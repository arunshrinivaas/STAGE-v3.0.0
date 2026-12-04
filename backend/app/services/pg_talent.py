"""PostgreSQL-backed Performer Opportunities & Applications service (Task 19B5).

Connects venue providers, organisers, and performers through Model 2 Open Talent
opportunities and ``performer_talent_applications`` within a single ``AsyncSession``
transaction, enforcing capacity limits, concurrency locks, ownership, and atomic
performer-event association on acceptance.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.cache_metadata import CacheMetadataRepository
from app.repositories.events import (
    EventRecord,
    EventUpdate as RepoEventUpdate,
    EventsRepository,
)
from app.repositories.exceptions import DuplicateEntityError
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.talent_applications import (
    TalentApplicationRecord,
    TalentApplicationsRepository,
)
from app.repositories.users import UserRecord
from app.schemas.event import EventCancelRequest, EventCreate, EventResponse, EventUpdate
from app.schemas.request import (
    TalentApplicationCreate,
    TalentApplicationResponse,
    TalentApplicationStatusUpdate,
    TalentApplicationWithdrawRequest,
)
from app.services.event_metadata import (
    embed_event_metadata,
    extract_and_sanitize_event_metadata,
)
from app.services.pg_discovery import _serialize_event
from app.services.pg_event_management import PostgresEventManagementService

MAX_APPLICATIONS_PER_SHOWCASE = 10
MAX_ACCEPTED_PERFORMERS_PER_SHOWCASE = 1
INACTIVE_OPPORTUNITY_STATUSES = frozenset(
    {"cancelled", "withdrawn", "unpublished", "draft", "closed", "completed"}
)


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _serialize_application(
    app: TalentApplicationRecord,
    *,
    event_title: Optional[str] = None,
) -> TalentApplicationResponse:
    return TalentApplicationResponse(
        id=app.id,
        eventId=app.event_id,
        eventTitle=app.event_title or event_title,
        performerId=app.performer_id,
        performerName=app.performer_name,
        performerHandle=app.performer_handle,
        artForm=app.art_form,
        sampleWorkUrl=app.sample_work_url,
        statement=app.statement,
        technicalRequirements=app.technical_requirements,
        status=app.status,
        statusReason=app.status_reason,
        appliedAt=app.applied_at.isoformat() if app.applied_at else "",
        updatedAt=app.updated_at.isoformat() if app.updated_at else None,
        withdrawnAt=app.withdrawn_at.isoformat() if app.withdrawn_at else None,
    )


class PostgresTalentService:
    """Orchestrates Model 2 opportunities and performer applications in PostgreSQL."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.apps_repo = TalentApplicationsRepository(session)
        self.events_repo = EventsRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.profiles_repo = PerformerProfilesRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.cache_repo = CacheMetadataRepository(session)
        self.event_mgmt = PostgresEventManagementService(session)

    async def _is_opportunity_owner(
        self,
        event: EventRecord,
        current_user: Optional[UserRecord],
    ) -> bool:
        if current_user is None:
            return False
        if current_user.role == "admin":
            return True
        if event.organiser_id and event.organiser_id == current_user.id:
            return True
        if current_user.role == "provider" and event.event_model == "model_2_open_talent" and event.venue_id:
            venue = await self.venues_repo.get_by_id(event.venue_id)
            if venue is not None and venue.provider_id == current_user.id:
                return True
        return False

    # ------------------------------------------------------------------
    # Opportunities (Model 2 Open Talent)
    # ------------------------------------------------------------------

    async def list_public_opportunities(
        self,
        *,
        current_user: Optional[UserRecord],
        venue_id: Optional[str] = None,
        category: Optional[str] = None,
        date: Optional[str] = None,
        city: Optional[str] = None,
        availability: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[EventResponse]:
        rows = await self.events_repo.list_events(
            venue_id=venue_id,
            event_model="model_2_open_talent",
            city=city,
            date_from=date,
            date_to=date,
            limit=limit,
            offset=offset,
        )
        is_admin = current_user is not None and current_user.role == "admin"
        results: List[EventResponse] = []
        for r in rows:
            meta, _ = extract_and_sanitize_event_metadata(r.description)
            opp_status = meta.get("opportunity_status")
            if r.status in INACTIVE_OPPORTUNITY_STATUSES or opp_status in INACTIVE_OPPORTUNITY_STATUSES:
                if not is_admin:
                    continue
            if category and category.strip().lower() not in r.art_form.lower():
                continue
            if availability and r.seat_status != availability:
                continue
            results.append(_serialize_event(r))
        return results

    async def get_opportunity(
        self,
        *,
        event_id: str,
        current_user: Optional[UserRecord],
    ) -> EventResponse:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None or ev.event_model != "model_2_open_talent":
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        meta, _ = extract_and_sanitize_event_metadata(ev.description)
        opp_status = meta.get("opportunity_status")
        is_inactive = ev.status in INACTIVE_OPPORTUNITY_STATUSES or opp_status in INACTIVE_OPPORTUNITY_STATUSES
        if is_inactive and not await self._is_opportunity_owner(ev, current_user):
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        return _serialize_event(ev)

    async def list_my_opportunities(
        self,
        *,
        current_user: UserRecord,
        limit: int = 100,
        offset: int = 0,
    ) -> List[EventResponse]:
        if current_user.role not in ("organiser", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only organisers, venue providers, or admins can list owned opportunities.",
            )
        if current_user.role == "admin":
            rows = await self.events_repo.list_events(
                event_model="model_2_open_talent",
                limit=limit,
                offset=offset,
            )
            return [_serialize_event(r) for r in rows]

        all_m2 = await self.events_repo.list_events(
            event_model="model_2_open_talent",
            limit=max(limit, 200),
            offset=0,
        )
        owned: List[EventResponse] = []
        for ev in all_m2:
            if await self._is_opportunity_owner(ev, current_user):
                owned.append(_serialize_event(ev))
        return owned[offset : offset + limit]

    async def create_opportunity(
        self,
        *,
        payload: EventCreate,
        current_user: UserRecord,
    ) -> EventResponse:
        if current_user.role not in ("organiser", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only venue providers, organisers, or admins can create opportunities.",
            )
        if payload.event_model != "model_2_open_talent":
            raise HTTPException(
                status_code=400,
                detail="Opportunities must use 'model_2_open_talent'.",
            )
        if not payload.venue_id:
            raise HTTPException(
                status_code=400,
                detail="An opportunity must reference a valid venueId.",
            )
        return await self.event_mgmt.create_event(payload=payload, current_user=current_user)

    async def update_opportunity(
        self,
        *,
        event_id: str,
        payload: EventUpdate,
        current_user: UserRecord,
    ) -> EventResponse:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None or ev.event_model != "model_2_open_talent":
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        return await self.event_mgmt.update_event(
            event_id=event_id,
            payload=payload,
            current_user=current_user,
        )

    async def set_opportunity_publish_state(
        self,
        *,
        event_id: str,
        publish: bool,
        reason: Optional[str],
        current_user: UserRecord,
    ) -> EventResponse:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None or ev.event_model != "model_2_open_talent":
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        return await self.event_mgmt.set_publish_state(
            event_id=event_id,
            publish=publish,
            reason=reason,
            current_user=current_user,
        )

    async def close_opportunity(
        self,
        *,
        event_id: str,
        payload: Optional[EventCancelRequest],
        current_user: UserRecord,
    ) -> EventResponse:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None or ev.event_model != "model_2_open_talent":
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        if not await self._is_opportunity_owner(ev, current_user):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You do not own this Open Talent opportunity.",
            )

        meta, clean_desc = extract_and_sanitize_event_metadata(ev.description)
        if ev.status == "completed" and meta.get("opportunity_status") == "closed":
            return _serialize_event(ev)

        updated_meta = dict(meta)
        updated_meta["opportunity_status"] = "closed"
        new_desc = embed_event_metadata(clean_desc, updated_meta)
        updated = await self.events_repo.update_event(
            event_id=event_id,
            updates=RepoEventUpdate(status="completed", description=new_desc),
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")

        await self.cache_repo.increment_generation(namespace="events")
        await self.cache_repo.increment_generation(namespace="talent")
        await self.outbox_repo.record_event(
            event_type="opportunity.closed",
            aggregate_type="event",
            aggregate_id=event_id,
            payload={
                "event_id": event_id,
                "actor_id": current_user.id,
                "reason": payload.reason if payload and payload.reason else "Opportunity closed by host",
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_event(updated)

    # ------------------------------------------------------------------
    # Performer Applications
    # ------------------------------------------------------------------

    async def submit_application(
        self,
        *,
        event_id: str,
        payload: TalentApplicationCreate,
        current_user: UserRecord,
    ) -> TalentApplicationResponse:
        if current_user.role not in ("performer", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only authenticated performers can submit talent applications.",
            )

        # Serialize concurrent submissions to the same opportunity
        await self.session.execute(
            text("SELECT id FROM events WHERE id = :eid FOR UPDATE"),
            {"eid": event_id},
        )

        event = await self.events_repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")

        if event.event_model != "model_2_open_talent":
            raise HTTPException(
                status_code=400,
                detail=f"Event '{event.title}' is not an open talent showcase (model: {event.event_model}).",
            )

        meta, _ = extract_and_sanitize_event_metadata(event.description)
        opp_status = meta.get("opportunity_status") or event.status
        if event.status in INACTIVE_OPPORTUNITY_STATUSES or opp_status in INACTIVE_OPPORTUNITY_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot apply: Open talent showcase '{event.title}' is {opp_status}.",
            )

        existing = await self.apps_repo.get_by_event_and_performer(
            event_id=event_id,
            performer_id=current_user.id,
        )
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate application: You have already applied for '{event.title}'.",
            )

        apps = await self.apps_repo.list_for_event(event_id=event_id, limit=100)
        active_count = sum(
            1 for a in apps if a.status in ("submitted", "under_review", "accepted")
        )
        if active_count >= MAX_APPLICATIONS_PER_SHOWCASE:
            raise HTTPException(
                status_code=400,
                detail=f"Performer application capacity reached for this showcase ({MAX_APPLICATIONS_PER_SHOWCASE} slots filled).",
            )

        profile = await self.profiles_repo.get_by_user_id(current_user.id)
        performer_handle = (
            profile.handle
            if profile is not None and profile.handle
            else f"@{current_user.name.lower().replace(' ', '.')}"
        )

        try:
            created = await self.apps_repo.create_application(
                event_id=event_id,
                performer_id=current_user.id,
                performer_name=current_user.name,
                performer_handle=performer_handle,
                art_form=payload.artForm,
                sample_work_url=payload.sampleWorkUrl,
                statement=payload.statement,
                technical_requirements=payload.technicalRequirements,
                status="submitted",
            )
        except DuplicateEntityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate application: You have already applied for '{event.title}'.",
            ) from exc

        target_recipient_id = event.organiser_id
        if not target_recipient_id and event.venue_id:
            venue = await self.venues_repo.get_by_id(event.venue_id)
            if venue is not None:
                target_recipient_id = venue.provider_id

        if target_recipient_id:
            await self.notifications_repo.create_notification(
                role="provider",
                recipient_id=target_recipient_id,
                title="New Open Talent Application",
                message=f"{current_user.name} applied to perform at '{event.title}' ({payload.artForm}).",
                notif_type="request",
                source_entity_id=created.id,
                source_entity_type="talent_application",
                dedup_key=f"talent_application.submitted:{target_recipient_id}:{created.id}",
                on_conflict_ignore=True,
            )

        await self.cache_repo.increment_generation(namespace="talent")
        await self.outbox_repo.record_event(
            event_type="talent_application.submitted",
            aggregate_type="talent_application",
            aggregate_id=created.id,
            payload={
                "id": created.id,
                "event_id": event_id,
                "event_title": event.title,
                "performer_id": current_user.id,
                "performer_name": current_user.name,
                "art_form": payload.artForm,
                "status": "submitted",
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_application(created, event_title=event.title)

    async def list_my_applications(
        self,
        *,
        current_user: UserRecord,
        limit: int = 100,
        offset: int = 0,
    ) -> List[TalentApplicationResponse]:
        if current_user.role not in ("performer", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only performers or admins can list personal applications.",
            )
        rows = await self.apps_repo.list_for_performer(
            performer_id=current_user.id,
            limit=limit,
            offset=offset,
        )
        return [_serialize_application(r) for r in rows]

    async def list_incoming_applications(
        self,
        *,
        current_user: UserRecord,
        limit: int = 100,
        offset: int = 0,
    ) -> List[TalentApplicationResponse]:
        if current_user.role not in ("organiser", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only organisers, venue providers, or admins can view incoming applications.",
            )
        rows = await self.apps_repo.list_for_organiser_or_provider(
            user_id=current_user.id,
            limit=limit,
            offset=offset,
        )
        return [_serialize_application(r) for r in rows]

    async def list_opportunity_applications(
        self,
        *,
        event_id: str,
        current_user: UserRecord,
        limit: int = 100,
        offset: int = 0,
    ) -> List[TalentApplicationResponse]:
        if current_user.role not in ("organiser", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only opportunity owners or admins can list applications.",
            )
        event = await self.events_repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")
        if not await self._is_opportunity_owner(event, current_user):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You do not own this Open Talent opportunity.",
            )
        rows = await self.apps_repo.list_for_event(
            event_id=event_id,
            limit=limit,
            offset=offset,
        )
        return [_serialize_application(r, event_title=event.title) for r in rows]

    async def get_application(
        self,
        *,
        application_id: str,
        current_user: UserRecord,
    ) -> TalentApplicationResponse:
        app = await self.apps_repo.get_by_id(application_id)
        if app is None:
            raise HTTPException(status_code=404, detail="Talent application not found.")
        event = await self.events_repo.get_by_id(app.event_id)
        is_owner = app.performer_id == current_user.id
        is_host = event is not None and await self._is_opportunity_owner(event, current_user)
        if not (is_owner or is_host):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You do not have permission to inspect this application.",
            )
        return _serialize_application(app, event_title=event.title if event else None)

    async def withdraw_application(
        self,
        *,
        application_id: str,
        payload: Optional[TalentApplicationWithdrawRequest],
        current_user: UserRecord,
    ) -> TalentApplicationResponse:
        if current_user.role not in ("performer", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only performers or admins can withdraw applications.",
            )
        existing = await self.apps_repo.get_by_id(application_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Talent application not found.")
        if current_user.role != "admin" and existing.performer_id != current_user.id:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You do not have permission to withdraw this application.",
            )

        event = await self.events_repo.get_by_id(existing.event_id)
        event_title = event.title if event else existing.event_title
        if existing.status == "withdrawn":
            return _serialize_application(existing, event_title=event_title)

        reason = payload.reason if payload and payload.reason else "Application withdrawn by performer."
        updated = await self.apps_repo.transition_status(
            application_id=application_id,
            status="withdrawn",
            status_reason=reason,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Talent application not found.")

        await self.cache_repo.increment_generation(namespace="talent")
        await self.outbox_repo.record_event(
            event_type="talent_application.withdrawn",
            aggregate_type="talent_application",
            aggregate_id=application_id,
            payload={
                "id": application_id,
                "event_id": existing.event_id,
                "event_title": event_title,
                "performer_id": existing.performer_id,
                "status": "withdrawn",
                "reason": reason,
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_application(updated, event_title=event_title)

    async def update_application_status(
        self,
        *,
        application_id: str,
        payload: TalentApplicationStatusUpdate,
        current_user: UserRecord,
    ) -> TalentApplicationResponse:
        if current_user.role not in ("organiser", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only opportunity owners or admins can review applications.",
            )
        if payload.status not in ("under_review", "accepted", "rejected"):
            raise HTTPException(
                status_code=400,
                detail="Invalid status. Allowed statuses: under_review, accepted, rejected.",
            )

        existing = await self.apps_repo.get_by_id(application_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Talent application not found.")

        # Serialize concurrent review/acceptance on the parent showcase
        await self.session.execute(
            text("SELECT id FROM events WHERE id = :eid FOR UPDATE"),
            {"eid": existing.event_id},
        )

        event = await self.events_repo.get_by_id(existing.event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Open talent opportunity not found.")

        if not await self._is_opportunity_owner(event, current_user):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only the opportunity owner or platform administrator can review this application.",
            )

        if existing.status == "withdrawn":
            raise HTTPException(
                status_code=400,
                detail="Cannot update status: Application has already been withdrawn by the performer.",
            )

        # Idempotent return when already in target status
        if existing.status == payload.status:
            return _serialize_application(existing, event_title=event.title)

        if payload.status == "accepted":
            event_apps = await self.apps_repo.list_for_event(event_id=event.id, limit=100)
            accepted_others = [
                a for a in event_apps if a.status == "accepted" and a.id != application_id
            ]
            if len(accepted_others) >= MAX_ACCEPTED_PERFORMERS_PER_SHOWCASE:
                raise HTTPException(
                    status_code=409,
                    detail="Selection capacity reached: an accepted performer is already assigned to this showcase.",
                )

            # Atomically associate the accepted performer with the Model 2 event
            handle = existing.performer_handle or f"@{existing.performer_name.lower().replace(' ', '.')}"
            await self.events_repo.update_event(
                event_id=event.id,
                updates=RepoEventUpdate(
                    performer_id=existing.performer_id,
                    performer_name=existing.performer_name,
                    performer_handle=handle,
                ),
            )

        previous_status = existing.status
        reason = payload.reason or f"Application status updated to {payload.status}."
        updated = await self.apps_repo.transition_status(
            application_id=application_id,
            status=payload.status,  # type: ignore[arg-type]
            status_reason=reason,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Talent application not found.")

        await self.notifications_repo.create_notification(
            role="performer",
            recipient_id=existing.performer_id,
            title="Talent Application Update",
            message=f"Your application for '{event.title}' has been marked '{payload.status}': {reason}",
            notif_type="approval",
            source_entity_id=application_id,
            source_entity_type="talent_application",
            dedup_key=f"talent_application.{payload.status}:{existing.performer_id}:{application_id}",
            on_conflict_ignore=True,
        )

        await self.cache_repo.increment_generation(namespace="talent")
        if payload.status == "accepted":
            await self.cache_repo.increment_generation(namespace="events")

        await self.outbox_repo.record_event(
            event_type="talent_application.status_changed",
            aggregate_type="talent_application",
            aggregate_id=application_id,
            payload={
                "id": application_id,
                "event_id": existing.event_id,
                "event_title": event.title,
                "performer_id": existing.performer_id,
                "status": payload.status,
                "previous_status": previous_status,
                "reason": reason,
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_application(updated, event_title=event.title)
