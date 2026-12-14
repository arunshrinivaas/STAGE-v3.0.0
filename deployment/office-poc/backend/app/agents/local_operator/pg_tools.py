"""PostgreSQL & UCG-backed LocalOperator specialist toolset (Task 24D.2).

Reuses ucg_gateway, AutonomousSchedulingService, and AgenticSchedulesRepository.
STRICT SECURITY:
- No arbitrary shell execution.
- No unrestricted filesystem access.
- Never mutates desktop Calendar/Reminders/Notes directly; produces approval-gated previews only.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel, Field

from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.repositories.agentic_schedules import AgenticSchedulesRepository
from app.schemas.agentic_execution import ToolMetadata
from app.services.pg_scheduling_engine import AutonomousSchedulingService
from app.ucg.compact_tools import local_sync_booking
from app.ucg.gateway import ucg_gateway


class InspectUcgDevicesInput(BaseModel):
    device_id: Optional[str] = Field(default=None, max_length=120)


class UcgDeviceItem(BaseModel):
    device_id: str
    device_name: str
    platform: str
    connected: bool = True


class InspectUcgDevicesOutput(BaseModel):
    connected: bool
    devices_found: int = Field(..., ge=0)
    devices: List[UcgDeviceItem] = Field(default_factory=list)
    integration_status: Dict[str, Any] = Field(default_factory=dict)


class ListUcgAdaptersInput(BaseModel):
    pass


class UcgAdapterCapability(BaseModel):
    adapter: str
    supported_actions: List[str]
    requires_approval: bool = True


class ListUcgAdaptersOutput(BaseModel):
    device_connected: bool
    adapters: List[UcgAdapterCapability] = Field(default_factory=list)


class ProposeScheduleOrSyncPreviewInput(BaseModel):
    objective: Optional[str] = Field(default=None, max_length=1000)
    city: str = Field(default="Chennai", max_length=100)
    timezone_name: str = Field(default="Asia/Kolkata", max_length=64)
    booking_code: Optional[str] = Field(default=None, max_length=80)
    lead_time_hours: int = Field(default=2, ge=1, le=72)
    device_id: Optional[str] = Field(default=None, max_length=120)


class ProposeScheduleOrSyncPreviewOutput(BaseModel):
    mode: str
    schedule_id: Optional[str] = None
    schedule_status: Optional[str] = None
    items_count: int = Field(default=0, ge=0)
    booking_preview: Optional[Dict[str, Any]] = None
    requires_explicit_approval: bool = True
    executed_externally: bool = False


class GetScheduleOperationStatusInput(BaseModel):
    schedule_id: str = Field(..., min_length=1, max_length=120)


class ScheduleItemStatus(BaseModel):
    id: str
    title: str
    item_type: str
    target_adapter: str
    sync_status: str
    scheduled_at: str


class GetScheduleOperationStatusOutput(BaseModel):
    schedule_id: str
    user_id: str
    status: str
    timezone: str
    items: List[ScheduleItemStatus] = Field(default_factory=list)


async def _handle_inspect_ucg_devices(
    ctx: TrustedToolContext, params: InspectUcgDevicesInput
) -> ToolHandlerOutput:
    user_devices = ucg_gateway.get_user_connected_devices(ctx.current_user.id)
    if params.device_id:
        conn = ucg_gateway.get_connection(params.device_id)
        if conn is not None and conn.user_id != ctx.current_user.id and ctx.current_user.role != "admin":
            raise PermissionError("Forbidden: You do not own this device.")
        user_devices = [conn] if (conn is not None and (conn.user_id == ctx.current_user.id or ctx.current_user.role == "admin")) else []

    items = [
        UcgDeviceItem(
            device_id=d.device_id,
            device_name=d.device_name,
            platform=d.platform,
            connected=True,
        )
        for d in user_devices
    ]
    sched_svc = AutonomousSchedulingService(ctx.session, ucg_dispatcher=ctx.ucg_dispatcher)
    int_status = sched_svc.get_integration_status(ctx.current_user.id)
    return ToolHandlerOutput(
        data=InspectUcgDevicesOutput(
            connected=len(items) > 0,
            devices_found=len(items),
            devices=items,
            integration_status=int_status,
        ),
        sources=["ucg:gateway", "service:pg_scheduling_engine"],
    )


async def _handle_list_ucg_adapters(
    ctx: TrustedToolContext, params: ListUcgAdaptersInput
) -> ToolHandlerOutput:
    devices = ucg_gateway.get_user_connected_devices(ctx.current_user.id)
    adapters = [
        UcgAdapterCapability(adapter="calendar", supported_actions=["create_event"], requires_approval=True),
        UcgAdapterCapability(adapter="reminders", supported_actions=["create_reminder"], requires_approval=True),
        UcgAdapterCapability(adapter="notes", supported_actions=["create_note"], requires_approval=True),
    ]
    return ToolHandlerOutput(
        data=ListUcgAdaptersOutput(device_connected=len(devices) > 0, adapters=adapters),
        sources=["ucg:gateway"],
    )


async def _handle_propose_schedule_or_sync_preview(
    ctx: TrustedToolContext, params: ProposeScheduleOrSyncPreviewInput
) -> ToolHandlerOutput:
    if params.booking_code:
        # Never pass approval_token from specialist tool; always preview-only!
        preview = await local_sync_booking(
            booking_code=params.booking_code,
            approval_token=None,
            lead_time_hours=params.lead_time_hours,
            device_id=params.device_id,
            user_id=ctx.current_user.id,
        )
        return ToolHandlerOutput(
            data=ProposeScheduleOrSyncPreviewOutput(
                mode="ucg_booking_preview",
                booking_preview=preview,
                requires_explicit_approval=True,
                executed_externally=False,
            ),
            sources=["ucg:compact_tools"],
        )

    if not params.objective:
        raise ValueError("Either 'objective' or 'booking_code' must be provided.")

    sched_svc = AutonomousSchedulingService(ctx.session, ucg_dispatcher=ctx.ucg_dispatcher)
    sched, items = await sched_svc.create_schedule_from_objective(
        current_user=ctx.current_user,
        objective=params.objective,
        instructions="Preview schedule only; external sync requires explicit approval.",
        task_id=ctx.task_id,
        step_id=ctx.step_id,
        timezone_name=params.timezone_name,
        city=params.city,
    )
    return ToolHandlerOutput(
        data=ProposeScheduleOrSyncPreviewOutput(
            mode="pg_schedule_plan",
            schedule_id=sched.id,
            schedule_status=sched.status,
            items_count=len(items),
            requires_explicit_approval=True,
            executed_externally=False,
        ),
        sources=["postgresql:agentic_schedules", "postgresql:agentic_schedule_items"],
    )


async def _handle_get_schedule_operation_status(
    ctx: TrustedToolContext, params: GetScheduleOperationStatusInput
) -> ToolHandlerOutput:
    repo = AgenticSchedulesRepository(ctx.session)
    sched = await repo.get_schedule(params.schedule_id)
    if sched is None:
        raise ValueError(f"Schedule '{params.schedule_id}' not found.")
    if ctx.current_user.role != "admin" and sched.user_id != ctx.current_user.id:
        raise PermissionError("Forbidden: You do not own this schedule.")
    items = await repo.list_items(sched.id)
    return ToolHandlerOutput(
        data=GetScheduleOperationStatusOutput(
            schedule_id=sched.id,
            user_id=sched.user_id,
            status=sched.status,
            timezone=sched.timezone,
            items=[
                ScheduleItemStatus(
                    id=it.id,
                    title=it.title,
                    item_type=it.item_type,
                    target_adapter=it.target_adapter,
                    sync_status=it.sync_status,
                    scheduled_at=it.scheduled_at.isoformat(),
                )
                for it in items
            ],
        ),
        sources=["postgresql:agentic_schedules", "postgresql:agentic_schedule_items"],
    )


LOCAL_OPERATOR_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_inspect_ucg_devices",
            specialist_owner="local_operator",
            purpose="Inspect connected UCG devices and scheduling integration status owned by the authenticated user.",
            input_schema_name="InspectUcgDevicesInput",
            output_schema_name="InspectUcgDevicesOutput",
            data_sources=["ucg:gateway", "service:pg_scheduling_engine"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=InspectUcgDevicesInput,
        output_model=InspectUcgDevicesOutput,
        handler=_handle_inspect_ucg_devices,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_list_ucg_adapters",
            specialist_owner="local_operator",
            purpose="List supported UCG productivity adapters (calendar, reminders, notes) and approval requirements.",
            input_schema_name="ListUcgAdaptersInput",
            output_schema_name="ListUcgAdaptersOutput",
            data_sources=["ucg:gateway"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=ListUcgAdaptersInput,
        output_model=ListUcgAdaptersOutput,
        handler=_handle_list_ucg_adapters,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_propose_schedule_or_sync_preview",
            specialist_owner="local_operator",
            purpose="Prepare a schedule plan or single-use UCG booking sync preview without executing desktop mutations.",
            input_schema_name="ProposeScheduleOrSyncPreviewInput",
            output_schema_name="ProposeScheduleOrSyncPreviewOutput",
            data_sources=["postgresql:agentic_schedules", "ucg:compact_tools"],
            required_permissions=["organiser", "admin"],
            action_kind="proposed_action",
            requires_approval=True,
        ),
        input_model=ProposeScheduleOrSyncPreviewInput,
        output_model=ProposeScheduleOrSyncPreviewOutput,
        handler=_handle_propose_schedule_or_sync_preview,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_schedule_operation_status",
            specialist_owner="local_operator",
            purpose="Retrieve persisted schedule and item sync status owned by the authenticated user.",
            input_schema_name="GetScheduleOperationStatusInput",
            output_schema_name="GetScheduleOperationStatusOutput",
            data_sources=["postgresql:agentic_schedules", "postgresql:agentic_schedule_items"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetScheduleOperationStatusInput,
        output_model=GetScheduleOperationStatusOutput,
        handler=_handle_get_schedule_operation_status,
    ),
]


def get_local_operator_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(LOCAL_OPERATOR_PG_TOOLS, ctx_provider=ctx_provider)
