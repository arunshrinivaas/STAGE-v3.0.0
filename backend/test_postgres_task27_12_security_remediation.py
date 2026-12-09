"""Task 27.12 — Critical & High Security Remediation Acceptance Test Suite.

Covers all 7 findings from Task 27.11:
- F-CRIT-01: Device bridge challenge-based pairing, per-device credentials, revocation, binding.
- F-HIGH-01: Delegated approval lookup, target-principal policy, atomic consumption, task visibility.
- F-HIGH-02: Execution-boundary persisted-approval verification & single-use consumption.
- F-HIGH-03: Legacy orchestrator tools delegation scope, principal isolation & audit logging.
- F-HIGH-04: ADK per-agent context binding & planning-time isolation.
- F-HIGH-05: Stdio MCP bridge token + explicit consent enforcement & payload sanitization.
- F-HIGH-06: Unpublished venue & conflict-reason isolation across StageMatch and ProviderOps.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import TrustedToolContext, execute_specialist_tool
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.agents.stage_match.pg_tools import AssessVenueSuitabilityInput, STAGE_MATCH_PG_TOOLS
from app.mcp_server import device_bridge
from app.repositories.agentic import AgenticRepository
from app.repositories.delegations import PrincipalDelegationRepository
from app.repositories.events import EventsRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_delegation_service import DelegationService
from app.services.pg_performer_ops_service import PerformerOperationsService
from app.services.pg_provider_ops_service import ProviderOperationsService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


# ---------------------------------------------------------------------------
# F-CRIT-01 & F-HIGH-05: Device Bridge & Stdio MCP Security
# ---------------------------------------------------------------------------


def test_f_crit_01_challenge_pairing_binding_and_revocation():
    device_bridge.reset_bridge_state_for_tests()
    client = TestClient(device_bridge.companion_app)

    # 1. Unauthenticated /pair without confirmed challenge -> 401
    unauth = client.post("/pair", json={"client_name": "Attacker", "session_id": "s-1"})
    assert unauth.status_code == 401
    assert "bridge_token" not in unauth.json()

    # 2. Unconfirmed challenge -> 403
    ch1 = device_bridge.issue_pairing_challenge(
        user_id="usr-alice", device_id="dev-alice-mac", client_name="STAGE Mac"
    )
    unconfirmed = client.post(
        "/pair",
        json={
            "client_name": "STAGE Mac",
            "session_id": "s-2",
            "user_id": "usr-alice",
            "device_id": "dev-alice-mac",
            "challenge_id": ch1["challenge_id"],
            "challenge_secret": ch1["challenge_secret"],
        },
    )
    assert unconfirmed.status_code == 403

    # 3. Wrong user confirming challenge -> 403
    with pytest.raises(HTTPException) as exc_wrong_user:
        device_bridge.confirm_pairing_challenge(challenge_id=ch1["challenge_id"], user_id="usr-bob")
    assert exc_wrong_user.value.status_code == 403

    # 4. Correct user confirms -> /pair issues unique per-device credential; replay -> 409
    device_bridge.confirm_pairing_challenge(challenge_id=ch1["challenge_id"], user_id="usr-alice")
    paired = client.post(
        "/pair",
        json={
            "client_name": "STAGE Mac",
            "session_id": "s-3",
            "user_id": "usr-alice",
            "device_id": "dev-alice-mac",
            "challenge_id": ch1["challenge_id"],
            "challenge_secret": ch1["challenge_secret"],
        },
    )
    assert paired.status_code == 200
    tok = paired.json()["bridge_token"]
    assert tok.startswith("stg_dev_")

    replay = client.post(
        "/pair",
        json={
            "client_name": "STAGE Mac",
            "session_id": "s-4",
            "user_id": "usr-alice",
            "device_id": "dev-alice-mac",
            "challenge_id": ch1["challenge_id"],
            "challenge_secret": ch1["challenge_secret"],
        },
    )
    assert replay.status_code == 409

    # 5. Header device/user mismatch -> 403
    mismatch = client.post(
        "/tools/device_open_maps_navigation",
        headers={
            "X-STAGE-Bridge-Token": tok,
            "X-STAGE-Device-Id": "dev-other",
            "X-STAGE-User-Id": "usr-alice",
        },
        json={"venue_name": "Hall", "address": "1 Main", "city": "Chennai", "user_consent_granted": True},
    )
    assert mismatch.status_code == 403

    # 6. Revocation invalidates credential immediately -> 401
    rev = client.post(
        "/pair/revoke",
        headers={"X-STAGE-Bridge-Token": tok},
        json={"device_id": "dev-alice-mac"},
    )
    assert rev.status_code == 200
    after_rev = client.post(
        "/tools/device_create_calendar_event",
        headers={"X-STAGE-Bridge-Token": tok},
        json={
            "title": "Show",
            "start_iso": "2026-12-20T18:00:00Z",
            "location": "Chennai",
            "user_consent_granted": True,
        },
    )
    assert after_rev.status_code == 401


def test_f_high_05_stdio_bridge_consent_and_payload_sanitization():
    device_bridge.reset_bridge_state_for_tests()
    client = TestClient(device_bridge.companion_app)
    ch = device_bridge.issue_pairing_challenge(
        user_id="usr-stdio", device_id="dev-stdio", client_name="Stdio Client"
    )
    device_bridge.confirm_pairing_challenge(challenge_id=ch["challenge_id"], user_id="usr-stdio")
    tok = client.post(
        "/pair",
        json={
            "client_name": "Stdio Client",
            "session_id": "s-stdio",
            "user_id": "usr-stdio",
            "device_id": "dev-stdio",
            "challenge_id": ch["challenge_id"],
            "challenge_secret": ch["challenge_secret"],
        },
    ).json()["bridge_token"]

    # Missing token -> -32001
    no_tok = device_bridge.handle_stdio_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "device_create_calendar_event",
                "arguments": {
                    "title": "Test",
                    "start_iso": "2026-12-20T18:00:00Z",
                    "location": "Chennai",
                    "user_consent_granted": True,
                },
            },
        }
    )
    assert no_tok["error"]["code"] == -32001

    # Valid token, client boolean True WITHOUT consent_id -> -32001 with consent message
    no_consent = device_bridge.handle_stdio_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "device_create_calendar_event",
                "arguments": {
                    "bridge_token": tok,
                    "title": "Test",
                    "start_iso": "2026-12-20T18:00:00Z",
                    "location": "Chennai",
                    "user_consent_granted": True,
                },
            },
        }
    )
    assert no_consent["error"]["code"] == -32001
    assert "consent" in no_consent["error"]["message"].lower()

    # Valid token + verifiable consent_id + CRLF injection stripped in .ics
    stdio_payload = {
        "title": "Recital\r\nATTENDEE:mailto:evil@example.com",
        "start_iso": "2026-12-20T18:00:00Z",
        "end_iso": None,
        "location": "Chennai",
        "description": "",
    }
    stdio_consent = device_bridge.issue_device_consent(
        user_id="usr-stdio",
        device_id="dev-stdio",
        tool_name="device_create_calendar_event",
        payload=stdio_payload,
    )
    ok = device_bridge.handle_stdio_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "device_create_calendar_event",
                "arguments": {
                    "bridge_token": tok,
                    "consent_id": stdio_consent["consent_id"],
                    **stdio_payload,
                },
            },
        }
    )
    ics = json.loads(ok["result"]["content"][0]["text"])["ics_payload"]
    assert "\r\nATTENDEE:" not in ics
    assert "SUMMARY:Recital  ATTENDEE:mailto:evil@example.com" in ics

    # Unknown method -> -32601
    unk = device_bridge.handle_stdio_jsonrpc_request({"jsonrpc": "2.0", "id": 4, "method": "tools/unknown"})
    assert unk["error"]["code"] == -32601

    # share_pass rejects non-http(s) URL
    bad_url = client.post(
        "/tools/device_share_pass",
        headers={"X-STAGE-Bridge-Token": tok},
        json={
            "booking_code": "STG-1",
            "verification_url": "javascript:alert(1)",
            "event_title": "Event",
            "user_consent_granted": True,
        },
    )
    assert bad_url.status_code == 400


# ---------------------------------------------------------------------------
# F-HIGH-01, F-HIGH-02, F-HIGH-03, F-HIGH-04, F-HIGH-06 (PostgreSQL)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_f_high_01_02_03_04_06_postgres_security_remediation(monkeypatch):
    url = _get_live_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL not set")

    monkeypatch.setenv("DATABASE_URL", url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None
    uid_org = f"usr-sec-org-{uuid.uuid4().hex[:6]}"
    uid_org2 = f"usr-sec-org2-{uuid.uuid4().hex[:6]}"
    uid_perf = f"usr-sec-perf-{uuid.uuid4().hex[:6]}"
    uid_prov = f"usr-sec-prov-{uuid.uuid4().hex[:6]}"
    vid_priv = f"ven-sec-priv-{uuid.uuid4().hex[:6]}"
    vid_pub = f"ven-sec-pub-{uuid.uuid4().hex[:6]}"
    ev_id = f"ev-sec-{uuid.uuid4().hex[:6]}"

    try:
        async with factory() as session:
            urepo = UserRepository(session)
            org = await urepo.create(
                user_id=uid_org, email=f"{uid_org}@example.com", password_hash="x",
                name="Sec Organiser", role="organiser",
            )
            org2 = await urepo.create(
                user_id=uid_org2, email=f"{uid_org2}@example.com", password_hash="x",
                name="Sec Target Organiser", role="organiser",
            )
            perf = await urepo.create(
                user_id=uid_perf, email=f"{uid_perf}@example.com", password_hash="x",
                name="Sec Performer", role="performer",
            )
            prov = await urepo.create(
                user_id=uid_prov, email=f"{uid_prov}@example.com", password_hash="x",
                name="Sec Provider", role="provider",
            )

            vrepo = StageVenuesRepository(session)
            await vrepo.create_venue(
                venue_id=vid_priv, provider_id=uid_prov, name="Private Secret Hall",
                venue_type="Private Studio", city="Chennai", neighborhood="Adyar",
                address="1 Secret Lane", seated_capacity=120, standing_capacity=150,
                formatted_capacity="120 seated", suitable_categories=["Music"],
                amenities=["Acoustic"], host_name="Sec Provider",
                host_role="Venue Host", host_policy="Standard", image_url="/img/priv.jpg",
                is_published=False,
            )
            await vrepo.create_venue(
                venue_id=vid_pub, provider_id=uid_prov, name="Public Concert Hall",
                venue_type="Concert Hall", city="Chennai", neighborhood="Mylapore",
                address="2 Main Road", seated_capacity=200, standing_capacity=250,
                formatted_capacity="200 seated", suitable_categories=["Music"],
                amenities=["Acoustic"], host_name="Sec Provider",
                host_role="Venue Host", host_policy="Standard", image_url="/img/pub.jpg",
                is_published=True,
            )

            # Create blocked slot with sensitive reason on published venue
            prov_svc = ProviderOperationsService(session)
            b_start = datetime.now(timezone.utc) + timedelta(days=10)
            b_end = b_start + timedelta(hours=3)
            await prov_svc.block_or_reserve_slot(
                venue_id=vid_pub, current_user=prov, slot_type="BLOCKED",
                start_utc=b_start, end_utc=b_end, reason="Private VIP family function",
            )

            # --- F-HIGH-06: Venue Isolation ---
            # 1. StageMatch suitability hides unpublished venue from non-owner
            suit_spec = next(t for t in STAGE_MATCH_PG_TOOLS if t.metadata.tool_name == "pg_assess_venue_suitability")
            non_owner_suit = await suit_spec.handler(
                TrustedToolContext(session=session, current_user=org),
                AssessVenueSuitabilityInput(
                    venue_id=vid_priv, city="Chennai", performance_genre="Music", expected_audience=80
                ),
            )
            assert non_owner_suit.data.suitable is False
            assert "Venue not found." in non_owner_suit.data.reasons

            owner_suit = await suit_spec.handler(
                TrustedToolContext(session=session, current_user=prov),
                AssessVenueSuitabilityInput(
                    venue_id=vid_priv, city="Chennai", performance_genre="Music", expected_audience=80
                ),
            )
            assert "Venue not found." not in owner_suit.data.reasons

            # 2. ProviderOps check_availability rejects unpublished venue for non-owner (404)
            with pytest.raises(HTTPException) as exc_unpub:
                await prov_svc.check_availability(
                    venue_id=vid_priv, start_utc=b_start, end_utc=b_end, current_user=org
                )
            assert exc_unpub.value.status_code == 404

            # 3. ProviderOps submit_booking_request(hold_provisional=True) rejects unpublished venue (404)
            with pytest.raises(HTTPException) as exc_hold:
                await prov_svc.submit_booking_request(
                    venue_id=vid_priv, requester=org, title="Illegal Hold",
                    start_utc=b_start, end_utc=b_end, hold_provisional=True,
                )
            assert exc_hold.value.status_code == 404

            # 4. Published venue conflict redacts slot_id and reason for non-owner, preserves for owner
            non_owner_avail = await prov_svc.check_availability(
                venue_id=vid_pub, start_utc=b_start, end_utc=b_end, current_user=org
            )
            assert non_owner_avail["available"] is False
            assert non_owner_avail["conflicts"][0]["slot_id"] is None
            assert non_owner_avail["conflicts"][0]["reason"] == "Unavailable"

            owner_avail = await prov_svc.check_availability(
                venue_id=vid_pub, start_utc=b_start, end_utc=b_end, current_user=prov
            )
            assert owner_avail["conflicts"][0]["slot_id"] is not None
            assert owner_avail["conflicts"][0]["reason"] == "Private VIP family function"

            # --- F-HIGH-04: ADK Per-Agent Context Binding ---
            orch = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=org)
            )
            sm_agent = next(sa for sa in orch.sub_agents if sa.name == "stage_match")
            sm_tool = next(t for t in sm_agent.tools if t.name == "pg_search_venues")
            sm_res = await sm_tool.func(city="Chennai")
            assert sm_res["success"] is True

            # Mismatched ctx.agent_name fails closed
            bad_orch = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(
                    session=session, current_user=org, agent_name="communications"
                )
            )
            bad_sm_tool = next(
                t for t in next(sa for sa in bad_orch.sub_agents if sa.name == "stage_match").tools
                if t.name == "pg_search_venues"
            )
            with pytest.raises(PermissionError):
                await bad_sm_tool.func(city="Chennai")

            # --- F-HIGH-02: Execution-Boundary Approval Verification ---
            erepo = EventsRepository(session)
            await erepo.create_event(
                event_id=ev_id,
                title="Security Gala",
                performer_name="Open Call",
                performer_handle="@opencall",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-25",
                time_str="18:00",
                date_time_iso="2026-12-25T18:00:00Z",
                venue_name="Public Concert Hall",
                neighborhood="Mylapore",
                city="Chennai",
                total_seats=200,
                available_seats=200,
                price_label="Free RSVP",
                image_url="/img/pub.jpg",
                description="Security Gala Model 2",
                event_model="model_2_open_talent",
                ticketing_type="free_rsvp",
                organiser_id=uid_org,
                status="scheduled",
            )
            perf_svc = PerformerOperationsService(session)
            wf = await perf_svc.prepare_application_workflow(event_id=ev_id, current_user=perf)

            # Forged approval_id fails closed at service boundary
            with pytest.raises(HTTPException) as exc_forged:
                await perf_svc.submit_application_workflow(
                    workflow_id=wf.id, current_user=perf, approval_id="forged-appr-id"
                )
            assert exc_forged.value.status_code == 403

            # Forged approval_reference fails closed in execute_specialist_tool
            submit_spec = next(t for t in PERFORMER_OPS_PG_TOOLS if t.metadata.tool_name == "pg_submit_performer_application")
            forged_tool_resp = await execute_specialist_tool(
                submit_spec,
                trusted_ctx=TrustedToolContext(
                    session=session, current_user=perf, agent_name="performer_ops",
                    approval_reference="forged-appr-id",
                ),
                raw_input={"workflow_id": wf.id, "approval_id": "forged-appr-id"},
            )
            assert forged_tool_resp.success is False

            # --- F-HIGH-01 & F-HIGH-03: Delegated Approval + Legacy Tool Enforcement ---
            d_svc = DelegationService(session)
            dlg_req = await d_svc.request_delegation(
                requesting_user=org,
                target_user_id=uid_perf,
                specialist_agent="performer_ops",
                permitted_actions=["pg_submit_performer_application"],
                expires_in_minutes=60,
            )
            dlg = await d_svc.grant_delegation(delegation_id=dlg_req.id, granting_user=perf)

            dlg_denied_req = await d_svc.request_delegation(
                requesting_user=org,
                target_user_id=uid_org2,
                specialist_agent="local_operator",
                permitted_actions=["pg_get_schedule_operation_status"],
                expires_in_minutes=60,
            )
            dlg_denied = await d_svc.grant_delegation(delegation_id=dlg_denied_req.id, granting_user=org2)

            arepo = AgenticRepository(session)
            task = await arepo.create_task(
                user_id=uid_org,
                title="Delegated submission test",
                objective="Delegated performer submission & schedule check",
            )
            await arepo.transition_task(task_id=task.id, new_status="PLANNING")
            task = await arepo.transition_task(task_id=task.id, new_status="READY")
            step_submit = await arepo.create_step(
                task_id=task.id, step_order=1, specialist_agent="performer_ops",
                tool_name="pg_submit_performer_application",
                title="Submit delegated performer application",
                description="Submit delegated performer application",
                requires_approval=True,
                action_category="application_submission",
                input_payload={"workflow_id": wf.id},
                delegation_id=dlg.id,
            )

            orch_svc = AgenticOrchestratorService(session)
            # Cycle 1: creates PENDING approval owned by perf (target_user), not org
            await orch_svc.run_task_cycle(task_id=task.id, actor_id=uid_org)
            approvals_for_task = await arepo.list_approvals_for_task(task_id=task.id)
            assert len(approvals_for_task) == 1
            appr = approvals_for_task[0]
            assert appr.user_id == uid_perf
            assert appr.status == "PENDING"

            # Cycle 2 while still PENDING: must NOT create duplicate approval
            await orch_svc.run_task_cycle(task_id=task.id, actor_id=uid_org)
            assert len(await arepo.list_approvals_for_task(task_id=task.id)) == 1

            # Requesting organiser cannot decide target_user's approval -> 403
            with pytest.raises(HTTPException) as exc_dec:
                await orch_svc.decide_approval(
                    approval_id=appr.id, approved=True, decision_note="Org attempt", current_user=org
                )
            assert exc_dec.value.status_code == 403

            # Target performer approves -> Cycle 3 executes as performer & consumes approval
            await orch_svc.decide_approval(
                approval_id=appr.id, approved=True, decision_note="Performer approved", current_user=perf
            )
            await orch_svc.run_task_cycle(task_id=task.id, actor_id=uid_org)

            step_after = await arepo.get_step(step_submit.id)
            assert step_after is not None and step_after.status == "COMPLETED"
            appr_after = await arepo.get_approval(appr.id)
            assert appr_after is not None and (appr_after.proposed_payload or {}).get("_consumed") is True

            # F-HIGH-03: Legacy tool outside delegation scope fails with PermissionError
            step_legacy_denied = await arepo.create_step(
                task_id=task.id, step_order=2, specialist_agent="local_operator",
                tool_name="pg_schedule_reminders",
                title="Out-of-scope legacy reminder",
                description="Out-of-scope legacy reminder",
                requires_approval=False,
                action_category="reminder_creation",
                input_payload={},
                delegation_id=dlg_denied.id,
            )
            with pytest.raises(PermissionError):
                await orch_svc._execute_step_tool(
                    task=task, step=step_legacy_denied, steps_so_far=[step_submit, step_legacy_denied]
                )

            # Legacy tool inside delegation scope executes as executing_user (org2), NOT task.user_id (org)
            dlg_rem_rec = await PrincipalDelegationRepository(session).create_delegation(
                granting_user_id=uid_org2,
                receiving_user_id=uid_org,
                target_user_id=uid_org2,
                specialist_agent="local_operator",
                permitted_actions=["pg_schedule_reminders"],
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            dlg_rem = await d_svc.grant_delegation(delegation_id=dlg_rem_rec.id, granting_user=org2)
            step_legacy_ok = await arepo.create_step(
                task_id=task.id, step_order=3, specialist_agent="local_operator",
                tool_name="pg_schedule_reminders",
                title="Delegated legacy reminder",
                description="Delegated legacy reminder",
                requires_approval=False,
                action_category="reminder_creation",
                input_payload={},
                delegation_id=dlg_rem.id,
            )
            await orch_svc._execute_step_tool(
                task=task, step=step_legacy_ok, steps_so_far=[step_submit, step_legacy_ok]
            )
            org2_rems = (
                await session.execute(text("SELECT id FROM user_reminders WHERE user_id = :u"), {"u": uid_org2})
            ).all()
            org_rems = (
                await session.execute(text("SELECT id FROM user_reminders WHERE user_id = :u"), {"u": uid_org})
            ).all()
            assert len(org2_rems) >= 1
            assert len(org_rems) == 0

            logs = await arepo.list_audit_logs(task.id)
            assert any(
                lg.event_type == "step.principal_authorized"
                and lg.actor_id == uid_org2
                and (lg.metadata_json or {}).get("tool_name") == "pg_schedule_reminders"
                for lg in logs
            )

            await session.commit()
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM user_reminders WHERE user_id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_org2, "u3": uid_perf})
            await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM principal_delegations WHERE target_user_id IN (:u1, :u2)"), {"u1": uid_perf, "u2": uid_org2})
            await session.execute(text("DELETE FROM performer_application_workflows WHERE user_id = :u"), {"u": uid_perf})
            await session.execute(text("DELETE FROM performer_talent_applications WHERE event_id = :e"), {"e": ev_id})
            await session.execute(text("DELETE FROM events WHERE id = :e"), {"e": ev_id})
            await session.execute(text("DELETE FROM venue_availability_slots WHERE venue_id IN (:v1, :v2)"), {"v1": vid_priv, "v2": vid_pub})
            await session.execute(text("DELETE FROM stage_venues WHERE id IN (:v1, :v2)"), {"v1": vid_priv, "v2": vid_pub})
            await session.execute(text("DELETE FROM users WHERE id IN (:u1, :u2, :u3, :u4)"), {"u1": uid_org, "u2": uid_org2, "u3": uid_perf, "u4": uid_prov})
            await session.commit()
        await pg_mod.dispose_postgres_engine()
