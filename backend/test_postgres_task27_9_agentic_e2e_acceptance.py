"""Task 27.9 — Agentic End-to-End Workflow Acceptance Test.

Exercises the PostgreSQL-backed AgenticOrchestratorService with mocked ADK Runner
planning and mocked external providers across all 7 specialist agents, verifying:
- Persistent objective, plan, steps, approvals, and audit logs
- Dependency ordering and idempotent task creation
- Role-specialist authorization and tool-ownership validation
- Approval-gated consequential actions (no real emails, bookings, payments, civic submissions, or UCG writes)
- Failure propagation, crash recovery, and replay safety
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.causes import CausesRepository
from app.repositories.events import EventsRepository
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService

OBJECTIVE_TEXT = (
    "Plan a Model 1 fundraising performance event for a registered cause at a suitable venue, "
    "identify a suitable performer, verify the relevant civic requirements, check venue availability "
    "and preparation requirements, coordinate the performer application, calculate the financial "
    "allocation, prepare communications and prepare local productivity actions."
)


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


class _FakeSessionSvc:
    async def create_session(self, **kwargs: Any) -> None:
        return None


def _make_runner_factory(plan_payload: List[Dict[str, Any]]):
    def _factory():
        class _FakeRunner:
            async def run_async(self, **kwargs: Any):
                yield SimpleNamespace(
                    author="stage_orchestrator",
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(function_call=None, text=json.dumps(plan_payload))]
                    ),
                )

        return _FakeRunner(), _FakeSessionSvc(), "stage_e2e_test"

    return _factory


@pytest.mark.asyncio
async def test_task27_9_agentic_e2e_acceptance_workflow(monkeypatch) -> None:
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.9 E2E acceptance test.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    uid_org = f"usr-279-org-{suffix}"
    uid_other_org = f"usr-279-oth-{suffix}"
    uid_prov = f"usr-279-prv-{suffix}"
    uid_perf = f"usr-279-prf-{suffix}"
    vid = f"ven-279-{suffix}"
    pid = f"perf-279-{suffix}"
    cid = f"cau-279-{suffix}"
    eid = f"evt-279-{suffix}"
    created_task_ids: List[str] = []

    start_utc = (datetime.now(timezone.utc) + timedelta(days=20)).replace(hour=13, minute=0, second=0, microsecond=0)
    end_utc = start_utc + timedelta(hours=3)

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            org = await users_repo.create(
                user_id=uid_org,
                name="Organiser 27.9",
                email=f"{uid_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_org,
            )
            other_org = await users_repo.create(
                user_id=uid_other_org,
                name="Other Organiser 27.9",
                email=f"{uid_other_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_other_org,
            )
            prov = await users_repo.create(
                user_id=uid_prov,
                name="Provider 27.9",
                email=f"{uid_prov}@example.com",
                password_hash="x",
                role="provider",
                username=uid_prov,
            )
            perf = await users_repo.create(
                user_id=uid_perf,
                name="Performer 27.9",
                email=f"{uid_perf}@example.com",
                password_hash="x",
                role="performer",
                username=uid_perf,
            )

            await StageVenuesRepository(session).create_venue(
                venue_id=vid,
                name="Kalakshetra Acoustic Hall",
                venue_type="Acoustic Hall",
                address="12 Cultural Ave",
                neighborhood="Adyar",
                city="Chennai",
                seated_capacity=240,
                standing_capacity=300,
                formatted_capacity="240 seated",
                suitable_categories=["Classical Music", "Carnatic"],
                amenities=["PA System", "Acoustic Panels"],
                availability_notice="Open",
                host_name="Provider 27.9",
                host_role="Host",
                host_policy="Approval required",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                provider_id=prov.id,
                is_published=True,
                status="published",
            )

            await PerformerProfilesRepository(session).create_profile(
                profile_id=pid,
                user_id=perf.id,
                name="Meera Krishnan Ensemble",
                handle=f"meera_{suffix}",
                art_form="Classical Music",
                bio="Verified Carnatic vocal & violin ensemble.",
                verified=True,
            )

            await CausesRepository(session).create_cause(
                cause_id=cid,
                title="Youth Classical Arts Scholarship",
                tagline="Empowering young classical artists",
                focus_area="Arts Education",
                description="Supports music scholarships for underserved students.",
                target_amount=100000.0,
                current_amount=15000.0,
                organizer_id=org.id,
                organizer_name=org.name,
                organizer_type="NGO",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                organizer_verified=True,
                status="active",
            )

            await EventsRepository(session).create_event(
                event_id=eid,
                title="Chennai Open Talent & Fundraising Showcase",
                performer_name="Open Talent Call",
                performer_handle=f"open_{suffix}",
                art_form="Classical Music",
                sub_genre="Carnatic",
                date=start_utc.strftime("%Y-%m-%d"),
                time_str="18:30",
                date_time_iso=start_utc.isoformat(),
                venue_id=vid,
                venue_name="Kalakshetra Acoustic Hall",
                neighborhood="Adyar",
                city="Chennai",
                total_seats=240,
                price_label="Free RSVP",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Open talent showcase for Chennai musicians.",
                event_model="model_2_open_talent",
                ticketing_type="free_rsvp",
                organiser_id=org.id,
                cause_id=cid,
                cause_percentage=0,
                status="scheduled",
            )

            # ------------------------------------------------------------------
            # 1. Organiser E2E Workflow via AgenticOrchestratorService
            #    Exercises 6 organiser-authorized specialists in dependency order;
            #    consequential actions remain approval-gated.
            # ------------------------------------------------------------------
            org_plan = [
                {
                    "key": "sm_venues",
                    "title": "StageMatch: Discover suitable venues",
                    "description": "Search Chennai venues for 180 guests.",
                    "specialist_agent": "stage_match",
                    "action_category": "discovery_read",
                    "tool_name": "pg_search_venues",
                    "depends_on_keys": [],
                    "input_payload": {"city": "Chennai", "min_capacity": 150},
                },
                {
                    "key": "sm_performers",
                    "title": "StageMatch: Identify suitable performer",
                    "description": "Search verified performers for Classical Music.",
                    "specialist_agent": "stage_match",
                    "action_category": "discovery_read",
                    "tool_name": "pg_search_performers",
                    "depends_on_keys": ["sm_venues"],
                    "input_payload": {"art_form": "Classical Music"},
                },
                {
                    "key": "prov_avail",
                    "title": "StageProviderOps: Check venue availability",
                    "description": "Check slot availability and buffers for selected venue.",
                    "specialist_agent": "stage_provider_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_check_venue_availability",
                    "depends_on_keys": ["sm_venues"],
                    "input_payload": {
                        "venue_id": vid,
                        "start_utc": start_utc.isoformat(),
                        "end_utc": end_utc.isoformat(),
                        "expected_attendance": 180,
                        "event_category": "Classical Music",
                    },
                },
                {
                    "key": "civic_rag",
                    "title": "CivicAssist: Verify civic requirements & create case",
                    "description": "Retrieve RAG guidance and open non-submitted civic case.",
                    "specialist_agent": "civic_assist",
                    "action_category": "compliance_research",
                    "tool_name": "pg_prepare_civic_checklist_and_case",
                    "depends_on_keys": ["sm_venues"],
                    "input_payload": {
                        "city": "Chennai",
                        "venue_name": "Kalakshetra Acoustic Hall",
                        "venue_type": "Acoustic Hall",
                        "expected_attendance": 180,
                        "uses_amplified_sound": True,
                    },
                },
                {
                    "key": "impact_alloc",
                    "title": "ImpactFlow: Calculate Model 1 financial allocation",
                    "description": "Compute deterministic 70/15/15 Decimal split.",
                    "specialist_agent": "impact_flow",
                    "action_category": "impact_analysis",
                    "tool_name": "pg_calculate_proposed_allocation",
                    "depends_on_keys": ["sm_venues"],
                    "input_payload": {
                        "event_model": "model_1_commercial",
                        "gross_amount": "1000.00",
                    },
                },
                {
                    "key": "local_sched",
                    "title": "LocalOperator: Prepare local productivity preview",
                    "description": "Propose schedule preview without dispatching to macOS.",
                    "specialist_agent": "local_operator",
                    "action_category": "external_calendar_write",
                    "tool_name": "pg_propose_schedule_or_sync_preview",
                    "depends_on_keys": ["prov_avail"],
                    "input_payload": {
                        "objective": OBJECTIVE_TEXT,
                        "city": "Chennai",
                        "timezone_name": "Asia/Kolkata",
                    },
                },
                {
                    "key": "comms_draft",
                    "title": "Communications: Prepare venue/host outreach draft",
                    "description": "Prepare approval-gated draft without sending email.",
                    "specialist_agent": "communications",
                    "action_category": "external_email_send",
                    "tool_name": "pg_prepare_message_draft",
                    "depends_on_keys": ["prov_avail"],
                    "input_payload": {
                        "recipient_type": "venue",
                        "recipient_name": "Provider 27.9",
                        "recipient_email": f"{uid_prov}@example.com",
                        "subject": "Model 1 Fundraising Hold Inquiry",
                        "body_text": "Requesting availability confirmation for Kalakshetra Acoustic Hall.",
                    },
                },
                {
                    "key": "civic_submit",
                    "title": "CivicAssist: Submit civic permission case (approval-gated)",
                    "description": "Requires explicit approval; must not transmit automatically.",
                    "specialist_agent": "civic_assist",
                    "action_category": "civic_authority_correspondence",
                    "tool_name": "pg_submit_civic_permission_case",
                    "depends_on_keys": ["civic_rag"],
                    "input_payload": {"case_id": "case-placeholder", "channel_type": "manual"},
                },
            ]

            orch_org = AgenticOrchestratorService(
                session,
                adk_runner_factory=_make_runner_factory(org_plan),
            )
            task_org, steps_org = await orch_org.create_and_plan_task(
                current_user=org,
                objective=OBJECTIVE_TEXT,
                idempotency_key=f"idem-279-{suffix}",
            )
            created_task_ids.append(task_org.id)
            assert task_org.objective == OBJECTIVE_TEXT
            assert len(steps_org) == 8

            # Idempotency: re-submitting same idempotency_key creates zero duplicates
            task_org_dup, steps_org_dup = await orch_org.create_and_plan_task(
                current_user=org,
                objective=OBJECTIVE_TEXT,
                idempotency_key=f"idem-279-{suffix}",
            )
            assert task_org_dup.id == task_org.id
            assert len(steps_org_dup) == 8

            # Execute organiser workflow cycle
            paused_org = await orch_org.run_task_cycle(task_id=task_org.id)
            assert paused_org.status == "AWAITING_APPROVAL"

            steps_after = await orch_org.repo.list_steps(task_org.id)
            by_title = {s.title: s for s in steps_after}

            # Steps 1-5 completed deterministically in dependency order
            assert by_title["StageMatch: Discover suitable venues"].status == "COMPLETED"
            assert any(v["id"] == vid for v in by_title["StageMatch: Discover suitable venues"].output_payload["venues"])

            assert by_title["StageMatch: Identify suitable performer"].status == "COMPLETED"
            assert any(p["id"] == pid for p in by_title["StageMatch: Identify suitable performer"].output_payload["performers"])

            assert by_title["StageProviderOps: Check venue availability"].status == "COMPLETED"
            assert by_title["StageProviderOps: Check venue availability"].output_payload["available"] is True

            assert by_title["CivicAssist: Verify civic requirements & create case"].status == "COMPLETED"
            civic_out = by_title["CivicAssist: Verify civic requirements & create case"].output_payload
            assert civic_out["civic_case_id"]
            assert civic_out["case_status"] != "APPROVED"
            assert civic_out["external_correspondence_sent"] is False
            assert len(civic_out["checklist"].get("checklist", [])) >= 1

            assert by_title["ImpactFlow: Calculate Model 1 financial allocation"].status == "COMPLETED"
            impact_out = by_title["ImpactFlow: Calculate Model 1 financial allocation"].output_payload
            assert impact_out["cause_share"] == "700.00"
            assert impact_out["performer_share"] == "150.00"
            assert impact_out["venue_share"] == "150.00"
            assert impact_out["settlement_executed"] is False

            # Consequential steps 6, 7, 8 remain AWAITING_APPROVAL
            assert by_title["LocalOperator: Prepare local productivity preview"].status == "AWAITING_APPROVAL"
            assert by_title["Communications: Prepare venue/host outreach draft"].status == "AWAITING_APPROVAL"
            assert by_title["CivicAssist: Submit civic permission case (approval-gated)"].status == "AWAITING_APPROVAL"

            # Verify no external side effects occurred yet
            msg_cnt = (await session.execute(text("SELECT COUNT(*) FROM communication_messages WHERE user_id = :u"), {"u": uid_org})).scalar_one()
            assert msg_cnt == 0
            booking_cnt = (await session.execute(text("SELECT COUNT(*) FROM venue_booking_requests WHERE venue_id = :v"), {"v": vid})).scalar_one()
            assert booking_cnt == 0

            # ------------------------------------------------------------------
            # 2. Approval & Cross-User Isolation Verification
            #    Approving ONE step (comms draft) must NOT bypass other pending steps,
            #    and must still leave the email in AWAITING_APPROVAL (unsent).
            # ------------------------------------------------------------------
            approvals = await orch_org.repo.list_approvals_for_user(user_id=uid_org, status="PENDING")
            assert len(approvals) == 3
            comms_step_id = by_title["Communications: Prepare venue/host outreach draft"].id
            comms_appr = next(a for a in approvals if a.step_id == comms_step_id)
            assert comms_appr.user_id == uid_org

            # Cross-user cannot decide another organiser's approval
            with pytest.raises(HTTPException) as exc_info:
                await orch_org.decide_approval(
                    approval_id=comms_appr.id,
                    approved=True,
                    decision_note="Unauthorized attempt",
                    current_user=other_org,
                )
            assert exc_info.value.status_code == 403

            # Approve ONLY the comms draft preparation step
            await orch_org.decide_approval(
                approval_id=comms_appr.id,
                approved=True,
                decision_note="Prepare draft only",
                current_user=org,
            )
            resumed_org = await orch_org.run_task_cycle(task_id=task_org.id)
            assert resumed_org.status == "AWAITING_APPROVAL"

            steps_resumed = {s.title: s for s in await orch_org.repo.list_steps(task_org.id)}
            comms_out = steps_resumed["Communications: Prepare venue/host outreach draft"].output_payload
            assert comms_out["dispatched"] is False
            assert comms_out["message_status"] == "AWAITING_APPROVAL"
            assert len(comms_out["content_hash"]) == 64
            # Other two approval-gated steps remain unexecuted
            assert steps_resumed["LocalOperator: Prepare local productivity preview"].status == "AWAITING_APPROVAL"
            assert steps_resumed["CivicAssist: Submit civic permission case (approval-gated)"].status == "AWAITING_APPROVAL"

            # ------------------------------------------------------------------
            # 3. Simulated Crash Recovery / Replay Without Duplicate Records
            # ------------------------------------------------------------------
            civic_step = by_title["CivicAssist: Verify civic requirements & create case"]
            await orch_org.repo.update_step(step_id=civic_step.id, status="RUNNING")
            recovered_task = await orch_org.run_task_cycle(task_id=task_org.id)
            assert recovered_task.status == "AWAITING_APPROVAL"
            case_cnt = (await session.execute(text("SELECT COUNT(*) FROM civic_permission_cases WHERE user_id = :u"), {"u": uid_org})).scalar_one()
            assert case_cnt == 1

            # ------------------------------------------------------------------
            # 4. Role-Specialist Boundary Enforcement + PerformerOps & ProviderOps
            # ------------------------------------------------------------------
            # Organiser is blocked from performer_ops and provider-only checklist tools
            disallowed_for_org = [
                {
                    "key": "bad_perf",
                    "title": "Blocked performer ops",
                    "description": "Organiser cannot run performer_ops",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performer_opportunities",
                    "depends_on_keys": [],
                    "input_payload": {},
                }
            ]
            assert orch_org._parse_adk_plan_json(json.dumps(disallowed_for_org), objective=OBJECTIVE_TEXT, user_role="organiser") == []

            unauth_perf_step = SimpleNamespace(
                id="st-unauth-perf",
                step_order=1,
                specialist_agent="performer_ops",
                tool_name="pg_discover_performer_opportunities",
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(PermissionError):
                await orch_org._execute_step_tool(task=task_org, step=unauth_perf_step, steps_so_far=[])

            unauth_prov_step = SimpleNamespace(
                id="st-unauth-prov",
                step_order=1,
                specialist_agent="stage_provider_ops",
                tool_name="pg_prepare_venue_infrastructure_checklist",
                input_payload={"venue_id": vid, "title": "Sound Check"},
                depends_on_step_ids=[],
            )
            with pytest.raises(RuntimeError):
                await orch_org._execute_step_tool(task=task_org, step=unauth_prov_step, steps_so_far=[])

            # Unknown tool raises ValueError (never returns fake completed)
            unknown_step = SimpleNamespace(
                id="st-unk",
                step_order=1,
                specialist_agent="stage_match",
                tool_name="fabricated_tool",
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(ValueError):
                await orch_org._execute_step_tool(task=task_org, step=unknown_step, steps_so_far=[])

            # Provider executes venue preparation checklist & compliance tracking via orchestrator
            prov_plan = [
                {
                    "key": "prov_chk",
                    "title": "StageProviderOps: Prepare infrastructure checklist",
                    "description": "Distinguish confirmed vs inferred equipment.",
                    "specialist_agent": "stage_provider_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_prepare_venue_infrastructure_checklist",
                    "depends_on_keys": [],
                    "input_payload": {"venue_id": vid, "title": "Acoustic Hall Setup", "required_equipment": ["PA System", "Stage Monitors"]},
                },
                {
                    "key": "prov_comp",
                    "title": "StageProviderOps: Track venue compliance",
                    "description": "Verify compliance docs do not grant event clearance.",
                    "specialist_agent": "stage_provider_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_track_venue_compliance",
                    "depends_on_keys": ["prov_chk"],
                    "input_payload": {"venue_id": vid},
                },
            ]
            orch_prov = AgenticOrchestratorService(session, adk_runner_factory=_make_runner_factory(prov_plan))
            task_prov, _ = await orch_prov.create_and_plan_task(current_user=prov, objective="Prepare venue checklist and compliance")
            created_task_ids.append(task_prov.id)
            done_prov = await orch_prov.run_task_cycle(task_id=task_prov.id)
            assert done_prov.status == "COMPLETED"
            prov_steps = {s.title: s for s in await orch_prov.repo.list_steps(task_prov.id)}
            assert prov_steps["StageProviderOps: Track venue compliance"].output_payload["event_legal_clearance_granted"] is False

            # Performer executes PerformerOps (7th specialist) via orchestrator:
            # discover opportunities + prepare application + approval-gated submit
            perf_plan = [
                {
                    "key": "perf_disc",
                    "title": "PerformerOps: Discover opportunities",
                    "description": "Discover matching STAGE opportunities.",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performer_opportunities",
                    "depends_on_keys": [],
                    "input_payload": {},
                },
                {
                    "key": "perf_prep",
                    "title": "PerformerOps: Prepare application workflow",
                    "description": "Prepare application without submitting.",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_prepare_performer_application",
                    "depends_on_keys": ["perf_disc"],
                    "input_payload": {"event_id": eid},
                },
                {
                    "key": "perf_sub",
                    "title": "PerformerOps: Submit application (approval-gated)",
                    "description": "Must remain pending approval.",
                    "specialist_agent": "performer_ops",
                    "action_category": "event_mutation",
                    "tool_name": "pg_submit_performer_application",
                    "depends_on_keys": ["perf_prep"],
                    "input_payload": {"workflow_id": "wf-pending"},
                },
            ]
            orch_perf = AgenticOrchestratorService(session, adk_runner_factory=_make_runner_factory(perf_plan))
            task_perf, _ = await orch_perf.create_and_plan_task(current_user=perf, objective="Coordinate performer application")
            created_task_ids.append(task_perf.id)
            paused_perf = await orch_perf.run_task_cycle(task_id=task_perf.id)
            assert paused_perf.status == "AWAITING_APPROVAL"
            perf_steps = {s.title: s for s in await orch_perf.repo.list_steps(task_perf.id)}
            assert perf_steps["PerformerOps: Discover opportunities"].status == "COMPLETED"
            assert perf_steps["PerformerOps: Prepare application workflow"].status == "COMPLETED"
            assert perf_steps["PerformerOps: Prepare application workflow"].output_payload["event_id"] == eid
            assert perf_steps["PerformerOps: Submit application (approval-gated)"].status == "AWAITING_APPROVAL"

            # Audit logs exist for all orchestrated tasks
            audit_cnt = (await session.execute(text("SELECT COUNT(*) FROM agentic_audit_logs WHERE task_id = :t"), {"t": task_org.id})).scalar_one()
            assert audit_cnt >= 10

            await session.commit()
    finally:
        async with factory() as session:
            for tid in created_task_ids:
                await session.execute(text("DELETE FROM agentic_audit_logs WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_approvals WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_task_steps WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_tasks WHERE id = :t"), {"t": tid})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id IN (:u1, :u2, :u3, :u4)"), {"u1": uid_org, "u2": uid_other_org, "u3": uid_prov, "u4": uid_perf})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM civic_permission_case_activities WHERE case_id IN (SELECT id FROM civic_permission_cases WHERE user_id = :u)"), {"u": uid_org})
            await session.execute(text("DELETE FROM civic_permission_cases WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM performer_application_workflows WHERE user_id = :u"), {"u": uid_perf})
            await session.execute(text("DELETE FROM performer_opportunity_matches WHERE user_id = :u"), {"u": uid_perf})
            await session.execute(text("DELETE FROM performer_operations_profiles WHERE user_id = :u"), {"u": uid_perf})
            await session.execute(text("DELETE FROM venue_preparation_checklists WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM venue_operations_profiles WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM events WHERE id = :e"), {"e": eid})
            await session.execute(text("DELETE FROM causes WHERE id = :c"), {"c": cid})
            await session.execute(text("DELETE FROM performer_profiles WHERE id = :p"), {"p": pid})
            await session.execute(text("DELETE FROM stage_venues WHERE id = :v"), {"v": vid})
            for u in (uid_org, uid_other_org, uid_prov, uid_perf):
                await session.execute(text("DELETE FROM users WHERE id = :u"), {"u": u})
            await session.commit()
