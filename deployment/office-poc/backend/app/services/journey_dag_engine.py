"""Dependency-Aware, Bounded-Parallel Agentic Event Journey Execution Engine (Task 2.5).

Provides:
1. Typed structured agent communication contracts (AgentExecutionResult).
2. Explicit dependency DAG construction across booking, communications, navigation,
   calendar, reminders, and notes specialist agents.
3. Bounded asynchronous parallel execution with per-agent timeouts and execution leases.
4. Dynamic replanning when dependencies (e.g. location/origin) are blocked or adapters fail.
5. Correlated structured observability metrics without exposing secrets or PII.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Set

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

FactClassification = Literal[
    "verified_fact",
    "inferred_recommendation",
    "user_provided",
    "missing_information",
    "external_provider_result",
]

AgentExecStatus = Literal[
    "SUCCEEDED",
    "BLOCKED",
    "AWAITING_AUTHORIZATION",
    "RETRY_PENDING",
    "FAILED",
    "UNKNOWN_OUTCOME",
    "SKIPPED",
]


class AgentExecutionResult(BaseModel):
    """Validated structured contract returned by every journey specialist step."""

    journey_id: str
    task_id: str
    agent_identity: str
    input_context_ref: str
    structured_result: Dict[str, Any] = Field(default_factory=dict)
    execution_status: AgentExecStatus
    fact_classification: FactClassification = "verified_fact"
    missing_information: List[str] = Field(default_factory=list)
    dependencies: List[str] = Field(default_factory=list)
    error_details: Optional[str] = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    evidence_refs: Dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0


class JourneyExecutionMetrics(BaseModel):
    """Structured observability summary for a journey orchestration run."""

    journey_id: str
    booking_code: str
    correlation_id: str
    parallel_waves: int = 0
    max_parallel_tasks: int = 0
    per_agent_durations_ms: Dict[str, float] = Field(default_factory=dict)
    retry_count: int = 0
    failed_count: int = 0
    blocked_count: int = 0
    end_to_end_duration_ms: float = 0.0


def build_action_dependencies(booking_id: str, idempotency_key: str) -> List[str]:
    """Return explicit prerequisite idempotency keys for a journey action."""
    if idempotency_key.endswith(":reminders:departure"):
        return [f"{booking_id}:maps:prepare_route"]
    if idempotency_key.endswith(":notes:create"):
        return [
            f"{booking_id}:maps:prepare_route",
            f"{booking_id}:calendar:create",
            f"{booking_id}:reminders:prep",
        ]
    return []


async def execute_journey_dag(
    *,
    journey: Dict[str, Any],
    actions: List[Dict[str, Any]],
    execute_single_action: Callable[[Dict[str, Any], Dict[str, AgentExecutionResult]], Awaitable[AgentExecutionResult]],
    max_concurrency: int = 4,
    per_agent_timeout_sec: float = 15.0,
) -> tuple[List[AgentExecutionResult], JourneyExecutionMetrics]:
    """Execute approved journey actions in dependency-respecting parallel waves.

    - Independent actions (e.g. Gmail, Maps, Calendar, Prep Reminder) run concurrently.
    - Dependent actions (Departure Reminder -> Maps; Notes -> Maps + Calendar + Prep Reminder)
      wait for prerequisites and receive structured upstream findings.
    - Already-completed actions are never re-executed.
    - Failed or blocked actions do not prevent unrelated branches from completing.
    """
    t0 = time.perf_counter()
    correlation_id = f"jrn-corr-{uuid.uuid4().hex[:10]}"
    journey_id = str(journey["id"])
    booking_id = str(journey["booking_id"])
    booking_code = str(journey.get("booking_code") or "")

    by_idem: Dict[str, Dict[str, Any]] = {str(a["idempotency_key"]): a for a in actions}
    results_by_idem: Dict[str, AgentExecutionResult] = {}

    # Seed already-completed/terminal actions so retries never repeat them
    for a in actions:
        ik = str(a["idempotency_key"])
        if a["status"] == "COMPLETED":
            results_by_idem[ik] = AgentExecutionResult(
                journey_id=journey_id,
                task_id=str(a["id"]),
                agent_identity=str(a["specialist_agent"]),
                input_context_ref=f"booking:{booking_code}",
                structured_result={"external_object_id": a.get("external_object_id")},
                execution_status="SUCCEEDED",
                fact_classification="external_provider_result",
                dependencies=build_action_dependencies(booking_id, ik),
                evidence_refs={"external_object_id": a.get("external_object_id")},
            )
        elif a["status"] in ("SKIPPED", "CANCELLED"):
            results_by_idem[ik] = AgentExecutionResult(
                journey_id=journey_id,
                task_id=str(a["id"]),
                agent_identity=str(a["specialist_agent"]),
                input_context_ref=f"booking:{booking_code}",
                execution_status="SKIPPED",
                dependencies=build_action_dependencies(booking_id, ik),
            )

    eligible_statuses = {"APPROVED", "RETRY_PENDING", "REQUIRES_PERMISSION"}
    pending: Dict[str, Dict[str, Any]] = {
        str(a["idempotency_key"]): a
        for a in actions
        if a.get("approved_by_user") and a["status"] in eligible_statuses
    }

    sem = asyncio.Semaphore(max(1, max_concurrency))
    metrics = JourneyExecutionMetrics(
        journey_id=journey_id,
        booking_code=booking_code,
        correlation_id=correlation_id,
    )
    all_results: List[AgentExecutionResult] = []
    executed_keys: Set[str] = set()

    async def _run_bounded(act: Dict[str, Any]) -> AgentExecutionResult:
        ik = str(act["idempotency_key"])
        agent_name = str(act["specialist_agent"])
        async with sem:
            a_start = time.perf_counter()
            try:
                res = await asyncio.wait_for(
                    execute_single_action(act, dict(results_by_idem)),
                    timeout=per_agent_timeout_sec,
                )
            except asyncio.TimeoutError:
                res = AgentExecutionResult(
                    journey_id=journey_id,
                    task_id=str(act["id"]),
                    agent_identity=agent_name,
                    input_context_ref=f"booking:{booking_code}",
                    execution_status="RETRY_PENDING",
                    fact_classification="missing_information",
                    dependencies=build_action_dependencies(booking_id, ik),
                    error_details=f"Agent '{agent_name}' exceeded {per_agent_timeout_sec}s timeout.",
                )
            res.duration_ms = round((time.perf_counter() - a_start) * 1000.0, 2)
            metrics.per_agent_durations_ms[agent_name] = (
                metrics.per_agent_durations_ms.get(agent_name, 0.0) + res.duration_ms
            )
            if res.execution_status == "RETRY_PENDING":
                metrics.retry_count += 1
            elif res.execution_status == "FAILED":
                metrics.failed_count += 1
            elif res.execution_status in ("BLOCKED", "AWAITING_AUTHORIZATION"):
                metrics.blocked_count += 1
            logger.info(
                "journey_agent_step journey_id=%s booking_code=%s task_id=%s agent=%s status=%s duration_ms=%.2f correlation_id=%s",
                journey_id,
                booking_code,
                act["id"],
                agent_name,
                res.execution_status,
                res.duration_ms,
                correlation_id,
            )
            return res

    while pending:
        ready_wave: List[Dict[str, Any]] = []
        for ik, act in list(pending.items()):
            deps = [d for d in build_action_dependencies(booking_id, ik) if d in by_idem]
            # A dependency is satisfied once it has produced any terminal/known result in this run or prior run.
            if all(d in results_by_idem for d in deps):
                ready_wave.append(act)

        if not ready_wave:
            # Remaining tasks have unsatisfied dependencies (e.g. prerequisite not approved/blocked)
            for ik, act in pending.items():
                results_by_idem[ik] = AgentExecutionResult(
                    journey_id=journey_id,
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{booking_code}",
                    execution_status="BLOCKED",
                    fact_classification="missing_information",
                    dependencies=build_action_dependencies(booking_id, ik),
                    missing_information=["Prerequisite task not yet completed."],
                )
                metrics.blocked_count += 1
            break

        metrics.parallel_waves += 1
        metrics.max_parallel_tasks = max(metrics.max_parallel_tasks, len(ready_wave))

        wave_results = await asyncio.gather(*[_run_bounded(act) for act in ready_wave])
        for act, res in zip(ready_wave, wave_results):
            ik = str(act["idempotency_key"])
            results_by_idem[ik] = res
            all_results.append(res)
            executed_keys.add(ik)
            pending.pop(ik, None)

    metrics.end_to_end_duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return all_results, metrics
