"""PostgreSQL-backed v3 Reminders router (Task 26.1).

Exposes `/api/v3/reminders` backed by `UserRemindersRepository` without altering
legacy SQLite `/api/reminders` routes.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.exceptions import RepositoryError
from app.repositories.user_reminders import (
    ReminderCategory,
    ReminderStatus,
    UserRemindersRepository,
)
from app.repositories.users import UserRecord
from app.services.pg_auth import get_pg_current_user, get_pg_db_required
from app.services.timezone_service import (
    get_user_timezone,
    parse_local_date_time_to_utc,
    utc_to_local,
)

router = APIRouter(prefix="/api/v3/reminders", tags=["Reminders v3 (PostgreSQL)"])


class V3ReminderCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    category: ReminderCategory = "custom"
    target_date: str = Field(..., min_length=4, max_length=32)
    target_time: Optional[str] = "19:00"
    venue: Optional[str] = ""
    advance_hours: int = Field(default=2, ge=0, le=168)

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_legacy_category(cls, value: Any) -> Any:
        if value in (None, "", "event"):
            return "custom"
        return value


class V3ReminderRescheduleRequest(BaseModel):
    new_date: str = Field(..., min_length=4, max_length=32)
    new_time: Optional[str] = "19:00"


class V3ReminderStatusRequest(BaseModel):
    status: ReminderStatus


@router.get("")
async def v3_list_reminders(
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    """List pending, completed, and missed reminders for the authenticated user."""
    try:
        user_tz = await get_user_timezone(session, current_user.id)
        repo = UserRemindersRepository(session)
        rows = await repo.list_for_user(
            user_id=current_user.id,
            include_cancelled=False,
            limit=200,
        )
        serialized: list[dict[str, Any]] = []
        for r in rows:
            item = r.model_dump(mode="json")
            if r.target_timestamp:
                try:
                    parsed_ts = datetime.fromisoformat(r.target_timestamp.replace("Z", "+00:00"))
                    local_dt = utc_to_local(parsed_ts, user_tz)
                    item["target_date"] = local_dt.strftime("%Y-%m-%d")
                    item["target_time"] = local_dt.strftime("%H:%M")
                    item["target_timestamp"] = local_dt.isoformat()
                except ValueError:
                    pass
            serialized.append(item)
        pending = [r for r in serialized if r["status"] == "pending"]
        completed = [r for r in serialized if r["status"] == "completed"]
        missed = [r for r in serialized if r["status"] == "missed"]
        return {
            "pending": pending,
            "completed": completed,
            "missed": missed,
            "total": len(serialized),
            "timezone": user_tz,
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")


@router.post("", status_code=201)
async def v3_create_reminder(
    payload: V3ReminderCreateRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    """Create a reminder for the authenticated user."""
    try:
        user_tz = await get_user_timezone(session, current_user.id)
        time_val = payload.target_time or "19:00"
        utc_dt = parse_local_date_time_to_utc(
            payload.target_date,
            time_val,
            user_tz,
            dst_policy="reject",
        )
        rec = await UserRemindersRepository(session).create_reminder(
            user_id=current_user.id,
            title=payload.title.strip(),
            category=payload.category,
            target_date=payload.target_date,
            target_time=time_val,
            target_timestamp=utc_dt.isoformat(),
            venue=payload.venue or "",
            status="pending",
            advance_hours=payload.advance_hours,
        )
        if rec is None:
            raise HTTPException(status_code=500, detail="Failed to create reminder.")
        return {
            "status": "success",
            "id": rec.id,
            "reminder": rec.model_dump(mode="json"),
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")


@router.patch("/{reminder_id}/reschedule")
async def v3_reschedule_reminder(
    reminder_id: str,
    payload: V3ReminderRescheduleRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    """Reschedule an owned reminder and reset status to pending."""
    try:
        user_tz = await get_user_timezone(session, current_user.id)
        time_val = payload.new_time or "19:00"
        utc_dt = parse_local_date_time_to_utc(
            payload.new_date,
            time_val,
            user_tz,
            dst_policy="reject",
        )
        rec = await UserRemindersRepository(session).reschedule_reminder(
            reminder_id=reminder_id,
            user_id=current_user.id,
            new_date=payload.new_date,
            new_time=time_val,
            target_timestamp=utc_dt.isoformat(),
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="Reminder not found.")
        return {
            "status": "success",
            "message": f"Reminder rescheduled to {payload.new_date} {payload.new_time or '19:00'}",
            "reminder": rec.model_dump(mode="json"),
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")


@router.patch("/{reminder_id}/status")
async def v3_update_reminder_status(
    reminder_id: str,
    payload: V3ReminderStatusRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    """Update status of an owned reminder."""
    try:
        rec = await UserRemindersRepository(session).update_status(
            reminder_id=reminder_id,
            user_id=current_user.id,
            status=payload.status,
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="Reminder not found.")
        return {
            "status": "success",
            "message": f"Reminder marked as {payload.status}",
            "reminder": rec.model_dump(mode="json"),
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")


@router.delete("/{reminder_id}")
async def v3_delete_reminder(
    reminder_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    """Cancel/soft-delete an owned reminder."""
    try:
        rec = await UserRemindersRepository(session).update_status(
            reminder_id=reminder_id,
            user_id=current_user.id,
            status="cancelled",
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="Reminder not found.")
        return {
            "status": "success",
            "message": "Reminder cancelled",
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")
