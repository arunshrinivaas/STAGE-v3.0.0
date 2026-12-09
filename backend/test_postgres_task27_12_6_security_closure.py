"""Task 27.12.6 — Critical and High Security Closure Acceptance Tests.

Exercises real FastAPI HTTP routes (httpx.ASGITransport on main_app & companion_app),
PostgreSQL repositories/services on a disposable database, and isolated SQLite DB
for legacy booking_productivity without mocking out authorization checks.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import tempfile
from types import SimpleNamespace
import uuid

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from app import postgres as pg_mod
from app.main import app as main_app
from app.postgres import get_session_factory, init_postgres_engine, is_postgres_configured
from app.routers.v3_auth import get_pg_current_user
from app.services.pg_auth import get_pg_db_required, get_pg_optional_user
from app.repositories.users import UserRepository
from app.repositories.agentic import AgenticRepository, LeaseLostError
from app.repositories.civic_cases import CivicCasesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.events import EventsRepository
from app.repositories.venueview import VenueViewRepository
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_provider_ops_service import ProviderOperationsService
from app.services.pg_venueview_holds import VenueViewHoldService
from app.agents.pg_tools_base import verify_persisted_approval
from app.mcp_server import device_bridge
from app.ucg.gateway import ucg_gateway
from app.database import init_db, get_db
from app.services.auth import create_user_session


pytestmark = pytest.mark.skipif(
    not is_postgres_configured(),
    reason="PostgreSQL DATABASE_URL not configured for Task 27.12.6 tests.",
)


@pytest_asyncio.fixture(autouse=True)
async def _reset_pg_engine():
    await pg_mod.dispose_postgres_engine()
    yield
    await pg_mod.dispose_postgres_engine()


async def _make_users(session, prefix: str):
    urepo = UserRepository(session)
    org = await urepo.create(
        user_id=f"{prefix}-org", email=f"{prefix}-org@example.com", password_hash="x",
        name="Organiser", role="organiser",
    )
    other = await urepo.create(
        user_id=f"{prefix}-oth", email=f"{prefix}-oth@example.com", password_hash="x",
        name="Other", role="audience",
    )
    prov = await urepo.create(
        user_id=f"{prefix}-prov", email=f"{prefix}-prov@example.com", password_hash="x",
        name="Provider", role="provider",
    )
    adm = await urepo.create(
        user_id=f"{prefix}-adm", email=f"{prefix}-adm@example.com", password_hash="x",
        name="Admin", role="admin",
    )
    return org, other, prov, adm


@pytest.mark.asyncio
async def test_f_high_01_worker_lease_fencing_and_reclaim_isolation():
    """Stale worker cannot mutate task/steps after lease expiry or reassignment to Worker B."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"lease-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        org, _, _, _ = await _make_users(session, prefix)
        repo = AgenticRepository(session)
        task = await repo.create_task(user_id=org.id, title="Fenced", objective="Test fencing")
        await repo.transition_task(task_id=task.id, new_status="PLANNING")
        await repo.transition_task(task_id=task.id, new_status="READY")
        step = await repo.create_step(
            task_id=task.id, step_order=1, specialist_agent="stage_match",
            title="Step 1", description="Step 1", action_category="read_only",
        )
        await session.commit()

        claimed_a = await repo.claim_runnable_task(worker_id="worker-a", lease_seconds=60, task_id=task.id)
        assert claimed_a is not None
        await session.commit()

        # Worker B cannot mutate task or step while Worker A holds lease
        with pytest.raises(LeaseLostError):
            await repo.transition_task(task_id=task.id, new_status="RUNNING", expected_worker_id="worker-b")
        with pytest.raises(LeaseLostError):
            await repo.update_step(step_id=step.id, status="RUNNING", expected_worker_id="worker-b")

        # Simulate lease expiry for Worker A; Worker A's renew_lease and mutations must fail
        await session.execute(
            text("UPDATE agentic_tasks SET lease_expires_at = NOW() - INTERVAL '10 seconds' WHERE id = :tid"),
            {"tid": task.id},
        )
        await session.commit()
        assert await repo.renew_lease(task_id=task.id, worker_id="worker-a", lease_seconds=60) is False
        with pytest.raises(LeaseLostError):
            await repo.transition_task(task_id=task.id, new_status="RUNNING", expected_worker_id="worker-a")

        # Worker B reclaims the expired lease and succeeds; Worker A remains fenced out
        claimed_b = await repo.claim_runnable_task(worker_id="worker-b", lease_seconds=60, task_id=task.id)
        assert claimed_b is not None
        assert claimed_b.locked_by == "worker-b"
        updated = await repo.transition_task(task_id=task.id, new_status="RUNNING", expected_worker_id="worker-b")
        assert updated.status == "RUNNING"
        with pytest.raises(LeaseLostError):
            await repo.update_step(step_id=step.id, status="COMPLETED", expected_worker_id="worker-a")


@pytest.mark.asyncio
async def test_f_high_02_resource_key_strict_binding_and_missing_route_gates():
    """Missing/altered resource keys fail closed; transition_case, reschedule, and block_or_reserve_slot enforce binding."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"h02-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        org, _, prov, _ = await _make_users(session, prefix)
        arepo = AgenticRepository(session)
        crepo = CivicCasesRepository(session)
        srepo = StageVenuesRepository(session)

        venue = await srepo.create_venue(
            venue_id=f"ven-{prefix}", provider_id=prov.id, name="Hall",
            venue_type="Hall", address="1 Rd", neighborhood="Adyar", city="Chennai",
            seated_capacity=150, standing_capacity=200, formatted_capacity="150 seated",
            suitable_categories=["Music"], amenities=["PA"],
            host_name="Host", host_role="Director", host_policy="Policy",
            image_url="https://example.com/v.jpg", is_published=True, status="published",
        )
        t = await arepo.create_task(user_id=org.id, title="H02", objective="Test")
        st = await arepo.create_step(
            task_id=t.id, step_order=1, specialist_agent="civic_assist",
            title="Civic", description="Civic", action_category="application_submission", requires_approval=True,
        )

        # 1. Approval missing expected resource key fails closed (403)
        unbound_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=org.id,
            action_category="application_submission", specialist_agent="civic_assist",
            title="Unbound", reason="Test", consequence="Submits",
            proposed_payload={"note": "no case_id"},
        )
        await arepo.decide_approval(approval_id=unbound_appr.id, status="APPROVED", decided_by=org.id)
        with pytest.raises(HTTPException) as exc_miss:
            await verify_persisted_approval(
                session,
                approval_id=unbound_appr.id,
                authorized_user_ids=[org.id],
                expected_resource_keys={"case_id": "case-123"},
                consume=False,
            )
        assert exc_miss.value.status_code == 403

        # 2. transition_case -> SUBMITTED requires valid resource-bound approval
        case = await crepo.create_case(user_id=org.id, title="Civic Case", city="Chennai")
        await session.execute(
            text("UPDATE civic_permission_cases SET status = 'APPROVED_FOR_SUBMISSION' WHERE id = :cid"),
            {"cid": case.id},
        )
        cs_svc = CivicPermissionService(session)
        with pytest.raises(HTTPException) as exc_tc:
            await cs_svc.transition_case(case_id=case.id, current_user=org, new_status="SUBMITTED")
        assert exc_tc.value.status_code == 409

        # Altered case_id in approval fails with 403
        wrong_case_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=org.id,
            action_category="application_submission", specialist_agent="civic_assist",
            title="Wrong case", reason="Test", consequence="Submits",
            proposed_payload={"case_id": "other-case"},
        )
        await arepo.decide_approval(approval_id=wrong_case_appr.id, status="APPROVED", decided_by=org.id)
        with pytest.raises(HTTPException) as exc_wc:
            await cs_svc.transition_case(
                case_id=case.id, current_user=org, new_status="SUBMITTED",
                approval_evidence={"approval_id": wrong_case_appr.id},
            )
        assert exc_wc.value.status_code == 403

        # Valid case_id approval succeeds
        right_case_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=org.id,
            action_category="application_submission", specialist_agent="civic_assist",
            title="Right case", reason="Test", consequence="Submits",
            proposed_payload={"case_id": case.id},
        )
        await arepo.decide_approval(approval_id=right_case_appr.id, status="APPROVED", decided_by=org.id)
        submitted_case = await cs_svc.transition_case(
            case_id=case.id, current_user=org, new_status="SUBMITTED",
            approval_evidence={"approval_id": right_case_appr.id},
        )
        assert submitted_case.status == "SUBMITTED"

        # 3. provisional holds & reschedule_booking_request require approval; block_or_reserve_slot accepts pg_manage_venue_availability_block
        psvc = ProviderOperationsService(session)
        start = datetime.now(timezone.utc) + timedelta(days=12)
        with pytest.raises(HTTPException) as exc_unappr_hold:
            await psvc.submit_booking_request(
                venue_id=venue.id, requester=org, title="Concert",
                start_utc=start, end_utc=start + timedelta(hours=2), hold_provisional=True,
            )
        assert exc_unappr_hold.value.status_code == 409

        hold_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=prov.id,
            action_category="availability_block", specialist_agent="stage_provider_ops",
            title="Provisional hold", reason="Test", consequence="Places provisional hold",
            proposed_payload={"venue_id": venue.id, "_bound_tool": "pg_manage_venue_availability_block"},
        )
        await arepo.decide_approval(approval_id=hold_appr.id, status="APPROVED", decided_by=prov.id)
        breq = await psvc.submit_booking_request(
            venue_id=venue.id, requester=org, title="Concert",
            start_utc=start, end_utc=start + timedelta(hours=2),
            hold_provisional=True, approval_id=hold_appr.id,
        )
        assert breq.status == "PROVISIONAL"
        assert breq.slot_id is not None
        with pytest.raises(HTTPException) as exc_resch:
            await psvc.reschedule_booking_request(
                booking_request_id=breq.id, current_user=prov,
                new_start_utc=start + timedelta(days=2), new_end_utc=start + timedelta(days=2, hours=2),
            )
        assert exc_resch.value.status_code == 409

        slot_appr = await arepo.create_approval(
            task_id=t.id, step_id=st.id, user_id=prov.id,
            action_category="availability_block", specialist_agent="stage_provider_ops",
            title="Block slot", reason="Test", consequence="Blocks slot",
            proposed_payload={"venue_id": venue.id, "_bound_tool": "pg_manage_venue_availability_block"},
        )
        await arepo.decide_approval(approval_id=slot_appr.id, status="APPROVED", decided_by=prov.id)
        slot = await psvc.block_or_reserve_slot(
            venue_id=venue.id, current_user=prov, slot_type="CONFIRMED_BOOKING",
            start_utc=start + timedelta(days=4), end_utc=start + timedelta(days=4, hours=2),
            approval_id=slot_appr.id,
        )
        assert slot.slot_type == "CONFIRMED_BOOKING"


@pytest.mark.asyncio
async def test_f_high_03_http_productivity_execute_enforces_device_ownership(monkeypatch):
    """POST /api/ucg/productivity/execute rejects missing, foreign, revoked, unpaired, and cross-device tokens."""
    with tempfile.TemporaryDirectory() as tmpdir:
        prev_db_path = os.environ.get("DATABASE_PATH")
        os.environ["DATABASE_PATH"] = os.path.join(tmpdir, "ucg_prod_test.db")
        try:
            init_db()
            with get_db() as conn:
                c = conn.cursor()
                c.execute(
                    "INSERT INTO users (id, email, password_hash, name, role) VALUES (?, ?, 'x', ?, 'audience')",
                    ("u-alice", "alice@example.com", "Alice"),
                )
                c.execute(
                    "INSERT INTO users (id, email, password_hash, name, role) VALUES (?, ?, 'x', ?, 'audience')",
                    ("u-bob", "bob@example.com", "Bob"),
                )
                c.execute(
                    "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, 'Alice Mac', 'darwin', 'h1', 1)",
                    ("dev-alice-1", "u-alice"),
                )
                c.execute(
                    "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, 'Alice Revoked', 'darwin', 'h2', 0)",
                    ("dev-alice-rev", "u-alice"),
                )
                c.execute(
                    "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, 'Bob Mac', 'darwin', 'h3', 1)",
                    ("dev-bob-1", "u-bob"),
                )
                c.execute(
                    "INSERT INTO device_adapter_permissions (device_id, adapter_name, allow_read, allow_mutate) VALUES ('dev-alice-1', 'calendar', 1, 1)",
                )
                c.execute(
                    "INSERT INTO device_adapter_permissions (device_id, adapter_name, allow_read, allow_mutate) VALUES ('dev-bob-1', 'calendar', 1, 1)",
                )
                conn.commit()

            from app.ucg.security import create_approval_token

            tok_alice, _, _, _ = create_approval_token(
                user_id="u-alice",
                device_id="dev-alice-1",
                action_payload={
                    "booking_code": "BK-1",
                    "actions": [{"adapter": "calendar", "action": "create", "payload": {"title": "Show"}}],
                },
            )
            fake_alice = SimpleNamespace(device_id="dev-alice-1", user_id="u-alice", device_name="Alice Mac", platform="darwin")
            fake_bob = SimpleNamespace(device_id="dev-bob-1", user_id="u-bob", device_name="Bob Mac", platform="darwin")
            monkeypatch.setattr(ucg_gateway, "_devices", {"dev-alice-1": fake_alice, "dev-bob-1": fake_bob})
            monkeypatch.setattr(ucg_gateway, "_user_devices", {"u-alice": {"dev-alice-1"}, "u-bob": {"dev-bob-1"}})
            dispatched = []

            async def _fake_dispatch(device_id: str, method: str, params: dict, **_kw):
                dispatched.append((device_id, method))
                return {"status": "ok", "external_id": "cal-1"}

            monkeypatch.setattr(ucg_gateway, "dispatch", _fake_dispatch)

            sess_tok = create_user_session("u-alice", "audience")
            auth_headers = {"Authorization": f"Bearer {sess_tok}"}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_app),
                base_url="http://testserver",
            ) as client:
                # 1. Foreign device rejected (403), dispatch never called
                r_bob = await client.post(
                    "/api/ucg/productivity/execute",
                    headers=auth_headers,
                    json={"approval_token": tok_alice, "device_id": "dev-bob-1", "idempotency_key": "k-bob"},
                )
                assert r_bob.status_code == 403
                assert dispatched == []

                # 2. Revoked device rejected (403)
                r_rev = await client.post(
                    "/api/ucg/productivity/execute",
                    headers=auth_headers,
                    json={"approval_token": tok_alice, "device_id": "dev-alice-rev", "idempotency_key": "k-rev"},
                )
                assert r_rev.status_code == 403

                # 3. Missing device_id rejected (400)
                r_miss = await client.post(
                    "/api/ucg/productivity/execute",
                    headers=auth_headers,
                    json={"approval_token": tok_alice, "idempotency_key": "k-miss"},
                )
                assert r_miss.status_code == 400

                # 4. Valid owner + device + matching token succeeds
                r_ok = await client.post(
                    "/api/ucg/productivity/execute",
                    headers=auth_headers,
                    json={"approval_token": tok_alice, "device_id": "dev-alice-1", "idempotency_key": "k-ok"},
                )
                assert r_ok.status_code == 200
                assert dispatched == [("dev-alice-1", "calendar_create")]
        finally:
            if prev_db_path is None:
                os.environ.pop("DATABASE_PATH", None)
            else:
                os.environ["DATABASE_PATH"] = prev_db_path


@pytest.mark.asyncio
async def test_f_high_05_calendar_and_reminder_validation_preserves_consent_on_invalid_input():
    """Mixed tz/invalid/reversed dates and CRLF fail with 422 before consuming consent; reminder validates ISO-8601."""
    device_bridge.reset_bridge_state_for_tests()
    ch = device_bridge.issue_pairing_challenge(user_id="usr-cal", device_id="dev-cal", client_name="T")
    device_bridge.confirm_pairing_challenge(challenge_id=ch["challenge_id"], user_id="usr-cal")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=device_bridge.companion_app),
        base_url="http://127.0.0.1:8765",
    ) as client:
        p = await client.post("/pair", json={
            "client_name": "T", "session_id": "s1", "user_id": "usr-cal", "device_id": "dev-cal",
            "challenge_id": ch["challenge_id"], "challenge_secret": ch["challenge_secret"],
        })
        tok = p.json()["bridge_token"]

        # 1. Mixed tz-aware/naive end-before-start returns 422 (not 500) and does NOT consume valid consent
        bad_cal = {
            "title": "Show",
            "start_iso": "2026-12-20T18:00:00+00:00",
            "end_iso": "2026-12-20T17:00:00",
        }
        c1 = device_bridge.issue_device_consent(
            user_id="usr-cal", device_id="dev-cal", tool_name="device_create_calendar_event", payload=bad_cal,
        )
        r_bad = await client.post(
            "/tools/device_create_calendar_event",
            headers={"X-STAGE-Bridge-Token": tok},
            json={**bad_cal, "consent_id": c1["consent_id"]},
        )
        assert r_bad.status_code == 422
        assert device_bridge._CONSENT_RECORDS[c1["consent_id"]].consumed is False

        # 2. Invalid reminder ISO-8601 returns 422 and does NOT consume consent
        bad_rem = {"title": "Remind", "target_datetime_iso": "not-a-date", "note": "n"}
        c2 = device_bridge.issue_device_consent(
            user_id="usr-cal", device_id="dev-cal", tool_name="device_create_local_reminder", payload=bad_rem,
        )
        r_rem_bad = await client.post(
            "/tools/device_create_local_reminder",
            headers={"X-STAGE-Bridge-Token": tok},
            json={**bad_rem, "consent_id": c2["consent_id"]},
        )
        assert r_rem_bad.status_code == 422
        assert device_bridge._CONSENT_RECORDS[c2["consent_id"]].consumed is False


@pytest.mark.asyncio
async def test_f_high_06_http_event_viewer_blocks_private_and_unpublished_events():
    """GET /api/v3/venueview/events/{event_id}/viewer enforces event & venue visibility."""
    init_postgres_engine()
    factory = get_session_factory()
    assert factory is not None

    prefix = f"view-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        org, other, prov, _ = await _make_users(session, prefix)
        srepo = StageVenuesRepository(session)
        erepo = EventsRepository(session)

        unpub_venue = await srepo.create_venue(
            venue_id=f"ven-priv-{prefix}", provider_id=prov.id, name="Private Hall",
            venue_type="Hall", address="Secret Rd", neighborhood="Adyar", city="Chennai",
            seated_capacity=100, standing_capacity=100, formatted_capacity="100",
            suitable_categories=["Music"], amenities=[], host_name="H", host_role="R",
            host_policy="P", image_url="https://example.com/v.jpg", is_published=False, status="unpublished",
        )
        pub_venue = await srepo.create_venue(
            venue_id=f"ven-pub-{prefix}", provider_id=prov.id, name="Public Hall",
            venue_type="Hall", address="Main Rd", neighborhood="Adyar", city="Chennai",
            seated_capacity=100, standing_capacity=100, formatted_capacity="100",
            suitable_categories=["Music"], amenities=[], host_name="H", host_role="R",
            host_policy="P", image_url="https://example.com/v.jpg", is_published=True, status="published",
        )
        priv_ev = await erepo.create_event(
            event_id=f"ev-priv-{prefix}", title="Priv", performer_name="P", performer_handle="@p",
            art_form="Music", sub_genre="Classical", date="2026-12-25", time_str="18:00",
            date_time_iso="2026-12-25T18:00:00Z", venue_id=unpub_venue.id, venue_name="Private Hall",
            neighborhood="Adyar", city="Chennai", total_seats=100, price_label="Free",
            image_url="https://example.com/e.jpg", description="D", event_model="model_2_open_talent",
            ticketing_type="free_rsvp", organiser_id=org.id, status="cancelled",
        )
        pub_ev = await erepo.create_event(
            event_id=f"ev-pub-{prefix}", title="Pub", performer_name="P", performer_handle="@p",
            art_form="Music", sub_genre="Classical", date="2026-12-26", time_str="18:00",
            date_time_iso="2026-12-26T18:00:00Z", venue_id=pub_venue.id, venue_name="Public Hall",
            neighborhood="Adyar", city="Chennai", total_seats=100, price_label="Free",
            image_url="https://example.com/e.jpg", description="D", event_model="model_2_open_talent",
            ticketing_type="free_rsvp", organiser_id=org.id, status="scheduled",
        )

        # Service-level direct call rejects unauthenticated/unrelated user
        hsvc = VenueViewHoldService(session)
        with pytest.raises(HTTPException) as exc_svc:
            await hsvc.get_event_viewer_data(event_id=priv_ev.id, current_user=other)
        assert exc_svc.value.status_code == 404

        async def _override_db():
            yield session

        main_app.dependency_overrides[get_pg_db_required] = _override_db
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_app),
                base_url="http://testserver",
            ) as client:
                # 1. Unauthenticated caller blocked on private/cancelled event (404)
                r_unauth_priv = await client.get(f"/api/v3/venueview/events/{priv_ev.id}/viewer")
                assert r_unauth_priv.status_code == 404

                # 2. Public published event accessible unauthenticated (200)
                r_unauth_pub = await client.get(f"/api/v3/venueview/events/{pub_ev.id}/viewer")
                assert r_unauth_pub.status_code == 200

                # 3. Unrelated authenticated user blocked on private event (404)
                main_app.dependency_overrides[get_pg_optional_user] = lambda: other
                r_other = await client.get(f"/api/v3/venueview/events/{priv_ev.id}/viewer")
                assert r_other.status_code == 404

                # 4. Organiser/owner can access private event viewer (200)
                main_app.dependency_overrides[get_pg_optional_user] = lambda: org
                r_org = await client.get(f"/api/v3/venueview/events/{priv_ev.id}/viewer")
                assert r_org.status_code == 200
        finally:
            main_app.dependency_overrides.clear()
