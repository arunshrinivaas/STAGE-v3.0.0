"""Typed execution context and step output contracts for STAGE Agentic Core (Task 24D.1).

Provides versioned Pydantic models for:
- Cross-step `StepExecutionContext` & `UpstreamStepReference`
- Per-tool step output validation (`validate_step_output`)
- Safe failure handling for malformed or legacy invalid outputs
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError

EXECUTION_CONTRACT_VERSION = "1.0"


class UpstreamStepReference(BaseModel):
    """Validated reference to a completed upstream dependency step."""

    step_id: str
    step_order: int = Field(..., ge=1)
    title: str
    specialist_agent: str
    tool_name: str
    status: Literal["COMPLETED"] = "COMPLETED"
    completed_at: Optional[datetime] = None
    output: Dict[str, Any] = Field(default_factory=dict)


class StepExecutionContext(BaseModel):
    """Structured execution context passed into `_execute_step_tool()`."""

    schema_version: str = EXECUTION_CONTRACT_VERSION
    task_id: str
    user_id: str
    step_id: str
    step_order: int = Field(..., ge=1)
    city: str
    upstream_steps: List[UpstreamStepReference] = Field(default_factory=list)
    excluded_dependency_ids: List[str] = Field(default_factory=list)

    # Typed fields extracted strictly from completed & validated upstream steps
    selected_venue_id: Optional[str] = None
    selected_venue_name: Optional[str] = None
    selected_venue_capacity: Optional[int] = Field(default=None, ge=0)
    discovered_performers: List[Dict[str, Any]] = Field(default_factory=list)
    expected_attendance: Optional[int] = Field(default=None, ge=1)
    civic_case_id: Optional[str] = None
    civic_checklist_summary: List[str] = Field(default_factory=list)
    verified_cause_titles: List[str] = Field(default_factory=list)
    schedule_id: Optional[str] = None
    anchor_at: Optional[str] = None
    local_device_connected: Optional[bool] = None


class BaseStepOutput(BaseModel):
    """Base envelope for persisted step `output_payload` records."""

    model_config = ConfigDict(extra="allow")
    schema_version: str = EXECUTION_CONTRACT_VERSION


class DiscoverPerformersVenuesOutput(BaseStepOutput):
    city: str
    venues_found: int = Field(..., ge=0)
    venues: List[Dict[str, Any]]
    performers_found: int = Field(..., ge=0)
    performers: List[Dict[str, Any]]
    integration_gaps: List[str] = Field(default_factory=list)


class CivicResearchChecklistOutput(BaseStepOutput):
    civic_case_id: Optional[str] = None
    classification: Dict[str, Any]
    rag_evidence: Dict[str, Any]
    checklist: Dict[str, Any]
    disclaimer: str
    resolved_venue_name: Optional[str] = None
    resolved_expected_audience: Optional[int] = Field(default=None, ge=0)
    missing_upstream_fields: List[str] = Field(default_factory=list)


class EvaluateCausesAllocationOutput(BaseStepOutput):
    verified_causes: List[Dict[str, Any]]
    model_1_allocation_sample: Dict[str, Any]
    model_3_allocation_sample: Dict[str, Any]
    integration_gaps: List[str] = Field(default_factory=list)


class ScheduleRemindersOutput(BaseStepOutput):
    reminders_created: int = Field(..., ge=0)
    reminder_ids: List[str]
    checklist_items: List[str]


class BuildAndSyncScheduleOutput(BaseStepOutput):
    schedule_id: str
    status: str
    timezone: str
    anchor_at: str
    clarification_question: Optional[str] = None
    items_count: int = Field(..., ge=0)
    items: List[Dict[str, Any]]
    integration_status: Dict[str, Any]


class SyncExternalScheduleOutput(BaseStepOutput):
    synced_items: int = Field(..., ge=0)
    failed_items: int = Field(..., ge=0)
    results: List[Dict[str, Any]]


class PrepareCommsDraftsOutput(BaseStepOutput):
    contacts_discovered: int = Field(..., ge=0)
    drafts_prepared: int = Field(..., ge=0)
    drafts: List[Dict[str, Any]]


class DispatchApprovedCommsOutput(BaseStepOutput):
    dispatched_count: int = Field(..., ge=0)
    failed_count: int = Field(..., ge=0)
    skipped_unapproved_count: int = Field(..., ge=0)
    results: List[Dict[str, Any]]


class DraftOutreachSubmissionsOutput(BaseStepOutput):
    draft_status: str
    letter_draft: Dict[str, Any]
    integration_gaps: List[str] = Field(default_factory=list)
    resolved_venue_name: Optional[str] = None
    resolved_expected_audience: Optional[int] = Field(default=None, ge=0)
    missing_upstream_fields: List[str] = Field(default_factory=list)


class UcgInspectWorkspaceOutput(BaseStepOutput):
    device_status: Dict[str, Any]


class StepOutputValidationResult(BaseModel):
    valid: bool
    tool_name: str
    normalized_output: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None


_TOOL_OUTPUT_MODELS: Dict[str, Type[BaseStepOutput]] = {
    "pg_discover_performers_and_venues": DiscoverPerformersVenuesOutput,
    "civic_research_and_checklist": CivicResearchChecklistOutput,
    "pg_evaluate_causes_and_allocation": EvaluateCausesAllocationOutput,
    "pg_schedule_reminders": ScheduleRemindersOutput,
    "pg_build_and_sync_schedule": BuildAndSyncScheduleOutput,
    "pg_sync_external_schedule": SyncExternalScheduleOutput,
    "pg_prepare_communications_drafts": PrepareCommsDraftsOutput,
    "pg_dispatch_approved_communications": DispatchApprovedCommsOutput,
    "draft_outreach_and_submissions": DraftOutreachSubmissionsOutput,
    "ucg_inspect_workspace": UcgInspectWorkspaceOutput,
}


def validate_step_output(
    tool_name: Optional[str],
    raw_output: Any,
    *,
    stamp_version: bool = True,
) -> StepOutputValidationResult:
    """Validate a step output payload against its typed contract.

    Backward-compatible with legacy persisted records that omit `schema_version`,
    while rejecting non-dict payloads, missing required fields, or invalid types.
    """
    tname = (tool_name or "").strip()
    if not isinstance(raw_output, dict):
        return StepOutputValidationResult(
            valid=False,
            tool_name=tname,
            error_message=f"Step output for '{tname}' must be a JSON object, got {type(raw_output).__name__}.",
        )

    model_cls = _TOOL_OUTPUT_MODELS.get(tname)
    if model_cls is None:
        normalized = dict(raw_output)
        if stamp_version and "schema_version" not in normalized:
            normalized["schema_version"] = EXECUTION_CONTRACT_VERSION
        return StepOutputValidationResult(
            valid=True,
            tool_name=tname,
            normalized_output=normalized,
        )

    candidate = dict(raw_output)
    if "schema_version" not in candidate:
        candidate["schema_version"] = EXECUTION_CONTRACT_VERSION

    try:
        validated = model_cls.model_validate(candidate)
    except ValidationError as exc:
        return StepOutputValidationResult(
            valid=False,
            tool_name=tname,
            error_message=f"Invalid output contract for '{tname}': {exc.errors()[0].get('msg', str(exc))}",
        )

    normalized = validated.model_dump(mode="json")
    if not stamp_version and "schema_version" not in raw_output:
        normalized.pop("schema_version", None)
    return StepOutputValidationResult(
        valid=True,
        tool_name=tname,
        normalized_output=normalized,
    )


# ---------------------------------------------------------------------------
# Task 24D.2: Common Specialist Tool Metadata & Response Envelopes
# ---------------------------------------------------------------------------


class ToolMetadata(BaseModel):
    """Explicit security, ownership, and schema declaration for a specialist tool."""

    tool_name: str
    specialist_owner: Literal[
        "stage_match",
        "civic_assist",
        "impact_flow",
        "communications",
        "local_operator",
        "stage_provider_ops",
        "performer_ops",
    ]
    purpose: str
    input_schema_name: str
    output_schema_name: str
    data_sources: List[str] = Field(default_factory=list)
    required_permissions: List[str] = Field(default_factory=lambda: ["organiser", "admin"])
    action_kind: Literal["read_only", "proposed_action"]
    requires_approval: bool


class ToolExecutionMetadata(BaseModel):
    """Audit-friendly execution metadata attached to every specialist tool response."""

    tool_name: str
    specialist_owner: str
    schema_version: str = EXECUTION_CONTRACT_VERSION
    action_kind: Literal["read_only", "proposed_action"]
    requires_approval: bool
    duration_ms: float = Field(..., ge=0.0)
    executed_at: datetime
    user_id: Optional[str] = None
    task_id: Optional[str] = None
    requesting_user_id: Optional[str] = None
    executing_user_id: Optional[str] = None
    target_user_id: Optional[str] = None
    delegation_id: Optional[str] = None
    approval_reference: Optional[str] = None


class SpecialistToolResponse(BaseModel):
    """Unified, JSON-serializable envelope returned by all PostgreSQL specialist tools."""

    success: bool
    data: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    source: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    execution_metadata: ToolExecutionMetadata
