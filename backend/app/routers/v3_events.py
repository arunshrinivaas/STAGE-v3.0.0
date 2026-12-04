"""PostgreSQL-native Event Management API router under ``/api/v3/events`` (Task 19B4).

Exposes authenticated organiser/provider/performer/admin event creation,
organiser-scoped listing, updates, publish/unpublish, Model 1 standard allocation
application, cancellation cascade, and event change history.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.outbox import OutboxRepository
from app.repositories.events import EventStatus
from app.repositories.users import UserRecord
from app.schemas.event import (
    EventCancelRequest,
    EventChangeHistoryResponse,
    EventCreate,
    EventResponse,
    EventUpdate,
)
from app.services.pg_auth import (
    get_pg_db_required,
    get_pg_optional_user,
    require_pg_role,
)
from app.services.pg_event_management import PostgresEventManagementService

router = APIRouter(prefix="/api/v3/events", tags=["v3-events"])


@router.get("/outbox/stats")
async def get_outbox_stats_v3(
    current_user: UserRecord = Depends(require_pg_role(["admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> dict:
    del current_user
    metrics = await OutboxRepository(session).get_metrics()
    return metrics.model_dump(mode="json")


@router.get("/outbox/dead-letter")
async def get_dead_letter_events_v3(
    limit: int = Query(50, ge=1, le=200),
    current_user: UserRecord = Depends(require_pg_role(["admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> list[dict]:
    del current_user
    rows = await OutboxRepository(session).get_dead_letter_events(limit=limit)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/outbox/{event_id}/redrive")
async def redrive_outbox_event_v3(
    event_id: str,
    reason: Optional[str] = Query(None),
    current_user: UserRecord = Depends(require_pg_role(["admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> dict:
    rec = await OutboxRepository(session).redrive_event(
        event_id=event_id,
        redriven_by=current_user.id,
        reason=reason,
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Outbox event not found or not eligible for redrive.")
    return rec.model_dump(mode="json")


@router.get("/my", response_model=List[EventResponse])
async def list_my_events_v3(
    status: Optional[EventStatus] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser", "performer", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[EventResponse]:
    """List events owned or managed by the authenticated user."""
    service = PostgresEventManagementService(session)
    return await service.list_my_events(
        current_user=current_user,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=EventResponse, status_code=201)
async def create_event_v3(
    payload: EventCreate,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "performer", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Create a new Model 1, Model 2, or Model 3 event in PostgreSQL."""
    service = PostgresEventManagementService(session)
    return await service.create_event(payload=payload, current_user=current_user)


@router.put("/{event_id}", response_model=EventResponse)
async def update_event_v3(
    event_id: str,
    payload: EventUpdate,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Update an owned event and record audit metadata in the transactional outbox."""
    service = PostgresEventManagementService(session)
    return await service.update_event(
        event_id=event_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{event_id}/publish", response_model=EventResponse)
async def publish_event_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Publish an unpublished/draft event (idempotent)."""
    service = PostgresEventManagementService(session)
    return await service.set_publish_state(
        event_id=event_id,
        publish=True,
        reason=payload.reason if payload else None,
        current_user=current_user,
    )


@router.post("/{event_id}/unpublish", response_model=EventResponse)
async def unpublish_event_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Unpublish an event from public discovery (idempotent)."""
    service = PostgresEventManagementService(session)
    return await service.set_publish_state(
        event_id=event_id,
        publish=False,
        reason=payload.reason if payload else None,
        current_user=current_user,
    )


@router.post("/{event_id}/apply-standard-allocation", response_model=EventResponse)
async def apply_standard_allocation_v3(
    event_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Apply standard Model 1 70/15/15 allocation to an unpublished incomplete event."""
    service = PostgresEventManagementService(session)
    return await service.apply_standard_allocation(
        event_id=event_id,
        current_user=current_user,
    )


@router.post("/{event_id}/cancel", response_model=EventResponse)
async def cancel_event_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    """Cancel an event with booking, digital pass, settlement reversal, and notification cascade."""
    service = PostgresEventManagementService(session)
    return await service.cancel_event(
        event_id=event_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/{event_id}/history", response_model=List[EventChangeHistoryResponse])
async def get_event_history_v3(
    event_id: str,
    limit: int = Query(100, ge=1, le=200),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[EventChangeHistoryResponse]:
    """Retrieve chronological change history for an event from transactional outbox records."""
    service = PostgresEventManagementService(session)
    return await service.get_event_history(
        event_id=event_id,
        current_user=current_user,
        limit=limit,
    )
