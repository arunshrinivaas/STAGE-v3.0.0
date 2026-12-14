"""PostgreSQL repository for STAGE Agentic Operating Core (Task 21A)."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

AgenticTaskStatus = Literal[
    "SUBMITTED",
    "PLANNING",
    "AWAITING_APPROVAL",
    "READY",
    "RUNNING",
    "VERIFYING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "PAUSED",
    "REQUIRES_INPUT",
]
AgenticStepStatus = Literal[
    "PENDING",
    "AWAITING_APPROVAL",
    "READY",
    "RUNNING",
    "COMPLETED",
    "FAILED",
    "SKIPPED",
    "CANCELLED",
]
ApprovalStatus = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]
AutonomyLevel = Literal["AUTO_ALLOW", "REQUIRE_APPROVAL", "DENY"]

VALID_TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "SUBMITTED": frozenset({"PLANNING", "CANCELLED", "FAILED"}),
    "PLANNING": frozenset({"READY", "AWAITING_APPROVAL", "REQUIRES_INPUT", "FAILED", "CANCELLED"}),
    "READY": frozenset({"RUNNING", "AWAITING_APPROVAL", "PAUSED", "CANCELLED", "FAILED"}),
    "AWAITING_APPROVAL": frozenset({"READY", "RUNNING", "PAUSED", "CANCELLED", "FAILED", "VERIFYING"}),
    "RUNNING": frozenset({"VERIFYING", "AWAITING_APPROVAL", "PAUSED", "REQUIRES_INPUT", "FAILED", "CANCELLED"}),
    "VERIFYING": frozenset({"COMPLETED", "FAILED", "AWAITING_APPROVAL"}),
    "PAUSED": frozenset({"READY", "RUNNING", "AWAITING_APPROVAL", "CANCELLED"}),
    "REQUIRES_INPUT": frozenset({"PLANNING", "READY", "CANCELLED"}),
    "FAILED": frozenset({"READY", "PLANNING", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "CANCELLED": frozenset(),
}


def _coerce_json_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        parsed = json.loads(value) if value.strip() else {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    if isinstance(value, dict):
        return value
    return {}


def _coerce_json_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value) if value.strip() else []
        return list(parsed) if isinstance(parsed, list) else []
    if isinstance(value, list):
        return value
    return []


class AgenticTaskRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str
    objective: str
    instructions: str | None = None
    idempotency_key: str | None = None
    status: AgenticTaskStatus = "SUBMITTED"
    current_step_index: int = 0
    retry_count: int = 0
    max_retries: int = 2
    context_json: dict[str, Any] = Field(default_factory=dict)
    plan_summary: str | None = None
    result_summary: str | None = None
    error_message: str | None = None
    execution_mode: str = "deterministic_adk"
    locked_by: str | None = None
    lease_expires_at: datetime | None = None
    heartbeat_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    @field_validator("context_json", mode="before")
    @classmethod
    def _v_ctx(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class AgenticStepRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    step_order: int
    title: str
    description: str
    specialist_agent: str
    action_category: str
    tool_name: str | None = None
    depends_on_step_ids: list[str] = Field(default_factory=list)
    delegation_id: str | None = None
    status: AgenticStepStatus = "PENDING"
    requires_approval: bool = False
    input_payload: dict[str, Any] = Field(default_factory=dict)
    output_payload: dict[str, Any] | None = None
    error_message: str | None = None
    retry_count: int = 0
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime

    @field_validator("depends_on_step_ids", mode="before")
    @classmethod
    def _v_deps(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_json_list(v)]

    @field_validator("input_payload", mode="before")
    @classmethod
    def _v_in(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)

    @field_validator("output_payload", mode="before")
    @classmethod
    def _v_out(cls, v: Any) -> dict[str, Any] | None:
        if v is None:
            return None
        return _coerce_json_dict(v)


class AgenticApprovalRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    step_id: str
    user_id: str
    action_category: str
    specialist_agent: str
    title: str
    reason: str
    consequence: str
    proposed_payload: dict[str, Any] = Field(default_factory=dict)
    status: ApprovalStatus = "PENDING"
    decision_note: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    expires_at: datetime | None = None
    payload_digest: str | None = None
    created_at: datetime

    @field_validator("proposed_payload", mode="before")
    @classmethod
    def _v_prop(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class AgenticPolicyRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    description: str
    scope: str = "global"
    action_category: str
    autonomy_level: AutonomyLevel = "REQUIRE_APPROVAL"
    requires_approval: bool = True
    conditions_json: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    created_at: datetime
    updated_at: datetime

    @field_validator("conditions_json", mode="before")
    @classmethod
    def _v_cond(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class AgenticAuditLogRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    step_id: str | None = None
    approval_id: str | None = None
    policy_id: str | None = None
    actor_id: str
    actor_type: str
    event_type: str
    previous_status: str | None = None
    new_status: str | None = None
    message: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


_TASK_COLS = """
    id, user_id, title, objective, instructions, idempotency_key,
    status, current_step_index, retry_count, max_retries,
    context_json, plan_summary, result_summary, error_message,
    execution_mode, locked_by, lease_expires_at, heartbeat_at,
    created_at, updated_at, completed_at
"""
_STEP_COLS = """
    id, task_id, step_order, title, description, specialist_agent,
    action_category, tool_name, depends_on_step_ids, delegation_id, status,
    requires_approval, input_payload, output_payload, error_message,
    retry_count, started_at, completed_at, created_at
"""
_APPROVAL_COLS = """
    id, task_id, step_id, user_id, action_category, specialist_agent,
    title, reason, consequence, proposed_payload, status,
    decision_note, decided_by, decided_at, expires_at, payload_digest, created_at
"""


def compute_approval_payload_digest(payload: dict[str, Any] | None) -> str:
    """Compute canonical SHA-256 digest of an approval's action payload (excluding internal metadata)."""
    raw = dict(payload or {})
    for k in ("_consumed", "_bound_tool", "_bound_agent", "_bound_delegation_id", "approval_id"):
        raw.pop(k, None)
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
_POLICY_COLS = """
    id, user_id, name, description, scope, action_category,
    autonomy_level, requires_approval, conditions_json, enabled,
    created_at, updated_at
"""
_AUDIT_COLS = """
    id, task_id, step_id, approval_id, policy_id, actor_id,
    actor_type, event_type, previous_status, new_status,
    message, metadata_json, created_at
"""


class LeaseLostError(RuntimeError):
    """Raised when a worker attempts to mutate a task or step after losing its lease."""


class AgenticRepository(BaseAsyncRepository):
    """Asynchronous PostgreSQL repository for agentic tasks, steps, approvals, policies, and audits."""

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------

    async def get_task_by_idempotency(
        self, *, user_id: str, idempotency_key: str
    ) -> AgenticTaskRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_TASK_COLS} FROM agentic_tasks "
                "WHERE user_id = :user_id AND idempotency_key = :idem LIMIT 1"
            ),
            {"user_id": user_id, "idem": idempotency_key},
            operation="agentic.get_task_by_idempotency",
        )
        return AgenticTaskRecord.model_validate(row) if row is not None else None

    async def create_task(
        self,
        *,
        user_id: str,
        title: str,
        objective: str,
        instructions: str | None = None,
        idempotency_key: str | None = None,
        context_json: dict[str, Any] | None = None,
        execution_mode: str = "deterministic_adk",
        max_retries: int = 2,
        task_id: str | None = None,
    ) -> AgenticTaskRecord:
        tid = task_id or f"atask-{uuid.uuid4().hex[:12]}"
        stmt = text(
            f"""
            INSERT INTO agentic_tasks (
                id, user_id, title, objective, instructions,
                idempotency_key, status, context_json, execution_mode, max_retries
            )
            VALUES (
                :id, :user_id, :title, :objective, :instructions,
                :idempotency_key, 'SUBMITTED', CAST(:context_json AS jsonb),
                :execution_mode, :max_retries
            )
            RETURNING {_TASK_COLS}
            """
        )
        try:
            res = await self.session.execute(
                stmt,
                {
                    "id": tid,
                    "user_id": user_id,
                    "title": title,
                    "objective": objective,
                    "instructions": instructions,
                    "idempotency_key": idempotency_key,
                    "context_json": json.dumps(context_json or {}, default=str),
                    "execution_mode": execution_mode,
                    "max_retries": max_retries,
                },
            )
            row = dict(res.mappings().one())
            return AgenticTaskRecord.model_validate(row)
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique" in err or "duplicate" in err:
                raise DuplicateEntityError("AgenticTask", f"idempotency_key={idempotency_key}") from exc
            raise RepositoryIntegrityError("agentic.create_task", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("agentic.create_task", type(exc).__name__) from exc

    async def get_task(self, task_id: str) -> AgenticTaskRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_TASK_COLS} FROM agentic_tasks WHERE id = :tid LIMIT 1"),
            {"tid": task_id},
            operation="agentic.get_task",
        )
        return AgenticTaskRecord.model_validate(row) if row is not None else None

    async def list_tasks_for_user(
        self,
        *,
        user_id: str,
        status: AgenticTaskStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AgenticTaskRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_TASK_COLS}
                FROM agentic_tasks
                WHERE user_id = :user_id
                  AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
                ORDER BY created_at DESC, id DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            {"user_id": user_id, "status": status, "limit": limit, "offset": offset},
            operation="agentic.list_tasks_for_user",
        )
        return [AgenticTaskRecord.model_validate(r) for r in rows]

    async def list_runnable_tasks(self, *, limit: int = 10) -> list[AgenticTaskRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_TASK_COLS}
                FROM agentic_tasks
                WHERE status IN ('SUBMITTED', 'READY', 'RUNNING')
                ORDER BY created_at ASC
                LIMIT :limit
                """
            ),
            {"limit": limit},
            operation="agentic.list_runnable_tasks",
        )
        return [AgenticTaskRecord.model_validate(r) for r in rows]

    async def claim_runnable_task(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 45,
        task_id: str | None = None,
    ) -> AgenticTaskRecord | None:
        """Atomically claim one eligible runnable task using FOR UPDATE SKIP LOCKED."""
        stmt = text(
            f"""
            WITH candidate AS (
                SELECT id
                FROM agentic_tasks
                WHERE status IN ('SUBMITTED', 'PLANNING', 'READY', 'RUNNING', 'VERIFYING')
                  AND (CAST(:task_id AS text) IS NULL OR id = CAST(:task_id AS text))
                  AND (
                      locked_by IS NULL
                      OR lease_expires_at IS NULL
                      OR lease_expires_at < NOW()
                  )
                ORDER BY created_at ASC, id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE agentic_tasks t
            SET locked_by = :worker_id,
                lease_expires_at = NOW() + make_interval(secs => :lease_seconds),
                heartbeat_at = NOW(),
                updated_at = NOW()
            FROM candidate
            WHERE t.id = candidate.id
            RETURNING t.id, t.user_id, t.title, t.objective, t.instructions, t.idempotency_key,
                      t.status, t.current_step_index, t.retry_count, t.max_retries,
                      t.context_json, t.plan_summary, t.result_summary, t.error_message,
                      t.execution_mode, t.locked_by, t.lease_expires_at, t.heartbeat_at,
                      t.created_at, t.updated_at, t.completed_at
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "worker_id": worker_id,
                "lease_seconds": max(5, int(lease_seconds)),
                "task_id": task_id,
            },
            operation="agentic.claim_runnable_task",
        )
        return AgenticTaskRecord.model_validate(row) if row is not None else None

    async def renew_lease(
        self,
        *,
        task_id: str,
        worker_id: str,
        lease_seconds: int = 45,
    ) -> bool:
        """Extend lease_expires_at and heartbeat_at only if this worker still holds the lock."""
        stmt = text(
            """
            UPDATE agentic_tasks
            SET lease_expires_at = clock_timestamp() + make_interval(secs => :lease_seconds),
                heartbeat_at = clock_timestamp(),
                updated_at = clock_timestamp()
            WHERE id = :task_id
              AND locked_by = :worker_id
              AND (lease_expires_at IS NULL OR lease_expires_at > clock_timestamp())
            RETURNING id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "task_id": task_id,
                "worker_id": worker_id,
                "lease_seconds": max(5, int(lease_seconds)),
            },
            operation="agentic.renew_lease",
        )
        return row is not None

    async def release_lease(self, *, task_id: str, worker_id: str) -> None:
        """Release the worker lease when execution yields, pauses, awaits approval, or finishes."""
        stmt = text(
            """
            UPDATE agentic_tasks
            SET locked_by = NULL,
                lease_expires_at = NULL,
                heartbeat_at = NULL,
                updated_at = NOW()
            WHERE id = :task_id
              AND locked_by = :worker_id
            """
        )
        try:
            await self.session.execute(stmt, {"task_id": task_id, "worker_id": worker_id})
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("agentic.release_lease", type(exc).__name__) from exc

    async def reclaim_expired_leases(self) -> list[dict[str, Any]]:
        """Clear expired worker leases on abandoned tasks so they become eligible for recovery."""
        stmt = text(
            """
            UPDATE agentic_tasks
            SET locked_by = NULL,
                lease_expires_at = NULL,
                updated_at = NOW()
            WHERE locked_by IS NOT NULL
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at < clock_timestamp()
              AND status IN ('SUBMITTED', 'PLANNING', 'READY', 'RUNNING', 'VERIFYING')
            RETURNING id, user_id, status, locked_by AS previous_worker
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {},
            operation="agentic.reclaim_expired_leases",
        )
        return rows

    async def transition_task(
        self,
        *,
        task_id: str,
        new_status: AgenticTaskStatus,
        plan_summary: str | None = None,
        result_summary: str | None = None,
        error_message: str | None = None,
        current_step_index: int | None = None,
        retry_count: int | None = None,
        execution_mode: str | None = None,
        expected_worker_id: str | None = None,
    ) -> AgenticTaskRecord:
        current = await self.get_task(task_id)
        if current is None:
            raise ValueError(f"Agentic task '{task_id}' not found.")
        if current.status != new_status and new_status not in VALID_TASK_TRANSITIONS.get(current.status, frozenset()):
            raise ValueError(f"Invalid task transition: {current.status} -> {new_status}")

        eff_worker = expected_worker_id or getattr(self, "_fenced_worker_id", None)
        fence_sql = (
            " AND locked_by = :expected_worker_id AND (lease_expires_at IS NULL OR lease_expires_at > clock_timestamp())"
            if eff_worker
            else ""
        )
        stmt = text(
            f"""
            UPDATE agentic_tasks
            SET status = :new_status,
                plan_summary = COALESCE(CAST(:plan_summary AS text), plan_summary),
                result_summary = COALESCE(CAST(:result_summary AS text), result_summary),
                error_message = CASE
                    WHEN :new_status IN ('READY', 'RUNNING', 'COMPLETED') THEN NULL
                    ELSE COALESCE(CAST(:error_message AS text), error_message)
                END,
                current_step_index = COALESCE(CAST(:step_idx AS integer), current_step_index),
                retry_count = COALESCE(CAST(:retry_count AS integer), retry_count),
                execution_mode = COALESCE(CAST(:execution_mode AS text), execution_mode),
                completed_at = CASE
                    WHEN :new_status = 'COMPLETED' THEN COALESCE(completed_at, NOW())
                    ELSE completed_at
                END,
                updated_at = NOW()
            WHERE id = :task_id{fence_sql}
            RETURNING {_TASK_COLS}
            """
        )
        params: dict[str, Any] = {
            "task_id": task_id,
            "new_status": new_status,
            "plan_summary": plan_summary,
            "result_summary": result_summary,
            "error_message": error_message,
            "step_idx": current_step_index,
            "retry_count": retry_count,
            "execution_mode": execution_mode,
        }
        if eff_worker:
            params["expected_worker_id"] = eff_worker
        row = await self._fetch_one_mapping(
            stmt,
            params,
            operation="agentic.transition_task",
        )
        if row is None:
            if eff_worker:
                raise LeaseLostError(f"Worker '{eff_worker}' lost lease on task '{task_id}'.")
            raise ValueError(f"Agentic task '{task_id}' not found during transition.")
        return AgenticTaskRecord.model_validate(row)

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------

    async def create_step(
        self,
        *,
        task_id: str,
        step_order: int,
        title: str,
        description: str,
        specialist_agent: str,
        action_category: str,
        tool_name: str | None = None,
        depends_on_step_ids: list[str] | None = None,
        delegation_id: str | None = None,
        status: AgenticStepStatus = "PENDING",
        requires_approval: bool = False,
        input_payload: dict[str, Any] | None = None,
        step_id: str | None = None,
    ) -> AgenticStepRecord:
        sid = step_id or f"astep-{uuid.uuid4().hex[:12]}"
        stmt = text(
            f"""
            INSERT INTO agentic_task_steps (
                id, task_id, step_order, title, description,
                specialist_agent, action_category, tool_name,
                depends_on_step_ids, delegation_id, status, requires_approval, input_payload
            )
            VALUES (
                :id, :task_id, :step_order, :title, :description,
                :specialist_agent, :action_category, :tool_name,
                CAST(:deps AS jsonb), :delegation_id, :status, :requires_approval, CAST(:input_payload AS jsonb)
            )
            RETURNING {_STEP_COLS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "id": sid,
                "task_id": task_id,
                "step_order": step_order,
                "title": title,
                "description": description,
                "specialist_agent": specialist_agent,
                "action_category": action_category,
                "tool_name": tool_name,
                "deps": json.dumps(depends_on_step_ids or []),
                "delegation_id": delegation_id,
                "status": status,
                "requires_approval": requires_approval,
                "input_payload": json.dumps(input_payload or {}, default=str),
            },
            operation="agentic.create_step",
        )
        assert row is not None
        return AgenticStepRecord.model_validate(row)

    async def list_steps(self, task_id: str) -> list[AgenticStepRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"SELECT {_STEP_COLS} FROM agentic_task_steps "
                "WHERE task_id = :tid ORDER BY step_order ASC, id ASC"
            ),
            {"tid": task_id},
            operation="agentic.list_steps",
        )
        return [AgenticStepRecord.model_validate(r) for r in rows]

    async def get_step(self, step_id: str) -> AgenticStepRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_STEP_COLS} FROM agentic_task_steps WHERE id = :sid LIMIT 1"),
            {"sid": step_id},
            operation="agentic.get_step",
        )
        return AgenticStepRecord.model_validate(row) if row is not None else None

    async def update_step(
        self,
        *,
        step_id: str,
        status: AgenticStepStatus,
        output_payload: dict[str, Any] | None = None,
        error_message: str | None = None,
        retry_count: int | None = None,
        requires_approval: bool | None = None,
        expected_worker_id: str | None = None,
    ) -> AgenticStepRecord | None:
        eff_worker = expected_worker_id or getattr(self, "_fenced_worker_id", None)
        fence_sql = (
            " AND EXISTS (SELECT 1 FROM agentic_tasks t WHERE t.id = agentic_task_steps.task_id "
            "AND t.locked_by = :expected_worker_id AND (t.lease_expires_at IS NULL OR t.lease_expires_at > NOW()))"
            if eff_worker
            else ""
        )
        stmt = text(
            f"""
            UPDATE agentic_task_steps
            SET status = :status,
                output_payload = COALESCE(CAST(:output_payload AS jsonb), output_payload),
                error_message = CASE
                    WHEN :status IN ('READY', 'RUNNING', 'COMPLETED') THEN NULL
                    ELSE COALESCE(CAST(:error_message AS text), error_message)
                END,
                retry_count = COALESCE(CAST(:retry_count AS integer), retry_count),
                requires_approval = COALESCE(CAST(:requires_approval AS boolean), requires_approval),
                started_at = CASE
                    WHEN :status = 'RUNNING' THEN COALESCE(started_at, NOW())
                    ELSE started_at
                END,
                completed_at = CASE
                    WHEN :status IN ('COMPLETED', 'SKIPPED', 'CANCELLED') THEN COALESCE(completed_at, NOW())
                    ELSE completed_at
                END
            WHERE id = :step_id{fence_sql}
            RETURNING {_STEP_COLS}
            """
        )
        params: dict[str, Any] = {
            "step_id": step_id,
            "status": status,
            "output_payload": json.dumps(output_payload, default=str) if output_payload is not None else None,
            "error_message": error_message,
            "retry_count": retry_count,
            "requires_approval": requires_approval,
        }
        if eff_worker:
            params["expected_worker_id"] = eff_worker
        row = await self._fetch_one_mapping(
            stmt,
            params,
            operation="agentic.update_step",
        )
        if row is None and eff_worker:
            raise LeaseLostError(f"Worker '{eff_worker}' lost lease while updating step '{step_id}'.")
        return AgenticStepRecord.model_validate(row) if row is not None else None

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    async def create_approval(
        self,
        *,
        task_id: str,
        step_id: str,
        user_id: str,
        action_category: str,
        specialist_agent: str,
        title: str,
        reason: str,
        consequence: str,
        proposed_payload: dict[str, Any] | None = None,
        approval_id: str | None = None,
        ttl_minutes: int = 1440,
        payload_digest: str | None = None,
    ) -> AgenticApprovalRecord:
        aid = approval_id or f"aapp-{uuid.uuid4().hex[:12]}"
        ttl = max(1, min(ttl_minutes, 60 * 24 * 30))
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl)
        digest = payload_digest or compute_approval_payload_digest(proposed_payload)
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO agentic_approvals (
                    id, task_id, step_id, user_id, action_category,
                    specialist_agent, title, reason, consequence,
                    proposed_payload, status, expires_at, payload_digest
                )
                VALUES (
                    :id, :task_id, :step_id, :user_id, :action_category,
                    :specialist_agent, :title, :reason, :consequence,
                    CAST(:proposed_payload AS jsonb), 'PENDING',
                    :expires_at,
                    :payload_digest
                )
                RETURNING {_APPROVAL_COLS}
                """
            ),
            {
                "id": aid,
                "task_id": task_id,
                "step_id": step_id,
                "user_id": user_id,
                "action_category": action_category,
                "specialist_agent": specialist_agent,
                "title": title,
                "reason": reason,
                "consequence": consequence,
                "proposed_payload": json.dumps(proposed_payload or {}, default=str),
                "expires_at": expires_at,
                "payload_digest": digest,
            },
            operation="agentic.create_approval",
        )
        assert row is not None
        return AgenticApprovalRecord.model_validate(row)

    async def get_approval(self, approval_id: str) -> AgenticApprovalRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_APPROVAL_COLS} FROM agentic_approvals WHERE id = :aid LIMIT 1"),
            {"aid": approval_id},
            operation="agentic.get_approval",
        )
        return AgenticApprovalRecord.model_validate(row) if row is not None else None

    async def list_approvals_for_user(
        self,
        *,
        user_id: str,
        status: ApprovalStatus | None = None,
        task_id: str | None = None,
        limit: int = 100,
    ) -> list[AgenticApprovalRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_APPROVAL_COLS}
                FROM agentic_approvals
                WHERE user_id = :user_id
                  AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
                  AND (CAST(:task_id AS text) IS NULL OR task_id = CAST(:task_id AS text))
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"user_id": user_id, "status": status, "task_id": task_id, "limit": limit},
            operation="agentic.list_approvals_for_user",
        )
        return [AgenticApprovalRecord.model_validate(r) for r in rows]

    async def list_approvals_for_task(
        self,
        *,
        task_id: str,
        limit: int = 200,
    ) -> list[AgenticApprovalRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_APPROVAL_COLS}
                FROM agentic_approvals
                WHERE task_id = :task_id
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"task_id": task_id, "limit": limit},
            operation="agentic.list_approvals_for_task",
        )
        return [AgenticApprovalRecord.model_validate(r) for r in rows]

    async def decide_approval(
        self,
        *,
        approval_id: str,
        status: ApprovalStatus,
        decided_by: str,
        decision_note: str | None = None,
    ) -> AgenticApprovalRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE agentic_approvals
                SET status = :status,
                    decided_by = :decided_by,
                    decision_note = :decision_note,
                    decided_at = NOW()
                WHERE id = :approval_id
                  AND status = 'PENDING'
                  AND (expires_at IS NULL OR expires_at > NOW())
                RETURNING {_APPROVAL_COLS}
                """
            ),
            {
                "approval_id": approval_id,
                "status": status,
                "decided_by": decided_by,
                "decision_note": decision_note,
            },
            operation="agentic.decide_approval",
        )
        return AgenticApprovalRecord.model_validate(row) if row is not None else None

    async def get_step_approval(
        self,
        *,
        task_id: str,
        step_id: str,
    ) -> AgenticApprovalRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                SELECT {_APPROVAL_COLS}
                FROM agentic_approvals
                WHERE task_id = :task_id
                  AND step_id = :step_id
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """
            ),
            {"task_id": task_id, "step_id": step_id},
            operation="agentic.get_step_approval",
        )
        return AgenticApprovalRecord.model_validate(row) if row is not None else None

    async def consume_approval(
        self,
        *,
        approval_id: str,
        step_id: str | None = None,
        bound_tool: str | None = None,
        expected_payload_digest: str | None = None,
    ) -> AgenticApprovalRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE agentic_approvals
                SET proposed_payload = jsonb_set(
                        COALESCE(proposed_payload, '{{}}'::jsonb),
                        '{{_consumed}}',
                        'true'::jsonb,
                        true
                    )
                WHERE id = :approval_id
                  AND status = 'APPROVED'
                  AND (expires_at IS NULL OR expires_at > NOW())
                  AND COALESCE(proposed_payload->>'_consumed', 'false') != 'true'
                  AND (CAST(:step_id AS text) IS NULL OR step_id = CAST(:step_id AS text))
                  AND (
                        CAST(:bound_tool AS text) IS NULL
                        OR COALESCE(proposed_payload->>'_bound_tool', '') IN ('', CAST(:bound_tool AS text))
                  )
                  AND (
                        CAST(:payload_digest AS text) IS NULL
                        OR payload_digest IS NULL
                        OR payload_digest = CAST(:payload_digest AS text)
                  )
                RETURNING {_APPROVAL_COLS}
                """
            ),
            {
                "approval_id": approval_id,
                "step_id": step_id,
                "bound_tool": bound_tool,
                "payload_digest": expected_payload_digest,
            },
            operation="agentic.consume_approval",
        )
        return AgenticApprovalRecord.model_validate(row) if row is not None else None

    # ------------------------------------------------------------------
    # Policies
    # ------------------------------------------------------------------

    async def list_policies_for_user(self, user_id: str) -> list[AgenticPolicyRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"SELECT {_POLICY_COLS} FROM agentic_policies "
                "WHERE user_id = :uid ORDER BY created_at ASC, id ASC"
            ),
            {"uid": user_id},
            operation="agentic.list_policies_for_user",
        )
        return [AgenticPolicyRecord.model_validate(r) for r in rows]

    async def get_policy(self, policy_id: str) -> AgenticPolicyRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_POLICY_COLS} FROM agentic_policies WHERE id = :pid LIMIT 1"),
            {"pid": policy_id},
            operation="agentic.get_policy",
        )
        return AgenticPolicyRecord.model_validate(row) if row is not None else None

    async def create_policy(
        self,
        *,
        user_id: str,
        name: str,
        description: str,
        action_category: str,
        autonomy_level: AutonomyLevel,
        requires_approval: bool,
        scope: str = "global",
        conditions_json: dict[str, Any] | None = None,
        enabled: bool = True,
        policy_id: str | None = None,
    ) -> AgenticPolicyRecord:
        pid = policy_id or f"apol-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO agentic_policies (
                    id, user_id, name, description, scope,
                    action_category, autonomy_level, requires_approval,
                    conditions_json, enabled
                )
                VALUES (
                    :id, :user_id, :name, :description, :scope,
                    :action_category, :autonomy_level, :requires_approval,
                    CAST(:conditions_json AS jsonb), :enabled
                )
                RETURNING {_POLICY_COLS}
                """
            ),
            {
                "id": pid,
                "user_id": user_id,
                "name": name,
                "description": description,
                "scope": scope,
                "action_category": action_category,
                "autonomy_level": autonomy_level,
                "requires_approval": requires_approval,
                "conditions_json": json.dumps(conditions_json or {}, default=str),
                "enabled": enabled,
            },
            operation="agentic.create_policy",
        )
        assert row is not None
        return AgenticPolicyRecord.model_validate(row)

    async def update_policy(
        self,
        *,
        policy_id: str,
        user_id: str,
        autonomy_level: AutonomyLevel | None = None,
        requires_approval: bool | None = None,
        enabled: bool | None = None,
        conditions_json: dict[str, Any] | None = None,
    ) -> AgenticPolicyRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE agentic_policies
                SET autonomy_level = COALESCE(CAST(:autonomy_level AS text), autonomy_level),
                    requires_approval = COALESCE(CAST(:requires_approval AS boolean), requires_approval),
                    enabled = COALESCE(CAST(:enabled AS boolean), enabled),
                    conditions_json = COALESCE(CAST(:conditions_json AS jsonb), conditions_json),
                    updated_at = NOW()
                WHERE id = :policy_id AND user_id = :user_id
                RETURNING {_POLICY_COLS}
                """
            ),
            {
                "policy_id": policy_id,
                "user_id": user_id,
                "autonomy_level": autonomy_level,
                "requires_approval": requires_approval,
                "enabled": enabled,
                "conditions_json": json.dumps(conditions_json, default=str) if conditions_json is not None else None,
            },
            operation="agentic.update_policy",
        )
        return AgenticPolicyRecord.model_validate(row) if row is not None else None

    # ------------------------------------------------------------------
    # Audit Logs (Append-Only)
    # ------------------------------------------------------------------

    async def append_audit_log(
        self,
        *,
        task_id: str,
        actor_id: str,
        actor_type: str,
        event_type: str,
        message: str,
        step_id: str | None = None,
        approval_id: str | None = None,
        policy_id: str | None = None,
        previous_status: str | None = None,
        new_status: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> AgenticAuditLogRecord:
        lid = f"alog-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO agentic_audit_logs (
                    id, task_id, step_id, approval_id, policy_id,
                    actor_id, actor_type, event_type,
                    previous_status, new_status, message, metadata_json
                )
                VALUES (
                    :id, :task_id, :step_id, :approval_id, :policy_id,
                    :actor_id, :actor_type, :event_type,
                    :previous_status, :new_status, :message, CAST(:metadata_json AS jsonb)
                )
                RETURNING {_AUDIT_COLS}
                """
            ),
            {
                "id": lid,
                "task_id": task_id,
                "step_id": step_id,
                "approval_id": approval_id,
                "policy_id": policy_id,
                "actor_id": actor_id,
                "actor_type": actor_type,
                "event_type": event_type,
                "previous_status": previous_status,
                "new_status": new_status,
                "message": message,
                "metadata_json": json.dumps(metadata_json or {}, default=str),
            },
            operation="agentic.append_audit_log",
        )
        assert row is not None
        return AgenticAuditLogRecord.model_validate(row)

    async def list_audit_logs(self, task_id: str, *, limit: int = 200) -> list[AgenticAuditLogRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"SELECT {_AUDIT_COLS} FROM agentic_audit_logs "
                "WHERE task_id = :tid ORDER BY created_at ASC, id ASC LIMIT :limit"
            ),
            {"tid": task_id, "limit": limit},
            operation="agentic.list_audit_logs",
        )
        return [AgenticAuditLogRecord.model_validate(r) for r in rows]
