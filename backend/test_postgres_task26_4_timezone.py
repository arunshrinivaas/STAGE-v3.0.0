from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from app import postgres as pg
from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.user_settings import UserSettingsRepository
from app.repositories.users import UserRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_reminders import router as v3_reminders_router
from app.services.pg_comms_engine import AutonomousCommsService, GmailOAuthProvider, encrypt_secret
from app.services.timezone_service import (
    DEFAULT_TIMEZONE,
    local_to_utc,
    parse_local_date_time_to_utc,
    utc_to_local,
    validate_iana_timezone,
)


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _build_tz_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v3_auth_router)
    app.include_router(v3_reminders_router)
    return app


# ---------------------------------------------------------------------------
# 1. Unit tests: IANA validation, UTC conversions & DST transitions
# ---------------------------------------------------------------------------


def test_iana_validation_rejects_invalid_identifiers() -> None:
    assert validate_iana_timezone("Asia/Kolkata").key == "Asia/Kolkata"
    assert validate_iana_timezone("America/New_York").key == "America/New_York"

    for bad in ("", "   ", "Mars/Olympus", "Invalid/Zone", "IST"):
        with pytest.raises(HTTPException) as exc:
            validate_iana_timezone(bad)
        assert exc.value.status_code == 400


def test_utc_to_local_and_local_to_utc_conversions() -> None:
    # 2026-06-15 19:00 EDT (UTC-4) == 2026-06-15 23:00 UTC
    utc_dt = parse_local_date_time_to_utc("2026-06-15", "19:00", "America/New_York")
    assert utc_dt == datetime(2026, 6, 15, 23, 0, tzinfo=timezone.utc)

    # Converting same UTC instant to Asia/Kolkata (UTC+5:30) yields 2026-06-16 04:30+05:30
    ist_dt = utc_to_local(utc_dt, "Asia/Kolkata")
    assert ist_dt.strftime("%Y-%m-%d %H:%M") == "2026-06-16 04:30"


def test_dst_nonexistent_and_ambiguous_times() -> None:
    # Spring forward in America/New_York: 2026-03-08 02:30 does not exist
    spring_naive = datetime(2026, 3, 8, 2, 30)
    with pytest.raises(HTTPException) as non_exc:
        local_to_utc(spring_naive, "America/New_York", dst_policy="reject")
    assert non_exc.value.status_code == 400

    snapped = local_to_utc(spring_naive, "America/New_York", dst_policy="earliest")
    assert snapped == datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc)  # 03:00 EDT

    # Fall back in America/New_York: 2026-11-01 01:30 occurs twice
    fall_naive = datetime(2026, 11, 1, 1, 30)
    with pytest.raises(HTTPException) as amb_exc:
        local_to_utc(fall_naive, "America/New_York", dst_policy="reject")
    assert amb_exc.value.status_code == 409

    earliest = local_to_utc(fall_naive, "America/New_York", dst_policy="earliest")
    latest = local_to_utc(fall_naive, "America/New_York", dst_policy="latest")
    assert earliest == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)  # EDT (UTC-4)
    assert latest == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)    # EST (UTC-5)


# ---------------------------------------------------------------------------
# 2. Live PostgreSQL Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_postgres_timezone_settings_reminders_dst_and_followups(monkeypatch) -> None:
    url = _require_live_postgres_url()
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    user_a_email = f"tz-a-{suffix}@stage.test"
    user_b_email = f"tz-b-{suffix}@stage.test"
    user_a_id: str | None = None
    user_b_id: str | None = None

    try:
        app = _build_tz_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            reg_a = await client.post(
                "/api/v3/auth/register",
                json={"name": "TZ User A", "email": user_a_email, "password": "password123", "role": "audience"},
            )
            assert reg_a.status_code == 201, reg_a.text
            tok_a = reg_a.json()["token"]
            user_a_id = reg_a.json()["user"]["id"]
            headers_a = {"Authorization": f"Bearer {tok_a}"}

            reg_b = await client.post(
                "/api/v3/auth/register",
                json={"name": "TZ User B", "email": user_b_email, "password": "password123", "role": "audience"},
            )
            assert reg_b.status_code == 201, reg_b.text
            tok_b = reg_b.json()["token"]
            user_b_id = reg_b.json()["user"]["id"]
            headers_b = {"Authorization": f"Bearer {tok_b}"}

            # Default timezone for existing/new user is Asia/Kolkata
            get_s = await client.get("/api/v3/users/me/settings", headers=headers_a)
            assert get_s.status_code == 200
            assert get_s.json()["timezone"] == DEFAULT_TIMEZONE

            # Invalid timezone rejected with 400
            bad_s = await client.put(
                "/api/v3/users/me/settings",
                headers=headers_a,
                json={"timezone": "Mars/Olympus"},
            )
            assert bad_s.status_code == 400

            # Valid timezone update persists
            upd_s = await client.put(
                "/api/v3/users/me/settings",
                headers=headers_a,
                json={"timezone": "America/New_York"},
            )
            assert upd_s.status_code == 200
            assert upd_s.json()["timezone"] == "America/New_York"

            # Create reminder in America/New_York (2026-06-15 19:00 EDT == 23:00 UTC)
            rem = await client.post(
                "/api/v3/reminders",
                headers=headers_a,
                json={
                    "title": "NY Evening Show",
                    "target_date": "2026-06-15",
                    "target_time": "19:00",
                    "venue": "Town Hall",
                    "category": "booking",
                },
            )
            assert rem.status_code == 201, rem.text
            rem_id = rem.json()["id"]
            assert rem.json()["reminder"]["target_timestamp"].startswith("2026-06-15T23:00:00+00:00")

            # DST nonexistent local time rejected
            dst_bad = await client.post(
                "/api/v3/reminders",
                headers=headers_a,
                json={
                    "title": "DST Gap",
                    "target_date": "2026-03-08",
                    "target_time": "02:30",
                    "category": "custom",
                },
            )
            assert dst_bad.status_code == 400

            # Reschedule in America/New_York
            resched = await client.patch(
                f"/api/v3/reminders/{rem_id}/reschedule",
                headers=headers_a,
                json={"new_date": "2026-06-16", "new_time": "18:00"},
            )
            assert resched.status_code == 200
            assert resched.json()["reminder"]["target_timestamp"].startswith("2026-06-16T22:00:00+00:00")

            # Change display timezone to Asia/Kolkata: underlying DB UTC instant MUST NOT change,
            # while GET /api/v3/reminders converts display into Asia/Kolkata (+05:30 -> 2026-06-17 03:30)
            await client.put(
                "/api/v3/users/me/settings",
                headers=headers_a,
                json={"timezone": "Asia/Kolkata"},
            )
            listed = await client.get("/api/v3/reminders", headers=headers_a)
            assert listed.status_code == 200
            assert listed.json()["timezone"] == "Asia/Kolkata"
            assert listed.json()["pending"][0]["target_date"] == "2026-06-17"
            assert listed.json()["pending"][0]["target_time"] == "03:30"

            async with factory() as session:
                db_ts = (
                    await session.execute(
                        text("SELECT target_timestamp FROM user_reminders WHERE id = :rid"),
                        {"rid": rem_id},
                    )
                ).scalar_one()
                assert db_ts.startswith("2026-06-16T22:00:00+00:00")

            # Ownership isolation: User B cannot reschedule User A's reminder
            b_resched = await client.patch(
                f"/api/v3/reminders/{rem_id}/reschedule",
                headers=headers_b,
                json={"new_date": "2026-06-20", "new_time": "12:00"},
            )
            assert b_resched.status_code == 404

            # Follow-up scheduling uses user's updated timezone (Europe/London)
            await client.put(
                "/api/v3/users/me/settings",
                headers=headers_a,
                json={"timezone": "Europe/London"},
            )
            async with factory() as session:
                user_a = await UserRepository(session).get_by_id(user_a_id)
                assert user_a is not None
                comms_repo = AgenticCommsRepository(session)
                await comms_repo.upsert_account(
                    user_id=user_a_id,
                    provider="gmail",
                    account_email=f"tz-a-{suffix}@gmail.com",
                    display_name="TZ A",
                    scopes=["https://www.googleapis.com/auth/gmail.send"],
                    encrypted_access_token=encrypt_secret("ya29.mock"),
                    encrypted_refresh_token=encrypt_secret("1//mock"),
                    token_expires_at=datetime(2099, 1, 1, tzinfo=timezone.utc),
                )
                agentic_repo = AgenticRepository(session)
                task = await agentic_repo.create_task(
                    user_id=user_a_id,
                    title="Followup TZ",
                    objective="Verify followup timezone",
                )
                step = await agentic_repo.create_step(
                    task_id=task.id,
                    step_order=1,
                    specialist_agent="communications",
                    title="Send",
                    description="Send email",
                    action_category="external_email_send",
                )
                svc = AutonomousCommsService(
                    session,
                    provider=GmailOAuthProvider(
                        transport=httpx.MockTransport(
                            lambda req: httpx.Response(200, json={"id": "gm-tz-1", "threadId": "gt-tz-1"})
                        )
                    ),
                )
                msg = await svc.prepare_draft(
                    current_user=user_a,
                    recipient_type="venue",
                    recipient_name="London Hall",
                    recipient_email="hall@example.com",
                    subject="TZ Followup",
                    body_text="Hello",
                    task_id=task.id,
                    step_id=step.id,
                )
                assert msg.approval_id is not None
                await agentic_repo.decide_approval(
                    approval_id=msg.approval_id,
                    status="APPROVED",
                    decided_by=user_a_id,
                    decision_note="OK",
                )
                await comms_repo.update_message(message_id=msg.id, status="APPROVED")
                await svc.dispatch_message(message_id=msg.id, current_user=user_a)
                followups = await comms_repo.list_followups_for_user(user_a_id)
                assert len(followups) == 1
                assert followups[0].timezone == "Europe/London"
                await session.commit()
    finally:
        async with factory() as session:
            uids = [u for u in (user_a_id, user_b_id) if u]
            if uids:
                await session.execute(text("DELETE FROM communication_followups WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM communication_messages WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM communication_threads WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM communication_accounts WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM agentic_approvals WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM agentic_task_steps WHERE task_id IN (SELECT id FROM agentic_tasks WHERE user_id = ANY(:uids))"), {"uids": uids})
                await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM agentic_policies WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM user_reminders WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM user_settings WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"), {"uids": uids})
                await session.execute(text("DELETE FROM users WHERE id = ANY(:uids)"), {"uids": uids})
                await session.commit()
        await pg.dispose_postgres_engine()
