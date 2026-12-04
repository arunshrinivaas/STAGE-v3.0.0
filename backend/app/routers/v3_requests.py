"""PostgreSQL-native Performance Requests API router under ``/api/v3/requests`` (Task 19B6)."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRecord
from app.schemas.request import (
    PerformanceRequestCreate,
    PerformanceRequestResponse,
    PerformanceRequestStatusUpdate,
    PerformanceRequestUpdate,
    PitchWithdrawRequest,
)
from app.services.pg_auth import (
    get_pg_current_user,
    get_pg_db_required,
    require_pg_role,
)
from app.services.pg_requests import PostgresRequestsService

router = APIRouter(prefix="/api/v3/requests", tags=["v3-requests"])


@router.get("", response_model=List[PerformanceRequestResponse])
async def list_requests_v3(
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[PerformanceRequestResponse]:
    service = PostgresRequestsService(session)
    return await service.list_requests(
        current_user=current_user,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get("/{request_id}", response_model=PerformanceRequestResponse)
async def get_request_v3(
    request_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.get_request(request_id=request_id, current_user=current_user)


@router.post("", response_model=PerformanceRequestResponse, status_code=201)
async def create_request_v3(
    payload: PerformanceRequestCreate,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.create_request(payload=payload, current_user=current_user)


@router.put("/{request_id}", response_model=PerformanceRequestResponse)
async def update_request_v3(
    request_id: str,
    payload: PerformanceRequestUpdate,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.update_request(
        request_id=request_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{request_id}/withdraw", response_model=PerformanceRequestResponse)
async def withdraw_request_v3(
    request_id: str,
    payload: Optional[PitchWithdrawRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.withdraw_request(
        request_id=request_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{request_id}/resubmit", response_model=PerformanceRequestResponse)
async def resubmit_request_v3(
    request_id: str,
    payload: Optional[PerformanceRequestUpdate] = None,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.resubmit_request(
        request_id=request_id,
        payload=payload,
        current_user=current_user,
    )


@router.patch("/{request_id}/status", response_model=PerformanceRequestResponse)
async def update_request_status_v3(
    request_id: str,
    payload: PerformanceRequestStatusUpdate,
    current_user: UserRecord = Depends(require_pg_role(["provider", "organiser"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> PerformanceRequestResponse:
    service = PostgresRequestsService(session)
    return await service.update_status(
        request_id=request_id,
        payload=payload,
        current_user=current_user,
    )
