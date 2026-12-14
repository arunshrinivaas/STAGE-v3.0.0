"""Shared PostgreSQL-backed specialist tool foundation & ADK adapter layer (Task 24D.2).

Enforces:
- Trusted backend-injected `TrustedToolContext` (user_id, role, task_id, session).
- Typed Pydantic input and output validation.
- Role/permission enforcement before execution.
- Bounded timeouts and safe structured error envelopes.
- Google ADK `FunctionTool` adapters that expose ONLY model-safe input arguments.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hmac
import inspect
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Type

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.agentic import (
    AgenticApprovalRecord,
    AgenticRepository,
    compute_approval_payload_digest,
)
from app.repositories.exceptions import RepositoryError
from app.repositories.users import UserRecord
from app.schemas.agentic_execution import (
    EXECUTION_CONTRACT_VERSION,
    SpecialistToolResponse,
    ToolExecutionMetadata,
    ToolMetadata,
)


@dataclass
class TrustedToolContext:
    """Trusted execution context injected exclusively by the backend orchestrator/API."""

    session: AsyncSession
    current_user: UserRecord
    task_id: Optional[str] = None
    step_id: Optional[str] = None
    email_provider: Any = None
    ucg_dispatcher: Any = None
    requesting_user_id: Optional[str] = None
    executing_user_id: Optional[str] = None
    target_user_id: Optional[str] = None
    actor_role: Optional[str] = None
    agent_name: Optional[str] = None
    plan_id: Optional[str] = None
    delegation_id: Optional[str] = None
    authorization_scope: tuple[str, ...] = field(default_factory=tuple)
    approval_reference: Optional[str] = None
    planning_only: bool = False

    def __post_init__(self) -> None:
        if self.requesting_user_id is None:
            self.requesting_user_id = self.current_user.id
        if self.executing_user_id is None:
            self.executing_user_id = self.current_user.id
        if self.actor_role is None:
            self.actor_role = self.current_user.role


@dataclass
class ToolHandlerOutput:
    """Typed internal return object from a specialist tool handler."""

    data: BaseModel
    sources: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


ToolHandlerFn = Callable[[TrustedToolContext, BaseModel], Awaitable[ToolHandlerOutput]]


@dataclass(frozen=True)
class SpecialistToolSpec:
    """Full declarative specification for a PostgreSQL-backed specialist tool."""

    metadata: ToolMetadata
    input_model: Type[BaseModel]
    output_model: Type[BaseModel]
    handler: ToolHandlerFn
    timeout_seconds: float = 15.0


def _build_exec_meta(
    spec: SpecialistToolSpec,
    *,
    ctx: TrustedToolContext,
    started_monotonic: float,
) -> ToolExecutionMetadata:
    elapsed_ms = round(max(0.0, (time.monotonic() - started_monotonic) * 1000.0), 3)
    return ToolExecutionMetadata(
        tool_name=spec.metadata.tool_name,
        specialist_owner=spec.metadata.specialist_owner,
        schema_version=EXECUTION_CONTRACT_VERSION,
        action_kind=spec.metadata.action_kind,
        requires_approval=spec.metadata.requires_approval,
        duration_ms=elapsed_ms,
        executed_at=datetime.now(timezone.utc),
        user_id=ctx.current_user.id,
        task_id=ctx.task_id,
        requesting_user_id=ctx.requesting_user_id,
        executing_user_id=ctx.executing_user_id,
        target_user_id=ctx.target_user_id,
        delegation_id=ctx.delegation_id,
        approval_reference=ctx.approval_reference,
    )


_SERVICE_CONSUMING_APPROVAL_TOOLS = frozenset(
    {
        "pg_submit_performer_application",
        "pg_submit_civic_permission_case",
        "pg_manage_venue_availability_block",
    }
)

# Explicit fail-closed allowlist of verified side-effect-free read-only tools for ADK planning.
PLANNING_SAFE_READ_ONLY_TOOLS = frozenset(
    {
        "pg_search_venues",
        "pg_get_venue_details",
        "pg_search_performers",
        "pg_score_venue_match",
        "pg_assess_venue_suitability",
        "pg_search_civic_guidance",
        "pg_get_civic_case_status",
        "pg_get_venue_operations_profile",
        "pg_check_venue_availability",
        "pg_get_performer_operations_profile",
        "pg_get_performer_earnings_summary",
        "pg_calculate_proposed_allocation",
        "pg_list_ucg_adapters",
        "pg_get_schedule_operation_status",
        "pg_get_message_draft_status",
    }
)


async def verify_persisted_approval(
    session: AsyncSession,
    *,
    approval_id: Optional[str],
    authorized_user_ids: Sequence[str],
    expected_task_id: Optional[str] = None,
    expected_step_id: Optional[str] = None,
    expected_tool_name: Optional[str] = None,
    expected_specialist_agent: Optional[str] = None,
    expected_action_categories: Optional[Sequence[str]] = None,
    expected_resource_keys: Optional[Dict[str, str]] = None,
    expected_payload: Optional[Dict[str, Any]] = None,
    require_task_step_binding: bool = False,
    consume: bool = False,
) -> AgenticApprovalRecord:
    """Verify that an approval_id references a persisted, APPROVED, unexpired, unconsumed, scope-bound record."""
    if not approval_id or not approval_id.strip():
        raise HTTPException(
            status_code=409,
            detail="Explicit persisted approval (approval_id) is required.",
        )
    repo = AgenticRepository(session)
    rec = await repo.get_approval(approval_id.strip())
    if rec is None:
        raise HTTPException(status_code=403, detail="Forbidden: Approval record not found.")
    if rec.status != "APPROVED":
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Approval '{approval_id}' has status '{rec.status}', not 'APPROVED'.",
        )
    if rec.expires_at is not None and rec.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Approval '{approval_id}' has expired.",
        )
    allowed_users = {uid for uid in authorized_user_ids if uid}
    if allowed_users and rec.user_id not in allowed_users:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Approval does not belong to an authorized principal.",
        )
    if require_task_step_binding and (not expected_task_id or not expected_step_id or not expected_tool_name):
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Task, step, and tool binding are required for this approval.",
        )
    if expected_task_id and rec.task_id != expected_task_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Approval is bound to a different task.",
        )
    if expected_step_id and rec.step_id != expected_step_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Approval is bound to a different step.",
        )
    payload = rec.proposed_payload or {}
    if payload.get("_consumed") is True or str(payload.get("_consumed", "")).lower() == "true":
        raise HTTPException(
            status_code=409,
            detail="Conflict: Approval has already been consumed.",
        )
    bound_tool = payload.get("_bound_tool")
    if expected_tool_name and bound_tool and str(bound_tool) != expected_tool_name:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Approval is bound to tool '{bound_tool}', not '{expected_tool_name}'.",
        )
    if expected_specialist_agent and rec.specialist_agent and rec.specialist_agent not in (expected_specialist_agent, "orchestrator"):
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Approval is scoped to specialist '{rec.specialist_agent}', not '{expected_specialist_agent}'.",
        )
    if expected_action_categories:
        allowed_cats = {c for c in expected_action_categories if c}
        if rec.action_category not in allowed_cats:
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Approval action_category '{rec.action_category}' is not valid for this operation.",
            )
    if expected_resource_keys:
        for res_key, res_val in expected_resource_keys.items():
            if res_key not in payload or payload.get(res_key) is None:
                raise HTTPException(
                    status_code=403,
                    detail=f"Forbidden: Approval is missing required resource binding '{res_key}'.",
                )
            if str(payload.get(res_key)) != str(res_val):
                raise HTTPException(
                    status_code=403,
                    detail=f"Forbidden: Approval resource '{res_key}' does not match target resource.",
                )
    expected_digest: Optional[str] = None
    if expected_payload is not None:
        expected_digest = compute_approval_payload_digest(expected_payload)
        if not rec.payload_digest:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Approval is missing a payload digest binding.",
            )
        if not hmac.compare_digest(rec.payload_digest, expected_digest):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Approval payload digest does not match proposed action payload.",
            )
    if consume:
        consumed = await repo.consume_approval(
            approval_id=rec.id,
            step_id=expected_step_id,
            bound_tool=expected_tool_name,
            expected_payload_digest=expected_digest,
        )
        if consumed is None:
            raise HTTPException(
                status_code=409,
                detail="Conflict: Approval could not be consumed (already used, expired, or invalidated).",
            )
        return consumed
    return rec


async def execute_specialist_tool(
    spec: SpecialistToolSpec,
    *,
    trusted_ctx: TrustedToolContext,
    raw_input: Optional[Dict[str, Any]] = None,
) -> SpecialistToolResponse:
    """Validate permissions, inputs, and outputs around a specialist tool execution."""
    started = time.monotonic()

    # 1. Enforce principal identity, specialist ownership, delegation scope, and role
    allowed_roles = set(spec.metadata.required_permissions)
    user_role = (trusted_ctx.current_user.role or "").strip().lower()
    if trusted_ctx.executing_user_id and trusted_ctx.executing_user_id != trusted_ctx.current_user.id:
        return SpecialistToolResponse(
            success=False,
            error="Forbidden: Executing principal identity mismatch.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    if trusted_ctx.agent_name and trusted_ctx.agent_name != spec.metadata.specialist_owner:
        return SpecialistToolResponse(
            success=False,
            error=f"Forbidden: Agent '{trusted_ctx.agent_name}' cannot execute tool owned by '{spec.metadata.specialist_owner}'.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    if trusted_ctx.delegation_id and spec.metadata.tool_name not in set(trusted_ctx.authorization_scope):
        return SpecialistToolResponse(
            success=False,
            error=f"Forbidden: Tool '{spec.metadata.tool_name}' is outside delegation '{trusted_ctx.delegation_id}' scope.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    if not getattr(trusted_ctx.current_user, "is_active", True):
        return SpecialistToolResponse(
            success=False,
            error="Forbidden: Authenticated user account is inactive.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    if allowed_roles and user_role not in allowed_roles:
        return SpecialistToolResponse(
            success=False,
            error=f"Forbidden: Role '{user_role}' is not authorized to invoke '{spec.metadata.tool_name}'.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )

    if trusted_ctx.planning_only and (
        spec.metadata.action_kind != "read_only"
        or spec.metadata.tool_name not in PLANNING_SAFE_READ_ONLY_TOOLS
    ):
        return SpecialistToolResponse(
            success=False,
            error=(
                f"Forbidden: Tool '{spec.metadata.tool_name}' is not permitted during ADK planning "
                "(read-only planning allowlist enforced)."
            ),
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    # 2. Validate model-supplied input payload against strict Pydantic schema before approval consumption
    try:
        parsed_input = spec.input_model.model_validate(raw_input or {})
    except ValidationError as exc:
        msg = exc.errors()[0].get("msg", str(exc)) if exc.errors() else str(exc)
        return SpecialistToolResponse(
            success=False,
            error=f"Invalid input for '{spec.metadata.tool_name}': {msg}",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )

    authorized_ids: list[str] = []
    should_consume_here = False
    expected_payload_arg = dict(raw_input or {}) if (trusted_ctx.task_id and raw_input is not None) else None
    if spec.metadata.requires_approval:
        authorized_ids = [
            uid
            for uid in (trusted_ctx.current_user.id, trusted_ctx.executing_user_id, trusted_ctx.target_user_id)
            if uid
        ]
        should_consume_here = spec.metadata.tool_name not in _SERVICE_CONSUMING_APPROVAL_TOOLS
        try:
            appr_rec = await verify_persisted_approval(
                trusted_ctx.session,
                approval_id=trusted_ctx.approval_reference,
                authorized_user_ids=authorized_ids,
                expected_task_id=trusted_ctx.task_id,
                expected_step_id=trusted_ctx.step_id,
                expected_tool_name=spec.metadata.tool_name,
                expected_specialist_agent=spec.metadata.specialist_owner,
                expected_payload=expected_payload_arg,
                consume=False,
            )
            if expected_payload_arg is None and appr_rec.payload_digest:
                await verify_persisted_approval(
                    trusted_ctx.session,
                    approval_id=trusted_ctx.approval_reference,
                    authorized_user_ids=authorized_ids,
                    expected_task_id=trusted_ctx.task_id,
                    expected_step_id=trusted_ctx.step_id,
                    expected_tool_name=spec.metadata.tool_name,
                    expected_specialist_agent=spec.metadata.specialist_owner,
                    expected_payload=dict(raw_input or {}),
                    consume=False,
                )
        except HTTPException as exc:
            return SpecialistToolResponse(
                success=False,
                error=str(exc.detail),
                source=list(spec.metadata.data_sources),
                execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
            )

    # 3. Execute handler + atomic approval consumption inside a DB savepoint
    try:
        async with trusted_ctx.session.begin_nested():
            if spec.metadata.requires_approval and should_consume_here:
                await verify_persisted_approval(
                    trusted_ctx.session,
                    approval_id=trusted_ctx.approval_reference,
                    authorized_user_ids=authorized_ids,
                    expected_task_id=trusted_ctx.task_id,
                    expected_step_id=trusted_ctx.step_id,
                    expected_tool_name=spec.metadata.tool_name,
                    expected_specialist_agent=spec.metadata.specialist_owner,
                    expected_payload=dict(raw_input or {}) if expected_payload_arg is not None else None,
                    consume=True,
                )
            handler_res = await asyncio.wait_for(
                spec.handler(trusted_ctx, parsed_input),
                timeout=spec.timeout_seconds,
            )
            validated_data = spec.output_model.model_validate(handler_res.data)
        return SpecialistToolResponse(
            success=True,
            data=validated_data.model_dump(mode="json"),
            error=None,
            source=handler_res.sources or list(spec.metadata.data_sources),
            warnings=handler_res.warnings,
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    except asyncio.TimeoutError:
        return SpecialistToolResponse(
            success=False,
            error=f"Tool '{spec.metadata.tool_name}' timed out after {spec.timeout_seconds}s.",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    except HTTPException as exc:
        return SpecialistToolResponse(
            success=False,
            error=str(exc.detail),
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    except RepositoryError as exc:
        return SpecialistToolResponse(
            success=False,
            error=f"Database error during '{spec.metadata.tool_name}': {type(exc).__name__}",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    except ValidationError as exc:
        return SpecialistToolResponse(
            success=False,
            error=f"Output validation failed for '{spec.metadata.tool_name}': {exc.errors()[0].get('msg', str(exc))}",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )
    except Exception as exc:
        return SpecialistToolResponse(
            success=False,
            error=f"Tool '{spec.metadata.tool_name}' failed: {type(exc).__name__}: {str(exc)[:200]}",
            source=list(spec.metadata.data_sources),
            execution_metadata=_build_exec_meta(spec, ctx=trusted_ctx, started_monotonic=started),
        )


def build_adk_function_tools(
    specs: Sequence[SpecialistToolSpec],
    *,
    ctx_provider: Callable[[], TrustedToolContext],
    planning_only: bool = False,
) -> List[Any]:
    """Wrap PostgreSQL specialist tool specs into Google ADK `FunctionTool` instances.

    Exposes ONLY `input_model` fields in the ADK function signature so the LLM can never
    supply `session`, `user_id`, `role`, `task_id`, credentials, or providers.
    """
    from google.adk.tools import FunctionTool

    adk_tools: List[Any] = []
    for spec in specs:
        if planning_only and (
            spec.metadata.action_kind != "read_only"
            or spec.metadata.tool_name not in PLANNING_SAFE_READ_ONLY_TOOLS
        ):
            continue
        fields = spec.input_model.model_fields
        params = [
            inspect.Parameter(
                name=fname,
                kind=inspect.Parameter.KEYWORD_ONLY,
                default=(inspect.Parameter.empty if finfo.is_required() else finfo.default),
                annotation=finfo.annotation or Any,
            )
            for fname, finfo in fields.items()
        ]

        def _make_wrapper(s: SpecialistToolSpec):
            async def _adk_tool_wrapper(**kwargs: Any) -> Dict[str, Any]:
                ctx = ctx_provider()
                res = await execute_specialist_tool(s, trusted_ctx=ctx, raw_input=kwargs)
                return res.model_dump(mode="json")

            _adk_tool_wrapper.__name__ = s.metadata.tool_name
            _adk_tool_wrapper.__doc__ = (
                f"{s.metadata.purpose} "
                f"(Owner: {s.metadata.specialist_owner}, Mode: {s.metadata.action_kind}, "
                f"Requires approval: {s.metadata.requires_approval})"
            )
            _adk_tool_wrapper.__signature__ = inspect.Signature(parameters=params, return_annotation=Dict[str, Any])  # type: ignore[attr-defined]
            return _adk_tool_wrapper

        wrapper_fn = _make_wrapper(spec)
        adk_tools.append(
            FunctionTool(
                wrapper_fn,
                require_confirmation=spec.metadata.requires_approval,
            )
        )
    return adk_tools
