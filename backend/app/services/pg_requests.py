"""PostgreSQL-backed Performance Requests service (Task 19B6)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.performance_requests import (
    PerformanceRequestRecord,
    PerformanceRequestUpdate as RepoRequestUpdate,
    PerformanceRequestsRepository,
)
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRecord
from app.schemas.request import (
    PerformanceRequestCreate,
    PerformanceRequestResponse,
    PerformanceRequestStatusUpdate,
    PerformanceRequestUpdate,
    PitchWithdrawRequest,
    RequestStatusHistoryEntry,
)


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _serialize_request(r: PerformanceRequestRecord) -> PerformanceRequestResponse:
    return PerformanceRequestResponse(
        id=r.id,
        performerId=r.performer_id,
        performerName=r.performer_name,
        performerHandle=r.performer_handle,
        title=r.title,
        artForm=r.art_form,
        preferredLocation=r.preferred_location,
        venueId=r.venue_id,
        venueName=r.venue_name,
        date=r.date,
        time=r.time,
        expectedAudienceSize=r.expected_audience_size,
        budget=float(r.budget),
        currency=r.currency,
        description=r.description,
        status=r.status,
        reviewNote=r.review_note,
        createdAt=r.created_at,
        technicalRider=r.technical_rider or "",
        durationMinutes=r.duration_minutes or 60,
        notes=r.notes or "",
        updatedAt=r.updated_at.isoformat() if r.updated_at else None,
        statusHistory=[RequestStatusHistoryEntry(**h) for h in (r.status_history or [])],
        withdrawnAt=r.withdrawn_at.isoformat() if r.withdrawn_at else None,
        withdrawalReason=r.withdrawal_reason,
    )


class PostgresRequestsService:
    """Orchestrates performer venue pitch requests in PostgreSQL."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = PerformanceRequestsRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)

    async def _is_venue_host_or_admin(
        self,
        req: PerformanceRequestRecord,
        current_user: UserRecord,
    ) -> bool:
        if current_user.role in ("admin", "organiser"):
            return True
        if current_user.role == "provider" and req.venue_id:
            venue = await self.venues_repo.get_by_id(req.venue_id)
            if venue is not None and venue.provider_id == current_user.id:
                return True
        return False

    async def list_requests(
        self,
        *,
        current_user: UserRecord,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[PerformanceRequestResponse]:
        if current_user.role == "performer":
            rows = await self.repo.list_requests(
                performer_id=current_user.id,
                status=status,  # type: ignore[arg-type]
                limit=limit,
                offset=offset,
            )
        elif current_user.role == "provider":
            rows = await self.repo.list_for_venue_provider(
                provider_id=current_user.id,
                status=status,  # type: ignore[arg-type]
                limit=limit,
                offset=offset,
            )
        elif current_user.role in ("organiser", "admin"):
            rows = await self.repo.list_requests(
                status=status,  # type: ignore[arg-type]
                limit=limit,
                offset=offset,
            )
        else:
            raise HTTPException(status_code=403, detail="Forbidden: Role cannot list performance requests.")
        return [_serialize_request(r) for r in rows]

    async def get_request(
        self,
        *,
        request_id: str,
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        req = await self.repo.get_by_id(request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        is_owner = req.performer_id == current_user.id
        is_host = await self._is_venue_host_or_admin(req, current_user)
        if not (is_owner or is_host):
            raise HTTPException(status_code=403, detail="Forbidden: You cannot inspect this request.")
        return _serialize_request(req)

    async def create_request(
        self,
        *,
        payload: PerformanceRequestCreate,
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        if current_user.role not in ("performer", "admin"):
            raise HTTPException(status_code=403, detail="Forbidden: Only performers can submit requests.")

        venue_name = payload.venueName
        venue_provider_id: Optional[str] = None
        if payload.venueId:
            venue = await self.venues_repo.get_by_id(payload.venueId)
            if venue is None:
                raise HTTPException(status_code=404, detail=f"Venue '{payload.venueId}' not found.")
            if not venue.is_published or venue.status == "unpublished":
                raise HTTPException(status_code=400, detail="Cannot pitch to an unpublished venue.")
            venue_name = venue_name or venue.name
            venue_provider_id = venue.provider_id

        now_iso = _utc_iso_now()
        history_entry = {
            "timestamp": now_iso,
            "action": "created",
            "toStatus": "pending",
            "actorRole": current_user.role,
            "actorName": current_user.name,
            "note": "Performance pitch submitted.",
        }

        created = await self.repo.create_request(
            performer_id=current_user.id,
            performer_name=current_user.name,
            performer_handle=payload.performerHandle or f"@{current_user.name.lower().replace(' ', '.')}",
            title=payload.title,
            art_form=payload.artForm,
            preferred_location=payload.preferredLocation,
            venue_id=payload.venueId,
            venue_name=venue_name,
            date=payload.date,
            time_str=payload.time,
            expected_audience_size=payload.expectedAudienceSize,
            budget=Decimal(str(payload.budget)),
            currency=payload.currency or "₹",
            description=payload.description,
            technical_rider=payload.technicalRider,
            duration_minutes=payload.durationMinutes,
            notes=payload.notes,
            status="pending",
            status_history=[history_entry],
        )
        if created is None:
            raise HTTPException(status_code=409, detail="Performance request could not be created.")

        if venue_provider_id:
            await self.notifications_repo.create_notification(
                role="provider",
                recipient_id=venue_provider_id,
                title="New Performance Pitch",
                message=f"{current_user.name} pitched '{created.title}' for {venue_name or 'your venue'}.",
                notif_type="request",
                source_entity_id=created.id,
                source_entity_type="performance_request",
                dedup_key=f"performance_request.created:{venue_provider_id}:{created.id}",
                on_conflict_ignore=True,
            )

        await self.outbox_repo.record_event(
            event_type="performance_request.created",
            aggregate_type="performance_request",
            aggregate_id=created.id,
            payload={
                "id": created.id,
                "performer_id": current_user.id,
                "venue_id": created.venue_id,
                "title": created.title,
                "status": created.status,
                "timestamp": now_iso,
            },
        )
        return _serialize_request(created)

    async def update_request(
        self,
        *,
        request_id: str,
        payload: PerformanceRequestUpdate,
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        existing = await self.repo.get_by_id(request_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        if current_user.role != "admin" and existing.performer_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this performance request.")
        if existing.status in ("withdrawn", "approved", "rejected"):
            raise HTTPException(status_code=400, detail=f"Cannot edit a request in '{existing.status}' status.")

        upd_kwargs: Dict[str, Any] = {}
        if payload.title is not None:
            upd_kwargs["title"] = payload.title
        if payload.artForm is not None:
            upd_kwargs["art_form"] = payload.artForm
        if payload.preferredLocation is not None:
            upd_kwargs["preferred_location"] = payload.preferredLocation
        if payload.venueId is not None:
            upd_kwargs["venue_id"] = payload.venueId
        if payload.venueName is not None:
            upd_kwargs["venue_name"] = payload.venueName
        if payload.date is not None:
            upd_kwargs["date"] = payload.date
        if payload.time is not None:
            upd_kwargs["time"] = payload.time
        if payload.expectedAudienceSize is not None:
            upd_kwargs["expected_audience_size"] = payload.expectedAudienceSize
        if payload.budget is not None:
            upd_kwargs["budget"] = Decimal(str(payload.budget))
        if payload.description is not None:
            upd_kwargs["description"] = payload.description
        if payload.technicalRider is not None:
            upd_kwargs["technical_rider"] = payload.technicalRider
        if payload.durationMinutes is not None:
            upd_kwargs["duration_minutes"] = payload.durationMinutes
        if payload.notes is not None:
            upd_kwargs["notes"] = payload.notes

        updated = await self.repo.update_request(
            request_id=request_id,
            updates=RepoRequestUpdate(**upd_kwargs),
            performer_id=None if current_user.role == "admin" else current_user.id,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        return _serialize_request(updated)

    async def withdraw_request(
        self,
        *,
        request_id: str,
        payload: Optional[PitchWithdrawRequest],
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        existing = await self.repo.get_by_id(request_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        if current_user.role != "admin" and existing.performer_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this performance request.")
        if existing.status == "withdrawn":
            return _serialize_request(existing)

        reason = payload.reason if payload and payload.reason else "Withdrawn by performer."
        now_iso = _utc_iso_now()
        updated = await self.repo.transition_status(
            request_id=request_id,
            status="withdrawn",
            withdrawal_reason=reason,
            status_history_entry={
                "timestamp": now_iso,
                "action": "withdrawn",
                "fromStatus": existing.status,
                "toStatus": "withdrawn",
                "actorRole": current_user.role,
                "actorName": current_user.name,
                "note": reason,
            },
            performer_id=None if current_user.role == "admin" else current_user.id,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")

        await self.outbox_repo.record_event(
            event_type="performance_request.withdrawn",
            aggregate_type="performance_request",
            aggregate_id=request_id,
            payload={"id": request_id, "status": "withdrawn", "reason": reason, "timestamp": now_iso},
        )
        return _serialize_request(updated)

    async def resubmit_request(
        self,
        *,
        request_id: str,
        payload: Optional[PerformanceRequestUpdate],
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        existing = await self.repo.get_by_id(request_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        if current_user.role != "admin" and existing.performer_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this performance request.")
        if existing.status != "returned":
            raise HTTPException(status_code=400, detail="Only returned requests can be resubmitted.")

        if payload is not None:
            await self.update_request(request_id=request_id, payload=payload, current_user=current_user)

        now_iso = _utc_iso_now()
        updated = await self.repo.transition_status(
            request_id=request_id,
            status="pending",
            review_note="Resubmitted by performer.",
            status_history_entry={
                "timestamp": now_iso,
                "action": "resubmitted",
                "fromStatus": "returned",
                "toStatus": "pending",
                "actorRole": current_user.role,
                "actorName": current_user.name,
                "note": "Resubmitted by performer.",
            },
            performer_id=None if current_user.role == "admin" else current_user.id,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        return _serialize_request(updated)

    async def update_status(
        self,
        *,
        request_id: str,
        payload: PerformanceRequestStatusUpdate,
        current_user: UserRecord,
    ) -> PerformanceRequestResponse:
        if payload.status not in ("approved", "rejected", "returned"):
            raise HTTPException(status_code=400, detail="Status must be approved, rejected, or returned.")

        existing = await self.repo.get_by_id(request_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")
        if not await self._is_venue_host_or_admin(existing, current_user):
            raise HTTPException(status_code=403, detail="Forbidden: You are not authorized to review this request.")
        if existing.status == "withdrawn":
            raise HTTPException(status_code=400, detail="Cannot review a withdrawn performance request.")
        if existing.status == payload.status:
            return _serialize_request(existing)

        now_iso = _utc_iso_now()
        note = payload.reviewNote or f"Request marked '{payload.status}'."
        updated = await self.repo.transition_status(
            request_id=request_id,
            status=payload.status,  # type: ignore[arg-type]
            review_note=note,
            status_history_entry={
                "timestamp": now_iso,
                "action": f"status_{payload.status}",
                "fromStatus": existing.status,
                "toStatus": payload.status,
                "actorRole": current_user.role,
                "actorName": current_user.name,
                "note": note,
            },
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Performance request not found.")

        await self.notifications_repo.create_notification(
            role="performer",
            recipient_id=existing.performer_id,
            title="Performance Request Update",
            message=f"Your pitch '{existing.title}' was marked '{payload.status}': {note}",
            notif_type="approval" if payload.status == "approved" else "alert",
            source_entity_id=request_id,
            source_entity_type="performance_request",
            dedup_key=f"performance_request.{payload.status}:{existing.performer_id}:{request_id}",
            on_conflict_ignore=True,
        )
        await self.outbox_repo.record_event(
            event_type="performance_request.status_changed",
            aggregate_type="performance_request",
            aggregate_id=request_id,
            payload={
                "id": request_id,
                "performer_id": existing.performer_id,
                "status": payload.status,
                "review_note": note,
                "timestamp": now_iso,
            },
        )
        return _serialize_request(updated)
