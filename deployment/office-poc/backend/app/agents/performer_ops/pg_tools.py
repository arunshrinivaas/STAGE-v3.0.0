"""PostgreSQL-backed Google ADK tools for Autonomous Performer Operations (Task 27.3)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    ToolMetadata,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.services.pg_performer_ops_service import PerformerOperationsService


class EmptyPerformerInput(BaseModel):
    pass


class PerformerProfileOutput(BaseModel):
    user_id: str
    has_operations_profile: bool
    operations_profile: Dict[str, Any] = Field(default_factory=dict)


class DiscoverOpportunitiesInput(BaseModel):
    notify_new: bool = False


class DiscoverOpportunitiesOutput(BaseModel):
    total_evaluated: int
    new_opportunities: int
    monitoring_enabled: bool
    matches: List[Dict[str, Any]] = Field(default_factory=list)


class PrepareApplicationInput(BaseModel):
    event_id: str
    statement_override: Optional[str] = None
    technical_requirements_override: Optional[str] = None


class ApplicationWorkflowOutput(BaseModel):
    workflow_id: str
    event_id: str
    status: str
    talent_application_id: Optional[str] = None
    selected_asset_ids: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)


class SubmitApplicationInput(BaseModel):
    workflow_id: str
    approval_id: Optional[str] = None


class ScheduleCommitmentInput(BaseModel):
    commitment_type: str = "REHEARSAL"
    title: str
    start_utc: datetime
    end_utc: datetime
    event_id: Optional[str] = None
    venue_name: Optional[str] = None


class ScheduleCommitmentOutput(BaseModel):
    commitment_id: str
    commitment_type: str
    status: str


class PerformerEarningsOutput(BaseModel):
    user_id: str
    total_performer_earnings: str
    total_cause_impact: str
    discrepancies: List[str] = Field(default_factory=list)


async def _handle_get_profile(ctx: TrustedToolContext, _params: EmptyPerformerInput) -> ToolHandlerOutput:
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    res = await svc.get_profile(current_user=ctx.current_user)
    return ToolHandlerOutput(
        data=PerformerProfileOutput(
            user_id=res["user_id"],
            has_operations_profile=res["operations_profile"] is not None,
            operations_profile=res["operations_profile"].model_dump(mode="json") if res["operations_profile"] else {},
        ),
        sources=["postgresql:performer_operations_profiles", "postgresql:performer_profiles"],
    )


async def _handle_discover_opportunities(ctx: TrustedToolContext, params: DiscoverOpportunitiesInput) -> ToolHandlerOutput:
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    res = await svc.discover_opportunities(current_user=ctx.current_user, notify_new=params.notify_new)
    return ToolHandlerOutput(
        data=DiscoverOpportunitiesOutput(
            total_evaluated=res["total_evaluated"],
            new_opportunities=res["new_opportunities"],
            monitoring_enabled=res["monitoring_enabled"],
            matches=[
                {
                    "event_id": m["match"].event_id,
                    "event_title": m["event_title"],
                    "match_score": m["match"].match_score,
                    "eligible": m["match"].eligible,
                    "is_new": m["is_new"],
                }
                for m in res["matches"]
            ],
        ),
        sources=["postgresql:events", "postgresql:performer_opportunity_matches"],
    )


async def _handle_prepare_application(ctx: TrustedToolContext, params: PrepareApplicationInput) -> ToolHandlerOutput:
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    wf = await svc.prepare_application_workflow(
        event_id=params.event_id,
        current_user=ctx.current_user,
        statement_override=params.statement_override,
        technical_requirements_override=params.technical_requirements_override,
    )
    return ToolHandlerOutput(
        data=ApplicationWorkflowOutput(
            workflow_id=wf.id,
            event_id=wf.event_id,
            status=wf.status,
            talent_application_id=wf.talent_application_id,
            selected_asset_ids=wf.selected_asset_ids_json,
            missing_information=wf.missing_information_json,
        ),
        sources=["postgresql:performer_application_workflows", "postgresql:performer_portfolio_assets"],
    )


async def _handle_submit_application(ctx: TrustedToolContext, params: SubmitApplicationInput) -> ToolHandlerOutput:
    from fastapi import HTTPException

    if params.approval_id and ctx.approval_reference and params.approval_id != ctx.approval_reference:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Model-supplied approval_id does not match trusted approval_reference.",
        )
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    wf = await svc.submit_application_workflow(
        workflow_id=params.workflow_id,
        current_user=ctx.current_user,
        approval_id=ctx.approval_reference,
    )
    return ToolHandlerOutput(
        data=ApplicationWorkflowOutput(
            workflow_id=wf.id,
            event_id=wf.event_id,
            status=wf.status,
            talent_application_id=wf.talent_application_id,
            selected_asset_ids=wf.selected_asset_ids_json,
            missing_information=wf.missing_information_json,
        ),
        sources=["postgresql:performer_application_workflows", "postgresql:performer_talent_applications"],
    )


async def _handle_schedule_commitment(ctx: TrustedToolContext, params: ScheduleCommitmentInput) -> ToolHandlerOutput:
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    c = await svc.schedule_commitment(
        current_user=ctx.current_user,
        commitment_type=params.commitment_type,  # type: ignore[arg-type]
        title=params.title,
        start_utc=params.start_utc,
        end_utc=params.end_utc,
        event_id=params.event_id,
        venue_name=params.venue_name,
    )
    return ToolHandlerOutput(
        data=ScheduleCommitmentOutput(commitment_id=c.id, commitment_type=c.commitment_type, status=c.status),
        sources=["postgresql:performer_calendar_commitments"],
    )


async def _handle_get_earnings(ctx: TrustedToolContext, _params: EmptyPerformerInput) -> ToolHandlerOutput:
    svc = PerformerOperationsService(ctx.session, email_provider=ctx.email_provider)
    res = await svc.get_performer_earnings_summary(current_user=ctx.current_user)
    return ToolHandlerOutput(
        data=PerformerEarningsOutput(
            user_id=res["user_id"],
            total_performer_earnings=res["total_performer_earnings"],
            total_cause_impact=res["total_cause_impact"],
            discrepancies=res["discrepancies"],
        ),
        sources=["postgresql:financial_settlements", "postgresql:events"],
    )


PERFORMER_OPS_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_performer_operations_profile",
            specialist_owner="performer_ops",
            purpose="Read the authenticated performer's operational career profile and autonomy preferences.",
            input_schema_name="EmptyPerformerInput",
            output_schema_name="PerformerProfileOutput",
            data_sources=["postgresql:performer_operations_profiles", "postgresql:performer_profiles"],
            required_permissions=["performer", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=EmptyPerformerInput,
        output_model=PerformerProfileOutput,
        handler=_handle_get_profile,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_discover_performer_opportunities",
            specialist_owner="performer_ops",
            purpose="Deterministically discover and score STAGE performance opportunities for the authenticated performer.",
            input_schema_name="DiscoverOpportunitiesInput",
            output_schema_name="DiscoverOpportunitiesOutput",
            data_sources=["postgresql:events", "postgresql:performer_opportunity_matches"],
            required_permissions=["performer", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=DiscoverOpportunitiesInput,
        output_model=DiscoverOpportunitiesOutput,
        handler=_handle_discover_opportunities,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_prepare_performer_application",
            specialist_owner="performer_ops",
            purpose="Prepare a Model 2 performer application draft using verified profile & portfolio assets.",
            input_schema_name="PrepareApplicationInput",
            output_schema_name="ApplicationWorkflowOutput",
            data_sources=["postgresql:performer_application_workflows", "postgresql:performer_portfolio_assets"],
            required_permissions=["performer", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=PrepareApplicationInput,
        output_model=ApplicationWorkflowOutput,
        handler=_handle_prepare_application,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_submit_performer_application",
            specialist_owner="performer_ops",
            purpose="Submit a prepared performer application via STAGE Model 2 workflow; requires explicit performer approval.",
            input_schema_name="SubmitApplicationInput",
            output_schema_name="ApplicationWorkflowOutput",
            data_sources=["postgresql:performer_application_workflows", "postgresql:performer_talent_applications"],
            required_permissions=["performer", "admin"],
            action_kind="proposed_action",
            requires_approval=True,
        ),
        input_model=SubmitApplicationInput,
        output_model=ApplicationWorkflowOutput,
        handler=_handle_submit_application,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_schedule_performer_commitment",
            specialist_owner="performer_ops",
            purpose="Schedule a performer rehearsal, provisional commitment, or confirmed booking with conflict detection.",
            input_schema_name="ScheduleCommitmentInput",
            output_schema_name="ScheduleCommitmentOutput",
            data_sources=["postgresql:performer_calendar_commitments"],
            required_permissions=["performer", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=ScheduleCommitmentInput,
        output_model=ScheduleCommitmentOutput,
        handler=_handle_schedule_commitment,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_performer_earnings_summary",
            specialist_owner="performer_ops",
            purpose="Read deterministic Model 1/2/3 performer earnings and settlement breakdowns.",
            input_schema_name="EmptyPerformerInput",
            output_schema_name="PerformerEarningsOutput",
            data_sources=["postgresql:financial_settlements", "postgresql:events"],
            required_permissions=["performer", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=EmptyPerformerInput,
        output_model=PerformerEarningsOutput,
        handler=_handle_get_earnings,
    ),
]


def get_performer_ops_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(PERFORMER_OPS_PG_TOOLS, ctx_provider=ctx_provider)
