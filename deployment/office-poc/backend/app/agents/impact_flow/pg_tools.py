"""PostgreSQL-backed ImpactFlow specialist toolset (Task 24D.2).

Reuses CausesRepository, EventsRepository, ContributionsRepository, and
PostgresFinancialWorkflowService. Never invents allocation math or settlement records.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.repositories.causes import CausesRepository
from app.repositories.contributions import ContributionsRepository
from app.repositories.events import EventsRepository
from app.schemas.agentic_execution import ToolMetadata
from app.services.pg_financial_workflow import PostgresFinancialWorkflowService


class SearchVerifiedCausesInput(BaseModel):
    keyword: Optional[str] = Field(default=None, max_length=100)
    limit: int = Field(default=10, ge=1, le=25)


class CauseSummaryItem(BaseModel):
    id: str
    title: str
    focus_area: str
    status: str
    organizer_verified: bool
    target_amount: str
    current_amount: str


class SearchVerifiedCausesOutput(BaseModel):
    causes_found: int = Field(..., ge=0)
    causes: List[CauseSummaryItem] = Field(default_factory=list)


class GetCauseDetailsInput(BaseModel):
    cause_id: str = Field(..., min_length=1, max_length=120)


class CauseDetailOutput(BaseModel):
    id: str
    title: str
    focus_area: str
    description: str
    status: str
    organizer_verified: bool
    target_amount: str
    current_amount: str
    total_confirmed_contributions: str
    contribution_count: int = Field(..., ge=0)


class InspectEventFinancialConfigInput(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=120)


class EventFinancialConfigOutput(BaseModel):
    event_id: str
    title: str
    status: str
    event_model: str
    ticketing_type: str
    cause_id: Optional[str] = None
    cause_name: Optional[str] = None
    price_label: str
    cause_percentage: Optional[str] = None


class CalculateProposedAllocationInput(BaseModel):
    event_model: Literal[
        "model_1_commercial",
        "model_1_cause_split",
        "model_2_open_talent",
        "model_2_free_rsvp",
        "model_3_cause_driven",
    ]
    gross_amount: str = Field(..., min_length=1, max_length=32)
    refunds_and_deductions: str = Field(default="0.00", max_length=32)


class ProposedAllocationOutput(BaseModel):
    event_model: str
    gross_amount: str
    net_distributable: str
    cause_share: str
    performer_share: str
    venue_share: str
    platform_fee: str
    is_projection: bool = True
    settlement_executed: bool = False
    note: str


class GetAuthorizedSettlementsInput(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=120)


class AuthorizedSettlementItem(BaseModel):
    id: str
    event_id: str
    cause_id: Optional[str] = None
    status: str
    gross_amount: str
    net_distributable: str


class GetAuthorizedSettlementsOutput(BaseModel):
    event_id: str
    settlements_found: int = Field(..., ge=0)
    settlements: List[AuthorizedSettlementItem] = Field(default_factory=list)


async def _handle_search_verified_causes(
    ctx: TrustedToolContext, params: SearchVerifiedCausesInput
) -> ToolHandlerOutput:
    repo = CausesRepository(ctx.session)
    causes = await repo.list_causes(status="active", organizer_verified=True, limit=params.limit)
    if params.keyword and params.keyword.strip():
        kw = params.keyword.strip().lower()
        causes = [
            c
            for c in causes
            if kw in c.title.lower() or kw in c.focus_area.lower() or kw in c.description.lower()
        ]
    items = [
        CauseSummaryItem(
            id=c.id,
            title=c.title,
            focus_area=c.focus_area,
            status=c.status,
            organizer_verified=c.organizer_verified,
            target_amount=str(c.target_amount),
            current_amount=str(c.current_amount),
        )
        for c in causes
    ]
    return ToolHandlerOutput(data=SearchVerifiedCausesOutput(causes_found=len(items), causes=items), sources=["postgresql:causes"])


async def _handle_get_cause_details(ctx: TrustedToolContext, params: GetCauseDetailsInput) -> ToolHandlerOutput:
    causes_repo = CausesRepository(ctx.session)
    contrib_repo = ContributionsRepository(ctx.session)
    c = await causes_repo.get_by_id(params.cause_id)
    if c is None:
        raise ValueError(f"Cause '{params.cause_id}' not found.")
    summary = await contrib_repo.get_cause_summary(cause_id=c.id)
    return ToolHandlerOutput(
        data=CauseDetailOutput(
            id=c.id,
            title=c.title,
            focus_area=c.focus_area,
            description=c.description,
            status=c.status,
            organizer_verified=c.organizer_verified,
            target_amount=str(c.target_amount),
            current_amount=str(c.current_amount),
            total_confirmed_contributions=str(summary.total_amount),
            contribution_count=int(summary.total_contributions),
        ),
        sources=["postgresql:causes", "postgresql:contributions"],
    )


async def _handle_inspect_event_financial_config(
    ctx: TrustedToolContext, params: InspectEventFinancialConfigInput
) -> ToolHandlerOutput:
    repo = EventsRepository(ctx.session)
    ev = await repo.get_by_id(params.event_id)
    if ev is None:
        raise ValueError(f"Event '{params.event_id}' not found.")
    if ctx.current_user.role != "admin" and ev.organiser_id != ctx.current_user.id:
        raise PermissionError("Forbidden: You do not own this event's financial configuration.")
    return ToolHandlerOutput(
        data=EventFinancialConfigOutput(
            event_id=ev.id,
            title=ev.title,
            status=ev.status,
            event_model=ev.event_model,
            ticketing_type=ev.ticketing_type,
            cause_id=ev.cause_id,
            cause_name=ev.cause_name,
            price_label=ev.price_label,
            cause_percentage=str(ev.cause_percentage) if ev.cause_percentage is not None else None,
        ),
        sources=["postgresql:events"],
    )


async def _handle_calculate_proposed_allocation(
    ctx: TrustedToolContext, params: CalculateProposedAllocationInput
) -> ToolHandlerOutput:
    gross = Decimal(params.gross_amount)
    deductions = Decimal(params.refunds_and_deductions)
    if gross < Decimal("0.00") or deductions < Decimal("0.00"):
        raise ValueError("Financial amounts must be non-negative.")

    if params.event_model in ("model_1_commercial", "model_1_cause_split"):
        res = PostgresFinancialWorkflowService.preview_model1_allocation(
            gross_amount=gross,
            refunds_and_deductions=deductions,
        )
        return ToolHandlerOutput(
            data=ProposedAllocationOutput(
                event_model=params.event_model,
                gross_amount=str(res["gross_amount"]),
                net_distributable=str(res["net_distributable_amount"]),
                cause_share=str(res["cause_share"]),
                performer_share=str(res["performer_share"]),
                venue_share=str(res["venue_share"]),
                platform_fee=str(res["platform_fee"]),
                is_projection=True,
                settlement_executed=False,
                note="Projected Model 1 (70% Cause / 15% Performer / 15% Venue / 0% Platform) breakdown; not a completed settlement.",
            ),
            sources=["service:pg_financial_workflow"],
        )

    if params.event_model in ("model_2_open_talent", "model_2_free_rsvp"):
        return ToolHandlerOutput(
            data=ProposedAllocationOutput(
                event_model=params.event_model,
                gross_amount="0.00",
                net_distributable="0.00",
                cause_share="0.00",
                performer_share="0.00",
                venue_share="0.00",
                platform_fee="0.00",
                is_projection=True,
                settlement_executed=False,
                note="Model 2 is free audience entry by default with no RSVP payment or settlement.",
            ),
            sources=["service:pg_financial_workflow"],
        )

    # Model 3: 100% of voluntary donations go to cause endowment; 0% performer/venue/platform deductions
    q_gross = gross.quantize(Decimal("0.01"))
    return ToolHandlerOutput(
        data=ProposedAllocationOutput(
            event_model="model_3_cause_driven",
            gross_amount=str(q_gross),
            net_distributable=str(q_gross),
            cause_share=str(q_gross),
            performer_share="0.00",
            venue_share="0.00",
            platform_fee="0.00",
            is_projection=True,
            settlement_executed=False,
            note="Projected Model 3 (100% voluntary donations to cause endowment, 0% deductions); not a completed settlement.",
        ),
        sources=["service:pg_financial_workflow"],
    )


async def _handle_get_authorized_settlements(
    ctx: TrustedToolContext, params: GetAuthorizedSettlementsInput
) -> ToolHandlerOutput:
    svc = PostgresFinancialWorkflowService(ctx.session)
    rows = await svc.list_event_settlements(event_id=params.event_id, authenticated_user=ctx.current_user)
    items = [
        AuthorizedSettlementItem(
            id=r.id,
            event_id=r.event_id,
            cause_id=r.cause_id,
            status=r.status,
            gross_amount=str(r.gross_amount),
            net_distributable=str(r.net_distributable),
        )
        for r in rows
    ]
    return ToolHandlerOutput(
        data=GetAuthorizedSettlementsOutput(
            event_id=params.event_id, settlements_found=len(items), settlements=items
        ),
        sources=["postgresql:financial_settlements"],
    )


IMPACT_FLOW_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_search_verified_causes",
            specialist_owner="impact_flow",
            purpose="Search verified active social-impact causes in PostgreSQL.",
            input_schema_name="SearchVerifiedCausesInput",
            output_schema_name="SearchVerifiedCausesOutput",
            data_sources=["postgresql:causes"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=SearchVerifiedCausesInput,
        output_model=SearchVerifiedCausesOutput,
        handler=_handle_search_verified_causes,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_cause_details",
            specialist_owner="impact_flow",
            purpose="Retrieve cause details and confirmed contribution summary from PostgreSQL.",
            input_schema_name="GetCauseDetailsInput",
            output_schema_name="CauseDetailOutput",
            data_sources=["postgresql:causes", "postgresql:contributions"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetCauseDetailsInput,
        output_model=CauseDetailOutput,
        handler=_handle_get_cause_details,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_inspect_event_financial_config",
            specialist_owner="impact_flow",
            purpose="Inspect an event's PostgreSQL model and allocation configuration.",
            input_schema_name="InspectEventFinancialConfigInput",
            output_schema_name="EventFinancialConfigOutput",
            data_sources=["postgresql:events"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=InspectEventFinancialConfigInput,
        output_model=EventFinancialConfigOutput,
        handler=_handle_inspect_event_financial_config,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_calculate_proposed_allocation",
            specialist_owner="impact_flow",
            purpose="Compute deterministic Model 1/2/3 allocation projections using PostgresFinancialWorkflowService.",
            input_schema_name="CalculateProposedAllocationInput",
            output_schema_name="ProposedAllocationOutput",
            data_sources=["service:pg_financial_workflow"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=CalculateProposedAllocationInput,
        output_model=ProposedAllocationOutput,
        handler=_handle_calculate_proposed_allocation,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_authorized_settlements",
            specialist_owner="impact_flow",
            purpose="Retrieve event settlement records only when authorized by organiser/provider/admin ownership.",
            input_schema_name="GetAuthorizedSettlementsInput",
            output_schema_name="GetAuthorizedSettlementsOutput",
            data_sources=["postgresql:financial_settlements"],
            required_permissions=["organiser", "admin", "provider"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetAuthorizedSettlementsInput,
        output_model=GetAuthorizedSettlementsOutput,
        handler=_handle_get_authorized_settlements,
    ),
]


def get_impact_flow_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(IMPACT_FLOW_PG_TOOLS, ctx_provider=ctx_provider)
