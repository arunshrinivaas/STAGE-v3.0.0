"""PostgreSQL-native Autonomous Performer Operations API router under ``/api/v3/performer-ops`` (Task 27.3)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.performer_operations import CommitmentType
from app.repositories.users import UserRecord
from app.services.pg_auth import get_pg_db_required, require_pg_role
from app.services.pg_performer_ops_service import PerformerOperationsService

router = APIRouter(prefix="/api/v3/performer-ops", tags=["v3-performer-ops"])


class PerformerProfileUpsertPayload(BaseModel):
    stage_name: Optional[str] = None
    categories_json: Optional[List[str]] = None
    genres_json: Optional[List[str]] = None
    styles_json: Optional[List[str]] = None
    experience_level: Optional[str] = None
    years_experience: Optional[int] = None
    city: Optional[str] = None
    service_area: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    coords_verified: Optional[bool] = None
    languages_json: Optional[List[str]] = None
    formats_json: Optional[List[str]] = None
    is_group: Optional[bool] = None
    group_members_json: Optional[List[Dict[str, Any]]] = None
    equipment_requirements_json: Optional[List[str]] = None
    technical_rider: Optional[str] = None
    preferred_venue_categories_json: Optional[List[str]] = None
    preferred_event_categories_json: Optional[List[str]] = None
    min_compensation: Optional[Decimal] = None
    compensation_currency: Optional[str] = None
    availability_prefs_json: Optional[Dict[str, Any]] = None
    travel_prefs_json: Optional[Dict[str, Any]] = None
    career_objectives: Optional[str] = None
    monitoring_enabled: Optional[bool] = None
    autonomy_policy_json: Optional[Dict[str, Any]] = None


class PortfolioAssetCreatePayload(BaseModel):
    asset_type: str
    title: str
    description: Optional[str] = None
    url_or_ref: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    is_private: bool = False
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ApplicationPreparePayload(BaseModel):
    event_id: str
    statement_override: Optional[str] = None
    technical_requirements_override: Optional[str] = None


class ApplicationSubmitPayload(BaseModel):
    approval_id: Optional[str] = None


class FollowupEmailPayload(BaseModel):
    recipient_email: str
    subject: Optional[str] = None
    body_text: Optional[str] = None


class CalendarCommitmentCreatePayload(BaseModel):
    commitment_type: CommitmentType = "REHEARSAL"
    title: str
    start_utc: datetime
    end_utc: datetime
    event_id: Optional[str] = None
    application_workflow_id: Optional[str] = None
    venue_name: Optional[str] = None
    travel_minutes: Optional[int] = None
    travel_verified: bool = False
    schedule_reminder: bool = True


@router.get("/profile")
async def get_performer_ops_profile_v3(
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    res = await svc.get_profile(current_user=current_user)
    return {
        "user_id": res["user_id"],
        "base_profile": res["base_profile"].model_dump(mode="json") if res["base_profile"] else None,
        "operations_profile": res["operations_profile"].model_dump(mode="json") if res["operations_profile"] else None,
    }


@router.put("/profile")
async def upsert_performer_ops_profile_v3(
    payload: PerformerProfileUpsertPayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    prof = await svc.upsert_profile(
        current_user=current_user,
        fields=payload.model_dump(exclude_none=True),
    )
    return prof.model_dump(mode="json")


@router.get("/portfolio")
async def list_portfolio_assets_v3(
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = PerformerOperationsService(session)
    assets = await svc.list_portfolio_assets(current_user=current_user)
    return [a.model_dump(mode="json") for a in assets]


@router.post("/portfolio", status_code=201)
async def add_portfolio_asset_v3(
    payload: PortfolioAssetCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    asset = await svc.add_portfolio_asset(
        current_user=current_user,
        asset_type=payload.asset_type,
        title=payload.title,
        description=payload.description,
        url_or_ref=payload.url_or_ref,
        tags=payload.tags,
        is_private=payload.is_private,
        metadata=payload.metadata,
    )
    return asset.model_dump(mode="json")


@router.get("/portfolio/{asset_id}")
async def get_portfolio_asset_v3(
    asset_id: str,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    asset = await svc.get_portfolio_asset(asset_id=asset_id, current_user=current_user)
    return asset.model_dump(mode="json")


@router.post("/opportunities/discover")
async def discover_opportunities_v3(
    notify_new: bool = Query(False),
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    res = await svc.discover_opportunities(current_user=current_user, notify_new=notify_new)
    res["matches"] = [
        {**m, "match": m["match"].model_dump(mode="json")}
        for m in res["matches"]
    ]
    return res


@router.get("/applications")
async def list_application_workflows_v3(
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = PerformerOperationsService(session)
    rows = await svc.ops_repo.list_workflows(current_user.id)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/applications/prepare", status_code=201)
async def prepare_application_workflow_v3(
    payload: ApplicationPreparePayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    wf = await svc.prepare_application_workflow(
        event_id=payload.event_id,
        current_user=current_user,
        statement_override=payload.statement_override,
        technical_requirements_override=payload.technical_requirements_override,
    )
    return wf.model_dump(mode="json")


@router.post("/applications/{workflow_id}/submit")
async def submit_application_workflow_v3(
    workflow_id: str,
    payload: ApplicationSubmitPayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    wf = await svc.submit_application_workflow(
        workflow_id=workflow_id,
        current_user=current_user,
        approval_id=payload.approval_id,
    )
    return wf.model_dump(mode="json")


@router.post("/applications/{workflow_id}/followup")
async def prepare_followup_email_v3(
    workflow_id: str,
    payload: FollowupEmailPayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    res = await svc.prepare_followup_email(
        workflow_id=workflow_id,
        current_user=current_user,
        recipient_email=payload.recipient_email,
        subject=payload.subject,
        body_text=payload.body_text,
    )
    return {
        "workflow": res["workflow"].model_dump(mode="json"),
        "message": res["message"].model_dump(mode="json"),
    }


@router.get("/calendar")
async def list_performer_calendar_v3(
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = PerformerOperationsService(session)
    rows = await svc.ops_repo.list_commitments(current_user.id, active_only=True)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/calendar", status_code=201)
async def schedule_performer_commitment_v3(
    payload: CalendarCommitmentCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    c = await svc.schedule_commitment(
        current_user=current_user,
        commitment_type=payload.commitment_type,
        title=payload.title,
        start_utc=payload.start_utc,
        end_utc=payload.end_utc,
        event_id=payload.event_id,
        application_workflow_id=payload.application_workflow_id,
        venue_name=payload.venue_name,
        travel_minutes=payload.travel_minutes,
        travel_verified=payload.travel_verified,
        schedule_reminder=payload.schedule_reminder,
    )
    return c.model_dump(mode="json")


@router.post("/calendar/{commitment_id}/cancel")
async def cancel_performer_commitment_v3(
    commitment_id: str,
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    c = await svc.cancel_commitment(commitment_id=commitment_id, current_user=current_user)
    return c.model_dump(mode="json")


@router.get("/earnings")
async def get_performer_earnings_v3(
    current_user: UserRecord = Depends(require_pg_role(["performer", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = PerformerOperationsService(session)
    return await svc.get_performer_earnings_summary(current_user=current_user)
