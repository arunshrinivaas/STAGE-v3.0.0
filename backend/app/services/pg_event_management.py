"""PostgreSQL-backed Event Management service for STAGE v3 (Task 19B4).

Implements event creation, organiser-scoped listing, updates, publish/unpublish,
standard Model 1 allocation application, cancellation cascade (bookings, passes,
settlement reversals, notifications), and audit history backed by PostgreSQL
repositories within the caller's ``AsyncSession``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any, Dict, List, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.bookings import BookingsRepository
from app.repositories.cache_metadata import CacheMetadataRepository
from app.repositories.causes import CausesRepository
from app.repositories.contributions import ContributionsRepository
from app.repositories.digital_passes import DigitalPassesRepository
from app.repositories.events import (
    EventRecord,
    EventStatus,
    EventUpdate as RepoEventUpdate,
    EventsRepository,
)
from app.repositories.exceptions import RepositoryIntegrityError
from app.repositories.financial_settlements import FinancialSettlementsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRecord
from app.schemas.event import (
    EventCancelRequest,
    EventChangeHistoryResponse,
    EventCreate,
    EventResponse,
    EventUpdate,
    assert_valid_event_discriminators,
)
from app.services.event_metadata import (
    embed_event_metadata,
    extract_and_sanitize_event_metadata,
)
from app.services.financial_settlement import (
    DEFAULT_CAUSE_PCT,
    DEFAULT_PERFORMER_PCT,
    DEFAULT_VENUE_PCT,
    resolve_model_1_allocation_state,
    validate_model_1_percentages,
)
from app.services.pg_discovery import _serialize_event


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class PostgresEventManagementService:
    """Orchestrates PostgreSQL event management within the caller's ``AsyncSession``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.events_repo = EventsRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.causes_repo = CausesRepository(session)
        self.bookings_repo = BookingsRepository(session)
        self.passes_repo = DigitalPassesRepository(session)
        self.contributions_repo = ContributionsRepository(session)
        self.settlements_repo = FinancialSettlementsRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.cache_repo = CacheMetadataRepository(session)

    async def _authorize_event_owner(
        self,
        event: EventRecord,
        current_user: UserRecord,
        *,
        action_label: str = "manage",
    ) -> None:
        if current_user.role == "admin":
            return

        if current_user.role == "provider":
            if event.event_model != "model_2_open_talent":
                raise HTTPException(
                    status_code=403,
                    detail="Forbidden: Venue providers may only manage Model 2 Open Talent opportunities.",
                )
            owns_via_venue = False
            if event.venue_id:
                venue = await self.venues_repo.get_by_id(event.venue_id)
                if venue is not None and venue.provider_id == current_user.id:
                    owns_via_venue = True
            if event.organiser_id != current_user.id and not owns_via_venue:
                raise HTTPException(
                    status_code=403,
                    detail=f"Forbidden: You do not have ownership rights to {action_label} this Open Talent opportunity.",
                )
            return

        if current_user.role != "organiser":
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Role '{current_user.role}' is not authorized to {action_label} events.",
            )

        if not event.organiser_id:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Unassigned legacy events can only be modified by an authorized administrator.",
            )
        if event.organiser_id != current_user.id:
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: You do not have ownership rights to {action_label} this showcase.",
            )

    async def create_event(
        self,
        *,
        payload: EventCreate,
        current_user: UserRecord,
    ) -> EventResponse:
        if current_user.role not in ("organiser", "performer", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Role '{current_user.role}' is not authorized to create events.",
            )

        try:
            assert_valid_event_discriminators(payload.event_model, payload.ticketing_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if current_user.role == "provider" and payload.event_model != "model_2_open_talent":
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Venue providers may only publish Model 2 Open Talent opportunities.",
            )

        if payload.total_seats <= 0:
            raise HTTPException(status_code=400, detail="total_seats must be greater than zero.")

        if payload.event_model == "model_1_commercial":
            c_pct = payload.cause_percentage if payload.cause_percentage is not None else DEFAULT_CAUSE_PCT
            p_pct = payload.performer_percentage if payload.performer_percentage is not None else DEFAULT_PERFORMER_PCT
            v_pct = payload.venue_percentage if payload.venue_percentage is not None else DEFAULT_VENUE_PCT
            is_valid_alloc, alloc_err = validate_model_1_percentages(c_pct, p_pct, v_pct, 0.0)
            if not is_valid_alloc:
                raise HTTPException(status_code=400, detail=alloc_err)
        elif payload.event_model == "model_2_open_talent":
            c_pct = 0.0
            p_pct = None
            v_pct = None
        else:
            if not payload.cause_id and not payload.beneficiary_name:
                raise HTTPException(
                    status_code=400,
                    detail="Model 3 Community Performance must identify a campaign or beneficiary.",
                )
            c_pct = 100.0
            p_pct = 0.0
            v_pct = 0.0

        cause_name = payload.cause_name
        if payload.cause_id:
            cause = await self.causes_repo.get_by_id(payload.cause_id)
            if cause is None:
                raise HTTPException(status_code=404, detail=f"Cause '{payload.cause_id}' not found.")
            if cause.status != "active":
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot link campaign '{cause.title}' to an event: campaign is {cause.status}.",
                )
            if not cause.organizer_verified:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot link campaign '{cause.title}': campaign organiser is not verified.",
                )
            cause_name = cause_name or cause.title

        venue_name = payload.venue_name or "The Vault Amphitheater"
        neighborhood = "Waterfront Arts"
        city = payload.city
        if payload.venue_id:
            venue = await self.venues_repo.get_by_id(payload.venue_id)
            if venue is None:
                raise HTTPException(status_code=404, detail=f"Venue '{payload.venue_id}' not found.")
            if current_user.role == "provider" and venue.provider_id != current_user.id:
                raise HTTPException(
                    status_code=403,
                    detail="Forbidden: You can only publish Open Talent opportunities for venues you own.",
                )
            if not venue.is_published or venue.status == "unpublished":
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot schedule event: Venue '{venue.name}' is currently unpublished and not accepting new events.",
                )
            if venue.availability_status in ("unavailable", "closed"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot schedule event: Venue '{venue.name}' is currently unavailable.",
                )
            venue_name = payload.venue_name or venue.name
            neighborhood = venue.neighborhood
            city = payload.city or venue.city

        if payload.event_model == "model_2_open_talent":
            price_label = (
                "Free entry / RSVP required"
                if payload.ticketing_type == "free_rsvp"
                else "Open Walk-in · Free Access"
            )
        elif payload.event_model == "model_3_cause_driven":
            price_label = payload.price_label or (
                "Free entry · Voluntary donations"
                if payload.ticketing_type != "paid_pass"
                else "₹250 Community Pass"
            )
        else:
            price_label = payload.price_label or f"₹{int(payload.ticket_price or 450)}"

        performer_name = payload.performer_name or current_user.name or "STAGE Ensemble"
        performer_handle = payload.performer_handle or f"@{performer_name.lower().replace(' ', '.')}"
        performer_id = payload.performer_id or current_user.id
        image_url = (
            payload.image_url
            or "https://images.unsplash.com/photo-1511192336575-5a79af67a629?w=900&auto=format&fit=crop&q=85"
        )

        meta_dict: Dict[str, Any] = {
            "event_model": payload.event_model,
            "ticketing_type": payload.ticketing_type,
            "performer_percentage": p_pct,
            "venue_percentage": v_pct,
            "platform_percentage": 0.0 if payload.event_model == "model_1_commercial" else None,
            "statutory_reserve_percentage": 0.0 if payload.event_model == "model_1_commercial" else None,
            "verification_tier": payload.verification_tier,
            "opportunity_status": "published",
        }
        if payload.attendance_mode is not None:
            meta_dict["attendance_mode"] = payload.attendance_mode
        if payload.seated_attendance is not None:
            meta_dict["seated_attendance"] = payload.seated_attendance
        if payload.standing_attendance is not None:
            meta_dict["standing_attendance"] = payload.standing_attendance
        if payload.mixed_capacity_limit is not None:
            meta_dict["mixed_capacity_limit"] = payload.mixed_capacity_limit

        persisted_description = embed_event_metadata(payload.description or "", meta_dict)
        event_id = f"evt-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        organiser_id = current_user.id if current_user.role in ("organiser", "provider", "admin") else None

        try:
            created = await self.events_repo.create_event(
                event_id=event_id,
                title=payload.title,
                performer_id=performer_id,
                performer_name=performer_name,
                performer_handle=performer_handle,
                performer_avatar_url="https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=160",
                performer_bio="STAGE Verified Performing Artist",
                art_form=payload.art_form,
                sub_genre=payload.sub_genre or "Classical",
                date=payload.date,
                time_str=payload.time,
                date_time_iso=f"{payload.date}T{payload.time}:00",
                venue_id=payload.venue_id,
                venue_name=venue_name,
                neighborhood=neighborhood,
                city=city,
                is_indoor=True,
                total_seats=payload.total_seats,
                available_seats=payload.total_seats,
                price_label=price_label,
                seat_status="available",
                image_url=image_url,
                description=persisted_description,
                cause_id=payload.cause_id,
                cause_name=cause_name,
                cause_percentage=Decimal(str(c_pct)),
                featured=False,
                is_demonstration=True,
                organiser_id=organiser_id,
                status="scheduled",
                event_model=payload.event_model,  # type: ignore[arg-type]
                ticketing_type=payload.ticketing_type,  # type: ignore[arg-type]
            )
        except RepositoryIntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="Event could not be created due to a data constraint conflict.",
            ) from exc

        if created is None:
            raise HTTPException(status_code=409, detail="Event could not be created.")

        await self.cache_repo.increment_generation(namespace="events")
        await self.outbox_repo.record_event(
            event_type="event.created",
            aggregate_type="event",
            aggregate_id=created.id,
            payload={
                "change_id": f"chg-{uuid.uuid4().hex[:12]}",
                "event_id": created.id,
                "title": created.title,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": "created",
                "changed_fields": ["title", "date", "time", "event_model", "ticketing_type"],
                "previous_values": {},
                "new_values": {
                    "title": created.title,
                    "event_model": created.event_model,
                    "ticketing_type": created.ticketing_type,
                    "status": created.status,
                },
                "reason": "Event created",
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_event(created)

    async def list_my_events(
        self,
        *,
        current_user: UserRecord,
        status: Optional[EventStatus] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[EventResponse]:
        if current_user.role not in ("organiser", "performer", "provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Role '{current_user.role}' is not authorized to list managed events.",
            )
        if current_user.role == "performer":
            rows = await self.events_repo.list_events(
                performer_id=current_user.id,
                status=status,
                limit=limit,
                offset=offset,
            )
        else:
            rows = await self.events_repo.list_events(
                organiser_id=current_user.id,
                status=status,
                limit=limit,
                offset=offset,
            )
        return [_serialize_event(r) for r in rows]

    async def update_event(
        self,
        *,
        event_id: str,
        payload: EventUpdate,
        current_user: UserRecord,
    ) -> EventResponse:
        existing = await self.events_repo.get_by_id(event_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self._authorize_event_owner(existing, current_user, action_label="edit")

        if existing.status in ("cancelled", "completed"):
            raise HTTPException(
                status_code=400,
                detail=f"Cannot edit an event with status '{existing.status}'.",
            )

        existing_meta, existing_clean_desc = extract_and_sanitize_event_metadata(existing.description)
        perf_pct_existing = existing_meta.get("performer_percentage")
        venue_pct_existing = existing_meta.get("venue_percentage")

        # Validate Model 1 allocation if any allocation field is touched
        alloc_updated = (
            payload.cause_percentage is not None
            or payload.performer_percentage is not None
            or payload.venue_percentage is not None
        )
        if alloc_updated:
            if existing.event_model == "model_1_commercial":
                eff_c = payload.cause_percentage if payload.cause_percentage is not None else float(existing.cause_percentage or 0)
                eff_p = payload.performer_percentage if payload.performer_percentage is not None else perf_pct_existing
                eff_v = payload.venue_percentage if payload.venue_percentage is not None else venue_pct_existing
                if eff_p is None or eff_v is None:
                    raise HTTPException(
                        status_code=400,
                        detail="Partial Model 1 allocation update rejected: Cause, Performer, and Venue percentages must all be provided.",
                    )
                ok, err = validate_model_1_percentages(float(eff_c), float(eff_p), float(eff_v), 0.0)
                if not ok:
                    raise HTTPException(status_code=400, detail=err)
            elif existing.event_model == "model_2_open_talent":
                raise HTTPException(
                    status_code=400,
                    detail="Cannot assign commercial revenue splits to Model 2 Open Talent events.",
                )

        if payload.venue_id is not None and payload.venue_id != existing.venue_id:
            v = await self.venues_repo.get_by_id(payload.venue_id)
            if v is None:
                raise HTTPException(status_code=404, detail=f"Venue '{payload.venue_id}' not found.")
            if not v.is_published or v.status == "unpublished":
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot move event to unpublished venue '{v.name}'.",
                )

        repo_kwargs: Dict[str, Any] = {}
        changed_fields: List[str] = []
        previous_values: Dict[str, Any] = {}
        new_values: Dict[str, Any] = {}

        if payload.total_seats is not None and payload.total_seats != existing.total_seats:
            booked_seats = max(0, existing.total_seats - existing.available_seats)
            if payload.total_seats < booked_seats:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot reduce total_seats below already booked seats ({booked_seats}).",
                )
            new_avail = payload.total_seats - booked_seats
            changed_fields.append("total_seats")
            previous_values["total_seats"] = existing.total_seats
            new_values["total_seats"] = payload.total_seats
            repo_kwargs["total_seats"] = payload.total_seats
            repo_kwargs["available_seats"] = new_avail

        scalar_pairs = (
            ("title", payload.title, existing.title),
            ("art_form", payload.art_form, existing.art_form),
            ("sub_genre", payload.sub_genre, existing.sub_genre),
            ("date", payload.date, existing.date),
            ("time", payload.time, existing.time),
            ("venue_id", payload.venue_id, existing.venue_id),
            ("venue_name", payload.venue_name, existing.venue_name),
            ("city", payload.city, existing.city),
            ("price_label", payload.price_label, existing.price_label),
            ("image_url", payload.image_url, existing.image_url),
        )
        for col_name, new_val, old_val in scalar_pairs:
            if new_val is not None and new_val != old_val:
                changed_fields.append(col_name)
                previous_values[col_name] = old_val
                new_values[col_name] = new_val
                repo_kwargs[col_name] = new_val

        if "date" in changed_fields or "time" in changed_fields:
            new_d = payload.date or existing.date
            new_t = payload.time or existing.time
            repo_kwargs["date_time_iso"] = f"{new_d}T{new_t}:00"

        if payload.cause_percentage is not None and Decimal(str(payload.cause_percentage)) != existing.cause_percentage:
            changed_fields.append("cause_percentage")
            previous_values["cause_percentage"] = float(existing.cause_percentage or 0)
            new_values["cause_percentage"] = float(payload.cause_percentage)
            repo_kwargs["cause_percentage"] = Decimal(str(payload.cause_percentage))

        desc_changed = payload.description is not None and payload.description != existing_clean_desc
        perf_changed = payload.performer_percentage is not None and payload.performer_percentage != perf_pct_existing
        venue_changed = payload.venue_percentage is not None and payload.venue_percentage != venue_pct_existing
        att_changed = payload.attendance_mode is not None and payload.attendance_mode != existing_meta.get("attendance_mode")
        opp_changed = payload.status is not None

        if desc_changed:
            changed_fields.append("description")
            previous_values["description"] = existing_clean_desc
            new_values["description"] = payload.description
        if perf_changed:
            changed_fields.append("performer_percentage")
            previous_values["performer_percentage"] = perf_pct_existing
            new_values["performer_percentage"] = payload.performer_percentage
        if venue_changed:
            changed_fields.append("venue_percentage")
            previous_values["venue_percentage"] = venue_pct_existing
            new_values["venue_percentage"] = payload.venue_percentage
        if opp_changed:
            changed_fields.append("status")
            previous_values["status"] = existing_meta.get("opportunity_status") or existing.status
            new_values["status"] = payload.status
            if payload.status == "closed":
                repo_kwargs["status"] = "completed"

        if (
            desc_changed
            or perf_changed
            or venue_changed
            or att_changed
            or opp_changed
            or payload.seated_attendance is not None
            or payload.standing_attendance is not None
            or payload.mixed_capacity_limit is not None
        ):
            updated_meta = dict(existing_meta)
            updated_meta.setdefault("event_model", existing.event_model)
            if payload.status in ("unpublished", "draft", "closed"):
                updated_meta["opportunity_status"] = payload.status
            elif payload.status == "scheduled":
                updated_meta["opportunity_status"] = "published"
            if payload.performer_percentage is not None:
                updated_meta["performer_percentage"] = payload.performer_percentage
            if payload.venue_percentage is not None:
                updated_meta["venue_percentage"] = payload.venue_percentage
            if payload.attendance_mode is not None:
                updated_meta["attendance_mode"] = payload.attendance_mode
            if payload.seated_attendance is not None:
                updated_meta["seated_attendance"] = payload.seated_attendance
            if payload.standing_attendance is not None:
                updated_meta["standing_attendance"] = payload.standing_attendance
            if payload.mixed_capacity_limit is not None:
                updated_meta["mixed_capacity_limit"] = payload.mixed_capacity_limit
            target_desc = payload.description if payload.description is not None else existing_clean_desc
            repo_kwargs["description"] = embed_event_metadata(target_desc, updated_meta)

        if not changed_fields:
            return _serialize_event(existing)

        updated = await self.events_repo.update_event(
            event_id=event_id,
            updates=RepoEventUpdate(**repo_kwargs),
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self.cache_repo.increment_generation(namespace="events")
        await self.outbox_repo.record_event(
            event_type="event.modified",
            aggregate_type="event",
            aggregate_id=event_id,
            payload={
                "change_id": f"chg-{uuid.uuid4().hex[:12]}",
                "event_id": event_id,
                "title": updated.title,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": "material" if any(f in {"date", "time", "venue_id", "total_seats", "price_label"} for f in changed_fields) else "minor",
                "changed_fields": changed_fields,
                "previous_values": previous_values,
                "new_values": new_values,
                "reason": payload.reason or "Event updated",
                "timestamp": _utc_iso_now(),
            },
        )
        if any(f in {"date", "time", "venue_id", "venue_name", "city", "neighborhood"} for f in changed_fields):
            try:
                from app.services.pg_journey_coordinator import JourneyCoordinator
                async with self.session.begin_nested():
                    await JourneyCoordinator(self.session).sync_event_changes(
                        event_id=event_id,
                        new_date=updated.date if "date" in changed_fields else None,
                        new_time=updated.time if "time" in changed_fields else None,
                        new_venue_name=updated.venue_name if ("venue_name" in changed_fields or "venue_id" in changed_fields) else None,
                        change_reason=payload.reason or "Organiser updated event schedule or venue",
                    )
            except Exception as j_exc:
                logger.warning("Journey sync failed for event %s: %s", event_id, j_exc)
        return _serialize_event(updated)

    async def set_publish_state(
        self,
        *,
        event_id: str,
        publish: bool,
        reason: Optional[str],
        current_user: UserRecord,
    ) -> EventResponse:
        existing = await self.events_repo.get_by_id(event_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self._authorize_event_owner(
            existing,
            current_user,
            action_label="publish" if publish else "unpublish",
        )

        if existing.status == "cancelled":
            raise HTTPException(status_code=400, detail="Cannot publish or unpublish a cancelled event.")

        existing_meta, clean_desc = extract_and_sanitize_event_metadata(existing.description)
        curr_opp = existing_meta.get("opportunity_status") or "published"
        target_opp = "published" if publish else "unpublished"
        if curr_opp == target_opp:
            return _serialize_event(existing)

        updated_meta = dict(existing_meta)
        updated_meta.setdefault("event_model", existing.event_model)
        updated_meta["opportunity_status"] = target_opp
        new_desc = embed_event_metadata(clean_desc, updated_meta)

        updated = await self.events_repo.update_event(
            event_id=event_id,
            updates=RepoEventUpdate(description=new_desc),
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self.cache_repo.increment_generation(namespace="events")
        await self.outbox_repo.record_event(
            event_type="event.published" if publish else "event.unpublished",
            aggregate_type="event",
            aggregate_id=event_id,
            payload={
                "change_id": f"chg-{uuid.uuid4().hex[:12]}",
                "event_id": event_id,
                "title": updated.title,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": "critical",
                "changed_fields": ["opportunity_status"],
                "previous_values": {"opportunity_status": curr_opp},
                "new_values": {"opportunity_status": target_opp},
                "reason": reason or ("Event published" if publish else "Event unpublished"),
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_event(updated)

    async def apply_standard_allocation(
        self,
        *,
        event_id: str,
        current_user: UserRecord,
    ) -> EventResponse:
        if current_user.role not in ("organiser", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Only an organiser or admin can apply standard allocation.",
            )

        existing = await self.events_repo.get_by_id(event_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self._authorize_event_owner(existing, current_user, action_label="update allocation on")

        if existing.event_model != "model_1_commercial":
            raise HTTPException(
                status_code=400,
                detail="Only Model 1 events can apply the standard 70/15/15 allocation.",
            )

        existing_meta, clean_desc = extract_and_sanitize_event_metadata(existing.description)
        if existing_meta.get("opportunity_status") not in ("unpublished", "draft"):
            raise HTTPException(
                status_code=400,
                detail="Only unpublished events can apply the standard 70/15/15 rule via this action.",
            )

        alloc_state = resolve_model_1_allocation_state(
            float(existing.cause_percentage or 0),
            existing_meta.get("performer_percentage"),
            existing_meta.get("venue_percentage"),
        )
        if alloc_state["allocation_complete"]:
            raise HTTPException(
                status_code=400,
                detail="Event already has a complete allocation; existing valid or legacy allocations cannot be silently overwritten.",
            )

        bookings = await self.bookings_repo.list_by_event(event_id=event_id, limit=1)
        contribs = await self.contributions_repo.list_by_event(event_id=event_id, limit=1)
        settlements = await self.settlements_repo.list_by_event(event_id=event_id, limit=1)
        if bookings or contribs or settlements:
            raise HTTPException(
                status_code=400,
                detail="Cannot modify allocation: event has existing bookings, payments, or settlements.",
            )

        prev_vals = {
            "cause_percentage": float(existing.cause_percentage or 0),
            "performer_percentage": existing_meta.get("performer_percentage"),
            "venue_percentage": existing_meta.get("venue_percentage"),
        }
        updated_meta = dict(existing_meta)
        updated_meta.update(
            {
                "event_model": "model_1_commercial",
                "performer_percentage": DEFAULT_PERFORMER_PCT,
                "venue_percentage": DEFAULT_VENUE_PCT,
                "platform_percentage": 0.0,
                "statutory_reserve_percentage": 0.0,
            }
        )
        new_desc = embed_event_metadata(clean_desc, updated_meta)
        updated = await self.events_repo.update_event(
            event_id=event_id,
            updates=RepoEventUpdate(
                cause_percentage=Decimal(str(DEFAULT_CAUSE_PCT)),
                description=new_desc,
            ),
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self.cache_repo.increment_generation(namespace="events")
        await self.outbox_repo.record_event(
            event_type="event.allocation_applied",
            aggregate_type="event",
            aggregate_id=event_id,
            payload={
                "change_id": f"chg-{uuid.uuid4().hex[:12]}",
                "event_id": event_id,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": "material",
                "changed_fields": ["cause_percentage", "performer_percentage", "venue_percentage"],
                "previous_values": prev_vals,
                "new_values": {
                    "cause_percentage": DEFAULT_CAUSE_PCT,
                    "performer_percentage": DEFAULT_PERFORMER_PCT,
                    "venue_percentage": DEFAULT_VENUE_PCT,
                },
                "reason": "Explicitly applied standard Model 1 70/15/15 allocation rule",
                "timestamp": _utc_iso_now(),
            },
        )
        return _serialize_event(updated)

    async def cancel_event(
        self,
        *,
        event_id: str,
        payload: Optional[EventCancelRequest],
        current_user: UserRecord,
    ) -> EventResponse:
        existing = await self.events_repo.get_by_id(event_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        await self._authorize_event_owner(existing, current_user, action_label="cancel")

        if existing.status == "completed":
            raise HTTPException(status_code=400, detail="Cannot cancel a completed showcase.")

        if existing.status == "cancelled":
            return _serialize_event(existing)

        reason = payload.reason.strip() if payload and payload.reason else "Cancelled by organiser"
        previous_status = existing.status

        updated = await self.events_repo.transition_status(
            event_id=event_id,
            status="cancelled",
            seat_status="cancelled",
            available_seats=0,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        # Cascade across active bookings, digital passes, and paid settlements
        bookings = await self.bookings_repo.list_by_event(event_id=event_id, limit=500)
        contribs = await self.contributions_repo.list_by_event(event_id=event_id, limit=500)
        contrib_by_booking = {c.booking_id: c for c in contribs if c.booking_id}

        for b in bookings:
            if b.status == "cancelled":
                continue
            is_paid = b.total_paid > Decimal("0.00")
            refund_status = "completed" if is_paid else "not_applicable"
            refund_amount = b.total_paid if is_paid else Decimal("0.00")

            await self.bookings_repo.cancel_booking(
                booking_id=b.id,
                reason=f"Showcase cancelled by organiser: {reason}",
                refund_status=refund_status,
                refund_amount=refund_amount,
            )
            await self.passes_repo.revoke_by_booking(booking_id=b.id, status="cancelled")

            if is_paid:
                c = contrib_by_booking.get(b.id)
                if c is not None:
                    stl = await self.settlements_repo.get_by_contribution_id(c.id)
                    if stl is not None and stl.status != "reversed":
                        await self.settlements_repo.transition_status(
                            settlement_id=stl.id,
                            status="reversed",
                        )
                        await self.settlements_repo.append_ledger_entry(
                            settlement_id=stl.id,
                            entry_type="reversal",
                            account="escrow",
                            amount=stl.net_distributable_amount or stl.gross_amount,
                            currency=stl.currency,
                            balance_after=Decimal("0.00"),
                            narrative=f"Event {event_id} cancelled: {reason}",
                        )
                        await self.outbox_repo.record_event(
                            event_id=f"ev-stlrev-{uuid.uuid4().hex[:12]}",
                            event_type="settlement.reversed",
                            aggregate_type="financial_settlement",
                            aggregate_id=stl.id,
                            payload={
                                "settlement_id": stl.id,
                                "booking_id": b.id,
                                "event_id": event_id,
                                "reason": reason,
                            },
                        )

                await self.outbox_repo.record_event(
                    event_type="payment.refund_simulated",
                    aggregate_type="payment_refund",
                    aggregate_id=f"ref-{b.id}",
                    payload={
                        "booking_id": b.id,
                        "event_id": event_id,
                        "refund_amount": float(refund_amount),
                        "currency": "₹",
                        "status": "completed",
                        "reason": f"Event cancelled: {reason}",
                        "is_simulated": True,
                    },
                )

            if b.user_id:
                await self.notifications_repo.create_notification(
                    role="audience",
                    recipient_id=b.user_id,
                    title=f"Notice: '{existing.title}' Cancelled",
                    message=f"'{existing.title}' has been cancelled. Reason: {reason}",
                    notif_type="alert",
                    source_entity_id=event_id,
                    source_entity_type="event",
                    dedup_key=f"event.cancelled:{b.user_id}:{event_id}",
                    on_conflict_ignore=True,
                )

        await self.cache_repo.increment_generation(namespace="events")
        await self.outbox_repo.record_event(
            event_type="event.cancelled",
            aggregate_type="event",
            aggregate_id=event_id,
            payload={
                "change_id": f"chg-{uuid.uuid4().hex[:12]}",
                "event_id": event_id,
                "title": existing.title,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": "critical",
                "changed_fields": ["status", "seat_status"],
                "previous_values": {"status": previous_status},
                "new_values": {"status": "cancelled", "seat_status": "cancelled"},
                "reason": reason,
                "timestamp": _utc_iso_now(),
            },
        )
        try:
            from app.services.pg_journey_coordinator import JourneyCoordinator
            async with self.session.begin_nested():
                coord = JourneyCoordinator(self.session)
                for j in await coord.repo.list_for_event(event_id):
                    await coord.cancel_journey(
                        booking_id=j["booking_id"],
                        reason=f"Event cancelled by organiser: {reason}",
                    )
        except Exception as j_exc:
            logger.warning("Journey cancellation sync failed for event %s: %s", event_id, j_exc)
        return _serialize_event(updated)

    async def get_event_history(
        self,
        *,
        event_id: str,
        current_user: Optional[UserRecord],
        limit: int = 100,
    ) -> List[EventChangeHistoryResponse]:
        existing = await self.events_repo.get_by_id(event_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")

        meta, _ = extract_and_sanitize_event_metadata(existing.description)
        opp_status = meta.get("opportunity_status")
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner = current_user is not None and existing.organiser_id == current_user.id
        if (existing.status == "cancelled" or opp_status in ("unpublished", "draft")) and not (is_admin or is_owner):
            raise HTTPException(status_code=404, detail="Event not found")

        outbox_rows = await self.outbox_repo.list_events(
            aggregate_type="event",
            aggregate_id=event_id,
            limit=limit,
        )
        history: List[EventChangeHistoryResponse] = []
        for row in reversed(outbox_rows):
            p = row.payload or {}
            history.append(
                EventChangeHistoryResponse(
                    id=str(p.get("change_id") or row.event_id),
                    eventId=event_id,
                    actorId=str(p.get("actor_id") or "system"),
                    actorName=p.get("actor_name"),
                    actorRole=str(p.get("actor_role") or "organiser"),
                    changeType=str(p.get("change_type") or row.event_type),
                    changedFields=list(p.get("changed_fields") or []),
                    previousValues=dict(p.get("previous_values") or {}),
                    newValues=dict(p.get("new_values") or {}),
                    reason=p.get("reason"),
                    createdAt=row.created_at.isoformat() if row.created_at else "",
                )
            )
        return history
