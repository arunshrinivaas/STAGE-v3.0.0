"""Persistent PostgreSQL + Google ADK Agentic Orchestrator (Task 21A).

Orchestrates multi-step user objectives across STAGE's specialist agents
(StageMatch, CivicAssist, ImpactFlow, LocalOperator) and deterministic
PostgreSQL services (UserRemindersRepository, NotificationRepository,
OutboxRepository), gated by the server-side PolicyEngineService.
"""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS
from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.agents.civic_assist.tools import (
    classify_venue,
    draft_permission_letter,
    generate_permission_checklist,
)
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.impact_flow.pg_tools import IMPACT_FLOW_PG_TOOLS
from app.agents.local_operator.pg_tools import LOCAL_OPERATOR_PG_TOOLS
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    TrustedToolContext,
    compute_approval_payload_digest,
    execute_specialist_tool,
)
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.agents.stage_match.pg_tools import STAGE_MATCH_PG_TOOLS
from app.services.pg_financial_workflow import PostgresFinancialWorkflowService
from app.config import is_valid_gemini_api_key, settings
from app.postgres import get_session_factory
from app.repositories.agentic import (
    AgenticApprovalRecord,
    AgenticAuditLogRecord,
    AgenticRepository,
    AgenticStepRecord,
    AgenticTaskRecord,
    LeaseLostError,
)
from app.repositories.causes import CausesRepository
from app.repositories.delegations import PrincipalDelegationRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord, UserRepository
from app.schemas.agentic_execution import (
    StepExecutionContext,
    UpstreamStepReference,
    validate_step_output,
)
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import AutonomousCommsService, EmailProviderProtocol
from app.services.pg_delegation_service import DelegationService
from app.services.pg_scheduling_engine import AutonomousSchedulingService, UcgDispatcher

logger = logging.getLogger("stage.agentic")

_KNOWN_CITIES = ("chennai", "bengaluru", "bangalore", "kolkata", "mumbai", "delhi", "hyderabad", "pune")

_SPECIALIST_TOOL_REGISTRY: Dict[str, SpecialistToolSpec] = {
    spec.metadata.tool_name: spec
    for spec in (
        *STAGE_MATCH_PG_TOOLS,
        *CIVIC_ASSIST_PG_TOOLS,
        *IMPACT_FLOW_PG_TOOLS,
        *LOCAL_OPERATOR_PG_TOOLS,
        *COMMUNICATIONS_PG_TOOLS,
        *PROVIDER_OPS_PG_TOOLS,
        *PERFORMER_OPS_PG_TOOLS,
    )
}

_LEGACY_ORCHESTRATOR_TOOLS = frozenset(
    {
        "pg_discover_performers_and_venues",
        "civic_research_and_checklist",
        "pg_evaluate_causes_and_allocation",
        "ucg_inspect_workspace",
        "pg_schedule_reminders",
        "pg_build_and_sync_schedule",
        "pg_sync_external_schedule",
        "pg_prepare_communications_drafts",
        "pg_dispatch_approved_communications",
        "draft_outreach_and_submissions",
    }
)
_ALLOWED_TOOLS = frozenset(_LEGACY_ORCHESTRATOR_TOOLS | set(_SPECIALIST_TOOL_REGISTRY.keys()))
_ALLOWED_AGENTS = frozenset(
    {
        "stage_orchestrator",
        "stage_match",
        "civic_assist",
        "impact_flow",
        "local_operator",
        "communications",
        "stage_provider_ops",
        "performer_ops",
    }
)
_SPECIALIST_ALLOWED_ROLES: Dict[str, frozenset[str]] = {
    "stage_orchestrator": frozenset({"organiser", "provider", "performer", "audience", "admin"}),
    "stage_match": frozenset({"organiser", "provider", "admin"}),
    "civic_assist": frozenset({"organiser", "admin"}),
    "impact_flow": frozenset({"organiser", "provider", "admin"}),
    "local_operator": frozenset({"organiser", "admin"}),
    "communications": frozenset({"organiser", "admin"}),
    "stage_provider_ops": frozenset({"provider", "organiser", "admin"}),
    "performer_ops": frozenset({"performer", "admin"}),
}
_ALLOWED_CATEGORIES = frozenset(
    {
        "discovery_read",
        "compliance_research",
        "impact_analysis",
        "reminder_scheduling",
        "external_communication",
        "external_calendar_write",
        "external_calendar_delete",
        "external_invitation_send",
        "external_email_send",
        "internal_notification",
        "thread_reply",
        "external_attachment_send",
        "contact_discovery",
        "followup_message",
        "civic_authority_correspondence",
        "financial_mutation",
        "event_mutation",
    }
)


def _extract_city(text: str) -> Optional[str]:
    lower = (text or "").lower()
    for city in _KNOWN_CITIES:
        if re.search(rf"\b{re.escape(city)}\b", lower):
            return city.title()
    return None


def _sanitize_untrusted_text(value: str, *, max_len: int = 2000) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value or "").strip()
    return cleaned[:max_len]


class AgenticOrchestratorService:
    """Transactional orchestrator for persistent agentic tasks."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        adk_runner_factory: Optional[Callable[[], Any]] = None,
        ucg_dispatcher: Optional[UcgDispatcher] = None,
        email_provider: Optional[EmailProviderProtocol] = None,
    ) -> None:
        self.session = session
        self.repo = AgenticRepository(session)
        self.policy = PolicyEngineService(session)
        self.venues_repo = StageVenuesRepository(session)
        self.profiles_repo = PerformerProfilesRepository(session)
        self.causes_repo = CausesRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self._adk_runner_factory = adk_runner_factory
        self._ucg_dispatcher = ucg_dispatcher
        self._email_provider = email_provider

    # ------------------------------------------------------------------
    # Task Creation & Planning
    # ------------------------------------------------------------------

    async def create_and_plan_task(
        self,
        *,
        current_user: UserRecord,
        objective: str,
        title: Optional[str] = None,
        instructions: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> tuple[AgenticTaskRecord, List[AgenticStepRecord]]:
        clean_obj = _sanitize_untrusted_text(objective, max_len=2000)
        if not clean_obj:
            raise HTTPException(status_code=400, detail="Objective must not be empty.")
        clean_inst = _sanitize_untrusted_text(instructions or "", max_len=2000) or None
        clean_title = _sanitize_untrusted_text(title or clean_obj[:72], max_len=120)

        if idempotency_key:
            existing = await self.repo.get_task_by_idempotency(
                user_id=current_user.id, idempotency_key=idempotency_key
            )
            if existing is not None:
                steps = await self.repo.list_steps(existing.id)
                return existing, steps

        await self.policy.get_or_create_default_policies(current_user.id)

        task = await self.repo.create_task(
            user_id=current_user.id,
            title=clean_title,
            objective=clean_obj,
            instructions=clean_inst,
            idempotency_key=idempotency_key,
            context_json=context or {},
            execution_mode="adk_gemini_live" if (settings.gemini_api_key or self._adk_runner_factory) else "deterministic_adk_tools",
        )
        await self.repo.append_audit_log(
            task_id=task.id,
            actor_id=current_user.id,
            actor_type="user",
            event_type="task.submitted",
            new_status="SUBMITTED",
            message=f"Objective submitted: {clean_title}",
        )

        # Transition SUBMITTED -> PLANNING
        task = await self.repo.transition_task(task_id=task.id, new_status="PLANNING")
        await self.repo.append_audit_log(
            task_id=task.id,
            actor_id="stage_orchestrator",
            actor_type="orchestrator",
            event_type="task.planning",
            previous_status="SUBMITTED",
            new_status="PLANNING",
            message="Orchestrator decomposing objective into specialist steps.",
        )

        planned_specs, resolved_mode, adk_trace = await self._plan_with_adk_orchestrator(
            task=task,
            user_id=current_user.id,
            user_role=current_user.role,
            objective=clean_obj,
            instructions=clean_inst or "",
        )
        for ev in adk_trace:
            await self.repo.append_audit_log(
                task_id=task.id,
                actor_id=ev.get("agent", "stage_orchestrator"),
                actor_type="orchestrator" if ev.get("agent") == "stage_orchestrator" else "agent",
                event_type=ev.get("event_type", "adk.event"),
                message=ev.get("message", "ADK orchestration event"),
                metadata_json=ev.get("metadata", {}),
            )
        created_steps: List[AgenticStepRecord] = []
        step_ids_by_key: Dict[str, str] = {}

        for idx, spec in enumerate(planned_specs, start=1):
            dep_ids = [step_ids_by_key[k] for k in spec.get("depends_on_keys", []) if k in step_ids_by_key]
            decision = await self.policy.evaluate_action(
                user_id=current_user.id,
                action_category=spec["action_category"],
                objective_text=clean_obj,
                instructions_text=clean_inst or "",
            )
            tool_spec = _SPECIALIST_TOOL_REGISTRY.get(spec["tool_name"])
            spec_requires_approval = bool(tool_spec and tool_spec.metadata.requires_approval)
            delegation_id = spec.get("delegation_id")
            if delegation_id:
                step_payload = spec.get("input_payload") or {}
                res_id = (
                    step_payload.get("event_id")
                    or step_payload.get("venue_id")
                    or (task.context_json or {}).get("event_id")
                    or (task.context_json or {}).get("venue_id")
                )
                try:
                    await DelegationService(self.session).validate_and_resolve_delegation(
                        delegation_id=str(delegation_id),
                        requesting_user=current_user,
                        specialist_agent=spec["specialist_agent"],
                        tool_name=spec["tool_name"],
                        resource_id=str(res_id) if res_id else None,
                    )
                except PermissionError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
            elif current_user.role not in _SPECIALIST_ALLOWED_ROLES.get(spec["specialist_agent"], frozenset()):
                raise HTTPException(
                    status_code=403,
                    detail=f"Role '{current_user.role}' is not authorized for specialist '{spec['specialist_agent']}'.",
                )
            step = await self.repo.create_step(
                task_id=task.id,
                step_order=idx,
                title=spec["title"],
                description=spec["description"],
                specialist_agent=spec["specialist_agent"],
                action_category=spec["action_category"],
                tool_name=spec["tool_name"],
                depends_on_step_ids=dep_ids,
                delegation_id=str(delegation_id) if delegation_id else None,
                status="READY" if not dep_ids else "PENDING",
                requires_approval=decision.requires_approval or not decision.allowed or spec_requires_approval,
                input_payload=spec.get("input_payload", {}),
            )
            step_ids_by_key[spec["key"]] = step.id
            created_steps.append(step)

        plan_summary = (
            f"Generated {len(created_steps)}-step multi-agent plan ({resolved_mode}) across "
            + ", ".join(dict.fromkeys(s.specialist_agent for s in created_steps))
            + "."
        )
        task = await self.repo.transition_task(
            task_id=task.id,
            new_status="READY",
            plan_summary=plan_summary,
            execution_mode=resolved_mode,
        )
        await self.repo.append_audit_log(
            task_id=task.id,
            actor_id="stage_orchestrator",
            actor_type="orchestrator",
            event_type="task.planned",
            previous_status="PLANNING",
            new_status="READY",
            message=plan_summary,
            metadata_json={"step_count": len(created_steps)},
        )
        await self.outbox_repo.record_event(
            event_type="agentic_task.created",
            aggregate_type="agentic_task",
            aggregate_id=task.id,
            payload={"task_id": task.id, "user_id": current_user.id, "step_count": len(created_steps)},
        )
        return task, created_steps

    def _decompose_objective(self, objective: str, instructions: str) -> List[Dict[str, Any]]:
        combined = f"{objective}\n{instructions}".lower()
        target_city = _extract_city(combined) or "Chennai"
        att_match = re.search(r"\b(\d{2,5})\s*(?:attendees|guests|seats|people)\b", combined)
        expected_attendance = int(att_match.group(1)) if att_match else 100
        specs: List[Dict[str, Any]] = []

        if any(w in combined for w in ("venue", "performer", "stage", "fundrais", "event", "plan")):
            specs.append(
                {
                    "key": "discover_stage",
                    "title": f"Discover performers & venues in {target_city}",
                    "description": "StageMatch queries PostgreSQL venues and performer profiles with deterministic scoring.",
                    "specialist_agent": "stage_match",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performers_and_venues",
                    "input_payload": {
                        "city": target_city,
                        "objective": objective,
                        "expected_attendance": expected_attendance,
                    },
                }
            )

        if any(w in combined for w in ("civic", "permission", "legal", "checklist", "curfew", "fundrais", "event")):
            specs.append(
                {
                    "key": "civic_research",
                    "title": "Research civic permissions & preparation checklist",
                    "description": "CivicAssist retrieves corpus guidance via RAG and builds a compliance checklist.",
                    "specialist_agent": "civic_assist",
                    "action_category": "compliance_research",
                    "tool_name": "civic_research_and_checklist",
                    "input_payload": {
                        "city": target_city,
                        "venue_type": "Acoustic Hall / Public Space",
                        "expected_attendance": expected_attendance,
                    },
                }
            )

        if any(w in combined for w in ("cause", "child", "welfare", "fundrais", "allocation", "impact", "charity", "budget", "revenue")):
            specs.append(
                {
                    "key": "impact_eval",
                    "title": "Evaluate verified causes & allocation rules",
                    "description": "ImpactFlow inspects verified PostgreSQL causes and Model 1 / Model 3 allocation rules.",
                    "specialist_agent": "impact_flow",
                    "action_category": "impact_analysis",
                    "tool_name": "pg_evaluate_causes_and_allocation",
                    "input_payload": {
                        "keyword": "child" if "child" in combined else "",
                        "expected_attendance": expected_attendance,
                    },
                }
            )

        if any(w in combined for w in ("local", "device", "workspace", "rider", "setlist")):
            specs.append(
                {
                    "key": "local_check",
                    "title": "Inspect local workspace & device status",
                    "description": "LocalOperator checks authorized UCG device and ~/STAGE_Workspace status.",
                    "specialist_agent": "local_operator",
                    "action_category": "discovery_read",
                    "tool_name": "ucg_inspect_workspace",
                    "input_payload": {},
                }
            )

        prereq_keys = [s["key"] for s in specs]

        if any(w in combined for w in ("schedule", "remind me", "days before", "apple calendar", "apple reminders", "calendar")):
            specs.append(
                {
                    "key": "build_schedule",
                    "title": "Build timezone-aware schedule & internal reminders",
                    "description": "Extract anchor date, relative milestones, dependencies, and check UCG device availability.",
                    "specialist_agent": "local_operator",
                    "action_category": "reminder_scheduling",
                    "tool_name": "pg_build_and_sync_schedule",
                    "depends_on_keys": prereq_keys,
                    "input_payload": {"city": target_city},
                }
            )
            if any(w in combined for w in ("apple calendar", "apple reminders", "calendar", "reminders")):
                specs.append(
                    {
                        "key": "sync_external_schedule",
                        "title": "Sync schedule to Apple Calendar & Reminders",
                        "description": "Create/update Apple Calendar events and Apple Reminders via UCG (approval-gated).",
                        "specialist_agent": "local_operator",
                        "action_category": "external_calendar_write",
                        "tool_name": "pg_sync_external_schedule",
                        "depends_on_keys": ["build_schedule"],
                        "input_payload": {"city": target_city},
                    }
                )
        elif any(w in combined for w in ("reminder", "deadline", "checklist", "plan")):
            specs.append(
                {
                    "key": "schedule_reminders",
                    "title": "Create preparation checklist & deadline reminders",
                    "description": "Schedule internal preparation deadlines via UserRemindersRepository.",
                    "specialist_agent": "stage_orchestrator",
                    "action_category": "reminder_scheduling",
                    "tool_name": "pg_schedule_reminders",
                    "depends_on_keys": prereq_keys,
                    "input_payload": {"city": target_city},
                }
            )

        if any(
            w in combined
            for w in ("email", "correspondence", "collaborat", "enquiry", "inquiry", "civic authority", "communicat")
        ):
            comm_deps = [s["key"] for s in specs if s["key"] in ("discover_stage", "civic_research")]
            specs.append(
                {
                    "key": "prepare_comms",
                    "title": "Discover verified contacts & prepare correspondence drafts",
                    "description": "Communications specialist resolves verified STAGE contacts & civic channels and prepares drafts.",
                    "specialist_agent": "communications",
                    "action_category": "contact_discovery",
                    "tool_name": "pg_prepare_communications_drafts",
                    "depends_on_keys": comm_deps,
                    "input_payload": {"city": target_city},
                }
            )
            specs.append(
                {
                    "key": "dispatch_comms",
                    "title": "Dispatch approved external correspondence",
                    "description": "Send approved drafts via connected Gmail OAuth account (policy & approval gated).",
                    "specialist_agent": "communications",
                    "action_category": "external_email_send",
                    "tool_name": "pg_dispatch_approved_communications",
                    "depends_on_keys": ["prepare_comms"],
                    "input_payload": {"city": target_city},
                }
            )
        elif any(
            w in combined
            for w in ("contact", "submit", "application", "approval", "letter", "outreach", "fundrais", "event")
        ):
            specs.append(
                {
                    "key": "external_outreach",
                    "title": "Prepare external outreach & official submission packets",
                    "description": "Draft outreach and permission application packets (gated by user approval).",
                    "specialist_agent": "civic_assist",
                    "action_category": "external_communication",
                    "tool_name": "draft_outreach_and_submissions",
                    "depends_on_keys": prereq_keys,
                    "input_payload": {"city": target_city},
                }
            )

        if not specs:
            specs.append(
                {
                    "key": "general_eval",
                    "title": "Analyze objective & synthesize STAGE action plan",
                    "description": "Evaluate STAGE platform entities relevant to the user objective.",
                    "specialist_agent": "stage_orchestrator",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performers_and_venues",
                    "input_payload": {"city": target_city, "objective": objective},
                }
            )
        return specs

    async def _plan_with_adk_orchestrator(
        self,
        *,
        task: AgenticTaskRecord,
        user_id: str,
        objective: str,
        instructions: str,
        user_role: Optional[str] = None,
    ) -> tuple[List[Dict[str, Any]], str, List[Dict[str, Any]]]:
        """Use Google ADK Runner + stage_orchestrator when live credentials or test runner exist."""
        adk_trace: List[Dict[str, Any]] = []
        has_live_key = is_valid_gemini_api_key(
            settings.gemini_api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        )

        if not has_live_key and self._adk_runner_factory is None:
            adk_trace.append(
                {
                    "agent": "stage_orchestrator",
                    "event_type": "adk.fallback",
                    "message": "GEMINI_API_KEY not configured; using deterministic ADK-tool planner.",
                    "metadata": {"execution_mode": "deterministic_adk_tools"},
                }
            )
            return self._decompose_objective(objective, instructions), "deterministic_adk_tools", adk_trace

        try:
            from google.adk import Runner
            from google.adk.sessions import InMemorySessionService
            from google.genai import types

            if self._adk_runner_factory is not None:
                runner, session_service, app_name = self._adk_runner_factory()
            else:
                from app.agents.pg_tools_base import TrustedToolContext

                app_name = "stage_agentic_core"
                session_service = InMemorySessionService()
                user_rec = await UserRepository(self.session).get_by_id(user_id)

                def _task_ctx_provider() -> TrustedToolContext:
                    if user_rec is None:
                        raise PermissionError(f"Authenticated user '{user_id}' not found for ADK tool execution.")
                    return TrustedToolContext(
                        session=self.session,
                        current_user=user_rec,
                        task_id=task.id,
                        plan_id=task.id,
                        delegation_id=None,
                        approval_reference=None,
                        authorization_scope=(),
                        planning_only=True,
                    )

                orchestrator = create_stage_orchestrator(
                    mcp_toolset=None,
                    ctx_provider=_task_ctx_provider,
                    planning_only=True,
                )
                runner = Runner(
                    agent=orchestrator,
                    app_name=app_name,
                    session_service=session_service,
                )

            session_id = f"agentic-{task.id}"
            await session_service.create_session(
                app_name=app_name,
                user_id=user_id,
                session_id=session_id,
                state={"task_id": task.id, "objective": objective},
            )

            planning_prompt = (
                "You are STAGE Orchestrator. Coordinate specialist agents "
                "(stage_match, civic_assist, impact_flow, local_operator, communications, "
                "stage_provider_ops, performer_ops) to decompose this objective "
                "into a JSON array of steps. Allowed tool_name values: "
                + ", ".join(sorted(_ALLOWED_TOOLS))
                + ". Allowed action_category values: "
                + ", ".join(sorted(_ALLOWED_CATEGORIES))
                + f".\nObjective: {objective}\nInstructions: {instructions or 'None'}\n"
                "Return ONLY a JSON array of objects with keys: key, title, description, "
                "specialist_agent, action_category, tool_name, depends_on_keys, input_payload."
            )
            user_content = types.Content(
                role="user",
                parts=[types.Part.from_text(text=planning_prompt)],
            )

            text_chunks: List[str] = []
            delegated_agents: List[str] = []
            async with asyncio.timeout(25.0):
                async with aclosing(
                    runner.run_async(
                        user_id=user_id,
                        session_id=session_id,
                        new_message=user_content,
                    )
                ) as agen:
                    async for event in agen:
                        author = getattr(event, "author", None) or "stage_orchestrator"
                        if author != "stage_orchestrator" and author not in delegated_agents:
                            delegated_agents.append(author)
                            adk_trace.append(
                                {
                                    "agent": author,
                                    "event_type": "adk.specialist_delegation",
                                    "message": f"ADK Runner routed context to specialist '{author}'.",
                                    "metadata": {"session_id": session_id},
                                }
                            )
                        content = getattr(event, "content", None)
                        parts = getattr(content, "parts", None) or []
                        for part in parts:
                            fc = getattr(part, "function_call", None)
                            if fc is not None:
                                fname = getattr(fc, "name", "") or ""
                                if fname == "transfer_to_agent":
                                    args = getattr(fc, "args", None) or {}
                                    target = args.get("agent_name") if isinstance(args, dict) else getattr(args, "agent_name", None)
                                    if target:
                                        adk_trace.append(
                                            {
                                                "agent": "stage_orchestrator",
                                                "event_type": "adk.transfer_to_agent",
                                                "message": f"ADK orchestrator delegated to '{target}'.",
                                                "metadata": {"target_agent": target},
                                            }
                                        )
                            ptxt = getattr(part, "text", None)
                            if ptxt:
                                text_chunks.append(ptxt)

            parsed = self._parse_adk_plan_json(
                "\n".join(text_chunks),
                objective=objective,
                user_role=user_role,
            )
            if parsed:
                adk_trace.append(
                    {
                        "agent": "stage_orchestrator",
                        "event_type": "adk.plan_synthesized",
                        "message": f"ADK Runner synthesized {len(parsed)} validated steps.",
                        "metadata": {"delegated_agents": delegated_agents, "execution_mode": "adk_gemini_live"},
                    }
                )
                return parsed, "adk_gemini_live", adk_trace

            adk_trace.append(
                {
                    "agent": "stage_orchestrator",
                    "event_type": "adk.fallback",
                    "message": "ADK Runner response did not yield a valid step schema; using deterministic ADK-tool planner.",
                    "metadata": {"execution_mode": "deterministic_adk_tools"},
                }
            )
        except Exception as exc:
            adk_trace.append(
                {
                    "agent": "stage_orchestrator",
                    "event_type": "adk.fallback",
                    "message": f"ADK Runner live execution unavailable ({type(exc).__name__}: {str(exc)[:180]}); using deterministic ADK-tool planner.",
                    "metadata": {"execution_mode": "deterministic_adk_tools"},
                }
            )

        return self._decompose_objective(objective, instructions), "deterministic_adk_tools", adk_trace

    def _parse_adk_plan_json(
        self,
        raw_text: str,
        *,
        objective: str,
        user_role: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        cleaned = (raw_text or "").strip()
        if not cleaned:
            return []
        fenced = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", cleaned, re.DOTALL)
        candidate = fenced.group(1) if fenced else cleaned
        if not candidate.startswith("["):
            bracket = re.search(r"(\[.*\])", candidate, re.DOTALL)
            candidate = bracket.group(1) if bracket else ""
        if not candidate:
            return []
        try:
            data = json.loads(candidate)
        except Exception:
            return []
        if not isinstance(data, list) or not data:
            return []

        target_city = _extract_city(objective) or "Chennai"
        validated: List[Dict[str, Any]] = []
        for idx, item in enumerate(data, start=1):
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool_name") or "").strip()
            agent = str(item.get("specialist_agent") or "").strip()
            cat = str(item.get("action_category") or "discovery_read").strip()
            delegation_id_raw = item.get("delegation_id")
            delegation_id = str(delegation_id_raw).strip() if delegation_id_raw else None
            if tool not in _ALLOWED_TOOLS:
                continue
            if agent not in _ALLOWED_AGENTS:
                # Reject unregistered specialist names instead of silently rewriting them
                continue
            if not delegation_id and user_role is not None and user_role not in _SPECIALIST_ALLOWED_ROLES.get(agent, frozenset()):
                continue
            spec = _SPECIALIST_TOOL_REGISTRY.get(tool)
            if spec is not None and spec.metadata.specialist_owner != agent:
                continue
            if cat not in _ALLOWED_CATEGORIES:
                cat = "discovery_read"
            payload = item.get("input_payload")
            if not isinstance(payload, dict):
                payload = {"city": target_city}
            else:
                # Strip any untrusted identity fields supplied by planner JSON
                for forbidden_key in (
                    "requesting_user_id",
                    "executing_user_id",
                    "current_user",
                    "actor_role",
                    "is_admin",
                    "user_id",
                ):
                    payload.pop(forbidden_key, None)
            deps = item.get("depends_on_keys")
            if not isinstance(deps, list):
                deps = []
            validated.append(
                {
                    "key": str(item.get("key") or f"step_{idx}"),
                    "title": _sanitize_untrusted_text(str(item.get("title") or f"Step {idx}"), max_len=120),
                    "description": _sanitize_untrusted_text(str(item.get("description") or ""), max_len=500),
                    "specialist_agent": agent,
                    "action_category": cat,
                    "tool_name": tool,
                    "delegation_id": delegation_id,
                    "depends_on_keys": [str(d) for d in deps],
                    "input_payload": payload,
                }
            )
        return validated

    # ------------------------------------------------------------------
    # Execution Loop (Runs Ready Steps, Gates Approvals, Handles Retries)
    # ------------------------------------------------------------------

    async def run_task_cycle(
        self,
        *,
        task_id: str,
        actor_id: str = "stage_orchestrator",
        worker_id: Optional[str] = None,
        lease_seconds: int = 45,
    ) -> AgenticTaskRecord:
        prev_fenced = getattr(self.repo, "_fenced_worker_id", None)
        self.repo._fenced_worker_id = worker_id
        try:
            return await self._run_task_cycle_inner(
                task_id=task_id,
                actor_id=actor_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
            )
        finally:
            self.repo._fenced_worker_id = prev_fenced
            if worker_id:
                try:
                    await self.repo.release_lease(task_id=task_id, worker_id=worker_id)
                except Exception as exc:
                    logger.warning("Failed to release lease for task '%s': %s", task_id, exc)

    async def _run_task_cycle_inner(
        self,
        *,
        task_id: str,
        actor_id: str = "stage_orchestrator",
        worker_id: Optional[str] = None,
        lease_seconds: int = 45,
    ) -> AgenticTaskRecord:
        task = await self.repo.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Agentic task not found.")

        if task.status in ("COMPLETED", "CANCELLED", "PAUSED"):
            return task

        if task.status == "READY":
            task = await self.repo.transition_task(task_id=task.id, new_status="RUNNING")
            await self.repo.append_audit_log(
                task_id=task.id,
                actor_id=actor_id,
                actor_type="orchestrator",
                event_type="task.started",
                previous_status="READY",
                new_status="RUNNING",
                message="Starting execution of planned specialist steps.",
            )

        steps = await self.repo.list_steps(task.id)
        # Crash recovery: reconcile any steps left in RUNNING from an interrupted worker
        for st in steps:
            if st.status == "RUNNING":
                if st.output_payload is not None:
                    await self.repo.update_step(step_id=st.id, status="COMPLETED")
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=st.id,
                        actor_id="stage_orchestrator",
                        actor_type="orchestrator",
                        event_type="step.recovered_completed",
                        previous_status="RUNNING",
                        new_status="COMPLETED",
                        message=f"Recovered already-executed step '{st.title}' without duplicating side effects.",
                    )
                elif st.retry_count < task.max_retries:
                    await self.repo.update_step(
                        step_id=st.id,
                        status="READY",
                        retry_count=st.retry_count + 1,
                        error_message="Recovered from interrupted worker lease.",
                    )
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=st.id,
                        actor_id="stage_orchestrator",
                        actor_type="orchestrator",
                        event_type="step.recovered_requeued",
                        previous_status="RUNNING",
                        new_status="READY",
                        message=f"Re-queued interrupted step '{st.title}' for safe retry.",
                    )
                else:
                    await self.repo.update_step(
                        step_id=st.id,
                        status="FAILED",
                        error_message="Interrupted step exceeded max retries.",
                    )

        step_map = {s.id: s for s in await self.repo.list_steps(task.id)}

        while True:
            # Refresh task status in case of concurrent pause/cancel
            task = await self.repo.get_task(task.id)
            if task is None or task.status in ("PAUSED", "CANCELLED", "COMPLETED"):
                return task  # type: ignore[return-value]

            if worker_id:
                renewed = False
                factory = get_session_factory()
                if factory is not None:
                    try:
                        async with factory() as hb_session:
                            renewed = await AgenticRepository(hb_session).renew_lease(
                                task_id=task.id, worker_id=worker_id, lease_seconds=lease_seconds
                            )
                            await hb_session.commit()
                    except Exception:
                        renewed = False
                else:
                    renewed = await self.repo.renew_lease(
                        task_id=task.id, worker_id=worker_id, lease_seconds=lease_seconds
                    )
                if not renewed:
                    logger.warning("Worker '%s' lost lease on task '%s'; aborting cycle.", worker_id, task.id)
                    return task

            steps = await self.repo.list_steps(task.id)
            step_map = {s.id: s for s in steps}

            # Propagate dependency outcomes across multi-level chains:
            # - Only COMPLETED satisfies depends_on_step_ids
            # - SKIPPED, FAILED, or CANCELLED prerequisites block dependent PENDING steps
            changed = True
            while changed:
                changed = False
                steps = await self.repo.list_steps(task.id)
                step_map = {s.id: s for s in steps}
                for st in steps:
                    if st.status != "PENDING":
                        continue
                    dep_records = [step_map[d] for d in st.depends_on_step_ids if d in step_map]
                    blocked_deps = [
                        d for d in dep_records if d.status in ("SKIPPED", "FAILED", "CANCELLED")
                    ]
                    if blocked_deps:
                        reasons = ", ".join(f"Step {d.step_order} ({d.status})" for d in blocked_deps)
                        err_msg = f"Blocked: prerequisite step(s) did not complete ({reasons})."
                        await self.repo.update_step(
                            step_id=st.id,
                            status="CANCELLED",
                            error_message=err_msg,
                            output_payload={
                                "blocked_by_step_ids": [d.id for d in blocked_deps],
                                "blocked_reasons": [d.status for d in blocked_deps],
                            },
                        )
                        await self.repo.append_audit_log(
                            task_id=task.id,
                            step_id=st.id,
                            actor_id="stage_orchestrator",
                            actor_type="orchestrator",
                            event_type="step.blocked_by_dependency",
                            previous_status="PENDING",
                            new_status="CANCELLED",
                            message=err_msg,
                        )
                        changed = True
                    elif all(d.status == "COMPLETED" for d in dep_records):
                        await self.repo.update_step(step_id=st.id, status="READY")
                        changed = True

            steps = await self.repo.list_steps(task.id)
            ready_steps = [s for s in steps if s.status == "READY"]
            awaiting_steps = [s for s in steps if s.status == "AWAITING_APPROVAL"]
            failed_steps = [s for s in steps if s.status == "FAILED"]
            blocked_steps = [
                s
                for s in steps
                if s.status == "CANCELLED" and (s.output_payload or {}).get("blocked_by_step_ids")
            ]

            if not ready_steps:
                if awaiting_steps:
                    if task.status != "AWAITING_APPROVAL":
                        task = await self.repo.transition_task(
                            task_id=task.id,
                            new_status="AWAITING_APPROVAL",
                        )
                    return task
                if failed_steps:
                    task = await self.repo.transition_task(
                        task_id=task.id,
                        new_status="FAILED",
                        error_message=failed_steps[0].error_message or "One or more steps failed.",
                    )
                    return task
                if blocked_steps:
                    summary = (
                        f"Halted with {len(blocked_steps)} blocked/cancelled dependent step(s); "
                        f"{sum(1 for s in steps if s.status == 'COMPLETED')}/{len(steps)} completed."
                    )
                    task = await self.repo.transition_task(
                        task_id=task.id,
                        new_status="REQUIRES_INPUT",
                        result_summary=summary,
                        error_message=blocked_steps[0].error_message or "Dependent step blocked.",
                    )
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        actor_id="stage_orchestrator",
                        actor_type="orchestrator",
                        event_type="task.blocked_dependencies",
                        previous_status="RUNNING",
                        new_status="REQUIRES_INPUT",
                        message=summary,
                    )
                    return task
                # All steps completed or skipped -> VERIFYING -> COMPLETED
                task = await self.repo.transition_task(task_id=task.id, new_status="VERIFYING")
                summary = await self._synthesize_completion_summary(task, steps)
                task = await self.repo.transition_task(
                    task_id=task.id,
                    new_status="COMPLETED",
                    result_summary=summary,
                    current_step_index=len(steps),
                )
                await self.repo.append_audit_log(
                    task_id=task.id,
                    actor_id="stage_orchestrator",
                    actor_type="orchestrator",
                    event_type="task.completed",
                    previous_status="VERIFYING",
                    new_status="COMPLETED",
                    message=summary,
                )
                await self.notifications_repo.create_notification(
                    role="organiser",
                    recipient_id=task.user_id,
                    title=f"Agentic Task Completed: {task.title}",
                    message=summary[:240],
                    notif_type="system",
                    source_entity_id=task.id,
                    source_entity_type="agentic_task",
                    dedup_key=f"agentic_task.completed:{task.id}",
                    on_conflict_ignore=True,
                )
                await self.outbox_repo.record_event(
                    event_type="agentic_task.completed",
                    aggregate_type="agentic_task",
                    aggregate_id=task.id,
                    payload={"task_id": task.id, "user_id": task.user_id, "summary": summary[:300]},
                )
                return task

            # Execute next READY step
            step = ready_steps[0]
            decision = await self.policy.evaluate_action(
                user_id=task.user_id,
                action_category=step.action_category,
                objective_text=task.objective,
                instructions_text=task.instructions or "",
            )
            effective_allowed = bool(decision.allowed)
            effective_requires_approval = bool(decision.requires_approval)
            effective_reason = decision.reason
            effective_policy_id = decision.policy_id
            if step.delegation_id:
                dlg_record = await PrincipalDelegationRepository(self.session).get_delegation(step.delegation_id)
                if dlg_record is not None:
                    target_decision = await self.policy.evaluate_action(
                        user_id=dlg_record.target_user_id,
                        action_category=step.action_category,
                        objective_text=task.objective,
                        instructions_text=task.instructions or "",
                    )
                    if not target_decision.allowed:
                        effective_allowed = False
                        effective_reason = target_decision.reason
                        effective_policy_id = target_decision.policy_id
                    if target_decision.requires_approval:
                        effective_requires_approval = True

            # Check if an approval already exists for this step (regardless of whether
            # it belongs to task.user_id or a delegated target_user_id)
            step_approval = await self.repo.get_step_approval(task_id=task.id, step_id=step.id)
            if step_approval is not None and (
                (step_approval.proposed_payload or {}).get("_consumed") is True
                or (
                    step_approval.expires_at is not None
                    and step_approval.expires_at <= datetime.now(timezone.utc)
                )
            ):
                if (
                    step_approval.expires_at is not None
                    and step_approval.expires_at <= datetime.now(timezone.utc)
                ):
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=step.id,
                        approval_id=step_approval.id,
                        actor_id="policy_engine",
                        actor_type="policy_engine",
                        event_type="approval.expired",
                        message=f"Approval '{step_approval.id}' expired at {step_approval.expires_at.isoformat()}.",
                    )
                step_approval = None

            if step_approval is not None and step_approval.status == "REJECTED":
                await self.repo.update_step(
                    step_id=step.id,
                    status="SKIPPED",
                    output_payload={"decision": "rejected_by_user", "note": step_approval.decision_note},
                )
                continue

            if not effective_allowed:
                await self.repo.update_step(
                    step_id=step.id,
                    status="CANCELLED",
                    error_message=effective_reason,
                )
                await self.repo.append_audit_log(
                    task_id=task.id,
                    step_id=step.id,
                    policy_id=effective_policy_id,
                    actor_id="policy_engine",
                    actor_type="policy_engine",
                    event_type="step.denied",
                    previous_status="READY",
                    new_status="CANCELLED",
                    message=effective_reason,
                )
                continue

            if (effective_requires_approval or step.requires_approval) and (step_approval is None or step_approval.status != "APPROVED"):
                if step_approval is None:
                    approval_user_id = task.user_id
                    if step.delegation_id:
                        dlg = await PrincipalDelegationRepository(self.session).get_delegation(step.delegation_id)
                        if dlg is not None:
                            approval_user_id = dlg.target_user_id
                    approval = await self.repo.create_approval(
                        task_id=task.id,
                        step_id=step.id,
                        user_id=approval_user_id,
                        action_category=step.action_category,
                        specialist_agent=step.specialist_agent,
                        title=step.title,
                        reason=effective_reason,
                        consequence=(
                            "Approving prepares/releases external communication or submission drafts "
                            "for this step. Rejecting skips external outreach while preserving "
                            "completed research, checklists, and reminders."
                        ),
                        proposed_payload={
                            **(step.input_payload or {}),
                            "_bound_tool": step.tool_name,
                            "_bound_agent": step.specialist_agent,
                            "_bound_delegation_id": step.delegation_id,
                        },
                    )
                    await self.repo.update_step(
                        step_id=step.id,
                        status="AWAITING_APPROVAL",
                        requires_approval=True,
                    )
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=step.id,
                        approval_id=approval.id,
                        policy_id=effective_policy_id,
                        actor_id="policy_engine",
                        actor_type="policy_engine",
                        event_type="approval.requested",
                        previous_status="READY",
                        new_status="AWAITING_APPROVAL",
                        message=f"Approval requested for '{step.title}': {effective_reason}",
                        metadata_json={
                            "approval_authority_user_id": approval_user_id,
                            "delegation_id": step.delegation_id,
                            "bound_tool": step.tool_name,
                        },
                    )
                    await self.notifications_repo.create_notification(
                        role="organiser",
                        recipient_id=approval_user_id,
                        title=f"Approval Required: {step.title}",
                        message=effective_reason,
                        notif_type="alert",
                        source_entity_id=approval.id,
                        source_entity_type="agentic_approval",
                        dedup_key=f"agentic_approval.pending:{approval.id}",
                        on_conflict_ignore=True,
                    )
                    await self.outbox_repo.record_event(
                        event_type="agentic_task.approval_required",
                        aggregate_type="agentic_task",
                        aggregate_id=task.id,
                        payload={"task_id": task.id, "approval_id": approval.id, "step_id": step.id},
                    )
                continue

            # Execute tool with bounded retry handling
            await self.repo.update_step(step_id=step.id, status="RUNNING")
            await self.repo.append_audit_log(
                task_id=task.id,
                step_id=step.id,
                actor_id=step.specialist_agent,
                actor_type="agent",
                event_type="step.started",
                previous_status="READY",
                new_status="RUNNING",
                message=f"Executing tool '{step.tool_name}' via {step.specialist_agent}.",
            )
            try:
                upstream_context = await self._build_step_execution_context(task=task, step=step)
                output = await asyncio.wait_for(
                    self._execute_step_tool(
                        task=task,
                        step=step,
                        steps_so_far=steps,
                        upstream_context=upstream_context,
                    ),
                    timeout=20.0,
                )
                val_res = validate_step_output(step.tool_name, output)
                if not val_res.valid:
                    raise ValueError(val_res.error_message or "Step output failed contract validation.")
                normalized_output = val_res.normalized_output
                await self.repo.update_step(
                    step_id=step.id,
                    status="COMPLETED",
                    output_payload=normalized_output,
                )
                await self.repo.append_audit_log(
                    task_id=task.id,
                    step_id=step.id,
                    actor_id=step.specialist_agent,
                    actor_type="agent",
                    event_type="step.completed",
                    previous_status="RUNNING",
                    new_status="COMPLETED",
                    message=f"Step '{step.title}' completed.",
                    metadata_json={
                        "tool": step.tool_name,
                        "has_gaps": bool(normalized_output.get("integration_gaps")),
                        "upstream_steps_used": [u.step_id for u in upstream_context.upstream_steps],
                    },
                )
            except Exception as exc:
                next_retry = step.retry_count + 1
                err_msg = str(exc)[:300]
                if next_retry <= task.max_retries:
                    await self.repo.update_step(
                        step_id=step.id,
                        status="READY",
                        error_message=err_msg,
                        retry_count=next_retry,
                    )
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=step.id,
                        actor_id="stage_orchestrator",
                        actor_type="orchestrator",
                        event_type="step.retry_scheduled",
                        previous_status="RUNNING",
                        new_status="READY",
                        message=f"Recoverable step error (attempt {next_retry}/{task.max_retries}): {err_msg}",
                    )
                else:
                    await self.repo.update_step(
                        step_id=step.id,
                        status="FAILED",
                        error_message=err_msg,
                        retry_count=next_retry,
                    )
                    await self.repo.append_audit_log(
                        task_id=task.id,
                        step_id=step.id,
                        actor_id="stage_orchestrator",
                        actor_type="orchestrator",
                        event_type="step.failed",
                        previous_status="RUNNING",
                        new_status="FAILED",
                        message=f"Step '{step.title}' failed after {next_retry} attempts: {err_msg}",
                    )

    # ------------------------------------------------------------------
    # Specialist Tool Execution (PostgreSQL + Reused ADK Tool Functions)
    # ------------------------------------------------------------------

    async def _build_step_execution_context(
        self,
        *,
        task: AgenticTaskRecord,
        step: AgenticStepRecord,
    ) -> StepExecutionContext:
        """Build durable, validated cross-step execution context from persisted PostgreSQL records."""
        persisted_steps = await self.repo.list_steps(task.id)
        dep_ids = set(step.depends_on_step_ids or [])
        city = str(step.input_payload.get("city") or _extract_city(task.objective) or "Chennai")

        upstream_refs: List[UpstreamStepReference] = []
        excluded_ids: List[str] = []

        selected_venue_id: Optional[str] = None
        selected_venue_name: Optional[str] = None
        selected_venue_capacity: Optional[int] = None
        discovered_performers: List[Dict[str, Any]] = []
        civic_case_id: Optional[str] = None
        civic_checklist_summary: List[str] = []
        verified_cause_titles: List[str] = []
        schedule_id: Optional[str] = None
        anchor_at: Optional[str] = None
        local_device_connected: Optional[bool] = None

        for st in persisted_steps:
            if st.task_id != task.id:
                continue
            if st.id not in dep_ids:
                continue
            if st.status != "COMPLETED" or st.output_payload is None:
                excluded_ids.append(st.id)
                continue
            val = validate_step_output(st.tool_name, st.output_payload, stamp_version=False)
            if not val.valid:
                excluded_ids.append(st.id)
                continue

            out = val.normalized_output
            upstream_refs.append(
                UpstreamStepReference(
                    step_id=st.id,
                    step_order=st.step_order,
                    title=st.title,
                    specialist_agent=st.specialist_agent,
                    tool_name=st.tool_name or "",
                    completed_at=st.completed_at,
                    output=out,
                )
            )

            if st.tool_name == "pg_discover_performers_and_venues":
                venues = out.get("venues") or []
                if isinstance(venues, list) and venues and isinstance(venues[0], dict):
                    top_v = venues[0]
                    if top_v.get("id"):
                        selected_venue_id = str(top_v["id"])
                    if top_v.get("name"):
                        selected_venue_name = str(top_v["name"])
                    cap = top_v.get("seated_capacity")
                    if isinstance(cap, int) and cap >= 0:
                        selected_venue_capacity = cap
                perfs = out.get("performers") or []
                if isinstance(perfs, list):
                    discovered_performers = [p for p in perfs if isinstance(p, dict)]

            elif st.tool_name == "civic_research_and_checklist":
                if out.get("civic_case_id"):
                    civic_case_id = str(out["civic_case_id"])
                cl = (out.get("checklist") or {}).get("checklist") or []
                if isinstance(cl, list):
                    civic_checklist_summary = [
                        str(item.get("step"))
                        for item in cl
                        if isinstance(item, dict) and item.get("step")
                    ]

            elif st.tool_name == "pg_evaluate_causes_and_allocation":
                causes = out.get("verified_causes") or []
                if isinstance(causes, list):
                    verified_cause_titles = [
                        str(c.get("title"))
                        for c in causes
                        if isinstance(c, dict) and c.get("title")
                    ]

            elif st.tool_name == "pg_build_and_sync_schedule":
                if out.get("schedule_id"):
                    schedule_id = str(out["schedule_id"])
                if out.get("anchor_at"):
                    anchor_at = str(out["anchor_at"])

            elif st.tool_name == "ucg_inspect_workspace":
                dev = out.get("device_status") or {}
                if isinstance(dev, dict) and "connected" in dev:
                    local_device_connected = bool(dev.get("connected"))

        raw_att = step.input_payload.get("expected_attendance")
        if raw_att is None:
            raw_att = (task.context_json or {}).get("expected_attendance")
        expected_attendance: Optional[int] = None
        if isinstance(raw_att, int) and not isinstance(raw_att, bool) and raw_att >= 1:
            expected_attendance = raw_att
        elif selected_venue_capacity is not None and selected_venue_capacity >= 1:
            expected_attendance = selected_venue_capacity

        return StepExecutionContext(
            task_id=task.id,
            user_id=task.user_id,
            step_id=step.id,
            step_order=step.step_order,
            city=city,
            upstream_steps=upstream_refs,
            excluded_dependency_ids=excluded_ids,
            selected_venue_id=selected_venue_id,
            selected_venue_name=selected_venue_name,
            selected_venue_capacity=selected_venue_capacity,
            discovered_performers=discovered_performers,
            expected_attendance=expected_attendance,
            civic_case_id=civic_case_id,
            civic_checklist_summary=civic_checklist_summary,
            verified_cause_titles=verified_cause_titles,
            schedule_id=schedule_id,
            anchor_at=anchor_at,
            local_device_connected=local_device_connected,
        )

    async def _execute_step_tool(
        self,
        *,
        task: AgenticTaskRecord,
        step: AgenticStepRecord,
        steps_so_far: List[AgenticStepRecord],
        upstream_context: Optional[StepExecutionContext] = None,
    ) -> Dict[str, Any]:
        if upstream_context is None:
            upstream_context = await self._build_step_execution_context(task=task, step=step)
        if step.specialist_agent not in _ALLOWED_AGENTS:
            raise HTTPException(
                status_code=400,
                detail=f"Unregistered specialist agent '{step.specialist_agent}'.",
            )
        requesting_user = await UserRepository(self.session).get_by_id(task.user_id)
        if requesting_user is None:
            raise PermissionError(f"Authenticated user '{task.user_id}' not found for specialist dispatch.")

        tool = step.tool_name
        city = upstream_context.city

        delegation_id = getattr(step, "delegation_id", None)
        executing_user = requesting_user
        target_user_id: Optional[str] = None
        auth_scope: tuple[str, ...] = ()

        if delegation_id:
            step_payload = step.input_payload or {}
            res_id = (
                step_payload.get("event_id")
                or step_payload.get("venue_id")
                or (task.context_json or {}).get("event_id")
                or (task.context_json or {}).get("venue_id")
            )
            dlg, target_user = await DelegationService(self.session).validate_and_resolve_delegation(
                delegation_id=delegation_id,
                requesting_user=requesting_user,
                specialist_agent=step.specialist_agent,
                tool_name=tool,
                resource_id=str(res_id) if res_id else None,
            )
            executing_user = target_user
            target_user_id = target_user.id
            auth_scope = tuple(dlg.permitted_actions_json)
        else:
            allowed_roles = _SPECIALIST_ALLOWED_ROLES.get(step.specialist_agent, frozenset())
            if requesting_user.role not in allowed_roles:
                raise PermissionError(
                    f"Role '{requesting_user.role}' is not authorized to invoke specialist '{step.specialist_agent}'."
                )

        if delegation_id and tool not in set(auth_scope):
            raise PermissionError(
                f"Forbidden: Tool '{tool}' is outside delegation '{delegation_id}' scope."
            )

        # Verify approval binding if an approval record exists for this step
        approval_ref: Optional[str] = None
        if hasattr(self.repo, "get_step_approval"):
            approval_lookup_uid = target_user_id or task.user_id
            matched_appr = await self.repo.get_step_approval(task_id=task.id, step_id=step.id)
            if matched_appr is not None and matched_appr.status == "APPROVED":
                if matched_appr.user_id != approval_lookup_uid:
                    raise PermissionError("Approved action principal mismatch.")
                if (
                    matched_appr.expires_at is not None
                    and matched_appr.expires_at <= datetime.now(timezone.utc)
                ):
                    raise PermissionError("Approval has expired.")
                if (matched_appr.proposed_payload or {}).get("_consumed") is True:
                    raise PermissionError("Approval has already been consumed.")
                if matched_appr.payload_digest:
                    actual_digest = compute_approval_payload_digest(dict(step.input_payload or {}))
                    if matched_appr.payload_digest != actual_digest:
                        raise PermissionError("Approved action payload tampered: digest mismatch.")
                bound_tool = (matched_appr.proposed_payload or {}).get("_bound_tool")
                bound_agent = (matched_appr.proposed_payload or {}).get("_bound_agent")
                bound_dlg = (matched_appr.proposed_payload or {}).get("_bound_delegation_id")
                if bound_tool and bound_tool != tool:
                    raise PermissionError("Approved action scope tampered: tool_name mismatch.")
                if bound_agent and bound_agent != step.specialist_agent:
                    raise PermissionError("Approved action scope tampered: specialist_agent mismatch.")
                if bound_dlg is not None and bound_dlg != delegation_id:
                    raise PermissionError("Approved action scope tampered: delegation_id mismatch.")
                approval_ref = matched_appr.id

        if getattr(step, "requires_approval", False) and not approval_ref:
            raise PermissionError(
                f"Forbidden: Step '{step.id}' ({tool}) requires an APPROVED persisted approval."
            )

        await self.repo.append_audit_log(
            task_id=task.id,
            step_id=step.id,
            approval_id=approval_ref,
            actor_id=executing_user.id,
            actor_type="principal",
            event_type="step.principal_authorized",
            message=f"Authorized {step.specialist_agent}.{tool} for executing principal {executing_user.id}.",
            metadata_json={
                "requesting_user_id": requesting_user.id,
                "executing_user_id": executing_user.id,
                "target_user_id": target_user_id,
                "specialist_agent": step.specialist_agent,
                "tool_name": tool,
                "delegation_id": delegation_id,
                "approval_reference": approval_ref,
                "authorization_decision": "ALLOW",
                "idempotency_key": task.idempotency_key,
            },
        )

        if tool in _SPECIALIST_TOOL_REGISTRY:
            spec = _SPECIALIST_TOOL_REGISTRY[tool]
            if spec.metadata.specialist_owner != step.specialist_agent:
                raise PermissionError(
                    f"Tool '{tool}' is owned by '{spec.metadata.specialist_owner}', not '{step.specialist_agent}'."
                )
            ctx = TrustedToolContext(
                session=self.session,
                current_user=executing_user,
                task_id=task.id,
                step_id=step.id,
                email_provider=self._email_provider,
                ucg_dispatcher=self._ucg_dispatcher,
                requesting_user_id=requesting_user.id,
                executing_user_id=executing_user.id,
                target_user_id=target_user_id,
                actor_role=executing_user.role,
                agent_name=step.specialist_agent,
                delegation_id=delegation_id,
                authorization_scope=auth_scope,
                approval_reference=approval_ref,
            )
            resp = await execute_specialist_tool(
                spec,
                trusted_ctx=ctx,
                raw_input=dict(step.input_payload or {}),
            )
            if not resp.success:
                raise RuntimeError(resp.error or f"Specialist tool '{tool}' failed.")
            return resp.data if isinstance(resp.data, dict) else {"result": resp.data}

        if tool == "pg_discover_performers_and_venues":
            expected_att = int(step.input_payload.get("expected_attendance") or 100)
            venues = await self.venues_repo.list_venues(city=city, is_published=True, limit=10)
            scored_venues = []
            for v in venues:
                score_val = 30
                if v.city.lower() == city.lower():
                    score_val += 25
                if v.availability_status == "open_slots":
                    score_val += 20
                if any("music" in c.lower() or "carnatic" in c.lower() for c in v.suitable_categories):
                    score_val += 10
                cap_fit = (v.seated_capacity or 0) >= expected_att
                if cap_fit:
                    score_val += 15
                scored_venues.append(
                    {
                        "id": v.id,
                        "name": v.name,
                        "city": v.city,
                        "neighborhood": v.neighborhood,
                        "seated_capacity": v.seated_capacity,
                        "capacity_fit": cap_fit,
                        "availability_status": v.availability_status,
                        "match_score": min(100, score_val),
                    }
                )
            scored_venues.sort(key=lambda item: item["match_score"], reverse=True)
            profiles = await self.profiles_repo.list_profiles(verified=True, limit=10)
            performers = [
                {"id": p.id, "name": p.name, "handle": p.handle, "art_form": p.art_form}
                for p in profiles
            ]
            gaps = []
            if not scored_venues:
                gaps.append(f"No published venues found in PostgreSQL registry for '{city}'.")
            elif not any(v["capacity_fit"] for v in scored_venues):
                gaps.append(
                    f"No published venue in '{city}' meets seated capacity >= {expected_att}; organiser confirmation needed."
                )
            if not performers:
                gaps.append("No verified performer profiles found in PostgreSQL registry.")
            return {
                "city": city,
                "venues_found": len(scored_venues),
                "venues": scored_venues,
                "performers_found": len(performers),
                "performers": performers,
                "integration_gaps": gaps,
            }

        if tool == "civic_research_and_checklist":
            v_type = str(step.input_payload.get("venue_type") or "Acoustic Hall")
            missing_fields: List[str] = []
            resolved_venue_name = upstream_context.selected_venue_name or (
                str(step.input_payload["venue_name"]) if step.input_payload.get("venue_name") else None
            )
            if not resolved_venue_name:
                missing_fields.append("selected_venue_name")
            checklist_venue_label = resolved_venue_name or "Unspecified Venue (Organiser Confirmation Required)"

            resolved_audience = upstream_context.expected_attendance
            if resolved_audience is None:
                missing_fields.append("expected_attendance")
            checklist_audience = resolved_audience if resolved_audience is not None else 0

            classification = classify_venue(venue_type=v_type, is_public_space=False)
            rag = retrieve_civic_guidance_rag(
                query=f"{city} fundraising performance sound curfew and municipal permissions",
                city=city,
                max_evidence_items=3,
            )
            checklist = generate_permission_checklist(
                venue_name=checklist_venue_label,
                venue_type=v_type,
                expected_audience=checklist_audience,
                uses_amplified_sound=True,
            )
            civic_case_id: Optional[str] = None
            from app.services.pg_civic_permission_service import CivicPermissionService
            civic_svc = CivicPermissionService(self.session, email_provider=self._email_provider)
            c_case = await civic_svc.create_case_from_assessment(
                current_user=executing_user,
                event_id=task.context_json.get("event_id"),
                task_id=task.id,
                city=city,
                venue_type=v_type,
                authority_email=task.context_json.get("civic_authority_email"),
                title=task.title,
                idempotency_key=f"task_civic:{task.id}",
            )
            civic_case_id = c_case.id
            return {
                "civic_case_id": civic_case_id,
                "classification": classification,
                "rag_evidence": rag,
                "checklist": checklist,
                "resolved_venue_name": resolved_venue_name,
                "resolved_expected_audience": resolved_audience,
                "missing_upstream_fields": missing_fields,
                "disclaimer": "Corpus guidance is demonstration-only; authority clearance requires human submission.",
            }

        if tool == "pg_evaluate_causes_and_allocation":
            keyword = str(step.input_payload.get("keyword") or "").strip().lower()
            causes = await self.causes_repo.list_causes(
                status="active", organizer_verified=True, limit=25
            )
            matched = [
                c
                for c in causes
                if not keyword
                or keyword in c.title.lower()
                or keyword in c.focus_area.lower()
                or keyword in c.description.lower()
            ]
            target_causes = matched or causes
            expected_att = upstream_context.expected_attendance or int(step.input_payload.get("expected_attendance") or 100)
            projected_gross = f"{expected_att * 500}.00"
            m1_sample = PostgresFinancialWorkflowService.preview_model1_allocation(
                gross_amount=projected_gross,
            )
            m3_sample = {
                "event_model": "model_3_cause_driven",
                "gross_amount": projected_gross,
                "cause_share": projected_gross,
                "performer_share": "0.00",
                "venue_share": "0.00",
                "platform_fee": "0.00",
                "settlement_executed": False,
            }
            gaps = []
            if not matched:
                gaps.append(
                    "No active verified cause specifically matching keyword "
                    f"'{keyword}' found in PostgreSQL; showing available verified causes."
                    if keyword
                    else "No active verified causes found in PostgreSQL."
                )
            return {
                "verified_causes": [
                    {
                        "id": c.id,
                        "title": c.title,
                        "focus_area": c.focus_area,
                        "target_amount": float(c.target_amount),
                        "current_amount": float(c.current_amount),
                    }
                    for c in target_causes
                ],
                "model_1_allocation_sample": m1_sample,
                "model_3_allocation_sample": m3_sample,
                "integration_gaps": gaps,
            }

        if tool == "pg_schedule_reminders":
            base_date = datetime.now(timezone.utc) + timedelta(days=14)
            reminder_specs = [
                (
                    f"Civic permission & sound curfew review ({city})",
                    "civic_deadline",
                    (base_date - timedelta(days=7)).strftime("%Y-%m-%d"),
                    f"agentic:{task.id}:civic_deadline",
                ),
                (
                    f"Performer & venue confirmation deadline ({city})",
                    "request_deadline",
                    (base_date - timedelta(days=4)).strftime("%Y-%m-%d"),
                    f"agentic:{task.id}:request_deadline",
                ),
                (
                    f"Fundraising checklist final readiness check ({city})",
                    "campaign_milestone",
                    (base_date - timedelta(days=1)).strftime("%Y-%m-%d"),
                    f"agentic:{task.id}:readiness_check",
                ),
            ]
            created_ids: List[str] = []
            for r_title, r_cat, r_date, d_key in reminder_specs:
                rem = await self.reminders_repo.create_reminder(
                    user_id=executing_user.id,
                    title=r_title,
                    category=r_cat,  # type: ignore[arg-type]
                    target_date=r_date,
                    venue=city,
                    dedup_key=d_key,
                    metadata_json={"agentic_task_id": task.id},
                    on_conflict_ignore=True,
                )
                if rem is not None:
                    created_ids.append(rem.id)
            return {
                "reminders_created": len(created_ids),
                "reminder_ids": created_ids,
                "checklist_items": [
                    "Confirm venue availability and acoustic specifications",
                    "Confirm verified child welfare cause linkage",
                    "Review CivicAssist permission checklist and draft letter",
                    "Obtain user approval before any external outreach or submission",
                ],
            }

        if tool == "pg_build_and_sync_schedule":
            sched_svc = AutonomousSchedulingService(
                self.session, ucg_dispatcher=self._ucg_dispatcher
            )
            tz_name = str(task.context_json.get("timezone") or "Asia/Kolkata")
            sched, items = await sched_svc.create_schedule_from_objective(
                current_user=executing_user,
                objective=task.objective,
                instructions=task.instructions or "",
                task_id=task.id,
                step_id=step.id,
                timezone_name=tz_name,
                city=city,
                explicit_anchor_iso=task.context_json.get("anchor_iso"),
                allow_outside_working_hours=bool(task.context_json.get("allow_outside_working_hours", False)),
            )
            return {
                "schedule_id": sched.id,
                "status": sched.status,
                "timezone": sched.timezone,
                "anchor_at": sched.anchor_at.isoformat(),
                "clarification_question": sched.clarification_question,
                "items_count": len(items),
                "items": [
                    {
                        "id": it.id,
                        "title": it.title,
                        "item_type": it.item_type,
                        "scheduled_at": it.scheduled_at.isoformat(),
                        "sync_status": it.sync_status,
                        "target_adapter": it.target_adapter,
                        "conflict_detected": it.conflict_detected,
                    }
                    for it in items
                ],
                "integration_status": sched_svc.get_integration_status(executing_user.id),
            }

        if tool == "pg_sync_external_schedule":
            sched_svc = AutonomousSchedulingService(
                self.session, ucg_dispatcher=self._ucg_dispatcher
            )
            schedules = await sched_svc.sched_repo.list_schedules_for_user(
                user_id=executing_user.id, task_id=task.id
            )
            synced_results = []
            for sched in schedules:
                items = await sched_svc.sched_repo.list_items(sched.id)
                for it in items:
                    if it.target_adapter in ("calendar", "reminders", "both") and it.sync_status != "CANCELLED":
                        res_item = await sched_svc.sync_schedule_item(
                            item_id=it.id,
                            current_user=executing_user,
                            auto_approve_for_authorized_step=True,
                        )
                        synced_results.append(
                            {
                                "item_id": res_item.id,
                                "title": res_item.title,
                                "sync_status": res_item.sync_status,
                                "external_calendar_id": res_item.external_calendar_id,
                                "external_reminder_id": res_item.external_reminder_id,
                                "last_error": res_item.last_error,
                            }
                        )
            if approval_ref and hasattr(self.repo, "consume_approval"):
                consumed = await self.repo.consume_approval(
                    approval_id=approval_ref,
                    step_id=step.id,
                    bound_tool=tool,
                )
                if consumed is None:
                    raise RuntimeError("Approval already consumed or expired.")
            return {
                "synced_items": len([r for r in synced_results if r["sync_status"] == "SYNCED"]),
                "failed_items": len([r for r in synced_results if r["sync_status"] == "FAILED"]),
                "results": synced_results,
            }

        if tool == "pg_prepare_communications_drafts":
            comms = AutonomousCommsService(self.session, provider=self._email_provider)
            contacts = await comms.discover_verified_contacts(user_id=executing_user.id, city=city)
            venue_context_line = (
                f"\nTarget Venue: {upstream_context.selected_venue_name}"
                if upstream_context.selected_venue_name
                else ""
            )
            civic_ref_line = (
                f"\nCivic Case Reference: {upstream_context.civic_case_id}"
                if upstream_context.civic_case_id
                else ""
            )
            drafts = []
            for idx, c in enumerate(contacts[:3], start=1):
                draft = await comms.prepare_draft(
                    current_user=executing_user,
                    recipient_type=c.contact_type,
                    recipient_name=c.name,
                    recipient_email=c.email,
                    subject=f"STAGE Collaboration & Event Enquiry ({city}) — {c.name}",
                    body_text=(
                        f"Hello {c.name},\n\n"
                        f"We are organising a verified STAGE social-impact event in {city}: {task.objective[:180]}."
                        f"{venue_context_line}\n"
                        "Please let us know your availability and requirements.\n\nWarm regards,\nSTAGE Organiser"
                    ),
                    task_id=task.id,
                    step_id=step.id,
                    action_category="external_email_send",
                    idempotency_key=f"{task.id}:draft:{c.id}:{idx}",
                )
                drafts.append({"id": draft.id, "recipient": c.name, "email": c.email, "status": draft.status})

            civic_draft = await comms.prepare_draft(
                current_user=executing_user,
                recipient_type="civic_authority",
                recipient_name=f"{city} Municipal Cultural & Police Permission Cell",
                recipient_email=task.context_json.get("civic_authority_email"),
                subject=f"Permission Enquiry: Cultural Fundraising Event in {city}",
                body_text=(
                    f"Respected Sir/Madam,\n\nWe are planning a cultural fundraising event in {city}."
                    f"{venue_context_line}{civic_ref_line}\n"
                    "Kindly advise on the formal sound & venue permission enquiry requirements.\n\n"
                    "Note: This is an enquiry draft; formal submission requires organiser review."
                ),
                task_id=task.id,
                step_id=step.id,
                action_category="civic_authority_correspondence",
                idempotency_key=f"{task.id}:draft:civic",
            )
            drafts.append(
                {
                    "id": civic_draft.id,
                    "recipient": civic_draft.recipient_name,
                    "email": civic_draft.recipient_email,
                    "status": civic_draft.status,
                }
            )
            return {
                "contacts_discovered": len(contacts),
                "drafts_prepared": len(drafts),
                "drafts": drafts,
            }

        if tool == "pg_dispatch_approved_communications":
            comms = AutonomousCommsService(self.session, provider=self._email_provider)
            msgs = await comms.comms_repo.list_messages_for_user(
                user_id=executing_user.id, task_id=task.id
            )
            dispatched = []
            skipped_unapproved = 0
            for m in msgs:
                if m.direction == "OUTBOUND" and m.status == "APPROVED":
                    res_m = await comms.dispatch_message(
                        message_id=m.id,
                        current_user=executing_user,
                        auto_approved_by_step=False,
                    )
                    dispatched.append(
                        {
                            "message_id": res_m.id,
                            "status": res_m.status,
                            "provider_message_id": res_m.provider_message_id,
                            "last_error": res_m.last_error,
                        }
                    )
                elif m.direction == "OUTBOUND" and m.status in ("AWAITING_APPROVAL", "DRAFTED"):
                    skipped_unapproved += 1
            if approval_ref and hasattr(self.repo, "consume_approval"):
                consumed = await self.repo.consume_approval(
                    approval_id=approval_ref,
                    step_id=step.id,
                    bound_tool=tool,
                )
                if consumed is None:
                    raise RuntimeError("Approval already consumed or expired.")
            return {
                "dispatched_count": len([d for d in dispatched if d["status"] == "SENT"]),
                "failed_count": len([d for d in dispatched if d["status"] == "FAILED"]),
                "skipped_unapproved_count": skipped_unapproved,
                "results": dispatched,
            }

        if tool == "draft_outreach_and_submissions":
            missing_fields: List[str] = []
            resolved_venue_name = upstream_context.selected_venue_name or (
                str(step.input_payload["venue_name"]) if step.input_payload.get("venue_name") else None
            )
            if not resolved_venue_name:
                missing_fields.append("selected_venue_name")
            resolved_audience = upstream_context.expected_attendance
            if resolved_audience is None:
                missing_fields.append("expected_attendance")
            draft = draft_permission_letter(
                applicant_name="Authenticated Organiser",
                event_title=task.title,
                venue_name=resolved_venue_name or "Unspecified Venue (Organiser Confirmation Required)",
                event_date=(datetime.now(timezone.utc) + timedelta(days=21)).strftime("%Y-%m-%d"),
                expected_audience=resolved_audience if resolved_audience is not None else 0,
                art_form="Music",
            )
            return {
                "draft_status": "DRAFT_APPROVED_FOR_MANUAL_DISPATCH",
                "letter_draft": draft,
                "resolved_venue_name": resolved_venue_name,
                "resolved_expected_audience": resolved_audience,
                "missing_upstream_fields": missing_fields,
                "integration_gaps": [
                    "External email/municipal submission gateway is not connected; "
                    "draft prepared for manual review and dispatch."
                ],
            }

        if tool == "ucg_inspect_workspace":
            from app.agents.local_operator.tools import inspect_local_device

            dev = await inspect_local_device(user_id=executing_user.id)
            return {"device_status": dev}

        raise ValueError(f"Unsupported or unregistered tool '{tool}'.")

    async def _synthesize_completion_summary(
        self,
        task: AgenticTaskRecord,
        steps: List[AgenticStepRecord],
    ) -> str:
        completed = sum(1 for s in steps if s.status == "COMPLETED")
        skipped = sum(1 for s in steps if s.status == "SKIPPED")
        return (
            f"Completed {completed}/{len(steps)} planned steps"
            + (f" ({skipped} skipped by user decision)" if skipped else "")
            + f" using mode '{task.execution_mode}'."
        )

    # ------------------------------------------------------------------
    # Control Operations: Pause, Resume, Cancel, Approval Decision
    # ------------------------------------------------------------------

    async def pause_task(self, *, task_id: str, current_user: UserRecord) -> AgenticTaskRecord:
        task = await self.repo.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Agentic task not found.")
        if current_user.role != "admin" and task.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this task.")
        if task.status == "PAUSED":
            return task
        try:
            updated = await self.repo.transition_task(task_id=task_id, new_status="PAUSED")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await self.repo.append_audit_log(
            task_id=task_id,
            actor_id=current_user.id,
            actor_type="user",
            event_type="task.paused",
            previous_status=task.status,
            new_status="PAUSED",
            message="Task paused by user.",
        )
        return updated

    async def resume_task(self, *, task_id: str, current_user: UserRecord) -> AgenticTaskRecord:
        task = await self.repo.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Agentic task not found.")
        if current_user.role != "admin" and task.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this task.")
        if task.status != "PAUSED":
            raise HTTPException(status_code=400, detail=f"Cannot resume task in '{task.status}' status.")
        updated = await self.repo.transition_task(task_id=task_id, new_status="READY")
        await self.repo.append_audit_log(
            task_id=task_id,
            actor_id=current_user.id,
            actor_type="user",
            event_type="task.resumed",
            previous_status="PAUSED",
            new_status="READY",
            message="Task resumed by user.",
        )
        lease_worker = f"resume:{current_user.id}:{task_id}:{uuid.uuid4().hex[:8]}"
        claimed = await self.repo.claim_runnable_task(
            worker_id=lease_worker,
            lease_seconds=60,
            task_id=task_id,
        )
        if claimed is None:
            return updated
        return await self.run_task_cycle(
            task_id=task_id,
            actor_id=current_user.id,
            worker_id=lease_worker,
            lease_seconds=60,
        )

    async def cancel_task(self, *, task_id: str, current_user: UserRecord) -> AgenticTaskRecord:
        task = await self.repo.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Agentic task not found.")
        if current_user.role != "admin" and task.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this task.")
        if task.status == "CANCELLED":
            return task
        try:
            updated = await self.repo.transition_task(task_id=task_id, new_status="CANCELLED")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        for st in await self.repo.list_steps(task_id):
            if st.status in ("PENDING", "READY", "AWAITING_APPROVAL"):
                await self.repo.update_step(step_id=st.id, status="CANCELLED")
        await self.repo.append_audit_log(
            task_id=task_id,
            actor_id=current_user.id,
            actor_type="user",
            event_type="task.cancelled",
            previous_status=task.status,
            new_status="CANCELLED",
            message="Task cancelled by user.",
        )
        return updated

    async def decide_approval(
        self,
        *,
        approval_id: str,
        approved: bool,
        decision_note: Optional[str],
        current_user: UserRecord,
    ) -> tuple[AgenticApprovalRecord, AgenticTaskRecord]:
        approval = await self.repo.get_approval(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="Approval request not found.")
        if current_user.role != "admin" and approval.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this approval request.")
        if approval.expires_at is not None and approval.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="Approval request has expired.")
        if approval.status != "PENDING":
            raise HTTPException(status_code=409, detail=f"Approval was already decided ({approval.status}).")

        target_status = "APPROVED" if approved else "REJECTED"
        decided = await self.repo.decide_approval(
            approval_id=approval_id,
            status=target_status,
            decided_by=current_user.id,
            decision_note=decision_note,
        )
        if decided is None:
            raise HTTPException(status_code=409, detail="Approval was already decided.")

        # Propagate explicit approval/rejection to linked communication draft if present
        linked_msg_id = (approval.proposed_payload or {}).get("message_id")
        if linked_msg_id:
            from app.repositories.agentic_comms import AgenticCommsRepository
            comms_repo = AgenticCommsRepository(self.session)
            await comms_repo.update_message(
                message_id=str(linked_msg_id),
                status="APPROVED" if approved else "REJECTED",
            )
            # Draft approvals belong to the draft-preparation step, which is already
            # completed; do not reset it to READY/SKIPPED. If the dispatch step has
            # already completed (e.g. user approved dispatch before this draft),
            # dispatch only this newly-approved message now.
            if approved:
                steps_for_task = await self.repo.list_steps(approval.task_id)
                dispatch_done = any(
                    st.tool_name == "pg_dispatch_approved_communications" and st.status == "COMPLETED"
                    for st in steps_for_task
                )
                if dispatch_done:
                    user_rec = await UserRepository(self.session).get_by_id(approval.user_id)
                    if user_rec is not None:
                        comms = AutonomousCommsService(self.session, provider=self._email_provider)
                        await comms.dispatch_message(
                            message_id=str(linked_msg_id),
                            current_user=user_rec,
                            auto_approved_by_step=False,
                        )
        else:
            await self.repo.update_step(
                step_id=approval.step_id,
                status="READY" if approved else "SKIPPED",
                output_payload=None if approved else {"decision": "rejected_by_user", "note": decision_note},
            )
        await self.repo.append_audit_log(
            task_id=approval.task_id,
            step_id=approval.step_id,
            approval_id=approval_id,
            actor_id=current_user.id,
            actor_type="user",
            event_type=f"approval.{target_status.lower()}",
            previous_status="PENDING",
            new_status=target_status,
            message=decision_note or f"Approval {target_status.lower()} by user.",
        )

        task = await self.repo.get_task(approval.task_id)
        assert task is not None
        if task.status == "AWAITING_APPROVAL":
            task = await self.repo.transition_task(task_id=task.id, new_status="READY")
        lease_worker = f"approval:{current_user.id}:{approval.id}"
        claimed = await self.repo.claim_runnable_task(
            worker_id=lease_worker,
            lease_seconds=60,
            task_id=task.id,
        )
        if claimed is not None:
            try:
                task = await self.run_task_cycle(
                    task_id=task.id,
                    actor_id=current_user.id,
                    worker_id=lease_worker,
                    lease_seconds=60,
                )
            finally:
                await self.repo.release_lease(task_id=task.id, worker_id=lease_worker)
        return decided, task


class PgAgenticWorker:
    """Durable PostgreSQL-backed background worker with lease claiming & crash recovery."""

    def __init__(
        self,
        *,
        worker_id: Optional[str] = None,
        lease_seconds: int = 45,
        poll_interval_seconds: float = 1.5,
    ) -> None:
        self.worker_id = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.lease_seconds = lease_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None
        self._wake_event: Optional[asyncio.Event] = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake_event = asyncio.Event()
        await self.recover_abandoned_tasks()
        self._task = asyncio.create_task(self._loop(), name=f"pg_agentic_worker:{self.worker_id}")
        logger.info("PgAgenticWorker '%s' started.", self.worker_id)

    async def stop(self) -> None:
        self._running = False
        if self._wake_event is not None:
            self._wake_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("PgAgenticWorker '%s' stopped.", self.worker_id)

    def wake(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    async def recover_abandoned_tasks(self) -> int:
        """Reclaim expired leases on startup/recovery without duplicating completed steps."""
        factory = get_session_factory()
        if factory is None:
            return 0
        try:
            async with factory() as session:
                repo = AgenticRepository(session)
                reclaimed = await repo.reclaim_expired_leases()
                for row in reclaimed:
                    await repo.append_audit_log(
                        task_id=row["id"],
                        actor_id=self.worker_id,
                        actor_type="orchestrator",
                        event_type="lease.reclaimed",
                        previous_status=row["status"],
                        new_status=row["status"],
                        message=f"Reclaimed expired lease from '{row.get('previous_worker')}' for recovery.",
                    )
                await session.commit()
                if reclaimed:
                    self.wake()
                return len(reclaimed)
        except Exception as exc:
            logger.warning("Agentic startup lease recovery error: %s", exc)
            return 0

    async def process_once(
        self,
        *,
        worker_id: Optional[str] = None,
        task_id: Optional[str] = None,
        lease_seconds: Optional[int] = None,
    ) -> Optional[str]:
        """Claim one eligible task using FOR UPDATE SKIP LOCKED and advance its execution."""
        factory = get_session_factory()
        if factory is None:
            return None
        wid = worker_id or self.worker_id
        lsec = lease_seconds or self.lease_seconds

        claimed: Optional[AgenticTaskRecord] = None
        async with factory() as claim_session:
            repo = AgenticRepository(claim_session)
            claimed = await repo.claim_runnable_task(
                worker_id=wid, lease_seconds=lsec, task_id=task_id
            )
            await claim_session.commit()

        if claimed is None:
            return None

        try:
            async with factory() as exec_session:
                svc = AgenticOrchestratorService(exec_session)
                await svc.run_task_cycle(
                    task_id=claimed.id,
                    actor_id=wid,
                    worker_id=wid,
                    lease_seconds=lsec,
                )
                await exec_session.commit()
        except LeaseLostError as exc:
            logger.warning("Worker '%s' lost lease for task '%s'; aborting without state overwrite: %s", wid, claimed.id, exc)
        except Exception as exc:
            logger.warning("Worker '%s' failed executing task '%s': %s", wid, claimed.id, exc)
            try:
                async with factory() as err_session:
                    repo = AgenticRepository(err_session)
                    t = await repo.get_task(claimed.id)
                    if t is not None and t.status in ("PLANNING", "READY", "RUNNING", "VERIFYING"):
                        next_retry = t.retry_count + 1
                        if next_retry <= t.max_retries:
                            await repo.transition_task(
                                task_id=t.id,
                                new_status="READY",
                                retry_count=next_retry,
                                error_message=str(exc)[:300],
                                expected_worker_id=wid,
                            )
                        else:
                            await repo.transition_task(
                                task_id=t.id,
                                new_status="FAILED",
                                retry_count=next_retry,
                                error_message=str(exc)[:300],
                                expected_worker_id=wid,
                            )
                    await repo.release_lease(task_id=claimed.id, worker_id=wid)
                    await err_session.commit()
            except Exception as inner_exc:
                logger.warning("Failed to record worker error for task '%s': %s", claimed.id, inner_exc)
        return claimed.id

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.recover_abandoned_tasks()
                processed = await self.process_once()
                if processed:
                    continue
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("PgAgenticWorker loop error: %s", exc)

            if self._wake_event is None:
                await asyncio.sleep(self.poll_interval_seconds)
            else:
                self._wake_event.clear()
                try:
                    await asyncio.wait_for(
                        self._wake_event.wait(), timeout=self.poll_interval_seconds
                    )
                except asyncio.TimeoutError:
                    pass


pg_agentic_worker = PgAgenticWorker()


async def dispatch_task_background(task_id: str) -> None:
    """Wake the durable PostgreSQL worker and process the task if unclaimed."""
    pg_agentic_worker.wake()
    await pg_agentic_worker.process_once(task_id=task_id)
