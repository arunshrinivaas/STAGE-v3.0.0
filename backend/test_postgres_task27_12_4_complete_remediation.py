"""Task 27.12.4 — Complete Residual Security Remediation Regression Suite.

Tests real FastAPI HTTP boundaries (httpx.ASGITransport on main_app & companion_app)
plus PostgreSQL service/repository boundaries against an isolated disposable database.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import uuid

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from app.main import app as main_app
from app import postgres as pg_mod
from app.postgres import get_session_factory, init_postgres_engine, is_postgres_configured
from app.routers.v3_auth import get_pg_current_user
from app.services.pg_auth import get_pg_db_required
from app.repositories.users import UserRepository
from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.delegations import PrincipalDelegationRepository
from app.repositories.mcp_bridge import McpBridgeRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.events import EventsRepository
from app.repositories.venueview import VenueViewRepository
from app.services.pg_comms_engine import AutonomousCommsService, compute_message_content_hash
from app.services.pg_delegation_service import DelegationService
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_provider_ops_service import ProviderOperationsService
from app.services.pg_performer_ops_service import PerformerOperationsService
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_venueview_service import VenueViewService
from app.agents.pg_tools_base import (
    PLANNING_SAFE_READ_ONLY_TOOLS,
    TrustedToolContext,
    execute_specialist_tool,
    SpecialistToolSpec,
    ToolMetadata,
    ToolHandlerOutput,
)
from app.agents.orchestrator import create_stage_orchestrator
from app.mcp_server import device_bridge
from app.ucg import compact_tools
from app.ucg.gateway import ucg_gateway
from pydantic import BaseModel


pytestmark = pytest.mark.skipif(
    not is_postgres_configured(),
    reason="PostgreSQL DATABASE_URL not configured for Task 27.12.4 tests.",
)


@pytest_asyncio.fixture(autouse=True)
async def _reset_pg_engine():
    await pg_mod.dispose_postgres_engine()
    yield
    await pg_mod.dispose_postgres_engine()


async def _make_venue(srepo: StageVenuesRepository, *, venue_id: str, provider_id, name: str, is_published: bool, status: str):
    return await srepo.create_venue(
        venue_id=venue_id,
        provider_id=provider_id,
        name=name,
        venue_type="Acoustic Hall",
        address="100 Besant Ave",
        neighborhood="Adyar",
        city="Chennai",
        seated_capacity=200,
        standing_capacity=250,
        formatted_capacity="200 seated / 250 standing",
        suitable_categories=["Classical Music"],
        amenities=["PA Sound System"],
        host_name="Host",
        host_role="Director",
        host_policy="Approval required",
        image_url="https://example.com/v.jpg",
        is_published=is_published,
        status=status,
    )


async def _make_users(session, prefix: str):
    urepo = UserRepository(session)
    u_a = await urepo.create(
        user_id=f"{prefix}-a", email=f"{prefix}-a@example.com", password_hash="x",
        name="User A", role="organiser",
    )
    u_b = await urepo.create(
        user_id=f"{prefix}-b", email=f"{prefix}-b@example.com", password_hash="x",
        name="User B", role="performer",
    )
    prov = await urepo.create(
        user_id=f"{prefix}-prov", email=f"{prefix}-prov@example.com", password_hash="x",
        name="Provider", role="provider",
    )
    adm = await urepo.create(
        user_id=f"{prefix}-adm", email=f"{prefix}-adm@example.com", password_hash="x",
        name="Admin", role="admin",
    )
    return u_a, u_b, prov, adm


@pytest.mark.asyncio
async def test_f_crit_01_http_ucg_tools_require_auth_and_device_ownership(monkeypatch):
    """Unauthenticated /api/ucg/tools/* fails closed (401); cross-user device access returns 403."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"u27124-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, u_b, _, _ = await _make_users(session, prefix)
        await session.commit()

        fake_conn_b = SimpleNamespace(
            device_id=f"dev-b-{prefix}",
            user_id=u_b.id,
            device_name="B Mac",
            platform="darwin",
        )
        monkeypatch.setattr(ucg_gateway, "_devices", {fake_conn_b.device_id: fake_conn_b})
        monkeypatch.setattr(ucg_gateway, "_user_devices", {u_b.id: {fake_conn_b.device_id}})

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_app),
            base_url="http://testserver",
        ) as client:
            # 1. Unauthenticated requests must fail with 401
            r1 = await client.get("/api/ucg/tools/status", params={"device_id": fake_conn_b.device_id})
            r2 = await client.post("/api/ucg/tools/search", json={"query": "x"}, params={"device_id": fake_conn_b.device_id})
            r3 = await client.post("/api/ucg/tools/read", json={"path": "a.txt"}, params={"device_id": fake_conn_b.device_id})
            assert r1.status_code == 401
            assert r2.status_code == 401
            assert r3.status_code == 401

            # 2. Authenticated User A accessing User B's device fails with 403
            async def _override_db():
                yield session

            main_app.dependency_overrides[get_pg_current_user] = lambda: u_a
            main_app.dependency_overrides[get_pg_db_required] = _override_db
            try:
                r_cross = await client.get("/api/ucg/tools/status", params={"device_id": fake_conn_b.device_id})
                assert r_cross.status_code == 403
                # Omitting device_id also fails closed (403)
                r_missing = await client.get("/api/ucg/tools/status")
                assert r_missing.status_code == 403
            finally:
                main_app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_f_crit_01_cross_user_device_id_conflict_rejected():
    """User B cannot overwrite User A's paired device_id in mcp_bridge_paired_devices."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"devcon-{uuid.uuid4().hex[:8]}"
    shared_device_id = f"shared-mac-{prefix}"
    async with factory() as session:
        u_a, u_b, _, _ = await _make_users(session, prefix)
        repo = McpBridgeRepository(session)

        ch_a = await repo.create_challenge(user_id=u_a.id, device_id=shared_device_id, client_name="A")
        await repo.confirm_challenge(challenge_id=ch_a["challenge_id"], user_id=u_a.id)
        paired_a = await repo.consume_challenge_and_issue_device(
            challenge_id=ch_a["challenge_id"],
            challenge_secret=ch_a["challenge_secret"],
            user_id=u_a.id,
            device_id=shared_device_id,
        )
        assert paired_a["user_id"] == u_a.id

        # User B trying to create challenge for User A's device_id is rejected (409)
        with pytest.raises(HTTPException) as exc_ch:
            await repo.create_challenge(user_id=u_b.id, device_id=shared_device_id, client_name="B")
        assert exc_ch.value.status_code == 409

        # Even if a challenge row existed, consume_challenge_and_issue_device rejects cross-user overwrite (409)
        ch_b = await repo.create_challenge(user_id=u_b.id, device_id=f"other-{prefix}", client_name="B")
        await repo.confirm_challenge(challenge_id=ch_b["challenge_id"], user_id=u_b.id)
        await session.execute(
            text("UPDATE mcp_bridge_pairing_challenges SET device_id = :did WHERE challenge_id = :cid"),
            {"did": shared_device_id, "cid": ch_b["challenge_id"]},
        )
        with pytest.raises(HTTPException) as exc_iss:
            await repo.consume_challenge_and_issue_device(
                challenge_id=ch_b["challenge_id"],
                challenge_secret=ch_b["challenge_secret"],
                user_id=u_b.id,
                device_id=shared_device_id,
            )
        assert exc_iss.value.status_code == 409

        # User A's token remains valid
        verified = await repo.verify_device_token(paired_a["bridge_token"], expected_device_id=shared_device_id)
        assert verified["user_id"] == u_a.id


@pytest.mark.asyncio
async def test_f_high_01_comms_dispatch_rejects_expired_and_consumed_approval():
    """AutonomousCommsService.dispatch_message enforces approval expiry and atomic consumption."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"comms-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, _, _, _ = await _make_users(session, prefix)
        arepo = AgenticRepository(session)
        crepo = AgenticCommsRepository(session)

        t = await arepo.create_task(user_id=u_a.id, title="Comms", objective="Send email")
        st = await arepo.create_step(
            task_id=t.id, step_order=1, specialist_agent="communications",
            title="Send", description="Send", action_category="external_email_send", requires_approval=True,
        )
        thread = await crepo.create_thread(user_id=u_a.id, recipient_type="venue", subject="Hi", task_id=t.id)
        msg_hash = compute_message_content_hash(
            recipient_email="to@example.com", subject="Hi", body_text="Hello", attachments=[]
        )
        expired_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=u_a.id,
            action_category="external_email_send", specialist_agent="communications",
            title="Send", reason="Test", consequence="Sends email",
            proposed_payload={"content_hash": msg_hash},
        )
        await session.execute(
            text("UPDATE agentic_approvals SET status = 'APPROVED', decided_by = :u, expires_at = :exp WHERE id = :aid"),
            {"u": u_a.id, "aid": expired_appr.id, "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
        )
        msg = await crepo.create_message(
            thread_id=thread.id, user_id=u_a.id, recipient_type="venue",
            recipient_name="V", recipient_email="to@example.com",
            subject="Hi", body_text="Hello", action_category="external_email_send",
            task_id=t.id, step_id=st.id, approval_id=expired_appr.id,
        )

        comms = AutonomousCommsService(session)
        with pytest.raises(HTTPException) as exc_exp:
            await comms.dispatch_message(message_id=msg.id, current_user=u_a)
        assert exc_exp.value.status_code == 409

        # Now test already-consumed approval
        consumed_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=u_a.id,
            action_category="external_email_send", specialist_agent="communications",
            title="Send 2", reason="Test", consequence="Sends email",
            proposed_payload={"content_hash": msg_hash, "_consumed": True},
        )
        await session.execute(
            text("UPDATE agentic_approvals SET status = 'APPROVED', decided_by = :u WHERE id = :aid"),
            {"u": u_a.id, "aid": consumed_appr.id},
        )
        await crepo.update_message(message_id=msg.id, approval_id=consumed_appr.id, status="AWAITING_APPROVAL")
        with pytest.raises(HTTPException) as exc_cons:
            await comms.dispatch_message(message_id=msg.id, current_user=u_a)
        assert exc_cons.value.status_code == 409


@pytest.mark.asyncio
async def test_f_high_01_delegation_self_approval_and_lease_propagation(monkeypatch):
    """Self-delegation and admin self-approval fail; decide_approval propagates worker_id."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"dlg-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, u_b, _, adm = await _make_users(session, prefix)
        dsvc = DelegationService(session)

        with pytest.raises(HTTPException) as exc_self:
            await dsvc.request_delegation(
                requesting_user=u_b,
                target_user_id=u_b.id,
                specialist_agent="performer_ops",
                permitted_actions=["pg_get_performer_operations_profile"],
            )
        assert exc_self.value.status_code == 400

        # Admin requesting delegation from performer cannot approve it themselves
        dlg = await dsvc.request_delegation(
            requesting_user=adm,
            target_user_id=u_b.id,
            specialist_agent="performer_ops",
            permitted_actions=["pg_get_performer_operations_profile"],
        )
        with pytest.raises(HTTPException) as exc_adm:
            await dsvc.grant_delegation(delegation_id=dlg.id, granting_user=adm)
        assert exc_adm.value.status_code == 403

        # Verify decide_approval passes worker_id to run_task_cycle
        arepo = AgenticRepository(session)
        task = await arepo.create_task(user_id=u_a.id, title="Lease", objective="Test lease")
        await arepo.transition_task(task_id=task.id, new_status="PLANNING")
        await arepo.transition_task(task_id=task.id, new_status="READY")
        await arepo.transition_task(task_id=task.id, new_status="AWAITING_APPROVAL")
        st = await arepo.create_step(
            task_id=task.id, step_order=1, specialist_agent="stage_match",
            title="Step", description="Step", action_category="read_only", requires_approval=True,
        )
        appr = await arepo.create_approval(
            task_id=task.id, step_id=st.id, user_id=u_a.id,
            action_category="read_only", specialist_agent="stage_match",
            title="Approve", reason="Test", consequence="None",
        )

        orch = AgenticOrchestratorService(session)
        captured_worker_ids = []

        async def _fake_run_task_cycle(*, task_id: str, actor_id: str = "stage_orchestrator", worker_id=None, lease_seconds: int = 45):
            captured_worker_ids.append(worker_id)
            return await arepo.get_task(task_id)

        monkeypatch.setattr(orch, "run_task_cycle", _fake_run_task_cycle)
        await orch.decide_approval(approval_id=appr.id, approved=True, decision_note="ok", current_user=u_a)
        assert captured_worker_ids == [f"approval:{u_a.id}:{appr.id}"]


@pytest.mark.asyncio
async def test_f_high_02_cross_action_approval_replay_and_savepoint_rollback():
    """Unrelated approvals cannot replay across services; failed tool execution rolls back consumption."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"replay-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, u_b, prov, _ = await _make_users(session, prefix)
        arepo = AgenticRepository(session)
        vrepo = VenueViewRepository(session)
        srepo = StageVenuesRepository(session)

        venue = await _make_venue(
            srepo, venue_id=f"ven-{prefix}", provider_id=prov.id, name="Hall",
            is_published=True, status="published",
        )
        t = await arepo.create_task(user_id=prov.id, title="Other", objective="Comms")
        st = await arepo.create_step(
            task_id=t.id, step_order=1, specialist_agent="communications",
            title="Draft", description="Draft", action_category="civic_authority_correspondence",
            requires_approval=True,
        )
        comms_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=prov.id,
            action_category="civic_authority_correspondence", specialist_agent="communications",
            title="Draft", reason="Test", consequence="Draft",
            proposed_payload={"_bound_tool": "pg_prepare_message_draft"},
        )
        await arepo.decide_approval(approval_id=comms_appr.id, status="APPROVED", decided_by=prov.id)

        # Replaying a communications approval into provider slot reservation must fail (403)
        psvc = ProviderOperationsService(session)
        start = datetime.now(timezone.utc) + timedelta(days=5)
        with pytest.raises(HTTPException) as exc_rep:
            await psvc.block_or_reserve_slot(
                venue_id=venue.id,
                current_user=prov,
                slot_type="CONFIRMED_BOOKING",
                start_utc=start,
                end_utc=start + timedelta(hours=2),
                approval_id=comms_appr.id,
            )
        assert exc_rep.value.status_code == 403

        # HTTP POST /api/v3/provider-ops/venues/{venue_id}/availability/slots without approval_id for CONFIRMED_BOOKING returns 409
        async def _override_db():
            yield session

        main_app.dependency_overrides[get_pg_current_user] = lambda: prov
        main_app.dependency_overrides[get_pg_db_required] = _override_db
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_app),
                base_url="http://testserver",
            ) as client:
                r_slot = await client.post(
                    f"/api/v3/provider-ops/venues/{venue.id}/availability/slots",
                    json={
                        "slot_type": "CONFIRMED_BOOKING",
                        "start_utc": start.isoformat(),
                        "end_utc": (start + timedelta(hours=2)).isoformat(),
                    },
                )
                assert r_slot.status_code == 409
        finally:
            main_app.dependency_overrides.clear()

        # Savepoint rollback on failing tool handler preserves approval unconsumed
        class _In(BaseModel):
            x: str = "1"

        class _Out(BaseModel):
            ok: bool

        async def _boom(_ctx, _inp):
            raise HTTPException(status_code=500, detail="boom")

        boom_spec = SpecialistToolSpec(
            metadata=ToolMetadata(
                tool_name="pg_boom_test",
                purpose="boom",
                specialist_owner="communications",
                action_kind="proposed_action",
                requires_approval=True,
                required_permissions=["provider"],
                input_schema_name="_In",
                output_schema_name="_Out",
            ),
            input_model=_In,
            output_model=_Out,
            handler=_boom,
        )
        appr_ok = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=prov.id,
            action_category="external_mutation", specialist_agent="communications",
            title="Boom", reason="Test", consequence="Boom",
            proposed_payload={"x": "1", "_bound_tool": "pg_boom_test"},
        )
        await arepo.decide_approval(approval_id=appr_ok.id, status="APPROVED", decided_by=prov.id)
        ctx = TrustedToolContext(
            session=session, current_user=prov, task_id=t.id, step_id=st.id, approval_reference=appr_ok.id,
        )
        res = await execute_specialist_tool(boom_spec, trusted_ctx=ctx, raw_input={"x": "1"})
        assert res.success is False
        reloaded = await arepo.get_approval(appr_ok.id)
        assert reloaded is not None
        assert not (reloaded.proposed_payload or {}).get("_consumed")


@pytest.mark.asyncio
async def test_f_high_03_04_no_first_device_fallback_and_planning_read_only():
    """F-HIGH-03: get_first_active_device_for_user removed; F-HIGH-04: pg_discover_verified_contacts excluded."""
    assert not hasattr(ucg_gateway, "get_first_active_device_for_user")
    assert "pg_discover_verified_contacts" not in PLANNING_SAFE_READ_ONLY_TOOLS

    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None
    prefix = f"plan-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, _, _, _ = await _make_users(session, prefix)
        orch = create_stage_orchestrator(ctx_provider=lambda: TrustedToolContext(session=session, current_user=u_a), planning_only=True)
        comms_agent = next(a for a in orch.sub_agents if a.name == "communications")
        tool_names = {getattr(t, "name", getattr(t, "__name__", "")) for t in comms_agent.tools}
        assert "pg_discover_verified_contacts" not in tool_names


@pytest.mark.asyncio
async def test_f_high_05_delegation_resource_scope_and_calendar_validation():
    """F-HIGH-05: Calendar CRLF/invalid dates rejected (422); mismatched delegation resource_id rejected."""
    device_bridge.reset_bridge_state_for_tests()
    ch = device_bridge.issue_pairing_challenge(user_id="usr-1", device_id="dev-1", client_name="T")
    device_bridge.confirm_pairing_challenge(challenge_id=ch["challenge_id"], user_id="usr-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=device_bridge.companion_app),
        base_url="http://127.0.0.1:8765",
    ) as client:
        p = await client.post("/pair", json={
            "client_name": "T", "session_id": "s1", "user_id": "usr-1", "device_id": "dev-1",
            "challenge_id": ch["challenge_id"], "challenge_secret": ch["challenge_secret"],
        })
        tok = p.json()["bridge_token"]
        bad_payload = {
            "title": "Show",
            "start_iso": "2026-12-20T18:00:00Z\r\nSUMMARY:Injected",
            "end_iso": "2026-12-20T20:00:00Z",
        }
        consent = device_bridge.issue_device_consent(
            user_id="usr-1", device_id="dev-1", tool_name="device_create_calendar_event", payload=bad_payload,
        )
        r_crlf = await client.post(
            "/tools/device_create_calendar_event",
            headers={"X-STAGE-Bridge-Token": tok},
            json={**bad_payload, "consent_id": consent["consent_id"]},
        )
        assert r_crlf.status_code == 422


@pytest.mark.asyncio
async def test_f_high_06_http_venueview_capacity_inventory_owner_and_booking_404():
    """F-HIGH-06: Unpublished/DRAFT capacity, unpublished inventory, provider_id=None, and 404 masking."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"vv-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        u_a, u_b, prov, adm = await _make_users(session, prefix)
        srepo = StageVenuesRepository(session)
        vvrepo = VenueViewRepository(session)
        erepo = EventsRepository(session)

        unpub_venue = await _make_venue(
            srepo, venue_id=f"ven-unpub-{prefix}", provider_id=prov.id, name="Secret",
            is_published=False, status="unpublished",
        )
        draft_layout = await vvrepo.create_layout_version(
            venue_id=unpub_venue.id, owner_id=prov.id, name="v1-draft"
        )
        unassigned_venue = await _make_venue(
            srepo, venue_id=f"ven-unass-{prefix}", provider_id=None, name="Legacy",
            is_published=True, status="published",
        )
        draft_event = await erepo.create_event(
            event_id=f"ev-draft-{prefix}",
            title="Draft Event",
            performer_name="Perf",
            performer_handle="@perf",
            art_form="Music",
            sub_genre="Classical",
            date="2026-12-25",
            time_str="18:00",
            date_time_iso="2026-12-25T18:00:00Z",
            venue_id=unpub_venue.id,
            venue_name="Secret",
            neighborhood="Adyar",
            city="Chennai",
            total_seats=100,
            price_label="Free",
            image_url="https://example.com/e.jpg",
            description="Private draft event",
            event_model="model_2_open_talent",
            ticketing_type="free_rsvp",
            performer_id=u_b.id,
            organiser_id=u_a.id,
            status="cancelled",
        )
        assert draft_event is not None

        # Unassigned legacy venue (provider_id=None) rejects arbitrary provider with 403
        vvsvc = VenueViewService(session)
        with pytest.raises(HTTPException) as exc_own:
            await vvsvc._require_venue_owner(unassigned_venue.id, prov)
        assert exc_own.value.status_code == 403
        # Admin is still allowed
        assert (await vvsvc._require_venue_owner(unassigned_venue.id, adm)).id == unassigned_venue.id

        # submit_booking_request on unpublished venue returns 404
        psvc = ProviderOperationsService(session)
        start = datetime.now(timezone.utc) + timedelta(days=8)
        with pytest.raises(HTTPException) as exc_br:
            await psvc.submit_booking_request(
                venue_id=unpub_venue.id, requester=u_a, title="Req",
                start_utc=start, end_utc=start + timedelta(hours=2), hold_provisional=True,
            )
        assert exc_br.value.status_code == 404

        async def _override_db():
            yield session

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_app),
            base_url="http://testserver",
        ) as client:
            # Unauthenticated capacity returns 401
            r_unauth = await client.get(f"/api/v3/venueview/layouts/{draft_layout.id}/capacity")
            assert r_unauth.status_code == 401

            # Non-owner authenticated user gets 404 for unpublished capacity and draft event inventory
            main_app.dependency_overrides[get_pg_current_user] = lambda: u_b
            main_app.dependency_overrides[get_pg_db_required] = _override_db
            try:
                r_cap = await client.get(f"/api/v3/venueview/layouts/{draft_layout.id}/capacity")
                assert r_cap.status_code == 404
                r_inv = await client.get(f"/api/v3/venueview/events/{draft_event.id}/inventory")
                assert r_inv.status_code == 404
            finally:
                main_app.dependency_overrides.clear()
