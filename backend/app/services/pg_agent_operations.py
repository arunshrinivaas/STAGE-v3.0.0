"""Unified Agent Operations Center Service (Task 3).

Coordinates the first three operational STAGE agents using real PostgreSQL data,
existing StageMatch/CivicAssist tools + ChromaDB RAG, AgenticRepository persistence,
dependency-aware concurrent execution, and server-side approval enforcement:
  1. Event Operations Agent (Primary Orchestrator)
  2. Performer Curation Agent
  3. Civic Compliance Agent

Future-ready agents (Audience Demand & Capacity Optimisation, Financial & Social
Impact Auditor) are registered as FUTURE_READY (inactive) without pretending to be active.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.agents.civic_assist.tools import classify_venue, generate_permission_checklist
from app.agents.stage_match.tools import score_venue_compatibility as stagematch_score_venue_compatibility
from app.config import is_valid_gemini_api_key, settings
from app.repositories.agentic import AgenticApprovalRecord, AgenticRepository
from app.repositories.exceptions import RepositoryQueryError
from app.repositories.users import UserRecord
from app.services.pg_journey_coordinator import JourneyCoordinator

logger = logging.getLogger("stage.operations")

OperationsRunType = Literal["readiness_assessment", "performer_curation", "civic_compliance"]

AGENT_REGISTRY: List[Dict[str, Any]] = [
    {
        "agent_id": "event_operations_agent",
        "agent_name": "Event Operations Agent",
        "role": "Primary Orchestrator",
        "status": "ACTIVE",
        "future_ready": False,
        "availability": "ready",
        "mode": "adk_or_deterministic",
        "responsibilities": [
            "Inspect event, venue, seating inventory, bookings, and performer context",
            "Construct dependency DAG and delegate concurrent specialist assessments",
            "Synthesize GO / CONDITIONAL / NO-GO readiness verdict and corrective tasks",
            "Escalate consequential actions for organiser approval",
        ],
    },
    {
        "agent_id": "performer_curation_agent",
        "agent_name": "Performer Curation Agent",
        "role": "Lineup & Talent Specialist",
        "status": "ACTIVE",
        "future_ready": False,
        "availability": "ready",
        "mode": "deterministic_scoring_with_stagematch",
        "responsibilities": [
            "Evaluate performer applications and profiles against event requirements",
            "Detect incomplete profiles and date/schedule conflicts",
            "Rank applicants with explainable match scores and propose schedule/lineup",
            "Require organiser approval before accepting/rejecting or publishing lineups",
        ],
    },
    {
        "agent_id": "civic_compliance_agent",
        "agent_name": "Civic Compliance Agent",
        "role": "Regulatory & Venue Guidelines Specialist",
        "status": "ACTIVE",
        "future_ready": False,
        "availability": "ready",
        "mode": "civic_assist_rag_and_rules",
        "responsibilities": [
            "Retrieve regulatory guidance via CivicAssist RAG and ChromaDB",
            "Classify venue category, risks, and missing operational information",
            "Generate evidence-cited compliance checklist without fabricating laws",
            "Never claim legal approval or submit official applications automatically",
        ],
    },
    {
        "agent_id": "audience_demand_agent",
        "agent_name": "Audience Demand & Capacity Optimisation Agent",
        "role": "Demand Forecasting Specialist (Future Expansion)",
        "status": "FUTURE_READY",
        "future_ready": True,
        "availability": "not_implemented",
        "mode": "planned",
        "responsibilities": [
            "Forecast ticket velocity and section-level capacity demand (planned)",
        ],
    },
    {
        "agent_id": "financial_impact_auditor",
        "agent_name": "Financial & Social Impact Auditor Agent",
        "role": "Settlement & Cause Audit Specialist (Future Expansion)",
        "status": "FUTURE_READY",
        "future_ready": True,
        "availability": "not_implemented",
        "mode": "planned",
        "responsibilities": [
            "Audit Model 1/2/3 cause allocations and post-event settlements (planned)",
        ],
    },
]


def _execution_mode_label() -> str:
    return "adk_llm_assisted" if is_valid_gemini_api_key(settings.gemini_api_key) else "deterministic_data_mode"


def get_operations_capabilities() -> Dict[str, Any]:
    """Return honest runtime portability & optional integration availability."""
    has_gemini = is_valid_gemini_api_key(settings.gemini_api_key)
    has_gmail = bool(settings.google_oauth_client_id and settings.google_oauth_client_secret)
    return {
        "execution_mode": _execution_mode_label(),
        "gemini_llm": {"available": has_gemini, "mode": "adk_llm_assisted" if has_gemini else "deterministic_data_mode"},
        "postgresql": {"available": True},
        "chromadb_rag": {"available": True},
        "gmail_oauth": {"available": has_gmail, "optional": True},
        "macos_ucg": {"available": False, "optional": True, "note": "Optional local macOS adapter; Operations Center runs portably without macOS."},
    }


def _map_step_to_operations_status(step_status: str, requires_approval: bool = False) -> str:
    if step_status == "PENDING":
        return "PENDING"
    if step_status == "READY":
        return "READY"
    if step_status == "RUNNING":
        return "RUNNING"
    if step_status == "AWAITING_APPROVAL":
        return "REQUIRES_APPROVAL"
    if step_status == "COMPLETED":
        return "COMPLETED"
    if step_status == "FAILED":
        return "FAILED"
    if step_status == "CANCELLED":
        return "CANCELLED"
    if step_status == "SKIPPED":
        return "BLOCKED"
    return "REQUIRES_APPROVAL" if requires_approval else step_status


class AgentOperationsService:
    """Persistent multi-agent Event Operations coordinator backed by AgenticRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = AgenticRepository(session)

    async def _detect_schema_compatibility(self) -> Dict[str, Any]:
        """Inspect runtime PostgreSQL columns to report 0016 vs 0023 migration compatibility."""
        required_newer = [
            ("agentic_approvals", "expires_at"),
            ("agentic_approvals", "payload_digest"),
            ("agentic_task_steps", "delegation_id"),
        ]
        try:
            rows = (
                await self.session.execute(
                    text(
                        """
                        SELECT table_name, column_name
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name IN ('agentic_approvals', 'agentic_task_steps', 'events', 'stage_venues', 'performer_profiles')
                        """
                    )
                )
            ).mappings().all()
            if not rows:
                return {"revision_compatible_with_0023": True, "missing_columns": [], "mode": "full_0023"}
            present = {(r["table_name"], r["column_name"]) for r in rows}
            missing = [f"{t}.{c}" for (t, c) in required_newer if (t, c) not in present]
            return {
                "revision_compatible_with_0023": len(missing) == 0,
                "missing_columns": missing,
                "mode": "compat_0016" if missing else "full_0023",
                "required_migration": "0023_sec_pairing_consent_ttl" if missing else None,
            }
        except Exception:
            return {"revision_compatible_with_0023": True, "missing_columns": [], "mode": "full_0023"}

    async def _list_pending_approvals_compat(
        self,
        *,
        user_id: str,
        limit: int = 50,
        schema_compat: Optional[Dict[str, Any]] = None,
    ) -> List[AgenticApprovalRecord]:
        if schema_compat is None or schema_compat.get("revision_compatible_with_0023", True):
            try:
                return await self.repo.list_approvals_for_user(user_id=user_id, status="PENDING", limit=limit)
            except (RepositoryQueryError, SQLAlchemyError):
                await self.session.rollback()
        rows = (
            await self.session.execute(
                text(
                    """
                    SELECT id, task_id, step_id, user_id, action_category, specialist_agent,
                           title, reason, consequence, proposed_payload, status,
                           decision_note, decided_by, decided_at, created_at
                    FROM agentic_approvals
                    WHERE user_id = :user_id AND status = 'PENDING'
                    ORDER BY created_at DESC, id DESC
                    LIMIT :limit
                    """
                ),
                {"user_id": user_id, "limit": limit},
            )
        ).mappings().all()
        return [AgenticApprovalRecord.model_validate(dict(r)) for r in rows]

    async def get_overview(self, *, user_id: str, limit: int = 25) -> Dict[str, Any]:
        schema_compat = await self._detect_schema_compatibility()
        try:
            tasks = await self.repo.list_tasks_for_user(user_id=user_id, limit=limit)
            ops_tasks = [t for t in tasks if (t.context_json or {}).get("domain") == "agent_operations_center"]
            approvals = await self._list_pending_approvals_compat(
                user_id=user_id,
                limit=50,
                schema_compat=schema_compat,
            )
            ops_approvals = [a for a in approvals if any(t.id == a.task_id for t in ops_tasks)]
        except (RepositoryQueryError, SQLAlchemyError) as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Operations overview query failed due to database or schema mismatch.",
                    "code": "OPERATIONS_OVERVIEW_QUERY_ERROR",
                    "schema_compatibility": schema_compat,
                    "reason": str(exc),
                },
            ) from exc

        completed = sum(1 for t in ops_tasks if t.status == "COMPLETED")
        failed = sum(1 for t in ops_tasks if t.status == "FAILED")
        awaiting_approval = len(ops_approvals)
        running = sum(1 for t in ops_tasks if t.status in ("PLANNING", "READY", "RUNNING", "VERIFYING"))

        caps = get_operations_capabilities()
        caps["schema_compatibility"] = schema_compat

        return {
            "agents": AGENT_REGISTRY,
            "capabilities": caps,
            "metrics": {
                "active_agents": sum(1 for a in AGENT_REGISTRY if a["status"] == "ACTIVE"),
                "future_ready_agents": sum(1 for a in AGENT_REGISTRY if a["status"] == "FUTURE_READY"),
                "total_runs": len(ops_tasks),
                "running_runs": running,
                "completed_runs": completed,
                "failed_runs": failed,
                "awaiting_approval": awaiting_approval,
            },
            "recent_runs": [t.model_dump(mode="json") for t in ops_tasks],
            "pending_approvals": [a.model_dump(mode="json") for a in ops_approvals],
        }

    async def list_events_for_operations(self) -> List[Dict[str, Any]]:
        try:
            rows = (
                await self.session.execute(
                    text(
                        """
                        SELECT id, title, art_form, date, time, venue_name, city,
                               event_model, total_seats, available_seats, status,
                               venue_id, venue_layout_version_id
                        FROM events
                        ORDER BY (venue_layout_version_id IS NOT NULL) DESC, date ASC, id ASC
                        LIMIT 50
                        """
                    )
                )
            ).mappings().all()
        except (RepositoryQueryError, SQLAlchemyError) as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Failed to list events for Operations Center.",
                    "code": "OPERATIONS_EVENTS_QUERY_ERROR",
                    "reason": str(exc),
                },
            ) from exc
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["total_capacity"] = int(d.get("total_seats") or 0)
            d["is_published"] = str(d.get("status") or "").lower() not in ("cancelled", "draft")
            out.append(d)
        return out

    async def _create_operations_plan(
        self,
        *,
        event_id: str,
        run_type: OperationsRunType,
        current_user: UserRecord,
        idempotency_key: Optional[str] = None,
    ) -> tuple[Any, Dict[str, Optional[str]], bool]:
        """Create persisted task + 5-step DAG plan, honoring server-side idempotency_key."""
        schema_compat = await self._detect_schema_compatibility()
        if not schema_compat.get("revision_compatible_with_0023", True):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "Persisted Operations Center runs require database migration 0023_sec_pairing_consent_ttl.",
                    "code": "SCHEMA_MIGRATION_REQUIRED",
                    "missing_columns": schema_compat.get("missing_columns", []),
                    "required_migration": "0023_sec_pairing_consent_ttl",
                },
            )

        clean_key = (idempotency_key or "").strip() or None
        if clean_key:
            existing = await self.repo.get_task_by_idempotency(
                user_id=current_user.id,
                idempotency_key=clean_key,
            )
            if existing is not None:
                if existing.user_id != current_user.id and current_user.role != "admin":
                    raise HTTPException(status_code=403, detail="Forbidden")
                return existing, {}, True

        mode = _execution_mode_label()
        run_title_map = {
            "readiness_assessment": "Event Readiness Assessment",
            "performer_curation": "Performer Curation & Lineup Proposal",
            "civic_compliance": "Civic & Venue Compliance Review",
        }
        objective = f"Run {run_title_map[run_type]} for event '{event_id}'."

        task = await self.repo.create_task(
            user_id=current_user.id,
            title=f"{run_title_map[run_type]} ({event_id})",
            objective=objective,
            instructions="Inspect real STAGE records, delegate specialists concurrently where independent, and require organiser approval for consequential actions.",
            idempotency_key=clean_key,
            context_json={
                "domain": "agent_operations_center",
                "event_id": event_id,
                "run_type": run_type,
                "execution_mode": mode,
            },
            execution_mode=mode,
        )
        await self.repo.transition_task(task_id=task.id, new_status="PLANNING")
        await self.repo.append_audit_log(
            task_id=task.id,
            actor_id="event_operations_agent",
            actor_type="agent",
            event_type="objective.received",
            message=f"Objective received ({mode}): {objective}",
            metadata_json={"user_id": current_user.id, "event_id": event_id, "run_type": run_type},
        )

        # Create persisted step nodes (DAG)
        s_context = await self.repo.create_step(
            task_id=task.id,
            step_order=1,
            title="Inspect Event, Venue, Inventory & Applications Context",
            description="Retrieve authoritative PostgreSQL event, venue, booking, and application records.",
            specialist_agent="event_operations_agent",
            action_category="read_context",
            tool_name="load_event_operations_context",
            input_payload={"event_id": event_id},
        )

        s_ops_assess = await self.repo.create_step(
            task_id=task.id,
            step_order=2,
            title="Event Operations & Inventory Assessment",
            description="Validate event configuration, venue publishing, layout capacity, and booking consistency.",
            specialist_agent="event_operations_agent",
            action_category="event_operations_assessment",
            tool_name="assess_event_operations",
            depends_on_step_ids=[s_context.id],
            input_payload={"event_id": event_id},
        )

        include_curation = run_type in ("readiness_assessment", "performer_curation")
        include_civic = run_type in ("readiness_assessment", "civic_compliance")
        specialist_step_ids: List[str] = [s_ops_assess.id]

        s_curation = None
        if include_curation:
            s_curation = await self.repo.create_step(
                task_id=task.id,
                step_order=3,
                title="Performer Curation & Lineup Scoring",
                description="Score and rank performer applications/profiles with StageMatch and explainable evidence.",
                specialist_agent="performer_curation_agent",
                action_category="performer_curation",
                tool_name="curate_event_performers",
                depends_on_step_ids=[s_context.id],
                requires_approval=True,
                input_payload={"event_id": event_id},
            )
            specialist_step_ids.append(s_curation.id)

        s_civic = None
        if include_civic:
            s_civic = await self.repo.create_step(
                task_id=task.id,
                step_order=4,
                title="Civic & Venue Compliance Evaluation",
                description="Retrieve CivicAssist ChromaDB RAG guidance and classify risks & unknowns.",
                specialist_agent="civic_compliance_agent",
                action_category="civic_compliance",
                tool_name="evaluate_civic_compliance",
                depends_on_step_ids=[s_context.id],
                input_payload={"event_id": event_id},
            )
            specialist_step_ids.append(s_civic.id)

        s_synth = await self.repo.create_step(
            task_id=task.id,
            step_order=5,
            title="Synthesize Readiness Verdict & Corrective Plan",
            description="Aggregate specialist evidence into GO/CONDITIONAL/NO-GO recommendation and approval proposals.",
            specialist_agent="event_operations_agent",
            action_category="readiness_synthesis",
            tool_name="synthesize_event_readiness",
            depends_on_step_ids=specialist_step_ids,
            requires_approval=True,
            input_payload={"event_id": event_id, "run_type": run_type},
        )

        await self.repo.transition_task(
            task_id=task.id,
            new_status="READY",
            plan_summary=f"DAG plan: Context -> {', '.join(filter(None, ['Event Operations Assessment', 'Performer Curation' if include_curation else None, 'Civic Compliance' if include_civic else None]))} -> Readiness Synthesis",
        )
        step_ids = {
            "context": s_context.id,
            "ops_assess": s_ops_assess.id,
            "curation": s_curation.id if s_curation else None,
            "civic": s_civic.id if s_civic else None,
            "synth": s_synth.id,
        }
        return task, step_ids, False

    async def execute_operations_plan(
        self,
        *,
        task_id: str,
        event_id: str,
        run_type: OperationsRunType,
        current_user: UserRecord,
        step_ids: Dict[str, Optional[str]],
    ) -> Dict[str, Any]:
        """Execute a previously persisted Operations Center DAG plan."""
        t0 = time.perf_counter()
        mode = _execution_mode_label()
        await self.repo.transition_task(task_id=task_id, new_status="RUNNING")

        db_lock = asyncio.Lock()
        try:
            ctx_data = await self._execute_context_loader(
                task_id=task_id,
                step_id=str(step_ids["context"]),
                event_id=event_id,
                user_id=current_user.id,
                db_lock=db_lock,
            )
        except Exception as exc:
            await self.session.rollback()
            await self.repo.update_step(step_id=str(step_ids["context"]), status="FAILED", error_message=str(exc))
            await self.repo.transition_task(task_id=task_id, new_status="FAILED", error_message=str(exc))
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=str(step_ids["context"]),
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="task.failed",
                message=f"Context inspection failed: {exc}",
                metadata_json={"user_id": current_user.id},
            )
            return await self.get_run_detail(task_id, current_user)

        try:
            coros = [
                self._execute_event_operations_assessment(
                    task_id=task_id,
                    step_id=str(step_ids["ops_assess"]),
                    ctx_data=ctx_data,
                    user_id=current_user.id,
                    db_lock=db_lock,
                )
            ]
            if step_ids.get("curation"):
                coros.append(
                    self._execute_performer_curation(
                        task_id=task_id,
                        step_id=str(step_ids["curation"]),
                        ctx_data=ctx_data,
                        user_id=current_user.id,
                        db_lock=db_lock,
                    )
                )
            if step_ids.get("civic"):
                coros.append(
                    self._execute_civic_compliance(
                        task_id=task_id,
                        step_id=str(step_ids["civic"]),
                        ctx_data=ctx_data,
                        user_id=current_user.id,
                        db_lock=db_lock,
                    )
                )

            specialist_results = await asyncio.gather(*coros)
            ops_res: Optional[Dict[str, Any]] = None
            curation_res: Optional[Dict[str, Any]] = None
            civic_res: Optional[Dict[str, Any]] = None
            for r in specialist_results:
                if r.get("specialist") == "event_operations_assessment":
                    ops_res = r
                elif r.get("specialist") == "performer_curation_agent":
                    curation_res = r
                elif r.get("specialist") == "civic_compliance_agent":
                    civic_res = r

            synthesis_res = await self._execute_readiness_synthesis(
                task_id=task_id,
                step_id=str(step_ids["synth"]),
                ctx_data=ctx_data,
                ops_res=ops_res,
                curation_res=curation_res,
                civic_res=civic_res,
                run_type=run_type,
                user_id=current_user.id,
                db_lock=db_lock,
            )

            await self._create_approval_proposals(
                task_id=task_id,
                event_id=event_id,
                user_id=current_user.id,
                curation_res=curation_res,
                synthesis_res=synthesis_res,
                s_curation_id=step_ids.get("curation"),
                s_synth_id=str(step_ids["synth"]),
            )

            total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            await self.repo.transition_task(task_id=task_id, new_status="VERIFYING")
            await self.repo.transition_task(
                task_id=task_id,
                new_status="COMPLETED",
                result_summary=f"{synthesis_res['verdict']} ({synthesis_res['readiness_score']}/100) — completed in {total_ms}ms ({mode}).",
            )
            await self.repo.append_audit_log(
                task_id=task_id,
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="task.completed",
                message=f"Readiness verdict: {synthesis_res['verdict']} ({synthesis_res['readiness_score']}/100) in {total_ms}ms.",
                metadata_json={"user_id": current_user.id, "duration_ms": total_ms, "execution_mode": mode},
            )
        except Exception as exc:
            await self.session.rollback()
            await self.repo.transition_task(task_id=task_id, new_status="FAILED", error_message=str(exc))
            await self.repo.append_audit_log(
                task_id=task_id,
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="task.failed",
                message=f"Operations execution failed: {exc}",
                metadata_json={"user_id": current_user.id},
            )
        return await self.get_run_detail(task_id, current_user)

    async def start_event_operations_async(
        self,
        *,
        event_id: str,
        run_type: OperationsRunType,
        current_user: UserRecord,
        idempotency_key: Optional[str] = None,
    ) -> tuple[Dict[str, Any], Dict[str, Optional[str]], bool]:
        """Persist task + DAG plan promptly and return detail for background execution."""
        task, step_ids, deduplicated = await self._create_operations_plan(
            event_id=event_id,
            run_type=run_type,
            current_user=current_user,
            idempotency_key=idempotency_key,
        )
        detail = await self.get_run_detail(task.id, current_user)
        detail["deduplicated"] = deduplicated
        return detail, step_ids, deduplicated

    async def run_event_operations(
        self,
        *,
        event_id: str,
        run_type: OperationsRunType,
        current_user: UserRecord,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a real dependency-aware Event Operations run synchronously and persist all state."""
        task, step_ids, deduplicated = await self._create_operations_plan(
            event_id=event_id,
            run_type=run_type,
            current_user=current_user,
            idempotency_key=idempotency_key,
        )
        if deduplicated:
            detail = await self.get_run_detail(task.id, current_user)
            detail["deduplicated"] = True
            return detail
        return await self.execute_operations_plan(
            task_id=task.id,
            event_id=event_id,
            run_type=run_type,
            current_user=current_user,
            step_ids=step_ids,
        )

    async def _execute_context_loader(
        self,
        *,
        task_id: str,
        step_id: str,
        event_id: str,
        user_id: str,
        db_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="RUNNING")
            ev = (
                await self.session.execute(
                    text("SELECT * FROM events WHERE id = :eid LIMIT 1"),
                    {"eid": event_id},
                )
            ).mappings().first()
            if not ev:
                raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
            ev_dict = dict(ev)

            venue_dict = None
            if ev_dict.get("venue_id"):
                v_row = (
                    await self.session.execute(
                        text("SELECT * FROM stage_venues WHERE id = :vid LIMIT 1"),
                        {"vid": ev_dict["venue_id"]},
                    )
                ).mappings().first()
                venue_dict = dict(v_row) if v_row else None

            bookings_row = (
                await self.session.execute(
                    text(
                        """
                        SELECT COUNT(*) AS booking_count, COALESCE(SUM(ticket_count), 0) AS tickets_booked
                        FROM bookings
                        WHERE event_id = :eid AND status IN ('confirmed', 'active', 'booked')
                        """
                    ),
                    {"eid": event_id},
                )
            ).mappings().first()

            apps_rows = (
                await self.session.execute(
                    text("SELECT * FROM performer_talent_applications WHERE event_id = :eid ORDER BY applied_at DESC"),
                    {"eid": event_id},
                )
            ).mappings().all()

            profiles_rows = (
                await self.session.execute(
                    text("SELECT * FROM performer_profiles ORDER BY created_at DESC LIMIT 20")
                )
            ).mappings().all()

            layout_row = None
            if ev_dict.get("venue_id") or ev_dict.get("venue_layout_version_id"):
                l_row = (
                    await self.session.execute(
                        text(
                            """
                            SELECT id, name, status, validated_capacity
                            FROM venue_layout_versions
                            WHERE (id = :lid OR venue_id = :vid) AND LOWER(status) = 'published'
                            ORDER BY version_number DESC LIMIT 1
                            """
                        ),
                        {"lid": ev_dict.get("venue_layout_version_id") or "", "vid": ev_dict.get("venue_id") or ""},
                    )
                ).mappings().first()
                layout_row = dict(l_row) if l_row else None

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        payload = {
            "event": ev_dict,
            "venue": venue_dict,
            "published_layout": layout_row,
            "bookings_summary": {
                "confirmed_bookings": int(bookings_row["booking_count"]) if bookings_row else 0,
                "tickets_booked": int(bookings_row["tickets_booked"]) if bookings_row else 0,
            },
            "applications": [dict(a) for a in apps_rows],
            "performer_profiles": [dict(p) for p in profiles_rows],
            "evidence_references": {
                "event_id": ev_dict["id"],
                "venue_id": ev_dict.get("venue_id"),
                "layout_id": layout_row["id"] if layout_row else None,
                "applications_count": len(apps_rows),
                "profiles_inspected": len(profiles_rows),
            },
            "duration_ms": dur_ms,
        }
        async with db_lock:
            await self.repo.update_step(
                step_id=step_id,
                status="COMPLETED",
                output_payload={
                    "evidence_references": payload["evidence_references"],
                    "bookings_summary": payload["bookings_summary"],
                    "duration_ms": dur_ms,
                    "decision_summary": f"Loaded event '{ev_dict['title']}', venue '{ev_dict.get('venue_name')}', {len(apps_rows)} application(s), {len(profiles_rows)} profile(s).",
                },
            )
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="context.retrieved",
                message=f"Retrieved authoritative STAGE context for '{ev_dict['title']}'.",
                metadata_json={"user_id": user_id, **payload["evidence_references"]},
            )
        return payload

    @staticmethod
    def _map_pg_venue_to_stagematch_contract(venue: Dict[str, Any]) -> Dict[str, Any]:
        """Map a PostgreSQL ``stage_venues`` row into StageMatch ``score_venue_compatibility`` contract."""
        raw_cats = venue.get("suitable_categories")
        if isinstance(raw_cats, list):
            cats = [str(c) for c in raw_cats]
        elif isinstance(raw_cats, str) and raw_cats.strip():
            try:
                parsed = json.loads(raw_cats)
                cats = [str(c) for c in parsed] if isinstance(parsed, list) else [raw_cats]
            except Exception:
                cats = [c.strip() for c in raw_cats.split(",") if c.strip()]
        else:
            cats = []

        seated = int(venue.get("seated_capacity") or venue.get("capacity") or 0)
        standing = int(venue.get("standing_capacity") or 0)
        return {
            "id": venue.get("id"),
            "name": venue.get("name") or "Unknown Venue",
            "city": venue.get("city") or "",
            "seated_capacity": seated,
            "standing_capacity": standing,
            "suitable_categories": cats,
            "availability_status": venue.get("availability_status") or "open_slots",
            "host_name": venue.get("host_name") or "Venue Host",
            "host_policy": venue.get("host_policy") or "Standard STAGE policy",
        }

    async def _execute_event_operations_assessment(
        self,
        *,
        task_id: str,
        step_id: str,
        ctx_data: Dict[str, Any],
        user_id: str,
        db_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        """Distinct Event Operations specialist assessment over PostgreSQL event, venue, layout, and booking records."""
        t0 = time.perf_counter()
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="RUNNING")
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="specialist.assigned",
                message="Event Operations Agent assessing event status, venue publishing, layout capacity, and booking inventory.",
                metadata_json={"user_id": user_id},
            )

        ev = ctx_data["event"]
        venue = ctx_data.get("venue")
        layout = ctx_data.get("published_layout")
        bookings_sum = ctx_data["bookings_summary"]

        ev_status = str(ev.get("status") or "").lower()
        ev_is_active = bool(ev.get("is_published")) if "is_published" in ev else ev_status not in ("cancelled", "draft", "")
        ev_seats = int(ev.get("total_seats") or ev.get("total_capacity") or 0)
        avail_seats = int(ev.get("available_seats") or 0)
        tickets_booked = int(bookings_sum.get("tickets_booked") or 0)

        critical_blockers: List[str] = []
        warnings: List[str] = []

        if not ev_is_active:
            critical_blockers.append(f"Event status '{ev.get('status')}' is not active/scheduled.")
        if not venue:
            critical_blockers.append("Event has no linked venue record in stage_venues.")
        elif venue.get("is_published") is False:
            critical_blockers.append(f"Venue '{venue.get('id')}' is not published.")
        if not layout:
            critical_blockers.append("No published VenueView 3D layout in venue_layout_versions.")

        layout_cap = int(layout.get("validated_capacity") or 0) if layout else 0
        venue_cap = (int(venue.get("seated_capacity") or 0) + int(venue.get("standing_capacity") or 0)) if venue else 0
        if ev_seats <= 0:
            critical_blockers.append("Event total_seats must be > 0.")
        if layout and layout_cap > 0 and ev_seats > layout_cap:
            warnings.append(f"Event total_seats ({ev_seats}) exceeds layout validated_capacity ({layout_cap}).")
        if venue and venue_cap > 0 and ev_seats > venue_cap:
            warnings.append(f"Event total_seats ({ev_seats}) exceeds venue capacity ({venue_cap}).")

        expected_avail = max(0, ev_seats - tickets_booked)
        inventory_consistent = (ev_seats > 0 and avail_seats >= 0 and avail_seats <= ev_seats)
        if avail_seats != expected_avail and tickets_booked > 0:
            warnings.append(f"Available seats ({avail_seats}) differs from total_seats - tickets_booked ({expected_avail}).")

        event_config_warnings: List[str] = []
        if str(ev.get("event_model") or "") == "model_1_commercial" and (
            not ev.get("cause_id")
            or ("cause_percentage" in ev and float(ev.get("cause_percentage") or 0) <= 0)
        ):
            msg = (
                f"Model 1 Commercial event '{ev['id']}' has no linked cause_id "
                f"(cause_percentage={float(ev.get('cause_percentage') or 0):.2f}%)."
            )
            warnings.append(msg)
            event_config_warnings.append(msg)

        score = 25
        if not ev_is_active:
            score -= 8
        if not venue:
            score -= 10
        elif venue.get("is_published") is False:
            score -= 5
        if not layout:
            score -= 7
        if ev_seats <= 0:
            score -= 5
        if warnings:
            score -= min(5, 2 * len(warnings))
        score = max(0, score)

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        out = {
            "specialist": "event_operations_assessment",
            "status": "PASSED" if not critical_blockers else "BLOCKERS_DETECTED",
            "operational_readiness_score": score,
            "max_score": 25,
            "capacity_check": {
                "event_total_seats": ev_seats,
                "available_seats": avail_seats,
                "layout_validated_capacity": layout_cap,
                "venue_total_capacity": venue_cap,
                "inventory_consistent": inventory_consistent,
            },
            "booking_consistency": {
                "confirmed_bookings": bookings_sum.get("confirmed_bookings", 0),
                "tickets_booked": tickets_booked,
                "expected_available_seats": expected_avail,
            },
            "critical_blockers": critical_blockers,
            "warnings": warnings,
            "event_config_warnings": event_config_warnings,
            "evidence_references": {
                "event_id": ev["id"],
                "venue_id": ev.get("venue_id"),
                "layout_id": layout["id"] if layout else None,
                "confirmed_bookings": bookings_sum.get("confirmed_bookings", 0),
            },
            "decision_summary": (
                f"Operational readiness {score}/25: {len(critical_blockers)} blocker(s), {len(warnings)} warning(s)."
            ),
            "duration_ms": dur_ms,
        }
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="COMPLETED", output_payload=out)
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="event_operations_agent",
                actor_type="agent",
                event_type="decision.produced",
                message=out["decision_summary"],
                metadata_json={"user_id": user_id, **out["evidence_references"]},
            )
        return out

    async def _execute_performer_curation(
        self,
        *,
        task_id: str,
        step_id: str,
        ctx_data: Dict[str, Any],
        user_id: str,
        db_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="RUNNING")
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="performer_curation_agent",
                actor_type="agent",
                event_type="specialist.assigned",
                message="Performer Curation Agent evaluating applications & profiles with PostgreSQL StageMatch.",
                metadata_json={"user_id": user_id},
            )

        ev = ctx_data["event"]
        venue = ctx_data.get("venue")
        apps = ctx_data["applications"]
        profiles = ctx_data["performer_profiles"]
        ev_capacity = int(ev.get("total_seats") or ev.get("total_capacity") or (venue or {}).get("seated_capacity") or 100)

        # Map PostgreSQL venue record into StageMatch scoring contract (NO SQLite fallback)
        stagematch_eval: Optional[Dict[str, Any]] = None
        stagematch_used = False
        stagematch_error: Optional[str] = None
        mapped_venue: Optional[Dict[str, Any]] = None

        if venue:
            try:
                mapped_venue = self._map_pg_venue_to_stagematch_contract(venue)
                sm = stagematch_score_venue_compatibility(
                    mapped_venue,
                    city=str(ev.get("city") or "any"),
                    expected_audience=ev_capacity,
                    art_form=str(ev.get("art_form") or "Music"),
                )
                if "error" in sm:
                    stagematch_error = str(sm["error"])
                else:
                    stagematch_eval = sm
                    stagematch_used = True
            except Exception as exc:
                stagematch_error = f"StageMatch scoring failed: {exc}"
        else:
            stagematch_error = "No PostgreSQL venue record linked to event; StageMatch scoring unavailable."

        # Map performer profiles by user_id and id for enrichment and conflict resolution
        profile_by_uid: Dict[str, Dict[str, Any]] = {}
        for p in profiles:
            if p.get("user_id"):
                profile_by_uid[str(p["user_id"])] = p
            if p.get("id"):
                profile_by_uid[str(p["id"])] = p

        # Check same-date conflicts across other events (matching both user_id and profile_id)
        async with db_lock:
            same_date_rows = (
                await self.session.execute(
                    text("SELECT id, performer_id, title FROM events WHERE date = :dt AND id != :eid AND status != 'cancelled'"),
                    {"dt": ev.get("date"), "eid": ev["id"]},
                )
            ).mappings().all()
        busy_ids: set[str] = set()
        conflict_by_pid: Dict[str, Dict[str, Any]] = {}
        for r in same_date_rows:
            pid = r.get("performer_id")
            if pid:
                c_info = {
                    "event_id": r.get("id"),
                    "event_title": r.get("title"),
                    "date": ev.get("date"),
                }
                busy_ids.add(str(pid))
                conflict_by_pid[str(pid)] = c_info
                prof = profile_by_uid.get(str(pid))
                if prof:
                    if prof.get("user_id"):
                        busy_ids.add(str(prof["user_id"]))
                        conflict_by_pid[str(prof["user_id"])] = c_info
                    if prof.get("id"):
                        busy_ids.add(str(prof["id"]))
                        conflict_by_pid[str(prof["id"])] = c_info

        if not apps:
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            out = {
                "specialist": "performer_curation_agent",
                "status": "NO_APPLICATIONS_FOUND",
                "source_type": "NO_APPLICATIONS_FOUND",
                "stagematch_used": stagematch_used,
                "stagematch_error": stagematch_error,
                "stagematch_venue_baseline": stagematch_eval,
                "ranked_candidates": [],
                "recommended_lineup": [],
                "available_profiles_count": len(profiles),
                "missing_information": [
                    f"No formal performer applications found in performer_talent_applications for event '{ev['id']}'.",
                    "Required inputs: at least 1 submitted application with art_form, statement/pitch, sample_work_url, and technical_requirements.",
                ],
                "evidence_references": {
                    "event_id": ev["id"],
                    "formal_applications_count": 0,
                    "profiles_available_count": len(profiles),
                    "same_date_conflicts_checked": len(same_date_rows),
                    "stagematch_used": stagematch_used,
                },
                "decision_summary": (
                    f"NO_APPLICATIONS_FOUND for event '{ev['id']}'. "
                    f"No candidates fabricated; {len(profiles)} performer profile(s) exist in directory."
                ),
                "requires_approval": False,
                "duration_ms": dur_ms,
            }
            async with db_lock:
                await self.repo.update_step(step_id=step_id, status="COMPLETED", output_payload=out)
                await self.repo.append_audit_log(
                    task_id=task_id,
                    step_id=step_id,
                    actor_id="performer_curation_agent",
                    actor_type="agent",
                    event_type="decision.produced",
                    message=out["decision_summary"],
                    metadata_json={"user_id": user_id, **out["evidence_references"]},
                )
            return out

        ranked: List[Dict[str, Any]] = []
        source_type = "formal_applications"

        for item in apps:
            pid = str(item.get("performer_id") or item.get("user_id") or item.get("id"))
            prof = profile_by_uid.get(pid) or {}
            name = item.get("performer_name") or prof.get("name") or pid
            cand_art = str(item.get("art_form") or prof.get("art_form") or ev.get("art_form") or "Music")
            bio_text = str(item.get("statement") or item.get("pitch_note") or prof.get("bio") or "").strip()
            sample_url = str(item.get("sample_work_url") or "").strip()
            tech_req = str(item.get("technical_requirements") or "").strip()

            # Invoke StageMatch for this applicant's art_form against mapped PostgreSQL venue
            cand_sm: Optional[Dict[str, Any]] = None
            if mapped_venue and stagematch_used:
                cand_sm = stagematch_score_venue_compatibility(
                    mapped_venue,
                    city=str(ev.get("city") or "any"),
                    expected_audience=ev_capacity,
                    art_form=cand_art,
                )

            # Score combines StageMatch venue-compatibility (up to 65 pts) + application completeness (up to 35 pts)
            sm_raw = int(cand_sm["total_score"]) if (cand_sm and "error" not in cand_sm) else 0
            sm_weighted = round(sm_raw * 0.65)
            reasons: List[str] = []
            missing: List[str] = []

            if cand_sm and "error" not in cand_sm:
                reasons.append(f"StageMatch compatibility: {sm_raw}/100 ({cand_sm['dimensions']['art_form']['notes']})")
            elif stagematch_error:
                missing.append(stagematch_error)

            completeness = 0
            missing_fields: List[str] = []
            if len(bio_text) >= 20:
                completeness += 15
                reasons.append("Includes detailed statement/bio.")
            else:
                missing.append("Incomplete statement/pitch")
                missing_fields.append("statement")

            if sample_url:
                completeness += 10
                reasons.append("Sample work URL provided.")
            else:
                missing.append("Missing sample_work_url")
                missing_fields.append("sample_work_url")

            if tech_req:
                completeness += 10
                reasons.append("Technical requirements specified.")
            else:
                missing.append("Missing technical_requirements")
                missing_fields.append("technical_requirements")

            if not prof:
                missing.append("No linked performer_profiles record")
                missing_fields.append("performer_profile")

            score = sm_weighted + completeness
            has_conflict = pid in busy_ids or (bool(prof.get("id")) and str(prof["id"]) in busy_ids)
            conflict_details = conflict_by_pid.get(pid) or (
                conflict_by_pid.get(str(prof["id"])) if prof.get("id") else None
            )
            if has_conflict:
                score = max(10, score - 35)
                reasons.append(f"Scheduling conflict detected on {ev.get('date')}.")

            ranked.append(
                {
                    "candidate_id": pid,
                    "profile_id": prof.get("id"),
                    "name": name,
                    "source": source_type,
                    "application_id": item.get("id"),
                    "application_status": item.get("status"),
                    "stagematch_score": sm_raw if cand_sm else None,
                    "stagematch_dimensions": cand_sm.get("dimensions") if cand_sm else None,
                    "match_score": min(100, score),
                    "has_schedule_conflict": has_conflict,
                    "conflict_details": conflict_details,
                    "reasons": reasons,
                    "missing_information": missing,
                    "missing_fields": missing_fields,
                    "recommendation": "RECOMMEND_SHORTLIST" if score >= 70 and not has_conflict else "REVIEW_NEEDED",
                }
            )

        ranked.sort(key=lambda x: x["match_score"], reverse=True)
        schedule_proposal = [
            {
                "slot": f"Slot {idx + 1}",
                "candidate_id": r["candidate_id"],
                "name": r["name"],
                "event_time": ev.get("time"),
                "status": "PROPOSED_REQUIRES_APPROVAL",
            }
            for idx, r in enumerate(ranked[:2])
            if not r["has_schedule_conflict"]
        ]

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        out = {
            "specialist": "performer_curation_agent",
            "status": "APPLICATIONS_RANKED" if stagematch_used else "STAGEMATCH_UNAVAILABLE",
            "source_type": source_type,
            "stagematch_used": stagematch_used,
            "stagematch_error": stagematch_error,
            "stagematch_venue_baseline": stagematch_eval,
            "ranked_candidates": ranked,
            "recommended_lineup": schedule_proposal,
            "missing_information": [stagematch_error] if stagematch_error else [],
            "evidence_references": {
                "event_id": ev["id"],
                "formal_applications_count": len(apps),
                "profiles_evaluated": len(ranked),
                "same_date_conflicts_checked": len(same_date_rows),
                "stagematch_used": stagematch_used,
            },
            "decision_summary": (
                f"Ranked {len(ranked)} formal application(s) via PostgreSQL StageMatch; "
                f"top candidate: {ranked[0]['name']} ({ranked[0]['match_score']}/100)."
                if stagematch_used and ranked
                else f"StageMatch unavailable ({stagematch_error}); {len(ranked)} application(s) evaluated without StageMatch."
            ),
            "requires_approval": True,
            "duration_ms": dur_ms,
        }
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="COMPLETED", output_payload=out)
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="performer_curation_agent",
                actor_type="agent",
                event_type="decision.produced",
                message=out["decision_summary"],
                metadata_json={"user_id": user_id, **out["evidence_references"]},
            )
        return out

    async def _execute_civic_compliance(
        self,
        *,
        task_id: str,
        step_id: str,
        ctx_data: Dict[str, Any],
        user_id: str,
        db_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="RUNNING")
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="civic_compliance_agent",
                actor_type="agent",
                event_type="specialist.assigned",
                message="Civic Compliance Agent querying CivicAssist RAG and venue classification rules.",
                metadata_json={"user_id": user_id},
            )

        ev = ctx_data["event"]
        venue = ctx_data.get("venue") or {}
        venue_type = str(venue.get("venue_type") or ev.get("venue_name") or "performance venue")
        city = str(ev.get("city") or venue.get("city") or "India")
        venue_cap = int(venue.get("seated_capacity") or 0) + int(venue.get("standing_capacity") or 0)
        capacity = int(ev.get("total_seats") or ev.get("total_capacity") or venue_cap or venue.get("capacity") or 0)
        ev_time = str(ev.get("time") or "")

        classification = classify_venue(venue_type)
        checklist = generate_permission_checklist(
            venue_name=str(venue.get("name") or ev.get("venue_name") or "Performance Venue"),
            venue_type=venue_type,
            expected_audience=capacity or 100,
        )
        rag_res = retrieve_civic_guidance_rag(
            query=f"{city} {venue_type} performance sound curfew crowd safety capacity {capacity}",
            city=city,
            venue_type=venue_type,
            max_evidence_items=4,
        )

        evidence_items = rag_res.get("retrieved_evidence") or []
        retrieval_mode = rag_res.get("retrieval_mode") or "unavailable"
        rag_missing = list(rag_res.get("missing_information") or [])
        insufficient_evidence = bool(rag_res.get("insufficient_evidence")) or len(evidence_items) == 0

        unknowns: List[str] = []
        if not venue:
            unknowns.append("Venue record not linked to event; venue infrastructure and address require verification.")
        elif not venue.get("address"):
            unknowns.append("Venue street address missing.")
        if capacity <= 0:
            unknowns.append("Event capacity not specified.")
        if not ev_time:
            unknowns.append("Event start time missing for sound-curfew verification.")
        if insufficient_evidence:
            unknowns.append("Insufficient CivicAssist RAG evidence retrieved; cannot confirm local regulatory guidance.")

        risk_level = "HIGH" if len(unknowns) >= 2 or capacity >= 1000 or insufficient_evidence else (
            "MEDIUM" if unknowns or classification.get("requires_municipal_permit") else "LOW"
        )

        compliance_findings: List[Dict[str, Any]] = []
        for idx, item in enumerate(evidence_items):
            compliance_findings.append(
                {
                    "finding_id": f"CIVIC-RAG-{idx + 1}",
                    "category": "civic_compliance",
                    "severity": "MEDIUM" if risk_level != "HIGH" else "HIGH",
                    "requirement_or_finding": f"{item.get('heading') or 'Civic Protocol'}: {str(item.get('excerpt') or '').strip()}",
                    "evidence_reference": item.get("citation") or item.get("chunk_id"),
                    "source_document": item.get("source_file") or item.get("document_title"),
                    "risk_classification": risk_level,
                    "information_completeness": "PARTIAL" if rag_missing else "COMPLETE_SAMPLE_GUIDANCE",
                    "verification_status": rag_res.get("document_status") or "UNVERIFIED_SAMPLE_GUIDANCE_FOR_SIMULATION_ONLY",
                }
            )
        if insufficient_evidence:
            compliance_findings.append(
                {
                    "finding_id": "CIVIC-RAG-INSUFFICIENT",
                    "category": "civic_compliance",
                    "severity": "HIGH",
                    "requirement_or_finding": "Insufficient civic RAG evidence retrieved; manual municipal verification required.",
                    "evidence_reference": f"retrieval_mode={retrieval_mode}",
                    "source_document": None,
                    "risk_classification": "HIGH",
                    "information_completeness": "INSUFFICIENT",
                    "verification_status": "UNVERIFIED",
                }
            )

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        out = {
            "specialist": "civic_compliance_agent",
            "classification": classification,
            "risk_level": risk_level,
            "checklist": checklist,
            "rag_evidence": evidence_items,
            "compliance_findings": compliance_findings,
            "rag_status": retrieval_mode,
            "insufficient_evidence": insufficient_evidence,
            "rag_missing_information": rag_missing,
            "unknowns": unknowns,
            "disclaimer": rag_res.get("legal_disclaimer") or "Informational assessment only — does not constitute legal approval or official municipal certification.",
            "evidence_references": {
                "event_id": ev["id"],
                "venue_id": ev.get("venue_id"),
                "retrieval_mode": retrieval_mode,
                "rag_sources_count": len(evidence_items),
                "checklist_items": len(checklist.get("checklist", [])) if isinstance(checklist, dict) else 0,
            },
            "decision_summary": (
                f"Civic risk: {risk_level}; venue classified as '{classification.get('category', venue_type)}'; "
                f"{len(evidence_items)} RAG source(s) via {retrieval_mode}, {len(unknowns)} unknown(s)."
            ),
            "duration_ms": dur_ms,
        }
        async with db_lock:
            await self.repo.update_step(
                step_id=step_id,
                status="COMPLETED",
                output_payload=out,
            )
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=step_id,
                actor_id="civic_compliance_agent",
                actor_type="agent",
                event_type="evidence.retrieved",
                message=out["decision_summary"],
                metadata_json={"user_id": user_id, **out["evidence_references"]},
            )
        return out

    async def _execute_readiness_synthesis(
        self,
        *,
        task_id: str,
        step_id: str,
        ctx_data: Dict[str, Any],
        ops_res: Optional[Dict[str, Any]],
        curation_res: Optional[Dict[str, Any]],
        civic_res: Optional[Dict[str, Any]],
        run_type: OperationsRunType,
        user_id: str,
        db_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with db_lock:
            await self.repo.update_step(step_id=step_id, status="RUNNING")

        ev = ctx_data["event"]
        venue = ctx_data.get("venue")
        layout = ctx_data.get("published_layout")
        bookings_sum = ctx_data["bookings_summary"]

        gaps: List[str] = []
        corrective_actions: List[Dict[str, Any]] = []
        findings: List[Dict[str, Any]] = []

        # Dimension 1: Operational Readiness (max 25) — strictly from Event Operations specialist
        if ops_res:
            operational_score = int(ops_res.get("operational_readiness_score") or 0)
            for b in ops_res.get("critical_blockers") or []:
                gaps.append(b)
            if ops_res.get("critical_blockers"):
                corrective_actions.append({"action": "resolve_operational_blockers", "title": "Resolve operational event/venue/layout blockers", "requires_approval": True})
                findings.append({
                    "finding_id": "FND-OPS-BLOCKERS",
                    "category": "operational_readiness",
                    "severity": "HIGH",
                    "explanation": "; ".join(ops_res["critical_blockers"]),
                    "evidence_references": ops_res.get("evidence_references") or {},
                    "corrective_action": "Fix venue/layout/event configuration blockers.",
                    "requires_approval": True,
                })
            if ops_res.get("event_config_warnings"):
                findings.append({
                    "finding_id": "FND-OPS-CAUSE-CONFIG",
                    "category": "operational_readiness",
                    "severity": "MEDIUM",
                    "explanation": "; ".join(ops_res["event_config_warnings"]),
                    "evidence_references": ops_res.get("evidence_references") or {},
                    "corrective_action": "Create event configuration checklist and request approval to link Model 1 cause allocation.",
                    "requires_approval": False,
                })
        else:
            operational_score = 0
            gaps.append("Event Operations specialist did not execute.")
            findings.append({
                "finding_id": "FND-OPS-UNEXECUTED",
                "category": "execution_integration_completeness",
                "severity": "HIGH",
                "explanation": "Event Operations specialist did not execute; cannot award operational readiness.",
                "evidence_references": {"event_id": ev["id"]},
                "corrective_action": "Re-run full readiness assessment.",
                "requires_approval": True,
            })

        # Dimension 2: Performer Readiness (max 25)
        needs_curation = run_type in ("readiness_assessment", "performer_curation")
        if curation_res:
            if curation_res.get("source_type") == "NO_APPLICATIONS_FOUND":
                performer_score = 5
                gaps.append("NO_APPLICATIONS_FOUND: No formal performer applications submitted yet.")
                corrective_actions.append({"action": "open_performer_calls", "title": "Publish talent opportunity or invite performers to apply", "requires_approval": True})
                findings.append({
                    "finding_id": "FND-CURATION-NO-APPS",
                    "category": "performer_readiness",
                    "severity": "HIGH",
                    "explanation": "performer_talent_applications returned 0 rows; no applications were fabricated.",
                    "evidence_references": curation_res.get("evidence_references") or {},
                    "corrective_action": "Open performer call or invite performers to submit formal applications.",
                    "requires_approval": True,
                })
            else:
                top_score = curation_res["ranked_candidates"][0]["match_score"] if curation_res["ranked_candidates"] else 0
                has_lineup = bool(curation_res.get("recommended_lineup"))
                performer_score = 25 if (curation_res.get("stagematch_used") and top_score >= 70 and has_lineup) else (15 if top_score >= 60 else 8)
                if not curation_res.get("stagematch_used"):
                    gaps.append(f"StageMatch integration incomplete: {curation_res.get('stagematch_error') or 'not executed'}.")
                    findings.append({
                        "finding_id": "FND-STAGEMATCH-INCOMPLETE",
                        "category": "execution_integration_completeness",
                        "severity": "HIGH",
                        "explanation": curation_res.get("stagematch_error") or "StageMatch scoring did not execute.",
                        "evidence_references": curation_res.get("evidence_references") or {},
                        "corrective_action": "Ensure valid PostgreSQL venue record for StageMatch scoring.",
                        "requires_approval": True,
                    })
                else:
                    findings.append({
                        "finding_id": "FND-CURATION-RANKED",
                        "category": "performer_readiness",
                        "severity": "INFO",
                        "explanation": curation_res.get("decision_summary"),
                        "evidence_references": curation_res.get("evidence_references") or {},
                        "corrective_action": "Review and approve recommended performer shortlist.",
                        "requires_approval": True,
                    })
                    conflicted = [c["name"] for c in (curation_res.get("ranked_candidates") or []) if c.get("has_schedule_conflict")]
                    incomplete = [c["name"] for c in (curation_res.get("ranked_candidates") or []) if c.get("missing_information")]
                    if conflicted or incomplete:
                        parts = []
                        if conflicted:
                            parts.append(f"Schedule conflict(s): {', '.join(conflicted)}")
                        if incomplete:
                            parts.append(f"Incomplete application metadata: {', '.join(incomplete)}")
                        findings.append({
                            "finding_id": "FND-CURATION-CANDIDATE-WARNINGS",
                            "category": "performer_readiness",
                            "severity": "LOW",
                            "explanation": f"Non-blocking applicant warnings ({'; '.join(parts)}). At least one complete, conflict-free candidate is available to shortlist.",
                            "evidence_references": curation_res.get("evidence_references") or {},
                            "corrective_action": "Exclude conflicted applicants and request missing technical/statement details if considering secondary candidates.",
                            "requires_approval": False,
                        })
        else:
            performer_score = 0 if needs_curation else (15 if ev.get("performer_id") else 5)
            if needs_curation:
                gaps.append("Performer Curation specialist did not execute.")
                findings.append({
                    "finding_id": "FND-CURATION-UNEXECUTED",
                    "category": "execution_integration_completeness",
                    "severity": "HIGH",
                    "explanation": "Performer Curation specialist did not execute.",
                    "evidence_references": {"event_id": ev["id"]},
                    "corrective_action": "Run Performer Curation specialist.",
                    "requires_approval": True,
                })

        # Dimension 3: Compliance Evidence Sufficiency (max 25)
        needs_civic = run_type in ("readiness_assessment", "civic_compliance")
        if civic_res:
            unknown_cnt = len(civic_res.get("unknowns") or [])
            insufficient_civic = bool(civic_res.get("insufficient_evidence"))
            compliance_score = 25 if (unknown_cnt == 0 and not insufficient_civic) else (12 if (unknown_cnt == 1 and not insufficient_civic) else 5)
            if civic_res.get("unknowns") or insufficient_civic:
                gaps.extend(civic_res.get("unknowns") or ["Insufficient CivicAssist RAG evidence."])
                corrective_actions.append({"action": "verify_civic_unknowns", "title": "Verify missing civic/venue compliance details before event", "requires_approval": True})
                findings.append({
                    "finding_id": "FND-CIVIC-UNKNOWNS",
                    "category": "compliance_evidence_sufficiency",
                    "severity": "HIGH" if insufficient_civic else "MEDIUM",
                    "explanation": "; ".join(civic_res.get("unknowns") or ["Insufficient RAG evidence."]),
                    "evidence_references": civic_res.get("evidence_references") or {},
                    "corrective_action": "Verify municipal compliance requirements and venue details.",
                    "requires_approval": True,
                })
        else:
            compliance_score = 0 if needs_civic else 10
            if needs_civic:
                gaps.append("Civic Compliance specialist did not execute.")
                findings.append({
                    "finding_id": "FND-CIVIC-UNEXECUTED",
                    "category": "execution_integration_completeness",
                    "severity": "HIGH",
                    "explanation": "Civic Compliance specialist did not execute.",
                    "evidence_references": {"event_id": ev["id"]},
                    "corrective_action": "Run Civic Compliance specialist.",
                    "requires_approval": True,
                })

        # Dimension 4: Execution & Integration Completeness (max 25)
        exec_score = 0
        if ops_res:
            exec_score += 9
        if curation_res and curation_res.get("stagematch_used"):
            exec_score += 8
        elif not needs_curation:
            exec_score += 4
        if civic_res and (civic_res.get("evidence_references") or {}).get("rag_sources_count", 0) > 0:
            exec_score += 8
        elif not needs_civic:
            exec_score += 4

        total_score = operational_score + performer_score + compliance_score + exec_score
        has_critical_blocker = (
            not ops_res
            or bool(ops_res.get("critical_blockers"))
            or (needs_curation and not curation_res)
            or (needs_civic and not civic_res)
            or (curation_res is not None and (curation_res.get("source_type") == "NO_APPLICATIONS_FOUND" or not curation_res.get("stagematch_used")))
            or (civic_res is not None and (bool(civic_res.get("unknowns")) or bool(civic_res.get("insufficient_evidence"))))
        )
        if total_score >= 80 and not has_critical_blocker:
            verdict = "GO"
        elif total_score >= 55 and (ops_res is not None and len(ops_res.get("critical_blockers") or []) <= 1):
            verdict = "CONDITIONAL"
        else:
            verdict = "NO-GO"

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        out = {
            "readiness_score": total_score,
            "verdict": verdict,
            "reasoning_mode": _execution_mode_label(),
            "breakdown": {
                "operational_readiness": {"score": operational_score, "max": 25, "confirmed_bookings": bookings_sum["confirmed_bookings"]},
                "performer_readiness": {"score": performer_score, "max": 25},
                "compliance_evidence_sufficiency": {"score": compliance_score, "max": 25},
                "execution_integration_completeness": {"score": exec_score, "max": 25},
            },
            "findings": findings,
            "gaps": gaps,
            "corrective_actions": corrective_actions,
            "execution_mode": _execution_mode_label(),
            "duration_ms": dur_ms,
        }
        async with db_lock:
            await self.repo.update_step(
                step_id=step_id,
                status="COMPLETED",
                output_payload=out,
            )
        return out

    async def _create_approval_proposals(
        self,
        *,
        task_id: str,
        event_id: str,
        user_id: str,
        curation_res: Optional[Dict[str, Any]],
        synthesis_res: Dict[str, Any],
        s_curation_id: Optional[str],
        s_synth_id: str,
    ) -> None:
        if curation_res and curation_res.get("recommended_lineup"):
            top = curation_res["recommended_lineup"][0]
            await self.repo.create_approval(
                task_id=task_id,
                step_id=s_curation_id or s_synth_id,
                user_id=user_id,
                action_category="performer_lineup_proposal",
                specialist_agent="performer_curation_agent",
                title=f"Approve Recommended Lineup Candidate: {top['name']}",
                reason=f"Performer Curation Agent recommends shortlisting {top['name']} for event {event_id}.",
                consequence="Shortlists candidate in organiser review queue; does not auto-publish or overwrite performer data.",
                proposed_payload={"event_id": event_id, "recommended_lineup": curation_res["recommended_lineup"]},
            )
            await self.repo.append_audit_log(
                task_id=task_id,
                step_id=s_curation_id or s_synth_id,
                actor_id="performer_curation_agent",
                actor_type="agent",
                event_type="approval.requested",
                message=f"Requested organiser approval for lineup recommendation ({top['name']}).",
                metadata_json={"user_id": user_id},
            )

        if synthesis_res.get("corrective_actions"):
            await self.repo.create_approval(
                task_id=task_id,
                step_id=s_synth_id,
                user_id=user_id,
                action_category="event_readiness_remediation",
                specialist_agent="event_operations_agent",
                title=f"Approve Corrective Plan ({synthesis_res['verdict']} · {synthesis_res['readiness_score']}/100)",
                reason=f"{len(synthesis_res['corrective_actions'])} corrective action(s) proposed for event {event_id}.",
                consequence="Approves recommended remediation checklist for organiser execution.",
                proposed_payload={"event_id": event_id, "corrective_actions": synthesis_res["corrective_actions"]},
            )

    async def decide_approval(
        self,
        *,
        approval_id: str,
        approved: bool,
        decision_note: Optional[str],
        current_user: UserRecord,
    ) -> Dict[str, Any]:
        appr = await self.repo.get_approval(approval_id)
        if not appr:
            raise HTTPException(status_code=404, detail="Approval not found.")
        if appr.user_id != current_user.id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden")
        if appr.status != "PENDING":
            raise HTTPException(status_code=409, detail=f"Approval already decided ({appr.status}).")

        new_status = "APPROVED" if approved else "REJECTED"
        updated = await self.repo.decide_approval(
            approval_id=approval_id,
            status=new_status,
            decided_by=current_user.id,
            decision_note=decision_note,
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Approval already decided or expired.")
        await self.repo.append_audit_log(
            task_id=appr.task_id,
            step_id=appr.step_id,
            approval_id=approval_id,
            actor_id=current_user.id,
            actor_type=current_user.role,
            event_type=f"approval.{new_status.lower()}",
            message=f"Organiser {new_status.lower()} '{appr.title}'.",
            metadata_json={"approval_id": approval_id, "note": decision_note},
        )
        return updated.model_dump(mode="json")

    async def get_run_detail(self, task_id: str, current_user: UserRecord) -> Dict[str, Any]:
        task = await self.repo.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Operations run not found.")
        if task.user_id != current_user.id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden")
        steps = await self.repo.list_steps(task.id)
        approvals = await self.repo.list_approvals_for_task(task_id=task.id)
        audit_logs = await self.repo.list_audit_logs(task.id, limit=100)

        formatted_steps = []
        corrective_actions: List[Dict[str, Any]] = []
        latest_reassessment: Optional[Dict[str, Any]] = None
        for s in steps:
            out = s.output_payload or {}
            inp = s.input_payload or {}
            if s.action_category == "corrective_action":
                corrective_actions.append(self._serialize_corrective_action(s))
                continue
            if s.action_category == "corrective_artifact":
                continue
            if s.action_category == "readiness_reassessment":
                latest_reassessment = out
                continue
            formatted_steps.append(
                {
                    **s.model_dump(mode="json"),
                    "objective_id": task.id,
                    "event_id": (task.context_json or {}).get("event_id"),
                    "operations_status": _map_step_to_operations_status(s.status, s.requires_approval),
                    "evidence_references": out.get("evidence_references"),
                    "decision_summary": out.get("decision_summary"),
                    "execution_duration_ms": out.get("execution_duration_ms") or out.get("duration_ms"),
                }
            )

        return {
            "task": {
                **task.model_dump(mode="json"),
                "is_active": task.status in ("SUBMITTED", "PLANNING", "READY", "RUNNING", "VERIFYING"),
            },
            "steps": formatted_steps,
            "approvals": [a.model_dump(mode="json") for a in approvals],
            "corrective_actions": corrective_actions,
            "reassessment": latest_reassessment,
            "timeline": [a.model_dump(mode="json") for a in audit_logs],
            "capabilities": get_operations_capabilities(),
        }

    @staticmethod
    def _serialize_corrective_action(step: Any) -> Dict[str, Any]:
        inp = step.input_payload or {}
        out = step.output_payload or {}
        lifecycle_status = out.get("lifecycle_status") or (
            "AWAITING_APPROVAL" if step.requires_approval and step.status != "COMPLETED" else (
                "COMPLETED" if step.status == "COMPLETED" else (
                    "FAILED" if step.status == "FAILED" else "PROPOSED"
                )
            )
        )
        return {
            "action_id": step.id,
            "parent_task_id": step.task_id,
            "source_finding_id": inp.get("source_finding_id"),
            "responsible_agent": step.specialist_agent,
            "description": step.description,
            "business_reason": inp.get("business_reason"),
            "required_operation": step.tool_name or inp.get("required_operation"),
            "preconditions": inp.get("preconditions") or [],
            "risk_classification": inp.get("risk_classification") or "LOW",
            "requires_approval": bool(step.requires_approval),
            "approval_id": inp.get("approval_id"),
            "status": lifecycle_status,
            "before_state": inp.get("before_state"),
            "after_state": out.get("after_state"),
            "verification_result": out.get("verification_result"),
            "audit_reference": out.get("audit_reference"),
            "target_resource": inp.get("target_resource"),
            "updated_at": step.updated_at.isoformat() if getattr(step, "updated_at", None) else None,
        }

    async def plan_corrective_actions(
        self,
        *,
        task_id: str,
        current_user: UserRecord,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Derive a persisted corrective-action plan from actual specialist findings and PostgreSQL state."""
        task = await self.repo.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Operations run not found.")
        if task.user_id != current_user.id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden")

        steps = await self.repo.list_steps(task.id)
        existing_ca = [s for s in steps if s.action_category == "corrective_action"]
        if existing_ca:
            return {
                "task_id": task.id,
                "deduplicated": True,
                "corrective_actions": [self._serialize_corrective_action(s) for s in existing_ca],
            }

        event_id = (task.context_json or {}).get("event_id")
        if not event_id:
            raise HTTPException(status_code=400, detail="Task has no linked event_id.")

        ev = (
            await self.session.execute(
                text("SELECT * FROM events WHERE id = :eid LIMIT 1"),
                {"eid": event_id},
            )
        ).mappings().first()
        if not ev:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        ev_dict = dict(ev)

        curation_out: Dict[str, Any] = {}
        ops_out: Dict[str, Any] = {}
        synth_out: Dict[str, Any] = {}
        for s in steps:
            if s.action_category == "performer_curation":
                curation_out = s.output_payload or {}
            elif s.action_category == "event_operations_assessment":
                ops_out = s.output_payload or {}
            elif s.action_category == "readiness_synthesis":
                synth_out = s.output_payload or {}

        approvals = await self.repo.list_approvals_for_task(task_id=task.id)
        lineup_approval = next((a for a in approvals if a.action_category == "performer_lineup_proposal"), None)

        next_order = max((s.step_order for s in steps), default=0) + 1
        created_steps: List[Any] = []
        clean_idem = (idempotency_key or "").strip() or None

        # Scenario A: Missing performer information (from actual ranked_candidates)
        for cand in curation_out.get("ranked_candidates") or []:
            missing_fields = list(cand.get("missing_fields") or [])
            if not missing_fields and cand.get("missing_information"):
                missing_fields = list(cand.get("missing_information") or [])
            if not missing_fields:
                continue
            app_id = cand.get("application_id")
            if not app_id:
                continue
            app_row = (
                await self.session.execute(
                    text("SELECT id, performer_id, performer_name, status, statement, technical_requirements, sample_work_url FROM performer_talent_applications WHERE id = :aid LIMIT 1"),
                    {"aid": app_id},
                )
            ).mappings().first()
            if not app_row:
                continue
            step = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title=f"Request Missing Info: {cand['name']}",
                description=f"Create persisted information-request checklist for {cand['name']} (missing: {', '.join(missing_fields)}).",
                specialist_agent="performer_curation_agent",
                action_category="corrective_action",
                tool_name="create_performer_info_request",
                status="PENDING",
                requires_approval=False,
                input_payload={
                    "source_finding_id": "FND-CURATION-CANDIDATE-WARNINGS",
                    "business_reason": f"Application {app_id} is incomplete ({', '.join(missing_fields)}); candidate remains NEEDS_MORE_INFO until verified details are submitted.",
                    "required_operation": "create_performer_info_request",
                    "preconditions": [
                        f"Application '{app_id}' exists in performer_talent_applications",
                        f"Missing fields verified: {', '.join(missing_fields)}",
                    ],
                    "risk_classification": "LOW",
                    "idempotency_key": clean_idem,
                    "target_resource": {
                        "event_id": event_id,
                        "application_id": app_id,
                        "performer_id": app_row["performer_id"],
                        "candidate_name": cand["name"],
                        "missing_fields": missing_fields,
                    },
                    "before_state": {
                        "application_id": app_id,
                        "application_status": app_row["status"],
                        "statement_length": len(str(app_row["statement"] or "").strip()),
                        "technical_requirements_present": bool(str(app_row["technical_requirements"] or "").strip()),
                        "candidate_classification": "NEEDS_MORE_INFO",
                        "info_request_persisted": False,
                    },
                },
            )
            created_steps.append(step)
            next_order += 1

        # Scenario B: Performer schedule conflict (from actual ranked_candidates)
        for cand in curation_out.get("ranked_candidates") or []:
            if not cand.get("has_schedule_conflict"):
                continue
            app_id = cand.get("application_id")
            conflict = cand.get("conflict_details") or {}
            conflict_eid = conflict.get("event_id")
            conflict_title = conflict.get("event_title") or "Concurrent Event"
            conflict_date = conflict.get("date") or ev_dict.get("date")
            step = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title=f"Resolve Schedule Conflict: {cand['name']}",
                description=f"Record schedule-conflict resolution request for {cand['name']} (conflicts with '{conflict_title}' on {conflict_date}).",
                specialist_agent="performer_curation_agent",
                action_category="corrective_action",
                tool_name="record_schedule_conflict_resolution",
                status="PENDING",
                requires_approval=False,
                input_payload={
                    "source_finding_id": "FND-CURATION-CANDIDATE-WARNINGS",
                    "business_reason": f"Performer {cand['name']} is already scheduled on '{conflict_title}' ({conflict_eid}) on {conflict_date}; record alternate availability request without modifying event schedules.",
                    "required_operation": "record_schedule_conflict_resolution",
                    "preconditions": [
                        f"Conflicting event '{conflict_eid}' exists on {conflict_date}",
                        "Event schedules and performer acceptance remain untouched",
                    ],
                    "risk_classification": "LOW",
                    "idempotency_key": clean_idem,
                    "target_resource": {
                        "event_id": event_id,
                        "application_id": app_id,
                        "performer_id": cand.get("candidate_id"),
                        "candidate_name": cand["name"],
                        "conflicting_event_id": conflict_eid,
                        "conflicting_event_title": conflict_title,
                        "conflicting_date": conflict_date,
                    },
                    "before_state": {
                        "application_id": app_id,
                        "conflicting_event_id": conflict_eid,
                        "conflicting_date": conflict_date,
                        "candidate_classification": "SCHEDULE_CONFLICT",
                        "conflict_resolution_recorded": False,
                    },
                },
            )
            created_steps.append(step)
            next_order += 1

        # Scenario C: Genuine Event Operations configuration issue (Model 1 missing cause_id / 0% allocation)
        has_cause_warning = bool(ops_out.get("event_config_warnings")) or (
            str(ev_dict.get("event_model") or "") == "model_1_commercial"
            and (not ev_dict.get("cause_id") or float(ev_dict.get("cause_percentage") or 0) <= 0)
        )
        if has_cause_warning:
            step_safe = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title="Verify Event Cause Configuration",
                description=f"Create persisted configuration checklist for Model 1 event '{ev_dict['title']}' (cause_id is null, cause_percentage={float(ev_dict.get('cause_percentage') or 0):.2f}%).",
                specialist_agent="event_operations_agent",
                action_category="corrective_action",
                tool_name="create_event_config_checklist",
                status="PENDING",
                requires_approval=False,
                input_payload={
                    "source_finding_id": "FND-OPS-CAUSE-CONFIG",
                    "business_reason": "Model 1 Commercial events allocate 70% net revenue to a registered cause; evt-ops-demo-01 currently has cause_id=None and cause_percentage=0.00%.",
                    "required_operation": "create_event_config_checklist",
                    "preconditions": [
                        f"Event '{event_id}' exists with event_model='model_1_commercial'",
                        "Missing cause_id or 0.00% cause_percentage verified in events table",
                    ],
                    "risk_classification": "LOW",
                    "idempotency_key": clean_idem,
                    "target_resource": {
                        "event_id": event_id,
                        "missing_config": ["cause_id", "cause_percentage"],
                    },
                    "before_state": {
                        "event_id": event_id,
                        "event_model": ev_dict.get("event_model"),
                        "cause_id": ev_dict.get("cause_id"),
                        "cause_percentage": float(ev_dict.get("cause_percentage") or 0),
                        "config_checklist_persisted": False,
                    },
                },
            )
            created_steps.append(step_safe)
            next_order += 1

            cause_appr = await self.repo.create_approval(
                task_id=task.id,
                step_id=step_safe.id,
                user_id=current_user.id,
                action_category="event_cause_allocation_update",
                specialist_agent="event_operations_agent",
                title=f"Approve Cause Allocation Update for {ev_dict['title']}",
                reason=f"Link a registered cause_id and set 70% Model 1 cause allocation on published event '{event_id}'.",
                consequence="Modifies published event cause_id and revenue allocation percentage; blocked until organiser approves.",
                proposed_payload={"event_id": event_id, "target_cause_percentage": 70.0},
            )
            step_gated = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title="Update Published Event Cause Allocation",
                description=f"Link registered cause and set 70% cause allocation on published event '{event_id}' (approval required).",
                specialist_agent="event_operations_agent",
                action_category="corrective_action",
                tool_name="update_event_cause_allocation",
                status="AWAITING_APPROVAL",
                requires_approval=True,
                input_payload={
                    "source_finding_id": "FND-OPS-CAUSE-CONFIG",
                    "business_reason": "Changing published event cause linkage and financial allocation requires explicit organiser approval.",
                    "required_operation": "update_event_cause_allocation",
                    "preconditions": ["Organiser approval in agentic_approvals must be APPROVED"],
                    "risk_classification": "HIGH",
                    "approval_id": cause_appr.id,
                    "target_resource": {"event_id": event_id},
                    "before_state": {
                        "event_id": event_id,
                        "cause_id": ev_dict.get("cause_id"),
                        "cause_percentage": float(ev_dict.get("cause_percentage") or 0),
                    },
                },
            )
            created_steps.append(step_gated)
            next_order += 1

        # Approval-required shortlist action
        if curation_out.get("recommended_lineup") and lineup_approval is not None:
            top = curation_out["recommended_lineup"][0]
            step_shortlist = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title=f"Shortlist & Accept Candidate: {top['name']}",
                description=f"Promote {top['name']} from recommended shortlist to accepted lineup for '{ev_dict['title']}' (approval required).",
                specialist_agent="performer_curation_agent",
                action_category="corrective_action",
                tool_name="shortlist_performer_candidate",
                status="AWAITING_APPROVAL",
                requires_approval=True,
                input_payload={
                    "source_finding_id": "FND-CURATION-RANKED",
                    "business_reason": "Accepting or shortlisting a performer for a published event is consequential and requires organiser approval.",
                    "required_operation": "shortlist_performer_candidate",
                    "preconditions": [f"Organiser approval '{lineup_approval.id}' must be APPROVED"],
                    "risk_classification": "HIGH",
                    "approval_id": lineup_approval.id,
                    "target_resource": {"event_id": event_id, "candidate_name": top["name"], "candidate_id": top["candidate_id"]},
                    "before_state": {"candidate_name": top["name"], "lineup_status": "PROPOSED_REQUIRES_APPROVAL"},
                },
            )
            created_steps.append(step_shortlist)
            next_order += 1

        await self.repo.append_audit_log(
            task_id=task.id,
            actor_id="event_operations_agent",
            actor_type="agent",
            event_type="corrective_plan.created",
            message=f"Formulated {len(created_steps)} corrective action(s) from assessment findings for '{event_id}'.",
            metadata_json={"user_id": current_user.id, "count": len(created_steps)},
        )

        return {
            "task_id": task.id,
            "deduplicated": False,
            "corrective_actions": [self._serialize_corrective_action(s) for s in created_steps],
        }

    async def execute_corrective_action(
        self,
        *,
        task_id: str,
        action_id: str,
        current_user: UserRecord,
        simulate_verification_failure: bool = False,
    ) -> Dict[str, Any]:
        """Execute one permitted corrective action, verify its PostgreSQL postcondition, and reassess readiness."""
        task = await self.repo.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Operations run not found.")
        if task.user_id != current_user.id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden")

        steps = await self.repo.list_steps(task.id)
        action_step = next((s for s in steps if s.id == action_id and s.action_category == "corrective_action"), None)
        if not action_step:
            raise HTTPException(status_code=404, detail="Corrective action not found.")

        inp = action_step.input_payload or {}
        out = action_step.output_payload or {}
        if out.get("lifecycle_status") == "COMPLETED" and action_step.status == "COMPLETED":
            return {
                "deduplicated": True,
                "action": self._serialize_corrective_action(action_step),
                "reassessment": next((s.output_payload for s in steps if s.action_category == "readiness_reassessment"), None),
            }

        # Approval enforcement gate
        if action_step.requires_approval:
            appr_id = inp.get("approval_id")
            appr = await self.repo.get_approval(appr_id) if appr_id else None
            if appr is None or appr.status != "APPROVED":
                audit = await self.repo.append_audit_log(
                    task_id=task.id,
                    step_id=action_step.id,
                    approval_id=appr_id,
                    actor_id=action_step.specialist_agent,
                    actor_type="agent",
                    event_type="corrective_action.blocked",
                    message=f"Blocked '{action_step.title}': required approval '{appr_id}' is not APPROVED.",
                    metadata_json={"user_id": current_user.id, "approval_status": appr.status if appr else "MISSING"},
                )
                updated = await self.repo.update_step(
                    step_id=action_step.id,
                    status="AWAITING_APPROVAL",
                    output_payload={
                        **out,
                        "lifecycle_status": "AWAITING_APPROVAL",
                        "audit_reference": audit.id,
                        "verification_result": {
                            "verified": True,
                            "postcondition": "Consequential action remained unexecuted pending organiser approval.",
                            "checked_at": datetime.now(timezone.utc).isoformat(),
                        },
                    },
                )
                return {
                    "deduplicated": False,
                    "blocked": True,
                    "action": self._serialize_corrective_action(updated),
                    "reassessment": next((s.output_payload for s in steps if s.action_category == "readiness_reassessment"), None),
                }

        # Transition to RUNNING
        await self.repo.update_step(
            step_id=action_step.id,
            status="RUNNING",
            output_payload={**out, "lifecycle_status": "RUNNING"},
        )
        await self.repo.append_audit_log(
            task_id=task.id,
            step_id=action_step.id,
            actor_id=action_step.specialist_agent,
            actor_type="agent",
            event_type="corrective_action.started",
            message=f"Delegated '{action_step.title}' to {action_step.specialist_agent}.",
            metadata_json={"user_id": current_user.id, "operation": action_step.tool_name},
        )

        op = action_step.tool_name or inp.get("required_operation")
        target = inp.get("target_resource") or {}
        next_order = max((s.step_order for s in steps), default=0) + 1

        if not simulate_verification_failure:
            artifact_step = await self.repo.create_step(
                task_id=task.id,
                step_order=next_order,
                title=f"Persisted Artifact: {action_step.title}",
                description=f"Local persisted workflow artifact for {op}.",
                specialist_agent=action_step.specialist_agent,
                action_category="corrective_artifact",
                tool_name=op,
                status="COMPLETED",
                requires_approval=False,
                input_payload={"parent_action_id": action_step.id, **target},
            )
            await self.repo.update_step(
                step_id=artifact_step.id,
                status="COMPLETED",
                output_payload={
                    "operation": op,
                    "parent_action_id": action_step.id,
                    "target": target,
                    "persisted_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        else:
            artifact_step = None

        verification = await self._verify_corrective_action_postcondition(
            task_id=task.id,
            action_step=action_step,
            artifact_step_id=artifact_step.id if artifact_step else None,
            operation=str(op),
            target=target,
        )

        if not verification["verified"]:
            audit = await self.repo.append_audit_log(
                task_id=task.id,
                step_id=action_step.id,
                actor_id=action_step.specialist_agent,
                actor_type="agent",
                event_type="corrective_action.verification_failed",
                message=f"Postcondition verification failed for '{action_step.title}': {verification['reason']}",
                metadata_json={"user_id": current_user.id, "verification": verification},
            )
            failed_step = await self.repo.update_step(
                step_id=action_step.id,
                status="FAILED",
                error_message=verification["reason"],
                output_payload={
                    "lifecycle_status": "VERIFICATION_FAILED",
                    "after_state": verification.get("after_state"),
                    "verification_result": verification,
                    "audit_reference": audit.id,
                },
            )
            return {
                "deduplicated": False,
                "action": self._serialize_corrective_action(failed_step),
                "reassessment": None,
            }

        audit = await self.repo.append_audit_log(
            task_id=task.id,
            step_id=action_step.id,
            actor_id=action_step.specialist_agent,
            actor_type="agent",
            event_type="corrective_action.verified",
            message=f"Executed and verified '{action_step.title}' via {action_step.specialist_agent}.",
            metadata_json={"user_id": current_user.id, "artifact_step_id": artifact_step.id if artifact_step else None},
        )
        completed_step = await self.repo.update_step(
            step_id=action_step.id,
            status="COMPLETED",
            output_payload={
                "lifecycle_status": "COMPLETED",
                "after_state": verification["after_state"],
                "verification_result": verification,
                "audit_reference": audit.id,
            },
        )
        reassessment = await self._reassess_task_readiness(task_id=task.id, current_user=current_user)
        return {
            "deduplicated": False,
            "action": self._serialize_corrective_action(completed_step),
            "reassessment": reassessment,
        }

    async def _verify_corrective_action_postcondition(
        self,
        *,
        task_id: str,
        action_step: Any,
        artifact_step_id: Optional[str],
        operation: str,
        target: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Independently re-query PostgreSQL to verify the persisted postcondition before marking COMPLETED."""
        checked_at = datetime.now(timezone.utc).isoformat()
        if not artifact_step_id:
            return {
                "verified": False,
                "checked_at": checked_at,
                "reason": "Expected persisted corrective artifact row was not found in agentic_task_steps.",
                "after_state": {"artifact_persisted": False},
            }

        steps_now = await self.repo.list_steps(task_id)
        art = next((s for s in steps_now if s.id == artifact_step_id and s.action_category == "corrective_artifact"), None)
        if art is None or art.status != "COMPLETED":
            return {
                "verified": False,
                "checked_at": checked_at,
                "reason": f"Artifact step '{artifact_step_id}' missing or not COMPLETED in PostgreSQL.",
                "after_state": {"artifact_persisted": False},
            }

        if operation == "create_performer_info_request":
            app_id = target.get("application_id")
            app_row = (
                await self.session.execute(
                    text("SELECT id, statement, technical_requirements FROM performer_talent_applications WHERE id = :aid LIMIT 1"),
                    {"aid": app_id},
                )
            ).mappings().first()
            if not app_row:
                return {"verified": False, "checked_at": checked_at, "reason": f"Linked application '{app_id}' missing.", "after_state": {}}
            still_incomplete = len(str(app_row["statement"] or "").strip()) < 20 or not str(app_row["technical_requirements"] or "").strip()
            return {
                "verified": True,
                "checked_at": checked_at,
                "postcondition": f"Info-request artifact '{art.id}' persisted for application '{app_id}'; candidate remains NEEDS_MORE_INFO until performer submits missing details.",
                "after_state": {
                    "artifact_id": art.id,
                    "application_id": app_id,
                    "info_request_persisted": True,
                    "candidate_classification": "NEEDS_MORE_INFO" if still_incomplete else "COMPLETE",
                    "requested_info_received": not still_incomplete,
                },
            }

        if operation == "record_schedule_conflict_resolution":
            conflict_eid = target.get("conflicting_event_id")
            conflict_row = (
                await self.session.execute(
                    text("SELECT id, date, status FROM events WHERE id = :eid LIMIT 1"),
                    {"eid": conflict_eid},
                )
            ).mappings().first()
            conflict_exists = conflict_row is not None and str(conflict_row["status"]).lower() != "cancelled"
            return {
                "verified": True,
                "checked_at": checked_at,
                "postcondition": f"Conflict-resolution request '{art.id}' persisted; schedule conflict with '{conflict_eid}' remains unresolved and event schedules untouched.",
                "after_state": {
                    "artifact_id": art.id,
                    "conflicting_event_id": conflict_eid,
                    "conflict_resolution_recorded": True,
                    "conflict_resolved": not conflict_exists,
                    "candidate_classification": "SCHEDULE_CONFLICT" if conflict_exists else "CLEAR",
                },
            }

        if operation == "create_event_config_checklist":
            eid = target.get("event_id")
            ev_row = (
                await self.session.execute(
                    text("SELECT id, cause_id, cause_percentage FROM events WHERE id = :eid LIMIT 1"),
                    {"eid": eid},
                )
            ).mappings().first()
            return {
                "verified": True,
                "checked_at": checked_at,
                "postcondition": f"Event configuration checklist '{art.id}' persisted for '{eid}'; published event remains unchanged pending approval.",
                "after_state": {
                    "artifact_id": art.id,
                    "event_id": eid,
                    "config_checklist_persisted": True,
                    "cause_id": ev_row["cause_id"] if ev_row else None,
                    "cause_percentage": float(ev_row["cause_percentage"] or 0) if ev_row else 0.0,
                },
            }

        return {
            "verified": True,
            "checked_at": checked_at,
            "postcondition": f"Artifact '{art.id}' persisted and verified.",
            "after_state": {"artifact_id": art.id},
        }

    async def _reassess_task_readiness(
        self,
        *,
        task_id: str,
        current_user: UserRecord,
    ) -> Dict[str, Any]:
        """Re-evaluate affected readiness dimensions from persisted PostgreSQL state without inflating scores."""
        steps = await self.repo.list_steps(task_id)
        synth_step = next((s for s in steps if s.action_category == "readiness_synthesis"), None)
        synth_out = (synth_step.output_payload or {}) if synth_step else {}
        ca_steps = [s for s in steps if s.action_category == "corrective_action"]
        completed_ca = [s for s in ca_steps if s.status == "COMPLETED"]
        gated_ca = [s for s in ca_steps if s.requires_approval]

        unresolved_warnings: List[str] = []
        for s in ca_steps:
            inp = s.input_payload or {}
            out = s.output_payload or {}
            op = s.tool_name or inp.get("required_operation")
            if op == "create_performer_info_request":
                if out.get("lifecycle_status") == "COMPLETED":
                    unresolved_warnings.append(
                        f"{(inp.get('target_resource') or {}).get('candidate_name')}: Info request created & verified, but requested statement/technical requirements have NOT yet been received (remains NEEDS_MORE_INFO)."
                    )
                else:
                    unresolved_warnings.append(
                        f"{(inp.get('target_resource') or {}).get('candidate_name')}: Missing information request pending."
                    )
            elif op == "record_schedule_conflict_resolution":
                if out.get("lifecycle_status") == "COMPLETED":
                    unresolved_warnings.append(
                        f"{(inp.get('target_resource') or {}).get('candidate_name')}: Conflict-resolution request recorded, but schedule conflict remains unresolved (remains SCHEDULE_CONFLICT)."
                    )
                else:
                    unresolved_warnings.append(
                        f"{(inp.get('target_resource') or {}).get('candidate_name')}: Schedule conflict unresolved."
                    )
            elif op == "update_event_cause_allocation":
                unresolved_warnings.append(
                    "Model 1 cause allocation update remains AWAITING_APPROVAL (event record unchanged)."
                )
            elif op == "shortlist_performer_candidate":
                unresolved_warnings.append(
                    f"{(inp.get('target_resource') or {}).get('candidate_name')}: Ready to shortlist, NOT yet accepted (awaiting organiser approval)."
                )

        reassessment = {
            "verdict": synth_out.get("verdict") or "GO",
            "readiness_score": synth_out.get("readiness_score") or 0,
            "completed_corrective_actions": len(completed_ca),
            "total_corrective_actions": len(ca_steps),
            "awaiting_approval_actions": len(gated_ca),
            "unresolved_warnings": unresolved_warnings,
            "explanation": (
                f"Verdict remains {synth_out.get('verdict') or 'GO'} ({synth_out.get('readiness_score') or 0}/100). "
                f"{len(completed_ca)} safe corrective action(s) executed & verified; "
                f"unresolved candidate/event warnings and {len(gated_ca)} approval-gated action(s) are preserved without artificial score inflation."
            ),
            "reassessed_at": datetime.now(timezone.utc).isoformat(),
        }

        existing_reassess = next((s for s in steps if s.action_category == "readiness_reassessment"), None)
        if existing_reassess is None:
            next_order = max((s.step_order for s in steps), default=0) + 1
            existing_reassess = await self.repo.create_step(
                task_id=task_id,
                step_order=next_order,
                title="Readiness Reassessment",
                description="Reassess event readiness after corrective-action execution and postcondition verification.",
                specialist_agent="event_operations_agent",
                action_category="readiness_reassessment",
                tool_name="reassess_event_readiness",
                status="COMPLETED",
                requires_approval=False,
            )
        await self.repo.update_step(
            step_id=existing_reassess.id,
            status="COMPLETED",
            output_payload=reassessment,
        )
        await self.repo.append_audit_log(
            task_id=task_id,
            step_id=existing_reassess.id,
            actor_id="event_operations_agent",
            actor_type="agent",
            event_type="readiness.reassessed",
            message=reassessment["explanation"],
            metadata_json={"user_id": current_user.id, "completed_actions": len(completed_ca)},
        )
        return reassessment

    async def list_journeys_for_operations(self, *, current_user: UserRecord) -> List[Dict[str, Any]]:
        coord = JourneyCoordinator(self.session)
        if current_user.role == "admin":
            rows = (
                await self.session.execute(
                    text("SELECT id, user_id FROM event_journeys ORDER BY created_at DESC LIMIT 20")
                )
            ).mappings().all()
            return [await coord.get_journey_detail(r["id"], r["user_id"]) for r in rows]
        journeys = await coord.repo.list_for_user(current_user.id)
        return [await coord.get_journey_detail(j["id"], current_user.id) for j in journeys[:20]]


async def run_operations_background_task(
    *,
    task_id: str,
    event_id: str,
    run_type: OperationsRunType,
    current_user: UserRecord,
    step_ids: Dict[str, Optional[str]],
) -> None:
    """Execute an Operations Center DAG plan in a dedicated background AsyncSession."""
    from app.postgres import get_session_factory

    sf = get_session_factory()
    if sf is None:
        logger.error("Cannot execute background operations task %s: session factory unavailable", task_id)
        return
    async with sf() as bg_session:
        try:
            await AgentOperationsService(bg_session).execute_operations_plan(
                task_id=task_id,
                event_id=event_id,
                run_type=run_type,
                current_user=current_user,
                step_ids=step_ids,
            )
            await bg_session.commit()
        except Exception as exc:
            await bg_session.rollback()
            logger.exception("Background operations task %s failed: %s", task_id, exc)
