"""PostgreSQL-backed Cause Management service for STAGE v3 (Task 19B3).

Implements transactional cause campaign creation, organiser-scoped listing,
updates, pause/resume/withdraw lifecycle transitions, and change history
retrieval backed by ``CausesRepository``, ``EventsRepository``,
``FinancialSettlementsRepository``, ``OutboxRepository``,
``NotificationRepository``, and ``CacheMetadataRepository``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.cache_metadata import CacheMetadataRepository
from app.repositories.causes import (
    CauseChangeHistoryRecord,
    CauseRecord,
    CauseStatus,
    CauseUpdate as RepoCauseUpdate,
    CausesRepository,
)
from app.repositories.events import EventsRepository
from app.repositories.exceptions import RepositoryIntegrityError
from app.repositories.financial_settlements import FinancialSettlementsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.users import UserRecord
from app.schemas.cause import (
    CauseActionRequest,
    CauseChangeHistoryResponse,
    CauseCreate,
    CauseResponse,
    CauseUpdate,
)
from app.services.pg_discovery import _serialize_cause


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _authorize_cause_mutation(cause: CauseRecord, current_user: UserRecord) -> None:
    """Enforce organiser ownership or admin override on cause mutations."""
    if current_user.role == "admin":
        return
    if current_user.role != "organiser":
        raise HTTPException(
            status_code=403,
            detail="Forbidden: only an organizer or platform administrator can modify cause campaigns.",
        )
    if not cause.organizer_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: legacy cause campaigns without an assigned organizer can only be modified by an administrator.",
        )
    if cause.organizer_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: you do not have permission to manage this cause campaign.",
        )


def _serialize_history_entry(record: CauseChangeHistoryRecord) -> CauseChangeHistoryResponse:
    return CauseChangeHistoryResponse(
        id=record.id,
        causeId=record.cause_id,
        actorId=record.actor_id,
        actorName=record.actor_name,
        actorRole=record.actor_role,
        changeType=record.change_type,
        changedFields=record.changed_fields,
        previousValues=record.previous_values,
        newValues=record.new_values,
        reason=record.reason,
        createdAt=record.created_at.isoformat() if record.created_at else "",
    )


class PostgresCauseManagementService:
    """Orchestrates PostgreSQL cause management within the caller's ``AsyncSession``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.causes_repo = CausesRepository(session)
        self.events_repo = EventsRepository(session)
        self.settlements_repo = FinancialSettlementsRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.cache_repo = CacheMetadataRepository(session)

    async def list_my_causes(
        self,
        *,
        current_user: UserRecord,
        status: Optional[CauseStatus] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[CauseResponse]:
        if current_user.role not in ("organiser", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: only an organizer or platform administrator can list managed causes.",
            )
        rows = await self.causes_repo.list_causes(
            organizer_id=current_user.id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return [_serialize_cause(r) for r in rows]

    async def create_cause(
        self,
        *,
        payload: CauseCreate,
        current_user: UserRecord,
    ) -> CauseResponse:
        if current_user.role not in ("organiser", "admin"):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: only an organizer or platform administrator can create cause campaigns.",
            )

        if payload.targetAmount <= 0:
            raise HTTPException(status_code=400, detail="Target amount must be greater than zero.")

        existing = await self.causes_repo.get_by_title_ci(payload.title.strip())
        if existing is not None:
            raise HTTPException(status_code=409, detail="A campaign with this title already exists.")

        cause_id = f"cause-{int(time.time() * 1000)}"
        if await self.causes_repo.get_by_id(cause_id) is not None:
            cause_id = f"{cause_id}-{datetime.now(timezone.utc).microsecond}"

        org_name = payload.organizer.name if payload.organizer else "Compassion Arts Collective"
        org_type = payload.organizer.type if payload.organizer else "Grassroots Cultural Trust"
        org_verified = bool(payload.organizer.verified) if payload.organizer else True

        try:
            created = await self.causes_repo.create_cause(
                cause_id=cause_id,
                title=payload.title.strip(),
                tagline=payload.tagline,
                description=payload.description,
                target_amount=Decimal(str(payload.targetAmount)),
                currency=payload.currency or "₹",
                organizer_name=org_name,
                organizer_type=org_type,
                organizer_verified=org_verified,
                focus_area=payload.focusArea,
                image_url=payload.imageUrl
                or "https://images.unsplash.com/photo-1509062522246-3755977927d7?w=900&auto=format&fit=crop&q=85",
                is_demonstration=True,
                organizer_id=current_user.id,
                status="active",
            )
        except RepositoryIntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="A campaign with this title or identifier already exists.",
            ) from exc

        if created is None:
            raise HTTPException(status_code=409, detail="Cause campaign could not be created.")

        await self.causes_repo.record_change_history(
            cause_id=created.id,
            actor_id=current_user.id,
            actor_name=current_user.name,
            actor_role=current_user.role,
            change_type="created",
            changed_fields=["title", "target_amount", "focus_area", "status"],
            previous_values={},
            new_values={
                "title": created.title,
                "target_amount": float(created.target_amount),
                "focus_area": created.focus_area,
                "status": created.status,
            },
            reason="Cause campaign created",
        )

        await self.cache_repo.increment_generation(namespace="causes")

        await self.outbox_repo.record_event(
            event_type="campaign.created",
            aggregate_type="campaign",
            aggregate_id=created.id,
            payload={
                "id": created.id,
                "title": created.title,
                "tagline": created.tagline,
                "target_amount": float(created.target_amount),
                "currency": created.currency,
                "organizer_name": created.organizer_name,
                "organizer_id": current_user.id,
                "focus_area": created.focus_area,
            },
        )

        return _serialize_cause(created)

    async def update_cause(
        self,
        *,
        cause_id: str,
        payload: CauseUpdate,
        current_user: UserRecord,
    ) -> CauseResponse:
        existing = await self.causes_repo.get_by_id(cause_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        _authorize_cause_mutation(existing, current_user)

        if existing.status == "withdrawn":
            raise HTTPException(status_code=400, detail="Cannot edit a withdrawn cause campaign.")

        if payload.title and payload.title.strip().lower() != existing.title.strip().lower():
            duplicate = await self.causes_repo.get_by_title_ci(payload.title.strip())
            if duplicate is not None and duplicate.id != cause_id:
                raise HTTPException(
                    status_code=409,
                    detail="A campaign with this title already exists.",
                )

        if payload.targetAmount is not None and payload.targetAmount <= 0:
            raise HTTPException(status_code=400, detail="Target amount must be greater than zero.")

        changed_fields: List[str] = []
        previous_values: Dict[str, Any] = {}
        new_values: Dict[str, Any] = {}
        repo_updates: Dict[str, Any] = {}

        if payload.title is not None and payload.title.strip() != existing.title:
            clean_title = payload.title.strip()
            changed_fields.append("title")
            previous_values["title"] = existing.title
            new_values["title"] = clean_title
            repo_updates["title"] = clean_title

        if payload.tagline is not None and payload.tagline != existing.tagline:
            changed_fields.append("tagline")
            previous_values["tagline"] = existing.tagline
            new_values["tagline"] = payload.tagline
            repo_updates["tagline"] = payload.tagline

        if payload.description is not None and payload.description != existing.description:
            changed_fields.append("description")
            previous_values["description"] = existing.description
            new_values["description"] = payload.description
            repo_updates["description"] = payload.description

        if payload.targetAmount is not None and Decimal(str(payload.targetAmount)) != existing.target_amount:
            changed_fields.append("target_amount")
            previous_values["target_amount"] = float(existing.target_amount)
            new_values["target_amount"] = float(payload.targetAmount)
            repo_updates["target_amount"] = Decimal(str(payload.targetAmount))

        if payload.focusArea is not None and payload.focusArea != existing.focus_area:
            changed_fields.append("focus_area")
            previous_values["focus_area"] = existing.focus_area
            new_values["focus_area"] = payload.focusArea
            repo_updates["focus_area"] = payload.focusArea

        if payload.imageUrl is not None and payload.imageUrl != existing.image_url:
            changed_fields.append("image_url")
            previous_values["image_url"] = existing.image_url
            new_values["image_url"] = payload.imageUrl
            repo_updates["image_url"] = payload.imageUrl

        if payload.organizer is not None:
            if payload.organizer.name != existing.organizer_name:
                changed_fields.append("organizer_name")
                previous_values["organizer_name"] = existing.organizer_name
                new_values["organizer_name"] = payload.organizer.name
                repo_updates["organizer_name"] = payload.organizer.name
            if payload.organizer.type != existing.organizer_type:
                changed_fields.append("organizer_type")
                previous_values["organizer_type"] = existing.organizer_type
                new_values["organizer_type"] = payload.organizer.type
                repo_updates["organizer_type"] = payload.organizer.type
            if bool(payload.organizer.verified) != bool(existing.organizer_verified):
                if current_user.role != "admin":
                    raise HTTPException(
                        status_code=403,
                        detail="Only platform administrators can change verification status.",
                    )
                changed_fields.append("organizer_verified")
                previous_values["organizer_verified"] = bool(existing.organizer_verified)
                new_values["organizer_verified"] = bool(payload.organizer.verified)
                repo_updates["organizer_verified"] = bool(payload.organizer.verified)

        if not changed_fields:
            return _serialize_cause(existing)

        owner_filter = None if current_user.role == "admin" else current_user.id
        try:
            updated = await self.causes_repo.update_cause(
                cause_id=cause_id,
                updates=RepoCauseUpdate(**repo_updates),
                organizer_id=owner_filter,
            )
        except RepositoryIntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="Cause update conflicts with an existing record.",
            ) from exc

        if updated is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        await self._record_audit_and_events(
            cause=updated,
            current_user=current_user,
            change_type="details_update",
            changed_fields=changed_fields,
            previous_values=previous_values,
            new_values=new_values,
            reason=payload.reason or "Cause campaign details updated",
            outbox_event_type="cause.modified",
        )
        return _serialize_cause(updated)

    async def pause_cause(
        self,
        *,
        cause_id: str,
        payload: Optional[CauseActionRequest],
        current_user: UserRecord,
    ) -> CauseResponse:
        existing = await self.causes_repo.get_by_id(cause_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        _authorize_cause_mutation(existing, current_user)

        if existing.status == "withdrawn":
            raise HTTPException(status_code=400, detail="Cannot pause a withdrawn cause campaign.")

        if existing.status == "paused":
            return _serialize_cause(existing)

        reason = payload.reason if payload and payload.reason else "Campaign paused by organiser"
        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.causes_repo.transition_status(
            cause_id=cause_id,
            status="paused",
            status_reason=reason,
            organizer_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        await self._record_audit_and_events(
            cause=updated,
            current_user=current_user,
            change_type="status_change",
            changed_fields=["status", "paused_at", "status_reason"],
            previous_values={"status": existing.status},
            new_values={
                "status": "paused",
                "paused_at": updated.paused_at.isoformat() if updated.paused_at else _utc_iso_now(),
                "status_reason": reason,
            },
            reason=reason,
            outbox_event_type="cause.paused",
        )
        return _serialize_cause(updated)

    async def resume_cause(
        self,
        *,
        cause_id: str,
        payload: Optional[CauseActionRequest],
        current_user: UserRecord,
    ) -> CauseResponse:
        existing = await self.causes_repo.get_by_id(cause_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        _authorize_cause_mutation(existing, current_user)

        if existing.status == "withdrawn":
            raise HTTPException(status_code=400, detail="Cannot resume a withdrawn cause campaign.")

        if existing.status == "active":
            return _serialize_cause(existing)

        if not existing.organizer_verified:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Cannot resume campaign: campaign organiser must be verified by "
                    "the platform before resuming public campaigns."
                ),
            )

        reason = payload.reason if payload and payload.reason else "Campaign resumed by organiser"
        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.causes_repo.transition_status(
            cause_id=cause_id,
            status="active",
            status_reason=reason,
            organizer_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        await self._record_audit_and_events(
            cause=updated,
            current_user=current_user,
            change_type="status_change",
            changed_fields=["status", "status_reason"],
            previous_values={"status": existing.status},
            new_values={"status": "active", "status_reason": reason},
            reason=reason,
            outbox_event_type="cause.active",
        )
        return _serialize_cause(updated)

    async def withdraw_cause(
        self,
        *,
        cause_id: str,
        payload: Optional[CauseActionRequest],
        current_user: UserRecord,
    ) -> CauseResponse:
        existing = await self.causes_repo.get_by_id(cause_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        _authorize_cause_mutation(existing, current_user)

        if existing.status == "withdrawn":
            return _serialize_cause(existing)

        # Safeguard 1: Active scheduled events linked to this cause
        linked_events = await self.events_repo.list_events(cause_id=cause_id, limit=100)
        active_events = [
            ev for ev in linked_events if ev.status not in ("cancelled", "completed")
        ]
        if active_events:
            event_titles = ", ".join(
                f"'{ev.title}' ({ev.status})" for ev in active_events[:3]
            )
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot withdraw campaign '{existing.title}': {len(active_events)} active "
                    f"event(s) ({event_titles}) are linked to this cause. Active events must be "
                    "completed or cancelled before withdrawal."
                ),
            )

        # Safeguard 2: Pending financial settlements must be reconciled first
        pending_settlements = await self.settlements_repo.list_by_cause(
            cause_id=cause_id,
            status="pending",
            limit=20,
        )
        if pending_settlements:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot withdraw campaign '{existing.title}': {len(pending_settlements)} "
                    "pending financial settlement(s) exist. Outstanding settlements must be "
                    "processed or reconciled first."
                ),
            )

        reason = (
            payload.reason
            if payload and payload.reason
            else "Campaign formally withdrawn/closed by organiser"
        )
        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.causes_repo.transition_status(
            cause_id=cause_id,
            status="withdrawn",
            status_reason=reason,
            organizer_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        await self._record_audit_and_events(
            cause=updated,
            current_user=current_user,
            change_type="status_change",
            changed_fields=["status", "withdrawn_at", "status_reason"],
            previous_values={"status": existing.status},
            new_values={
                "status": "withdrawn",
                "withdrawn_at": updated.withdrawn_at.isoformat() if updated.withdrawn_at else _utc_iso_now(),
                "status_reason": reason,
            },
            reason=reason,
            outbox_event_type="cause.withdrawn",
        )
        return _serialize_cause(updated)

    async def get_cause_history(
        self,
        *,
        cause_id: str,
        current_user: Optional[UserRecord],
        limit: int = 100,
        offset: int = 0,
    ) -> List[CauseChangeHistoryResponse]:
        existing = await self.causes_repo.get_by_id(cause_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        is_admin = current_user is not None and current_user.role == "admin"
        is_owner = current_user is not None and existing.organizer_id == current_user.id
        if existing.status in ("paused", "withdrawn") and not (is_admin or is_owner):
            raise HTTPException(status_code=404, detail="Campaign not found")

        records = await self.causes_repo.get_change_history(
            cause_id=cause_id,
            limit=limit,
            offset=offset,
        )
        return [_serialize_history_entry(r) for r in records]

    async def _record_audit_and_events(
        self,
        *,
        cause: CauseRecord,
        current_user: UserRecord,
        change_type: str,
        changed_fields: List[str],
        previous_values: Dict[str, Any],
        new_values: Dict[str, Any],
        reason: str,
        outbox_event_type: str,
    ) -> None:
        now_iso = _utc_iso_now()
        notification_ids: List[str] = []

        # Notify cause organiser (if present) and performers of linked active events
        recipients: Dict[str, str] = {}
        if cause.organizer_id:
            recipients[cause.organizer_id] = "organiser"

        linked_events = await self.events_repo.list_events(cause_id=cause.id, limit=50)
        for ev in linked_events:
            if ev.status not in ("cancelled", "completed") and ev.performer_id:
                recipients.setdefault(ev.performer_id, "performer")

        notif_msg = (
            f"Cause campaign '{cause.title}' status updated to '{cause.status}'."
            if change_type == "status_change"
            else f"Cause campaign '{cause.title}' details updated ({', '.join(changed_fields)})."
        )

        for uid, urole in recipients.items():
            created_notif = await self.notifications_repo.create_notification(
                role=urole,
                recipient_id=uid,
                title=f"Cause Campaign: {cause.title}",
                message=notif_msg,
                notif_type="alert",
                source_entity_id=cause.id,
                source_entity_type="cause",
                dedup_key=f"{outbox_event_type}:{uid}:{cause.id}:{int(time.time() * 1000)}",
                on_conflict_ignore=True,
            )
            if created_notif is not None:
                notification_ids.append(created_notif.id)

        history_rec = await self.causes_repo.record_change_history(
            cause_id=cause.id,
            actor_id=current_user.id,
            actor_name=current_user.name,
            actor_role=current_user.role,
            change_type=change_type,  # type: ignore[arg-type]
            changed_fields=changed_fields,
            previous_values=previous_values,
            new_values=new_values,
            reason=reason,
            notification_refs=notification_ids,
        )

        await self.cache_repo.increment_generation(namespace="causes")

        await self.outbox_repo.record_event(
            event_type=outbox_event_type,
            aggregate_type="cause",
            aggregate_id=cause.id,
            payload={
                "change_id": history_rec.id,
                "cause_id": cause.id,
                "cause_title": cause.title,
                "actor_id": current_user.id,
                "actor_name": current_user.name,
                "actor_role": current_user.role,
                "change_type": change_type,
                "changed_fields": changed_fields,
                "previous_values": previous_values,
                "new_values": new_values,
                "reason": reason,
                "notification_ids": notification_ids,
                "timestamp": now_iso,
            },
        )
