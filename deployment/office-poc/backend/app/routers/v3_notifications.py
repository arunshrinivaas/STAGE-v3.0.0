"""PostgreSQL-native Notifications API router under ``/api/v3/notifications`` (Task 19B6)."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.notifications import NotificationRecord, NotificationRepository
from app.repositories.users import UserRecord
from app.schemas.notification import NotificationResponse
from app.services.pg_auth import get_pg_current_user, get_pg_db_required

router = APIRouter(prefix="/api/v3/notifications", tags=["v3-notifications"])


def _serialize_notification(n: NotificationRecord) -> NotificationResponse:
    return NotificationResponse(
        id=n.id,
        role=n.role,
        title=n.title,
        message=n.message,
        timestamp=n.timestamp,
        read=bool(n.read),
        type=n.type,
        recipient_id=n.recipient_id,
        source_entity_id=n.source_entity_id,
        source_entity_type=n.source_entity_type,
        dedup_key=n.dedup_key,
    )


@router.get("", response_model=List[NotificationResponse])
async def list_notifications_v3(
    unread_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[NotificationResponse]:
    """List notifications visible to the authenticated user with per-user read state."""
    repo = NotificationRepository(session)
    rows = await repo.list_for_user(
        user_id=current_user.id,
        user_role=current_user.role,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )
    return [_serialize_notification(r) for r in rows]


@router.post("/mark-all-read")
async def mark_all_notifications_read_v3(
    role: Optional[str] = Query(None),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> dict:
    """Mark all visible notifications as read for the authenticated user."""
    repo = NotificationRepository(session)
    count = await repo.mark_all_as_read(
        user_id=current_user.id,
        user_role=current_user.role,
    )
    return {"status": "success", "message": f"Marked {count} notifications as read."}


@router.post("/{notification_id}/read")
@router.patch("/{notification_id}/read")
async def mark_notification_read_v3(
    notification_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> dict:
    """Mark a single visible notification as read (supports both POST and PATCH)."""
    repo = NotificationRepository(session)
    ok = await repo.mark_as_read(
        notification_id=notification_id,
        user_id=current_user.id,
        user_role=current_user.role,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"status": "success", "id": notification_id, "read": True}
