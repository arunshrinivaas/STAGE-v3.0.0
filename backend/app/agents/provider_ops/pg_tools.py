"""PostgreSQL-backed Google ADK tools for Stage Provider Operations (Task 27.2)."""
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
from app.services.pg_provider_ops_service import ProviderOperationsService


class GetVenueProfileInput(BaseModel):
    venue_id: str


class GetVenueProfileOutput(BaseModel):
    venue_id: str
    venue_name: str
    has_profile: bool
    profile: Dict[str, Any] = Field(default_factory=dict)


class CheckVenueAvailabilityInput(BaseModel):
    venue_id: str
    start_utc: datetime
    end_utc: datetime
    expected_attendance: Optional[int] = None
    event_category: Optional[str] = None


class CheckVenueAvailabilityOutput(BaseModel):
    venue_id: str
    available: bool
    setup_buffer_minutes: int
    teardown_buffer_minutes: int
    conflicts: List[Dict[str, Any]] = Field(default_factory=list)
    constraint_violations: List[str] = Field(default_factory=list)


class PrepareBookingProposalInput(BaseModel):
    venue_id: str
    title: str
    start_utc: datetime
    end_utc: datetime
    event_category: Optional[str] = None
    expected_attendance: Optional[int] = None
    hold_provisional: bool = False
    approval_id: Optional[str] = None


class PrepareBookingProposalOutput(BaseModel):
    booking_request_id: str
    status: str
    assessment: Dict[str, Any] = Field(default_factory=dict)
    proposal: Dict[str, Any] = Field(default_factory=dict)


class ManageAvailabilityBlockInput(BaseModel):
    venue_id: str
    slot_type: str = "BLOCKED"
    start_utc: datetime
    end_utc: datetime
    reason: Optional[str] = None


class ManageAvailabilityBlockOutput(BaseModel):
    slot_id: str
    venue_id: str
    slot_type: str
    status: str


class PrepareInfrastructureChecklistInput(BaseModel):
    venue_id: str
    title: str
    required_equipment: Optional[List[str]] = None
    event_id: Optional[str] = None


class PrepareInfrastructureChecklistOutput(BaseModel):
    checklist_id: str
    readiness_status: str
    missing_infrastructure: List[str] = Field(default_factory=list)
    items: List[Dict[str, Any]] = Field(default_factory=list)


class TrackComplianceInput(BaseModel):
    venue_id: str


class TrackComplianceOutput(BaseModel):
    venue_id: str
    total_documents: int
    expired_count: int
    unverified_count: int
    event_legal_clearance_granted: bool


class CreateStaffTaskInput(BaseModel):
    venue_id: str
    assignee_name: str
    title: str
    category: str = "general"
    due_date: Optional[str] = None


class CreateStaffTaskOutput(BaseModel):
    task_id: str
    status: str
    assignee_name: str


class GetVenueSettlementsInput(BaseModel):
    venue_id: str


class GetVenueSettlementsOutput(BaseModel):
    venue_id: str
    total_venue_revenue: str
    total_cause_allocation: str
    total_performer_allocation: str
    discrepancies: List[str] = Field(default_factory=list)


async def _handle_get_profile(ctx: TrustedToolContext, params: GetVenueProfileInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    res = await svc.get_profile(venue_id=params.venue_id, current_user=ctx.current_user)
    return ToolHandlerOutput(
        data=GetVenueProfileOutput(
            venue_id=res["venue"].id,
            venue_name=res["venue"].name,
            has_profile=res["profile"] is not None,
            profile=res["profile"].model_dump(mode="json") if res["profile"] else {},
        ),
        sources=["postgresql:stage_venues", "postgresql:venue_operations_profiles"],
    )


async def _handle_check_availability(ctx: TrustedToolContext, params: CheckVenueAvailabilityInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    res = await svc.check_availability(
        venue_id=params.venue_id,
        start_utc=params.start_utc,
        end_utc=params.end_utc,
        expected_attendance=params.expected_attendance,
        event_category=params.event_category,
        current_user=ctx.current_user,
    )
    return ToolHandlerOutput(
        data=CheckVenueAvailabilityOutput(**{k: res[k] for k in ("venue_id", "available", "setup_buffer_minutes", "teardown_buffer_minutes", "conflicts", "constraint_violations")}),
        sources=["postgresql:venue_availability_slots", "postgresql:venue_operations_profiles"],
    )


async def _handle_prepare_booking_proposal(ctx: TrustedToolContext, params: PrepareBookingProposalInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    req = await svc.submit_booking_request(
        venue_id=params.venue_id,
        requester=ctx.current_user,
        title=params.title,
        start_utc=params.start_utc,
        end_utc=params.end_utc,
        event_category=params.event_category,
        expected_attendance=params.expected_attendance,
        hold_provisional=params.hold_provisional,
        approval_id=params.approval_id,
    )
    return ToolHandlerOutput(
        data=PrepareBookingProposalOutput(
            booking_request_id=req.id,
            status=req.status,
            assessment=req.assessment_json,
            proposal=req.proposal_json,
        ),
        sources=["postgresql:venue_booking_requests", "postgresql:venue_availability_slots"],
    )


async def _handle_manage_block(ctx: TrustedToolContext, params: ManageAvailabilityBlockInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    slot = await svc.block_or_reserve_slot(
        venue_id=params.venue_id,
        current_user=ctx.current_user,
        slot_type=params.slot_type,  # type: ignore[arg-type]
        start_utc=params.start_utc,
        end_utc=params.end_utc,
        reason=params.reason,
        approval_id=ctx.approval_reference,
    )
    return ToolHandlerOutput(
        data=ManageAvailabilityBlockOutput(
            slot_id=slot.id,
            venue_id=slot.venue_id,
            slot_type=slot.slot_type,
            status=slot.status,
        ),
        sources=["postgresql:venue_availability_slots"],
    )


async def _handle_prepare_checklist(ctx: TrustedToolContext, params: PrepareInfrastructureChecklistInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    chk = await svc.generate_preparation_checklist(
        venue_id=params.venue_id,
        current_user=ctx.current_user,
        title=params.title,
        required_equipment=params.required_equipment,
        event_id=params.event_id,
    )
    return ToolHandlerOutput(
        data=PrepareInfrastructureChecklistOutput(
            checklist_id=chk.id,
            readiness_status=chk.readiness_status,
            missing_infrastructure=chk.missing_infrastructure_json,
            items=chk.items_json,
        ),
        sources=["postgresql:venue_preparation_checklists", "postgresql:venue_operations_profiles"],
    )


async def _handle_track_compliance(ctx: TrustedToolContext, params: TrackComplianceInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    summary = await svc.get_compliance_summary(venue_id=params.venue_id, current_user=ctx.current_user)
    return ToolHandlerOutput(
        data=TrackComplianceOutput(
            venue_id=summary["venue_id"],
            total_documents=summary["total_documents"],
            expired_count=summary["expired_count"],
            unverified_count=summary["unverified_count"],
            event_legal_clearance_granted=summary["event_legal_clearance_granted"],
        ),
        sources=["postgresql:venue_compliance_documents"],
    )


async def _handle_create_staff_task(ctx: TrustedToolContext, params: CreateStaffTaskInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    task = await svc.create_staff_task(
        venue_id=params.venue_id,
        current_user=ctx.current_user,
        assignee_name=params.assignee_name,
        title=params.title,
        category=params.category,
        due_date=params.due_date,
    )
    return ToolHandlerOutput(
        data=CreateStaffTaskOutput(task_id=task.id, status=task.status, assignee_name=task.assignee_name),
        sources=["postgresql:venue_staff_tasks"],
    )


async def _handle_get_settlements(ctx: TrustedToolContext, params: GetVenueSettlementsInput) -> ToolHandlerOutput:
    svc = ProviderOperationsService(ctx.session)
    summary = await svc.get_venue_financial_summary(venue_id=params.venue_id, current_user=ctx.current_user)
    return ToolHandlerOutput(
        data=GetVenueSettlementsOutput(
            venue_id=summary["venue_id"],
            total_venue_revenue=summary["total_venue_revenue"],
            total_cause_allocation=summary["total_cause_allocation"],
            total_performer_allocation=summary["total_performer_allocation"],
            discrepancies=summary["discrepancies"],
        ),
        sources=["postgresql:financial_settlements", "postgresql:events"],
    )


PROVIDER_OPS_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_venue_operations_profile",
            specialist_owner="stage_provider_ops",
            purpose="Read a provider-owned venue operational profile and constraints.",
            input_schema_name="GetVenueProfileInput",
            output_schema_name="GetVenueProfileOutput",
            data_sources=["postgresql:stage_venues", "postgresql:venue_operations_profiles"],
            required_permissions=["provider", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetVenueProfileInput,
        output_model=GetVenueProfileOutput,
        handler=_handle_get_profile,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_check_venue_availability",
            specialist_owner="stage_provider_ops",
            purpose="Check venue availability, setup/teardown buffers, capacity, and booking conflicts.",
            input_schema_name="CheckVenueAvailabilityInput",
            output_schema_name="CheckVenueAvailabilityOutput",
            data_sources=["postgresql:venue_availability_slots", "postgresql:venue_operations_profiles"],
            required_permissions=["provider", "organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=CheckVenueAvailabilityInput,
        output_model=CheckVenueAvailabilityOutput,
        handler=_handle_check_availability,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_prepare_venue_booking_proposal",
            specialist_owner="stage_provider_ops",
            purpose="Assess a venue booking request and prepare a booking proposal without auto-confirming commercial commitments.",
            input_schema_name="PrepareBookingProposalInput",
            output_schema_name="PrepareBookingProposalOutput",
            data_sources=["postgresql:venue_booking_requests", "postgresql:venue_availability_slots"],
            required_permissions=["provider", "organiser", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=PrepareBookingProposalInput,
        output_model=PrepareBookingProposalOutput,
        handler=_handle_prepare_booking_proposal,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_manage_venue_availability_block",
            specialist_owner="stage_provider_ops",
            purpose="Create an authorised availability block or external calendar block slot for an owned venue.",
            input_schema_name="ManageAvailabilityBlockInput",
            output_schema_name="ManageAvailabilityBlockOutput",
            data_sources=["postgresql:venue_availability_slots"],
            required_permissions=["provider", "admin"],
            action_kind="proposed_action",
            requires_approval=True,
        ),
        input_model=ManageAvailabilityBlockInput,
        output_model=ManageAvailabilityBlockOutput,
        handler=_handle_manage_block,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_prepare_venue_infrastructure_checklist",
            specialist_owner="stage_provider_ops",
            purpose="Generate an equipment & infrastructure readiness checklist distinguishing provider-confirmed items from AI-inferred requirements.",
            input_schema_name="PrepareInfrastructureChecklistInput",
            output_schema_name="PrepareInfrastructureChecklistOutput",
            data_sources=["postgresql:venue_preparation_checklists", "postgresql:venue_operations_profiles"],
            required_permissions=["provider", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=PrepareInfrastructureChecklistInput,
        output_model=PrepareInfrastructureChecklistOutput,
        handler=_handle_prepare_checklist,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_track_venue_compliance",
            specialist_owner="stage_provider_ops",
            purpose="Read venue compliance documents, expiry counts, and verification status.",
            input_schema_name="TrackComplianceInput",
            output_schema_name="TrackComplianceOutput",
            data_sources=["postgresql:venue_compliance_documents"],
            required_permissions=["provider", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=TrackComplianceInput,
        output_model=TrackComplianceOutput,
        handler=_handle_track_compliance,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_create_venue_staff_task",
            specialist_owner="stage_provider_ops",
            purpose="Assign a setup, teardown, inspection, or compliance task to venue staff.",
            input_schema_name="CreateStaffTaskInput",
            output_schema_name="CreateStaffTaskOutput",
            data_sources=["postgresql:venue_staff_tasks"],
            required_permissions=["provider", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=CreateStaffTaskInput,
        output_model=CreateStaffTaskOutput,
        handler=_handle_create_staff_task,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_venue_settlement_summary",
            specialist_owner="stage_provider_ops",
            purpose="Read deterministic Model 1/2/3 financial settlement breakdowns and discrepancies for an owned venue.",
            input_schema_name="GetVenueSettlementsInput",
            output_schema_name="GetVenueSettlementsOutput",
            data_sources=["postgresql:financial_settlements", "postgresql:events"],
            required_permissions=["provider", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetVenueSettlementsInput,
        output_model=GetVenueSettlementsOutput,
        handler=_handle_get_settlements,
    ),
]


def get_provider_ops_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(PROVIDER_OPS_PG_TOOLS, ctx_provider=ctx_provider)
