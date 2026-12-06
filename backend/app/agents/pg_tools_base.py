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
import inspect
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Type

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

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
    )


async def execute_specialist_tool(
    spec: SpecialistToolSpec,
    *,
    trusted_ctx: TrustedToolContext,
    raw_input: Optional[Dict[str, Any]] = None,
) -> SpecialistToolResponse:
    """Validate permissions, inputs, and outputs around a specialist tool execution."""
    started = time.monotonic()

    # 1. Enforce role/permission from trusted backend UserRecord (never model args)
    allowed_roles = set(spec.metadata.required_permissions)
    user_role = (trusted_ctx.current_user.role or "").strip().lower()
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

    # 2. Validate model-supplied input payload against strict Pydantic schema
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

    # 3. Execute handler under bounded timeout
    try:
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
) -> List[Any]:
    """Wrap PostgreSQL specialist tool specs into Google ADK `FunctionTool` instances.

    Exposes ONLY `input_model` fields in the ADK function signature so the LLM can never
    supply `session`, `user_id`, `role`, `task_id`, credentials, or providers.
    """
    from google.adk.tools import FunctionTool

    adk_tools: List[Any] = []
    for spec in specs:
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
