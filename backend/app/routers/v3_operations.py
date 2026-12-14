"""Unified Agent Operations Center API router under ``/api/v3/operations`` (Task 3)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRecord
from app.services.pg_agent_operations import (
    AgentOperationsService,
    OperationsRunType,
    run_operations_background_task,
)
from app.services.pg_auth import get_pg_db_required, require_pg_role

router = APIRouter(prefix="/api/v3/operations", tags=["v3-operations"])
_require_ops_operator = require_pg_role(["organiser", "admin"])


class OperationsRunRequest(BaseModel):
    run_type: OperationsRunType = "readiness_assessment"
    idempotency_key: Optional[str] = Field(None, max_length=128)
    async_mode: bool = False


class OperationsApprovalRequest(BaseModel):
    approved: bool
    decision_note: Optional[str] = Field(None, max_length=500)


class CorrectivePlanRequest(BaseModel):
    idempotency_key: Optional[str] = Field(None, max_length=128)


@router.get("/overview")
async def get_operations_overview(
    limit: int = Query(25, ge=1, le=100),
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    return await AgentOperationsService(session).get_overview(user_id=current_user.id, limit=limit)


@router.get("/events")
async def list_operations_events(
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    del current_user
    return await AgentOperationsService(session).list_events_for_operations()


@router.post("/events/{event_id}/run")
async def run_event_operations(
    event_id: str,
    payload: OperationsRunRequest,
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = AgentOperationsService(session)
    if payload.async_mode:
        detail, step_ids, deduplicated = await svc.start_event_operations_async(
            event_id=event_id,
            run_type=payload.run_type,
            current_user=current_user,
            idempotency_key=payload.idempotency_key,
        )
        await session.commit()
        if not deduplicated and step_ids:
            asyncio.create_task(
                run_operations_background_task(
                    task_id=detail["task"]["id"],
                    event_id=event_id,
                    run_type=payload.run_type,
                    current_user=current_user,
                    step_ids=step_ids,
                )
            )
        return detail

    detail = await svc.run_event_operations(
        event_id=event_id,
        run_type=payload.run_type,
        current_user=current_user,
        idempotency_key=payload.idempotency_key,
    )
    await session.commit()
    return detail


@router.get("/runs/{task_id}")
async def get_operations_run_detail(
    task_id: str,
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    return await AgentOperationsService(session).get_run_detail(task_id=task_id, current_user=current_user)


@router.post("/runs/{task_id}/corrective-actions/plan")
async def plan_corrective_actions_route(
    task_id: str,
    payload: Optional[CorrectivePlanRequest] = None,
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    res = await AgentOperationsService(session).plan_corrective_actions(
        task_id=task_id,
        current_user=current_user,
        idempotency_key=payload.idempotency_key if payload else None,
    )
    await session.commit()
    return res


@router.post("/runs/{task_id}/corrective-actions/{action_id}/execute")
async def execute_corrective_action_route(
    task_id: str,
    action_id: str,
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    res = await AgentOperationsService(session).execute_corrective_action(
        task_id=task_id,
        action_id=action_id,
        current_user=current_user,
    )
    await session.commit()
    return res


@router.post("/approvals/{approval_id}/decide")
async def decide_operations_approval(
    approval_id: str,
    payload: OperationsApprovalRequest,
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    res = await AgentOperationsService(session).decide_approval(
        approval_id=approval_id,
        approved=payload.approved,
        decision_note=payload.decision_note,
        current_user=current_user,
    )
    await session.commit()
    return res


@router.get("/journeys")
async def list_operations_journeys(
    current_user: UserRecord = Depends(_require_ops_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    return await AgentOperationsService(session).list_journeys_for_operations(current_user=current_user)
