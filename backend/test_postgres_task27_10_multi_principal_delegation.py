"""Task 27.10 — Multi-Principal Delegation, Identity Isolation & Authorization Tests."""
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
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import TrustedToolContext, execute_specialist_tool
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.repositories.events import EventsRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_delegation_service import DelegationService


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

        return _FakeRunner(), _FakeSessionSvc(), "stage_2710_test"

    return _factory


@pytest.mark.asyncio
async def test_task27_10_multi_principal_delegation_and_isolation(monkeypatch) -> None:
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.10 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    uid_org = f"usr-2710-org-{suffix}"
    uid_org2 = f"usr-2710-org2-{suffix}"
    uid_prov = f"usr-2710-prv-{suffix}"
    uid_prov2 = f"usr-2710-prv2-{suffix}"
    uid_perf = f"usr-2710-prf-{suffix}"
    uid_perf2 = f"usr-2710-prf2-{suffix}"
    vid = f"ven-2710-{suffix}"
    eid = f"evt-2710-{suffix}"
    created_task_ids: List[str] = []

    start_utc = (datetime.now(timezone.utc) + timedelta(days=25)).replace(hour=13, minute=0, second=0, microsecond=0)
    end_utc = start_utc + timedelta(hours=3)

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            org = await users_repo.create(
                user_id=uid_org, name="Organiser 1", email=f"{uid_org}@example.com",
                password_hash="x", role="organiser", username=uid_org,
            )
            org2 = await users_repo.create(
                user_id=uid_org2, name="Organiser 2", email=f"{uid_org2}@example.com",
                password_hash="x", role="organiser", username=uid_org2,
            )
            prov = await users_repo.create(
                user_id=uid_prov, name="Provider 1", email=f"{uid_prov}@example.com",
                password_hash="x", role="provider", username=uid_prov,
            )
            prov2 = await users_repo.create(
                user_id=uid_prov2, name="Provider 2", email=f"{uid_prov2}@example.com",
                password_hash="x", role="provider", username=uid_prov2,
            )
            perf = await users_repo.create(
                user_id=uid_perf, name="Performer 1", email=f"{uid_perf}@example.com",
                password_hash="x", role="performer", username=uid_perf,
            )
            perf2 = await users_repo.create(
                user_id=uid_perf2, name="Performer 2", email=f"{uid_perf2}@example.com",
                password_hash="x", role="performer", username=uid_perf2,
            )

            await StageVenuesRepository(session).create_venue(
                venue_id=vid, name="Principal Hall", venue_type="Acoustic Hall",
                address="10 Isolation Way", neighborhood="Adyar", city="Chennai",
                seated_capacity=200, standing_capacity=250, formatted_capacity="200 seated",
                suitable_categories=["Classical Music"], amenities=["PA System"],
                availability_notice="Open", host_name="Provider 1", host_role="Host",
                host_policy="Approval required",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                provider_id=prov.id, is_published=True, status="published",
            )

            await EventsRepository(session).create_event(
                event_id=eid, title="Model 2 Showcase", performer_name="Open Call",
                performer_handle=f"open_{suffix}", art_form="Classical Music", sub_genre="Carnatic",
                date=start_utc.strftime("%Y-%m-%d"), time_str="18:30", date_time_iso=start_utc.isoformat(),
                venue_id=vid, venue_name="Principal Hall", neighborhood="Adyar", city="Chennai",
                total_seats=200, price_label="Free RSVP",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Model 2 event.", event_model="model_2_open_talent",
                ticketing_type="free_rsvp", organiser_id=org.id, cause_percentage=0, status="scheduled",
            )

            # ------------------------------------------------------------------
            # 1. TrustedToolContext Anti-Forgery & Cross-Specialist Checks
            # ------------------------------------------------------------------
            perf_prof_spec = next(s for s in PERFORMER_OPS_PG_TOOLS if s.metadata.tool_name == "pg_get_performer_operations_profile")
            # Caller-supplied executing_user_id mismatch -> blocked
            forged_ctx = TrustedToolContext(
                session=session, current_user=org, requesting_user_id=org.id, executing_user_id=perf.id
            )
            forged_resp = await execute_specialist_tool(perf_prof_spec, trusted_ctx=forged_ctx, raw_input={})
            assert forged_resp.success is False
            assert "mismatch" in (forged_resp.error or "").lower()

            # Cross-specialist invocation -> blocked
            cross_spec_ctx = TrustedToolContext(
                session=session, current_user=perf, agent_name="stage_match"
            )
            cross_resp = await execute_specialist_tool(perf_prof_spec, trusted_ctx=cross_spec_ctx, raw_input={})
            assert cross_resp.success is False
            assert "cannot execute tool owned by" in (cross_resp.error or "").lower()

            # Cross-provider resource isolation
            prov_prof_spec = next(s for s in PROVIDER_OPS_PG_TOOLS if s.metadata.tool_name == "pg_get_venue_operations_profile")
            p2_ctx = TrustedToolContext(session=session, current_user=prov2, agent_name="stage_provider_ops")
            p2_resp = await execute_specialist_tool(prov_prof_spec, trusted_ctx=p2_ctx, raw_input={"venue_id": vid})
            assert p2_resp.success is False

            # ------------------------------------------------------------------
            # 2. Delegation Lifecycle: Request -> Explicit Grant -> Scoped Exec -> Revoke
            # ------------------------------------------------------------------
            dlg_svc = DelegationService(session)
            dlg = await dlg_svc.request_delegation(
                requesting_user=org,
                target_user_id=perf.id,
                specialist_agent="performer_ops",
                permitted_actions=[
                    "pg_discover_performer_opportunities",
                    "pg_prepare_performer_application",
                    "pg_submit_performer_application",
                ],
                expires_in_minutes=60,
                resource_type="event",
                resource_id=eid,
            )
            assert dlg.status == "PENDING"

            # Duplicate request returns same pending delegation
            dlg_dup = await dlg_svc.request_delegation(
                requesting_user=org,
                target_user_id=perf.id,
                specialist_agent="performer_ops",
                permitted_actions=[
                    "pg_discover_performer_opportunities",
                    "pg_prepare_performer_application",
                    "pg_submit_performer_application",
                ],
                expires_in_minutes=60,
                resource_type="event",
                resource_id=eid,
            )
            assert dlg_dup.id == dlg.id

            # Organiser CANNOT self-approve performer's delegation (403)
            with pytest.raises(HTTPException) as exc_info:
                await dlg_svc.grant_delegation(delegation_id=dlg.id, granting_user=org)
            assert exc_info.value.status_code == 403

            # Pending delegation fails closed before consent
            with pytest.raises(PermissionError):
                await dlg_svc.validate_and_resolve_delegation(
                    delegation_id=dlg.id, requesting_user=org,
                    specialist_agent="performer_ops", tool_name="pg_discover_performer_opportunities",
                )

            # Target performer explicitly grants consent -> ACTIVE
            dlg_active = await dlg_svc.grant_delegation(
                delegation_id=dlg.id, granting_user=perf, consent_note="Approved for Model 2 prep"
            )
            assert dlg_active.status == "ACTIVE"
            assert dlg_active.consent_evidence_json["consented_by"] == perf.id

            # Wrong receiving principal (org2) cannot use org's delegation
            with pytest.raises(PermissionError):
                await dlg_svc.validate_and_resolve_delegation(
                    delegation_id=dlg.id, requesting_user=org2,
                    specialist_agent="performer_ops", tool_name="pg_discover_performer_opportunities",
                )

            # Wrong action scope (outside permitted_actions) -> blocked
            with pytest.raises(PermissionError):
                await dlg_svc.validate_and_resolve_delegation(
                    delegation_id=dlg.id, requesting_user=org,
                    specialist_agent="performer_ops", tool_name="pg_schedule_performer_commitment",
                )

            # ------------------------------------------------------------------
            # 3. Performer Ops Delegated Workflow via AgenticOrchestratorService
            # ------------------------------------------------------------------
            # Planner JSON tries to inject forged identity keys in input_payload; must be stripped
            delegated_plan = [
                {
                    "key": "p_disc",
                    "title": "Discover performer opportunities (delegated)",
                    "description": "Delegated discovery under performer principal.",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performer_opportunities",
                    "delegation_id": dlg.id,
                    "depends_on_keys": [],
                    "input_payload": {"requesting_user_id": "forged", "is_admin": True},
                },
                {
                    "key": "p_prep",
                    "title": "Prepare performer application (delegated)",
                    "description": "Prepare draft workflow without submitting.",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_prepare_performer_application",
                    "delegation_id": dlg.id,
                    "depends_on_keys": ["p_disc"],
                    "input_payload": {"event_id": eid},
                },
                {
                    "key": "p_sub",
                    "title": "Submit performer application (delegated, approval-gated)",
                    "description": "Requires performer approval.",
                    "specialist_agent": "performer_ops",
                    "action_category": "event_mutation",
                    "tool_name": "pg_submit_performer_application",
                    "delegation_id": dlg.id,
                    "depends_on_keys": ["p_prep"],
                    "input_payload": {"workflow_id": "wf-pending"},
                },
            ]
            orch_org = AgenticOrchestratorService(session, adk_runner_factory=_make_runner_factory(delegated_plan))
            task_d, steps_d = await orch_org.create_and_plan_task(
                current_user=org,
                objective="Coordinate Model 2 performer participation",
                context={"event_id": eid},
            )
            created_task_ids.append(task_d.id)
            # Forged identity keys were stripped
            assert "requesting_user_id" not in steps_d[0].input_payload
            assert "is_admin" not in steps_d[0].input_payload

            paused_d = await orch_org.run_task_cycle(task_id=task_d.id)
            assert paused_d.status == "AWAITING_APPROVAL"

            # Cross-user objective isolation: org2 cannot pause org's task
            with pytest.raises(HTTPException) as exc_pause:
                await orch_org.pause_task(task_id=task_d.id, current_user=org2)
            assert exc_pause.value.status_code == 403

            # Verify audit log records requesting=org, executing=perf, target=perf, delegation_id
            audit_rows = (
                await session.execute(
                    text("SELECT metadata_json FROM agentic_audit_logs WHERE task_id = :t AND event_type = 'step.principal_authorized'"),
                    {"t": task_d.id},
                )
            ).all()
            assert len(audit_rows) >= 2
            meta0 = audit_rows[0][0]
            assert meta0["requesting_user_id"] == org.id
            assert meta0["executing_user_id"] == perf.id
            assert meta0["target_user_id"] == perf.id
            assert meta0["delegation_id"] == dlg.id

            # Approval for p_sub is bound to PERFORMER (perf.id), NOT organiser (org.id)
            perf_approvals = await orch_org.repo.list_approvals_for_user(user_id=perf.id, status="PENDING")
            sub_step = next(s for s in steps_d if s.tool_name == "pg_submit_performer_application")
            sub_appr = next(a for a in perf_approvals if a.step_id == sub_step.id)

            # Organiser CANNOT approve performer's submission (403)
            with pytest.raises(HTTPException) as exc_appr:
                await orch_org.decide_approval(
                    approval_id=sub_appr.id, approved=True, decision_note="Org bypass attempt", current_user=org
                )
            assert exc_appr.value.status_code == 403

            # Post-approval tampering check: if step tool_name changed after approval, execution fails
            await orch_org.decide_approval(
                approval_id=sub_appr.id, approved=True, decision_note="Performer approves", current_user=perf
            )
            tampered_step = SimpleNamespace(
                id=sub_step.id,
                step_order=sub_step.step_order,
                specialist_agent=sub_step.specialist_agent,
                tool_name="pg_schedule_performer_commitment",
                delegation_id=dlg.id,
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(PermissionError):
                await orch_org._execute_step_tool(task=task_d, step=tampered_step, steps_so_far=[])

            # Revoke delegation -> replay of delegated step fails closed
            revoked = await dlg_svc.revoke_delegation(delegation_id=dlg.id, actor_user=perf, reason="No longer needed")
            assert revoked.status == "REVOKED"
            assert len(revoked.revocation_history_json) == 1

            replay_step = SimpleNamespace(
                id=steps_d[0].id,
                step_order=1,
                specialist_agent="performer_ops",
                tool_name="pg_discover_performer_opportunities",
                delegation_id=dlg.id,
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(PermissionError):
                await orch_org._execute_step_tool(task=task_d, step=replay_step, steps_so_far=[])

            # Expired delegation fails closed
            exp_dlg = await dlg_svc.repo.create_delegation(
                granting_user_id=perf2.id,
                receiving_user_id=org.id,
                target_user_id=perf2.id,
                specialist_agent="performer_ops",
                permitted_actions=["pg_discover_performer_opportunities"],
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )
            await dlg_svc.repo.activate_delegation(exp_dlg.id, consent_evidence={"consented_by": perf2.id})
            with pytest.raises(PermissionError):
                await dlg_svc.validate_and_resolve_delegation(
                    delegation_id=exp_dlg.id, requesting_user=org,
                    specialist_agent="performer_ops", tool_name="pg_discover_performer_opportunities",
                )

            # ------------------------------------------------------------------
            # 4. Provider Ops Boundary: Organiser can check/propose, cannot block slots
            # ------------------------------------------------------------------
            prov_plan = [
                {
                    "key": "v_prop",
                    "title": "Prepare venue booking proposal",
                    "description": "Organiser prepares provisional request (not confirmed).",
                    "specialist_agent": "stage_provider_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_prepare_venue_booking_proposal",
                    "depends_on_keys": [],
                    "input_payload": {
                        "venue_id": vid,
                        "title": "Charity Concert Hold",
                        "start_utc": start_utc.isoformat(),
                        "end_utc": end_utc.isoformat(),
                        "event_category": "Classical Music",
                        "expected_attendance": 180,
                    },
                }
            ]
            orch_prov_req = AgenticOrchestratorService(session, adk_runner_factory=_make_runner_factory(prov_plan))
            task_pr, _ = await orch_prov_req.create_and_plan_task(current_user=org, objective="Propose venue booking")
            created_task_ids.append(task_pr.id)
            done_pr = await orch_prov_req.run_task_cycle(task_id=task_pr.id)
            assert done_pr.status == "COMPLETED"
            pr_steps = await orch_prov_req.repo.list_steps(task_pr.id)
            assert pr_steps[0].output_payload["status"] != "CONFIRMED"

            # Organiser CANNOT mutate provider availability blocks without provider delegation
            block_step = SimpleNamespace(
                id="st-block",
                step_order=1,
                specialist_agent="stage_provider_ops",
                tool_name="pg_manage_venue_availability_block",
                delegation_id=None,
                input_payload={
                    "venue_id": vid,
                    "slot_type": "blocked",
                    "start_utc": start_utc.isoformat(),
                    "end_utc": end_utc.isoformat(),
                    "reason": "Unauthorized block",
                },
                depends_on_step_ids=[],
            )
            with pytest.raises(RuntimeError):
                await orch_prov_req._execute_step_tool(task=task_pr, step=block_step, steps_so_far=[])

            await session.commit()
    finally:
        async with factory() as session:
            for tid in created_task_ids:
                await session.execute(text("DELETE FROM agentic_audit_logs WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_approvals WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_task_steps WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_tasks WHERE id = :t"), {"t": tid})
            await session.execute(text("DELETE FROM principal_delegations WHERE receiving_user_id IN (:u1, :u2)"), {"u1": uid_org, "u2": uid_org2})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id IN (:u1, :u2, :u3, :u4, :u5, :u6)"), {
                "u1": uid_org, "u2": uid_org2, "u3": uid_prov, "u4": uid_prov2, "u5": uid_perf, "u6": uid_perf2
            })
            await session.execute(text("DELETE FROM venue_booking_requests WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM venue_availability_slots WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM venue_operations_profiles WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM performer_application_workflows WHERE user_id IN (:u1, :u2)"), {"u1": uid_perf, "u2": uid_perf2})
            await session.execute(text("DELETE FROM performer_opportunity_matches WHERE user_id IN (:u1, :u2)"), {"u1": uid_perf, "u2": uid_perf2})
            await session.execute(text("DELETE FROM performer_operations_profiles WHERE user_id IN (:u1, :u2)"), {"u1": uid_perf, "u2": uid_perf2})
            await session.execute(text("DELETE FROM events WHERE id = :e"), {"e": eid})
            await session.execute(text("DELETE FROM stage_venues WHERE id = :v"), {"v": vid})
            for u in (uid_org, uid_org2, uid_prov, uid_prov2, uid_perf, uid_perf2):
                await session.execute(text("DELETE FROM users WHERE id = :u"), {"u": u})
            await session.commit()
