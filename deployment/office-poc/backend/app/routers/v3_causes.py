"""PostgreSQL-native Cause Management API router under ``/api/v3/causes`` (Task 19B3).

Exposes authenticated organiser/admin cause creation, organiser-scoped listing,
updates, pause/resume/withdraw lifecycle transitions, and change history.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.causes import CauseStatus
from app.repositories.users import UserRecord
from app.schemas.cause import (
    CauseActionRequest,
    CauseChangeHistoryResponse,
    CauseCreate,
    CauseResponse,
    CauseUpdate,
)
from app.services.pg_auth import (
    get_pg_db_required,
    get_pg_optional_user,
    require_pg_role,
)
from app.services.pg_cause_management import PostgresCauseManagementService

router = APIRouter(prefix="/api/v3/causes", tags=["v3-causes"])


@router.get("/my", response_model=List[CauseResponse])
async def list_my_causes_v3(
    status: Optional[CauseStatus] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[CauseResponse]:
    """List cause campaigns owned by the authenticated organiser."""
    service = PostgresCauseManagementService(session)
    return await service.list_my_causes(
        current_user=current_user,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=CauseResponse, status_code=201)
async def create_cause_v3(
    payload: CauseCreate,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CauseResponse:
    """Create a new cause campaign owned by the authenticated organiser."""
    service = PostgresCauseManagementService(session)
    return await service.create_cause(payload=payload, current_user=current_user)


@router.put("/{cause_id}", response_model=CauseResponse)
async def update_cause_v3(
    cause_id: str,
    payload: CauseUpdate,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CauseResponse:
    """Update an owned cause campaign and record audit change history."""
    service = PostgresCauseManagementService(session)
    return await service.update_cause(
        cause_id=cause_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{cause_id}/pause", response_model=CauseResponse)
async def pause_cause_v3(
    cause_id: str,
    payload: Optional[CauseActionRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CauseResponse:
    """Pause an active cause campaign (idempotent if already paused)."""
    service = PostgresCauseManagementService(session)
    return await service.pause_cause(
        cause_id=cause_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{cause_id}/resume", response_model=CauseResponse)
async def resume_cause_v3(
    cause_id: str,
    payload: Optional[CauseActionRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CauseResponse:
    """Resume a paused cause campaign when organiser is verified (idempotent)."""
    service = PostgresCauseManagementService(session)
    return await service.resume_cause(
        cause_id=cause_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{cause_id}/withdraw", response_model=CauseResponse)
async def withdraw_cause_v3(
    cause_id: str,
    payload: Optional[CauseActionRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CauseResponse:
    """Withdraw/close a cause campaign if no active events or pending settlements exist."""
    service = PostgresCauseManagementService(session)
    return await service.withdraw_cause(
        cause_id=cause_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/{cause_id}/history", response_model=List[CauseChangeHistoryResponse])
async def get_cause_history_v3(
    cause_id: str,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[CauseChangeHistoryResponse]:
    """Retrieve chronological change history for a cause campaign."""
    service = PostgresCauseManagementService(session)
    return await service.get_cause_history(
        cause_id=cause_id,
        current_user=current_user,
        limit=limit,
        offset=offset,
    )
