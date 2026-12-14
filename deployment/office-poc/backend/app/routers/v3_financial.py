"""PostgreSQL-backed v3 Contributions & Financial Settlements Router (Task 18B).

Exposed strictly under `/api/v3` without altering legacy SQLite endpoints.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import (
    CauseContributionSummary,
    SettlementAllocationRecord,
    SettlementLedgerRecord,
    SettlementRecord,
    SettlementStatus,
    UserRecord,
)
from app.repositories.exceptions import RepositoryError
from app.schemas.contribution import ContributionResponse, VoluntaryContributionCreate
from app.services.pg_auth import get_pg_current_user, get_pg_db_required, require_pg_role
from app.services.pg_financial_workflow import PostgresFinancialWorkflowService

router = APIRouter(prefix="/api/v3", tags=["Contributions & Settlements v3 (PostgreSQL)"])


class V3AllocationPreviewRequest(BaseModel):
    gross_amount: Decimal = Field(..., gt=0)
    refunds_and_deductions: Decimal = Field(Decimal("0.00"), ge=0)
    cause_pct: Optional[Decimal] = None
    performer_pct: Optional[Decimal] = None
    venue_pct: Optional[Decimal] = None
    platform_pct: Decimal = Decimal("0.00")


class V3SettlementTransitionRequest(BaseModel):
    status: SettlementStatus


class V3VoluntaryContributionResponse(BaseModel):
    contribution: ContributionResponse
    settlement: SettlementRecord


class V3SettlementDetailsResponse(BaseModel):
    settlement: SettlementRecord
    allocation: Optional[SettlementAllocationRecord]
    ledger: List[SettlementLedgerRecord]


def _get_financial_service(
    session: AsyncSession = Depends(get_pg_db_required),
) -> PostgresFinancialWorkflowService:
    return PostgresFinancialWorkflowService(session)


@router.post(
    "/causes/{cause_id}/contribute",
    response_model=V3VoluntaryContributionResponse,
    status_code=201,
)
async def v3_make_voluntary_contribution(
    cause_id: str,
    payload: VoluntaryContributionCreate,
    current_user: UserRecord = Depends(
        require_pg_role(["audience", "performer", "organiser"])
    ),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        contrib, settlement = await service.make_voluntary_contribution(
            cause_id=cause_id,
            payload=payload,
            authenticated_user=current_user,
        )
        return V3VoluntaryContributionResponse(
            contribution=contrib, settlement=settlement
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL contribution service is unavailable.",
        )


@router.get("/contributions", response_model=List[ContributionResponse])
async def v3_list_contributions(
    cause_id: Optional[str] = Query(None),
    event_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        return await service.list_contributions_for_user(
            authenticated_user=current_user,
            cause_id=cause_id,
            event_id=event_id,
            limit=limit,
            offset=offset,
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL contribution service is unavailable.",
        )


@router.get(
    "/causes/{cause_id}/contributions/summary",
    response_model=CauseContributionSummary,
)
async def v3_get_cause_contribution_summary(
    cause_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    del current_user
    try:
        return await service.get_cause_contribution_summary(cause_id=cause_id)
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL contribution service is unavailable.",
        )


@router.get("/settlements", response_model=List[SettlementRecord])
async def v3_list_settlements(
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        from sqlalchemy import text
        from app.repositories.financial_settlements import (
            _SETTLEMENT_COLUMNS,
            _SETTLEMENT_COLUMNS_ALIASED,
        )

        if current_user.role == "admin":
            cond = "WHERE status = :status" if status is not None else ""
            params: Dict[str, Any] = {"limit": limit, "offset": offset}
            if status is not None:
                params["status"] = status
            res = await service.session.execute(
                text(
                    f"SELECT {_SETTLEMENT_COLUMNS} FROM financial_settlements "
                    f"{cond} ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"
                ),
                params,
            )
            return [SettlementRecord.model_validate(dict(r)) for r in res.mappings().all()]

        conditions = ["(e.organiser_id = :organiser_id OR c.organizer_id = :organiser_id)"]
        params = {"organiser_id": current_user.id, "limit": limit, "offset": offset}
        if status is not None:
            conditions.append("fs.status = :status")
            params["status"] = status
        res = await service.session.execute(
            text(
                f"SELECT {_SETTLEMENT_COLUMNS_ALIASED} "
                "FROM financial_settlements fs "
                "JOIN events e ON fs.event_id = e.id "
                "LEFT JOIN causes c ON fs.campaign_id = c.id "
                f"WHERE {' AND '.join(conditions)} "
                "ORDER BY fs.created_at DESC, fs.id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        )
        return [SettlementRecord.model_validate(dict(r)) for r in res.mappings().all()]
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.post("/settlements/calculate-preview")
async def v3_preview_allocation(
    payload: V3AllocationPreviewRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
) -> Dict[str, Any]:
    del current_user
    alloc = PostgresFinancialWorkflowService.preview_model1_allocation(
        gross_amount=payload.gross_amount,
        refunds_and_deductions=payload.refunds_and_deductions,
        cause_pct=payload.cause_pct,
        performer_pct=payload.performer_pct,
        venue_pct=payload.venue_pct,
        platform_pct=payload.platform_pct,
    )
    return {"status": "success", "allocation": alloc}


@router.get("/events/{event_id}/settlements", response_model=List[SettlementRecord])
async def v3_list_event_settlements(
    event_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        return await service.list_event_settlements(
            event_id=event_id, authenticated_user=current_user
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.get("/settlements/{settlement_id}", response_model=V3SettlementDetailsResponse)
async def v3_get_settlement(
    settlement_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        stl, alloc, ledger = await service.get_settlement_details(
            settlement_id=settlement_id, authenticated_user=current_user
        )
        return V3SettlementDetailsResponse(
            settlement=stl, allocation=alloc, ledger=ledger
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.get(
    "/settlements/{settlement_id}/allocations",
    response_model=Optional[SettlementAllocationRecord],
)
async def v3_get_settlement_allocation(
    settlement_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        _, alloc, _ = await service.get_settlement_details(
            settlement_id=settlement_id, authenticated_user=current_user
        )
        return alloc
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.get(
    "/settlements/{settlement_id}/ledger",
    response_model=List[SettlementLedgerRecord],
)
async def v3_get_settlement_ledger(
    settlement_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        _, _, ledger = await service.get_settlement_details(
            settlement_id=settlement_id, authenticated_user=current_user
        )
        return ledger
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.post("/settlements/{settlement_id}/execute", response_model=SettlementRecord)
async def v3_execute_settlement(
    settlement_id: str,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        return await service.execute_settlement_disbursement(
            settlement_id=settlement_id, authenticated_user=current_user
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )


@router.post("/settlements/{settlement_id}/transition", response_model=SettlementRecord)
async def v3_transition_settlement_status(
    settlement_id: str,
    payload: V3SettlementTransitionRequest,
    current_user: UserRecord = Depends(require_pg_role(["organiser"])),
    service: PostgresFinancialWorkflowService = Depends(_get_financial_service),
):
    try:
        return await service.transition_settlement_status(
            settlement_id=settlement_id,
            target_status=payload.status,
            authenticated_user=current_user,
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL settlement service is unavailable.",
        )
