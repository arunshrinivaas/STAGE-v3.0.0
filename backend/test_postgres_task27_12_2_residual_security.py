"""Task 27.12.2 — Residual Security Remediation & Authorization Hardening Acceptance Tests.

Covers all 7 residual remediation areas:
- A (F-CRIT-01): Authenticated PostgreSQL pairing control plane, persistence across restart, revocation.
- B (F-HIGH-01): Approval TTL/expiry, performer/provider target-principal HTTP decision, lease locking.
- C (F-HIGH-02): Canonical payload_digest binding, atomic consumption in execute_specialist_tool.
- D (F-HIGH-03): UCG cross-tenant device isolation (no arbitrary first-device fallback).
- E (F-HIGH-04): ADK planning-time mutation isolation (read-only allowlist & planning_only=True).
- F (F-HIGH-05): Verifiable server-side consent_id, PG delegation check, share_pass HTTPS/domain allowlist.
- G (F-HIGH-06): Legacy SQLite venues.py, PostgreSQL v3_venueview.py, and create_slot_atomic TOCTOU lock.
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.local_operator.tools import inspect_local_device
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import (
    PLANNING_SAFE_READ_ONLY_TOOLS,
    TrustedToolContext,
    execute_specialist_tool,
)
from app.database import init_db
from app.main import app as main_app
from app.mcp_server import device_bridge
from app.repositories.agentic import AgenticRepository, compute_approval_payload_digest
from app.repositories.mcp_bridge import McpBridgeRepository, compute_consent_digest
from app.repositories.provider_operations import ProviderOperationsRepository, VenueSlotConflictError
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.routers import ucg as ucg_router
from app.routers import v3_agentic as v3_agentic_router
from app.routers import v3_venueview as v3_venueview_router
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_delegation_service import DelegationService
from app.ucg import compact_tools
from app.ucg.gateway import ucg_gateway


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


# ---------------------------------------------------------------------------
# D (F-HIGH-03): UCG Cross-Tenant Device Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_f_high_03_ucg_cross_tenant_device_isolation(monkeypatch):
    # Register an active device belonging to User B in ucg_gateway
    fake_conn_b = SimpleNamespace(device_id="dev-user-b", user_id="usr-b", device_name="Bob Mac", platform="darwin")
    monkeypatch.setattr(ucg_gateway, "_devices", {"dev-user-b": fake_conn_b})

    # Missing user_id fails closed (never falls back to Bob's device)
    with pytest.raises(PermissionError):
        await compact_tools.local_status(device_id=None, user_id=None)

    with pytest.raises(PermissionError):
        await inspect_local_device(device_id=None, user_id=None)

    with pytest.raises(PermissionError):
        await compact_tools.local_search(query="setlist", device_id=None, user_id=None)

    with pytest.raises(PermissionError):
        await compact_tools.local_read(path="notes.txt", device_id=None, user_id=None)

    # User A passing Bob's device_id fails closed with PermissionError
    with pytest.raises(PermissionError):
        await compact_tools.local_status(device_id="dev-user-b", user_id="usr-a")

    # Omitting device_id fails closed (no arbitrary first-device fallback)
    with pytest.raises(PermissionError):
        await inspect_local_device(user_id="usr-a")

    # User A querying their own offline device gets connected=False and zero cross-tenant count leakage
    res_a = await compact_tools.local_status(device_id="dev-user-a-offline", user_id="usr-a")
    assert res_a.connected is False
    assert res_a.device_id == "dev-user-a-offline"
    assert res_a.active_connections_count == 0


# ---------------------------------------------------------------------------
# E (F-HIGH-04): ADK Planning-Time Mutation Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_f_high_04_adk_planning_strips_mutating_tools_and_blocks_execution(monkeypatch):
    # Even mutating tools with requires_approval=False MUST be absent in planning_only=True
    orch_plan = create_stage_orchestrator(planning_only=True)
    for sa in orch_plan.sub_agents:
        for tool in sa.tools:
            assert tool.name in PLANNING_SAFE_READ_ONLY_TOOLS, (
                f"Mutating/unclassified tool '{tool.name}' leaked into planning orchestrator!"
            )

    # Specifically confirm requires_approval=False mutating tools are excluded
    perf_plan = next(sa for sa in orch_plan.sub_agents if sa.name == "performer_ops")
    perf_plan_names = {t.name for t in perf_plan.tools}
    assert "pg_prepare_performer_application" not in perf_plan_names
    assert "pg_schedule_performer_commitment" not in perf_plan_names

    prov_plan = next(sa for sa in orch_plan.sub_agents if sa.name == "stage_provider_ops")
    prov_plan_names = {t.name for t in prov_plan.tools}
    assert "pg_prepare_venue_booking_proposal" not in prov_plan_names

    # Direct execute_specialist_tool with planning_only=True also fails closed on mutating tools
    prep_spec = next(t for t in PERFORMER_OPS_PG_TOOLS if t.metadata.tool_name == "pg_prepare_performer_application")
    fake_user = SimpleNamespace(id="usr-1", role="performer", is_active=True)
    resp = await execute_specialist_tool(
        prep_spec,
        trusted_ctx=TrustedToolContext(
            session=SimpleNamespace(),  # type: ignore[arg-type]
            current_user=fake_user,  # type: ignore[arg-type]
            agent_name="performer_ops",
            planning_only=True,
        ),
        raw_input={"event_id": "ev-1"},
    )
    assert resp.success is False
    assert "planning" in (resp.error or "").lower()


# ---------------------------------------------------------------------------
# F (F-HIGH-05): share_pass Domain Allowlist, URL Userinfo & CRLF Checks
# ---------------------------------------------------------------------------


def test_f_high_05_share_pass_strict_domain_and_scheme_validation():
    device_bridge.reset_bridge_state_for_tests()
    client = TestClient(device_bridge.companion_app)
    ch = device_bridge.issue_pairing_challenge(user_id="usr-sp", device_id="dev-sp", client_name="SP")
    device_bridge.confirm_pairing_challenge(challenge_id=ch["challenge_id"], user_id="usr-sp")
    tok = client.post(
        "/pair",
        json={
            "client_name": "SP",
            "session_id": "s-sp",
            "user_id": "usr-sp",
            "device_id": "dev-sp",
            "challenge_id": ch["challenge_id"],
            "challenge_secret": ch["challenge_secret"],
        },
    ).json()["bridge_token"]

    for bad_url in (
        "https://evil.example.com/phish",
        "http://stage.app/verify-pass?token=t",
        "https://user:pass@stage.app/verify-pass?token=t",
        "javascript:alert(1)",
    ):
        payload = {"booking_code": "STG-1", "verification_url": bad_url, "event_title": "Show"}
        cns = device_bridge.issue_device_consent(
            user_id="usr-sp", device_id="dev-sp", tool_name="device_share_pass",
            resource_id="STG-1", payload=payload,
        )
        res = client.post(
            "/tools/device_share_pass",
            headers={"X-STAGE-Bridge-Token": tok},
            json={**payload, "consent_id": cns["consent_id"]},
        )
        assert res.status_code == 400, f"Expected 400 for {bad_url}, got {res.status_code}"

    ok_payload = {
        "booking_code": "STG-1",
        "verification_url": "https://stage.app/verify-pass?token=t",
        "event_title": "Show\r\nInjected",
    }
    ok_cns = device_bridge.issue_device_consent(
        user_id="usr-sp", device_id="dev-sp", tool_name="device_share_pass",
        resource_id="STG-1", payload=ok_payload,
    )
    ok_res = client.post(
        "/tools/device_share_pass",
        headers={"X-STAGE-Bridge-Token": tok},
        json={**ok_payload, "consent_id": ok_cns["consent_id"]},
    )
    assert ok_res.status_code == 200
    assert "\r" not in ok_res.json()["share_data"]["title"]
    assert "\n" not in ok_res.json()["share_data"]["title"]


# ---------------------------------------------------------------------------
# G (F-HIGH-06): Legacy SQLite Venue Publication Filtering
# ---------------------------------------------------------------------------


def test_f_high_06_legacy_sqlite_venues_exclude_unpublished(tmp_path: Path, monkeypatch):
    import app.database as db_mod
    from app.config import settings

    db_file = tmp_path / "legacy_venue_sec.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setattr(settings, "database_path", str(db_file))
    if hasattr(db_mod, "DB_PATH"):
        monkeypatch.setattr(db_mod, "DB_PATH", str(db_file))
    init_db()

    with db_mod.get_db() as conn:
        conn.execute(
            """
            INSERT INTO stage_venues (
                id, name, venue_type, city, neighborhood, address,
                seated_capacity, standing_capacity, formatted_capacity,
                suitable_categories, amenities, availability_notice,
                host_name, host_role, host_policy, image_url,
                provider_id, is_published, status
            ) VALUES (
                'ven-unpub-sqlite', 'Hidden SQLite Venue', 'Studio', 'Chennai', 'Adyar', '1 Lane',
                50, 60, '50 seated', '["Music"]', '[]', '24h notice',
                'Host', 'Provider', 'Policy', '/v.jpg',
                NULL, 0, 'unpublished'
            )
            """
        )
        conn.commit()

    client = TestClient(main_app)
    lst = client.get("/api/venues")
    assert lst.status_code == 200
    assert all(v["id"] != "ven-unpub-sqlite" for v in lst.json())

    det = client.get("/api/venues/ven-unpub-sqlite")
    assert det.status_code == 404


# ---------------------------------------------------------------------------
# A, B, C, F, G: Full PostgreSQL Integration Acceptance
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_task27_12_2_postgres_residual_security_hardening(monkeypatch):
    url = _get_live_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL not set")

    monkeypatch.setenv("DATABASE_URL", url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_org = f"usr-27122-org-{uuid.uuid4().hex[:6]}"
    uid_perf = f"usr-27122-perf-{uuid.uuid4().hex[:6]}"
    uid_prov = f"usr-27122-prov-{uuid.uuid4().hex[:6]}"
    vid_priv = f"ven-27122-priv-{uuid.uuid4().hex[:6]}"
    vid_pub = f"ven-27122-pub-{uuid.uuid4().hex[:6]}"
    dev_id = f"dev-27122-{uuid.uuid4().hex[:6]}"

    try:
        async with factory() as session:
            urepo = UserRepository(session)
            org = await urepo.create(
                user_id=uid_org, email=f"{uid_org}@example.com", password_hash="x",
                name="Org 27.12.2", role="organiser",
            )
            perf = await urepo.create(
                user_id=uid_perf, email=f"{uid_perf}@example.com", password_hash="x",
                name="Perf 27.12.2", role="performer",
            )
            prov = await urepo.create(
                user_id=uid_prov, email=f"{uid_prov}@example.com", password_hash="x",
                name="Prov 27.12.2", role="provider",
            )

            # --- A (F-CRIT-01) & F (F-HIGH-05): Durable PostgreSQL Pairing + Consent ---
            ch = await ucg_router.create_bridge_pairing_challenge(
                body=ucg_router.BridgeChallengeCreateRequest(
                    device_id=dev_id, client_name="PG Mac", session_id="s-pg"
                ),
                current_user=perf,
                session=session,
            )
            # Wrong user cannot confirm challenge
            with pytest.raises(HTTPException) as exc_conf_wrong:
                await ucg_router.confirm_bridge_pairing_challenge(
                    body=ucg_router.BridgeChallengeConfirmRequest(challenge_id=ch["challenge_id"]),
                    current_user=org,
                    session=session,
                )
            assert exc_conf_wrong.value.status_code == 403

            await ucg_router.confirm_bridge_pairing_challenge(
                body=ucg_router.BridgeChallengeConfirmRequest(challenge_id=ch["challenge_id"]),
                current_user=perf,
                session=session,
            )

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=device_bridge.companion_app),
                base_url="http://127.0.0.1:8765",
            ) as bridge_client:
                pair_res = await bridge_client.post(
                    "/pair",
                    json={
                        "client_name": "PG Mac",
                        "session_id": "s-pg",
                        "user_id": uid_perf,
                        "device_id": dev_id,
                        "challenge_id": ch["challenge_id"],
                        "challenge_secret": ch["challenge_secret"],
                    },
                )
                assert pair_res.status_code == 200
                pg_tok = pair_res.json()["bridge_token"]

                # Create durable PG consent bound to exact payload
                cal_payload = {
                    "title": "PG Consent Rehearsal",
                    "start_iso": "2026-12-28T18:00:00Z",
                    "end_iso": None,
                    "location": "Chennai",
                    "description": "",
                }
                cns_res = await ucg_router.create_bridge_consent(
                    body=ucg_router.BridgeConsentCreateRequest(
                        device_id=dev_id,
                        tool_name="device_create_calendar_event",
                        payload=cal_payload,
                    ),
                    current_user=perf,
                    session=session,
                )
                # Tampered payload rejected (403 digest mismatch)
                bad_cal = await bridge_client.post(
                    "/tools/device_create_calendar_event",
                    headers={"X-STAGE-Bridge-Token": pg_tok},
                    json={**cal_payload, "title": "TAMPERED", "consent_id": cns_res["consent_id"]},
                )
                assert bad_cal.status_code == 403

                # Exact payload succeeds once, replay returns 409
                ok_cal = await bridge_client.post(
                    "/tools/device_create_calendar_event",
                    headers={"X-STAGE-Bridge-Token": pg_tok},
                    json={**cal_payload, "consent_id": cns_res["consent_id"]},
                )
                assert ok_cal.status_code == 200
                replay_cal = await bridge_client.post(
                    "/tools/device_create_calendar_event",
                    headers={"X-STAGE-Bridge-Token": pg_tok},
                    json={**cal_payload, "consent_id": cns_res["consent_id"]},
                )
                assert replay_cal.status_code == 409

                # Revoke via control plane and verify in-memory reset does NOT restore revoked device
                await ucg_router.revoke_bridge_device(
                    body=ucg_router.BridgeDeviceRevokeRequest(device_id=dev_id),
                    current_user=perf,
                    session=session,
                )
                device_bridge.reset_bridge_state_for_tests()
                revoked_res = await bridge_client.post(
                    "/tools/device_create_calendar_event",
                    headers={"X-STAGE-Bridge-Token": pg_tok},
                    json={**cal_payload, "consent_id": cns_res["consent_id"]},
                )
                assert revoked_res.status_code == 401

            # --- B (F-HIGH-01) & C (F-HIGH-02): Performer/Provider HTTP Approval, Expiry & Payload Digest ---
            arepo = AgenticRepository(session)
            t = await arepo.create_task(user_id=uid_org, title="Approval Hardening", objective="Hardening")
            await arepo.transition_task(task_id=t.id, new_status="PLANNING")
            await arepo.transition_task(task_id=t.id, new_status="READY")

            # 1. Performer target principal can decide their delegated approval via v3_agentic router
            s_perf = await arepo.create_step(
                task_id=t.id, step_order=1, specialist_agent="performer_ops",
                title="Performer approval", description="Performer approval",
                action_category="application_submission", requires_approval=True,
            )
            a_perf = await arepo.create_approval(
                task_id=t.id, step_id=s_perf.id, user_id=uid_perf,
                action_category="application_submission", specialist_agent="performer_ops",
                title="Performer approval", reason="Test", consequence="Test",
            )
            dec_perf = await v3_agentic_router.decide_agentic_approval_v3(
                approval_id=a_perf.id,
                payload=v3_agentic_router.AgenticApprovalDecisionRequest(approved=False, decisionNote="Perf declined"),
                current_user=perf,
                session=session,
            )
            assert dec_perf["approval"]["status"] == "REJECTED"

            # Repeat/concurrent decision returns 409
            with pytest.raises(HTTPException) as exc_rep:
                await v3_agentic_router.decide_agentic_approval_v3(
                    approval_id=a_perf.id,
                    payload=v3_agentic_router.AgenticApprovalDecisionRequest(approved=True, decisionNote="Replay"),
                    current_user=perf,
                    session=session,
                )
            assert exc_rep.value.status_code == 409

            # 2. Expired approval rejected at decision & execution
            s_exp = await arepo.create_step(
                task_id=t.id, step_order=2, specialist_agent="stage_provider_ops",
                title="Expired approval", description="Expired approval",
                action_category="booking_confirmation", requires_approval=True,
            )
            a_exp = await arepo.create_approval(
                task_id=t.id, step_id=s_exp.id, user_id=uid_prov,
                action_category="booking_confirmation", specialist_agent="stage_provider_ops",
                title="Expired approval", reason="Test", consequence="Test",
            )
            await session.execute(
                text("UPDATE agentic_approvals SET expires_at = NOW() - interval '5 minutes' WHERE id = :aid"),
                {"aid": a_exp.id},
            )
            with pytest.raises(HTTPException) as exc_exp:
                await v3_agentic_router.decide_agentic_approval_v3(
                    approval_id=a_exp.id,
                    payload=v3_agentic_router.AgenticApprovalDecisionRequest(approved=True, decisionNote="Too late"),
                    current_user=prov,
                    session=session,
                )
            assert exc_exp.value.status_code == 409

            # 3. Payload digest mismatch & atomic consumption in execute_specialist_tool
            draft_input = {
                "recipient_type": "venue",
                "recipient_name": "Host",
                "recipient_email": "host@example.com",
                "subject": "Original Subject",
                "body_text": "Original body",
            }
            s_draft = await arepo.create_step(
                task_id=t.id, step_order=3, specialist_agent="communications",
                tool_name="pg_prepare_message_draft",
                title="Draft message", description="Draft message",
                action_category="communications_dispatch", requires_approval=True,
                input_payload=draft_input,
            )
            a_draft = await arepo.create_approval(
                task_id=t.id, step_id=s_draft.id, user_id=uid_org,
                action_category="communications_dispatch", specialist_agent="communications",
                title="Approve draft", reason="Test", consequence="Test",
                proposed_payload={**draft_input, "_bound_tool": "pg_prepare_message_draft"},
            )
            await arepo.decide_approval(approval_id=a_draft.id, status="APPROVED", decided_by=uid_org)

            draft_spec = next(t for t in COMMUNICATIONS_PG_TOOLS if t.metadata.tool_name == "pg_prepare_message_draft")
            tampered_resp = await execute_specialist_tool(
                draft_spec,
                trusted_ctx=TrustedToolContext(
                    session=session, current_user=org, task_id=t.id, step_id=s_draft.id,
                    agent_name="communications", approval_reference=a_draft.id,
                ),
                raw_input={**draft_input, "subject": "TAMPERED SUBJECT"},
            )
            assert tampered_resp.success is False
            assert "digest" in (tampered_resp.error or "").lower()

            ok_resp = await execute_specialist_tool(
                draft_spec,
                trusted_ctx=TrustedToolContext(
                    session=session, current_user=org, task_id=t.id, step_id=s_draft.id,
                    agent_name="communications", approval_reference=a_draft.id,
                ),
                raw_input=draft_input,
            )
            assert ok_resp.success is True

            # Consumed immediately inside execute_specialist_tool -> second call fails closed
            replay_resp = await execute_specialist_tool(
                draft_spec,
                trusted_ctx=TrustedToolContext(
                    session=session, current_user=org, task_id=t.id, step_id=s_draft.id,
                    agent_name="communications", approval_reference=a_draft.id,
                ),
                raw_input=draft_input,
            )
            assert replay_resp.success is False

            # --- G (F-HIGH-06): VenueView isolation & create_slot_atomic lock ---
            vrepo = StageVenuesRepository(session)
            await vrepo.create_venue(
                venue_id=vid_priv, provider_id=uid_prov, name="Private VV Hall",
                venue_type="Studio", city="Chennai", neighborhood="Adyar", address="1 Lane",
                seated_capacity=100, standing_capacity=120, formatted_capacity="100 seated",
                suitable_categories=["Music"], amenities=[], host_name="Prov",
                host_role="Provider", host_policy="Policy", image_url="/v.jpg", is_published=False,
            )
            await vrepo.create_venue(
                venue_id=vid_pub, provider_id=uid_prov, name="Public VV Hall",
                venue_type="Hall", city="Chennai", neighborhood="Mylapore", address="2 Rd",
                seated_capacity=200, standing_capacity=250, formatted_capacity="200 seated",
                suitable_categories=["Music"], amenities=[], host_name="Prov",
                host_role="Provider", host_policy="Policy", image_url="/v.jpg", is_published=True,
            )
            with pytest.raises(HTTPException) as exc_vv:
                await v3_venueview_router.list_venue_layouts(
                    venue_id=vid_priv, current_user=org, session=session
                )
            assert exc_vv.value.status_code == 404

            # Provider can access their own unpublished venue's layouts
            own_vv = await v3_venueview_router.list_venue_layouts(
                venue_id=vid_priv, current_user=prov, session=session
            )
            assert isinstance(own_vv, list)

            # create_slot_atomic rejects unpublished venue after FOR UPDATE lock
            ops_repo = ProviderOperationsRepository(session)
            t_start = datetime.now(timezone.utc) + timedelta(days=5)
            with pytest.raises(VenueSlotConflictError):
                await ops_repo.create_slot_atomic(
                    venue_id=vid_priv,
                    provider_id=uid_prov,
                    slot_type="PROVISIONAL_HOLD",
                    start_utc=t_start,
                    end_utc=t_start + timedelta(hours=2),
                    require_published_or_owner_id=uid_org,
                )

            await session.commit()
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM mcp_bridge_consents WHERE user_id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_perf, "u3": uid_prov})
            await session.execute(text("DELETE FROM mcp_bridge_paired_devices WHERE user_id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_perf, "u3": uid_prov})
            await session.execute(text("DELETE FROM mcp_bridge_pairing_challenges WHERE user_id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_perf, "u3": uid_prov})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM stage_venues WHERE id IN (:v1, :v2)"), {"v1": vid_priv, "v2": vid_pub})
            await session.execute(text("DELETE FROM users WHERE id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_perf, "u3": uid_prov})
            await session.commit()
        await pg_mod.dispose_postgres_engine()
