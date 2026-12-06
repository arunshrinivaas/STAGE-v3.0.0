"""Task 25.7.3: Autonomous Journey Gmail Integration Tests.

Tests real JourneyCoordinator -> AutonomousCommsService -> GmailOAuthProvider
using httpx.MockTransport and PostgreSQL stage_v3_mig_test (with cleanup).
Never sends real emails.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.main import app
from app.repositories.user_sessions import UserSessionRepository
from app.repositories.users import UserRepository
from app.services.pg_auth import generate_opaque_token, hash_bearer_token
from app.services.pg_comms_engine import GmailOAuthProvider
from app.services.pg_journey_coordinator import JourneyCoordinator

TEST_ENC_KEY = "stage-task-25-7-3-journey-gmail-test-key"


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL") or os.getenv("DATABASE_URL")


async def _cleanup_test_entities(user_ids: List[str], event_ids: List[str], booking_ids: List[str]) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        for bid in booking_ids:
            await session.execute(text("DELETE FROM event_journeys WHERE booking_id = :bid"), {"bid": bid})
            await session.execute(text("DELETE FROM bookings WHERE id = :bid"), {"bid": bid})
        for eid in event_ids:
            await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
        for uid in user_ids:
            await session.execute(text("DELETE FROM communication_followups WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_contacts WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_accounts WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_oauth_states WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM agentic_approvals WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        await session.commit()


def _fake_non_gmail_adapter(calls: List[tuple[str, str, Dict[str, Any]]]):
    async def _dispatch(user_id: str, target_app: str, op: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        calls.append((target_app, op, payload))
        return {"external_id": f"{target_app}-ext-{len(calls)}"}

    return _dispatch


@pytest.mark.asyncio
async def test_audience_oauth_routes_and_isolation(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set DATABASE_URL or LIVE_POSTGRES_TEST_URL.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", TEST_ENC_KEY)
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid-aud-test")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "csec-aud-test")
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    aud1_id = f"usr-aud1-{uuid.uuid4().hex[:8]}"
    aud2_id = f"usr-aud2-{uuid.uuid4().hex[:8]}"
    org_id = f"usr-org1-{uuid.uuid4().hex[:8]}"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == GmailOAuthProvider.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "aud-acc-1", "refresh_token": "aud-ref-1", "expires_in": 3600})
        if url == GmailOAuthProvider.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": "audience.patron@gmail.com", "historyId": "500"})
        if url == GmailOAuthProvider.REVOKE_URL:
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})

    monkeypatch.setattr(
        "app.services.pg_comms_engine.GmailOAuthProvider._client",
        lambda self, timeout=None: httpx.AsyncClient(timeout=timeout or 10.0, transport=httpx.MockTransport(handler)),
    )

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            sess_repo = UserSessionRepository(session)
            aud1 = await users_repo.create(user_id=aud1_id, name="Audience One", email=f"{aud1_id}@example.com", password_hash="x", role="audience", username=aud1_id)
            aud2 = await users_repo.create(user_id=aud2_id, name="Audience Two", email=f"{aud2_id}@example.com", password_hash="x", role="audience", username=aud2_id)
            org = await users_repo.create(user_id=org_id, name="Organiser", email=f"{org_id}@example.com", password_hash="x", role="organiser", username=org_id)
            tok_aud1 = generate_opaque_token()
            tok_aud2 = generate_opaque_token()
            tok_org = generate_opaque_token()
            from datetime import datetime, timedelta, timezone
            exp = datetime.now(timezone.utc) + timedelta(days=1)
            await sess_repo.create_session(session_id=f"sess-{uuid.uuid4().hex[:8]}", user_id=aud1.id, role=aud1.role, token_hash=hash_bearer_token(tok_aud1), expires_at=exp)
            await sess_repo.create_session(session_id=f"sess-{uuid.uuid4().hex[:8]}", user_id=aud2.id, role=aud2.role, token_hash=hash_bearer_token(tok_aud2), expires_at=exp)
            await sess_repo.create_session(session_id=f"sess-{uuid.uuid4().hex[:8]}", user_id=org.id, role=org.role, token_hash=hash_bearer_token(tok_org), expires_at=exp)
            await session.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # 1. Audience user starts & completes their own Gmail OAuth flow
            r_start = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok_aud1}"},
                json={"redirectUri": "http://localhost:3000/dashboard/audience"},
            )
            assert r_start.status_code == 200
            state = r_start.json()["state"]
            assert "accounts.google.com" in r_start.json()["authorization_url"]

            r_cb = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {tok_aud1}"},
                json={"code": "aud-code", "redirectUri": "http://localhost:3000/dashboard/audience", "state": state},
            )
            assert r_cb.status_code == 200
            acct_data = r_cb.json()
            assert acct_data["account_email"] == "audience.patron@gmail.com"
            assert "encrypted_access_token" not in acct_data

            # 2. Audience user 2 cannot see or revoke audience user 1's account
            r_list2 = await client.get("/api/v3/agentic/comms/accounts", headers={"Authorization": f"Bearer {tok_aud2}"})
            assert r_list2.status_code == 200
            assert r_list2.json() == []

            r_del2 = await client.delete(
                f"/api/v3/agentic/comms/accounts/{acct_data['id']}",
                headers={"Authorization": f"Bearer {tok_aud2}"},
            )
            assert r_del2.status_code == 403

            # 3. Audience user still blocked from organiser-only comms workspace
            r_ws_aud = await client.get("/api/v3/agentic/comms", headers={"Authorization": f"Bearer {tok_aud1}"})
            assert r_ws_aud.status_code == 403

            # 4. Organiser retains access to organiser-only comms workspace
            r_ws_org = await client.get("/api/v3/agentic/comms", headers={"Authorization": f"Bearer {tok_org}"})
            assert r_ws_org.status_code == 200

            # 5. Audience user 1 revokes their own account
            r_del1 = await client.delete(
                f"/api/v3/agentic/comms/accounts/{acct_data['id']}",
                headers={"Authorization": f"Bearer {tok_aud1}"},
            )
            assert r_del1.status_code == 200
            assert r_del1.json()["status"] == "REVOKED"
    finally:
        await _cleanup_test_entities([aud1_id, aud2_id, org_id], [], [])
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_journey_gmail_full_lifecycle_security_and_reliability(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set DATABASE_URL or LIVE_POSTGRES_TEST_URL.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", TEST_ENC_KEY)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-jg-{uuid.uuid4().hex[:8]}"
    eid = f"evt-jg-{uuid.uuid4().hex[:8]}"
    bid = f"bkg-jg-{uuid.uuid4().hex[:8]}"
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}"

    send_state = {"count": 0, "timeout_mode": None}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == GmailOAuthProvider.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "jrn-acc-1", "refresh_token": "jrn-ref-1", "expires_in": 3600})
        if url == GmailOAuthProvider.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": "patron.journey@gmail.com", "historyId": "800"})
        if url == GmailOAuthProvider.SEND_URL:
            if send_state["timeout_mode"] is not None:
                raise httpx.ReadTimeout("Simulated send timeout")
            send_state["count"] += 1
            return httpx.Response(200, json={"id": f"gm-jrn-{send_state['count']}", "threadId": f"gt-jrn-{send_state['count']}"})
        if url.startswith(GmailOAuthProvider.MESSAGE_URL) and ("rfc822msgid:" in url or "rfc822msgid%3A" in url):
            if send_state["timeout_mode"] == "reconcile_found":
                return httpx.Response(200, json={"messages": [{"id": "gm-jrn-reconciled", "threadId": "gt-jrn-reconciled"}]})
            return httpx.Response(200, json={"messages": []})
        if url == GmailOAuthProvider.REVOKE_URL:
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})

    provider = GmailOAuthProvider(
        client_id="cid-jrn",
        client_secret="csec-jrn",
        transport=httpx.MockTransport(handler),
        max_retries=1,
        backoff_base_seconds=0.01,
    )

    non_gmail_calls: List[tuple[str, str, Dict[str, Any]]] = []

    def _make_coord(sess) -> JourneyCoordinator:
        async def _hybrid(user_id: str, target_app: str, op: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            if target_app == "gmail":
                return await JourneyCoordinator(sess, email_provider=provider)._dispatch_external(
                    user_id=user_id, target_app=target_app, operation_type=op, payload=payload
                )
            return await _fake_non_gmail_adapter(non_gmail_calls)(user_id, target_app, op, payload)

        return JourneyCoordinator(sess, adapter_dispatcher=_hybrid, email_provider=provider)

    try:
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=uid,
                name="Journey Patron",
                email=f"{uid}@example.com",
                password_hash="x",
                role="audience",
                username=uid,
            )
            await session.execute(
                text(
                    """
                    INSERT INTO events (
                        id, title, performer_id, performer_name, performer_handle,
                        art_form, sub_genre, date, time, date_time_iso,
                        venue_id, venue_name, neighborhood, city, total_seats, available_seats, price_label,
                        seat_status, image_url, description, status, event_model, ticketing_type
                    )
                    VALUES (
                        :eid, 'Classical Evening', 'perf-1', 'Artist', '@artist',
                        'Music', 'Classical', '2026-12-28', '7:00 PM', '2026-12-28T19:00:00',
                        'venue-01', 'Star Theatre', 'North', 'Kolkata',
                        50, 49, '₹500', 'available', '/images/events/evt-01-sitar-cello.svg',
                        'Journey Gmail test event', 'scheduled', 'model_1_commercial', 'paid_pass'
                    )
                    """
                ),
                {"eid": eid},
            )
            await session.execute(
                text(
                    """
                    INSERT INTO bookings (
                        id, booking_code, event_id, user_id, event_title, event_art_form,
                        event_date, event_time, venue_name, city, ticket_count,
                        total_paid, currency, attendee_name, attendee_email, qr_code_placeholder, status, booked_at
                    )
                    VALUES (
                        :bid, :bcode, :eid, :uid, 'Classical Evening', 'Music',
                        '2026-12-28', '7:00 PM', 'Star Theatre', 'Kolkata',
                        1, 500.00, 'INR', 'Journey Patron', :email, :bcode, 'confirmed', NOW()
                    )
                    """
                ),
                {"bid": bid, "bcode": bcode, "eid": eid, "uid": uid, "email": user.email},
            )
            await session.commit()

        # 4 & 5. Booking confirmation prepares email; missing Gmail connection -> REQUIRES_PERMISSION (no fabricated ID!)
        async with factory() as session:
            coord = _make_coord(session)
            d1 = await coord.prepare_journey_for_booking(booking_id=bid, source_outbox_event_id="obx-1")
            # 9. Duplicate outbox delivery is idempotent
            d2 = await coord.prepare_journey_for_booking(booking_id=bid, source_outbox_event_id="obx-1")
            assert d1["journey"]["id"] == d2["journey"]["id"]
            jid = d1["journey"]["id"]

            exec_no_gmail = await coord.approve_and_execute_journey(journey_id=jid, user_id=uid, decision="approved_all")
            by_app = {a["target_app"]: a for a in exec_no_gmail["actions"]}
            assert by_app["gmail"]["status"] == "REQUIRES_PERMISSION"
            assert by_app["gmail"]["external_object_id"] is None
            assert exec_no_gmail["journey"]["status"] == "PARTIAL_ATTENTION"
            assert send_state["count"] == 0
            await session.commit()

        # Connect user's Gmail account, then tamper test & real mocked send
        async with factory() as session:
            from app.services.pg_comms_engine import AutonomousCommsService
            comms = AutonomousCommsService(session, provider=provider)
            st = await comms.start_gmail_oauth(user_id=uid, redirect_uri="http://localhost:3000/dashboard/audience")
            await comms.complete_gmail_oauth(
                user_id=uid, code="c1", redirect_uri="http://localhost:3000/dashboard/audience", state=st["state"]
            )
            await session.commit()

        # 7. Tampering with communication_messages after approval is rejected
        async with factory() as session:
            coord = _make_coord(session)
            detail = await coord.get_journey_detail(jid, uid)
            gmail_act = next(a for a in detail["actions"] if a["target_app"] == "gmail")
            cmsg_id = gmail_act["payload_json"]["communication_message_id"]
            await session.execute(
                text("UPDATE communication_messages SET body_text = 'Tampered body!' WHERE id = :mid"),
                {"mid": cmsg_id},
            )
            await session.commit()

        async with factory() as session:
            coord = _make_coord(session)
            retry_tamper = await coord.retry_failed_actions(journey_id=jid, user_id=uid)
            gmail_after_tamper = next(a for a in retry_tamper["actions"] if a["target_app"] == "gmail")
            assert gmail_after_tamper["status"] != "COMPLETED"
            assert send_state["count"] == 0
            # Restore original body
            await session.execute(
                text("UPDATE communication_messages SET body_text = :body, status = 'APPROVED' WHERE id = :mid"),
                {"body": gmail_act["payload_json"]["body"], "mid": cmsg_id},
            )
            await session.commit()

        # 8, 10, 15. Concurrent dispatch & backend restart simulation -> sends EXACTLY ONCE and persists gm-jrn-1
        async def _concurrent_retry():
            async with factory() as s_c:
                c_c = _make_coord(s_c)
                res = await c_c.retry_failed_actions(journey_id=jid, user_id=uid)
                await s_c.commit()
                return res

        await asyncio.gather(_concurrent_retry(), _concurrent_retry(), return_exceptions=True)
        assert send_state["count"] == 1

        # Fresh session (simulated backend restart) -> retry does NOT resend
        async with factory() as session:
            coord_restart = _make_coord(session)
            after_restart = await coord_restart.retry_failed_actions(journey_id=jid, user_id=uid)
            assert send_state["count"] == 1
            gmail_done = next(a for a in after_restart["actions"] if a["target_app"] == "gmail")
            assert gmail_done["status"] == "COMPLETED"
            assert gmail_done["external_object_id"] == "gm-jrn-1"
            assert "gm-jrn-1" in (after_restart["journey"]["email_message_ids_json"] or [])

            # 12. Event modification -> new PENDING_APPROVAL email even when require_email_approval=False!
            await coord_restart.repo.upsert_policy(uid, {"require_email_approval": False})
            sync_res = await coord_restart.sync_event_changes(
                event_id=eid,
                new_date="2026-12-29",
                new_time="8:00 PM",
                change_reason="Moved to Dec 29 at 8:00 PM",
            )
            upd_gmail = [a for a in sync_res[0]["actions"] if a["target_app"] == "gmail" and ":update:" in a["idempotency_key"]]
            assert len(upd_gmail) == 1
            assert upd_gmail[0]["status"] == "PENDING_APPROVAL"
            assert send_state["count"] == 1

            # 11. Timeout on update email -> UNKNOWN_OUTCOME when not found
            send_state["timeout_mode"] = "reconcile_missing"
            exec_unk = await coord_restart.approve_and_execute_journey(
                journey_id=jid, user_id=uid, decision="approved_selected", selected_action_ids=[upd_gmail[0]["id"]]
            )
            unk_act = next(a for a in exec_unk["actions"] if a["id"] == upd_gmail[0]["id"])
            assert unk_act["status"] == "UNKNOWN_OUTCOME"
            send_state["timeout_mode"] = None

            # 13. Cancellation notification prepared ONLY when booking/event is actually cancelled
            await session.execute(text("UPDATE bookings SET status = 'cancelled' WHERE id = :bid"), {"bid": bid})
            cancel_res = await coord_restart.cancel_journey(booking_id=bid, reason="User cancelled")
            cancel_gmail = [a for a in cancel_res["actions"] if a["target_app"] == "gmail" and ":cancel:" in a["idempotency_key"]]
            assert len(cancel_gmail) == 1
            assert cancel_gmail[0]["status"] == "PENDING_APPROVAL"
            await session.commit()
    finally:
        await _cleanup_test_entities([uid], [eid], [bid])
        await pg_mod.dispose_postgres_engine()
