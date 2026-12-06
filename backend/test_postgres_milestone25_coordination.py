"""Milestone 25: Autonomous Cross-Application Coordination Engine PostgreSQL & Adapter Tests."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app import postgres as pg
from app.repositories.journeys import JourneyRepository
from app.services.pg_journey_coordinator import JourneyCoordinator
from daemon.adapters.macos_calendar import MacOSCalendarAdapter
from daemon.adapters.macos_maps import AppleMapsAdapter
from daemon.adapters.macos_notes import MacOSNotesAdapter
from daemon.adapters.macos_reminders import MacOSRemindersAdapter


def _require_pg() -> str:
    url = os.environ.get("LIVE_POSTGRES_TEST_URL") or os.environ.get("DATABASE_URL")
    if not url or "postgresql" not in url:
        pytest.skip("PostgreSQL LIVE_POSTGRES_TEST_URL / DATABASE_URL not set.")
    return url


async def _seed_temp_booking(session, *, status: str = "confirmed") -> tuple[str, str, str]:
    uid = f"usr-m25-{uuid.uuid4().hex[:8]}"
    email = f"{uid}@example.test"
    eid = f"evt-m25-{uuid.uuid4().hex[:8]}"
    bid = f"bk-m25-{uuid.uuid4().hex[:8]}"
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}"

    await session.execute(
        text(
            """
            INSERT INTO users (id, name, email, role, password_hash)
            VALUES (:id, 'M25 User', :em, 'audience', 'hash')
            """
        ),
        {"id": uid, "em": email},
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
                :eid, 'M25 Concert', 'perf-1', 'Artist', '@artist',
                'Music', 'Classical', '2026-12-20', '7:00 PM', '2026-12-20T19:00:00',
                'venue-01', 'The Vault Amphitheater', 'Waterfront', 'Kolkata',
                50, 49, '₹500', 'available', '/images/events/evt-01-sitar-cello.svg',
                'M25 test concert', 'scheduled', 'model_1_commercial', 'paid_pass'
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
                :bid, :bcode, :eid, :uid, 'M25 Concert', 'Music',
                '2026-12-20', '7:00 PM', 'The Vault Amphitheater', 'Kolkata',
                1, 500.00, 'INR', 'M25 User', :em, :bcode, :st, NOW()
            )
            """
        ),
        {"bid": bid, "bcode": bcode, "eid": eid, "uid": uid, "em": email, "st": status},
    )
    return uid, eid, bid


@pytest.mark.asyncio
async def test_m25_full_lifecycle_approval_partial_retry_change_and_cancel():
    url = _require_pg()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(url)
    factory = pg.get_session_factory()
    assert factory is not None

    dispatch_calls: list[tuple[str, str, dict]] = []
    notes_fail_once = {"failed": False}

    cal = MacOSCalendarAdapter(mock_mode=True)
    rem = MacOSRemindersAdapter(mock_mode=True)
    nts = MacOSNotesAdapter(mock_mode=True)
    mps = AppleMapsAdapter(mock_mode=True)

    async def dispatcher(user_id: str, target_app: str, op: str, payload: dict) -> dict:
        dispatch_calls.append((target_app, op, dict(payload)))
        if target_app == "notes" and op == "create" and not notes_fail_once["failed"]:
            notes_fail_once["failed"] = True
            raise RuntimeError("Transient Notes iCloud lock")
        if target_app == "calendar":
            if op == "create":
                return await cal.create_event(payload)
            if op == "update":
                return await cal.update_event(payload)
            if op == "cancel":
                return await cal.delete_event(payload)
        if target_app == "reminders":
            if op == "create":
                return await rem.create_reminder(payload)
            if op == "reschedule":
                return await rem.update_reminder(payload)
            if op == "cancel":
                return await rem.delete_reminder(payload)
        if target_app == "notes":
            if op == "create":
                return await nts.create_note(payload)
            return await nts.update_note(payload)
        if target_app == "maps":
            return await mps.prepare_route(payload)
        if target_app == "gmail":
            return {"external_id": f"gmail-{uuid.uuid4().hex[:8]}", "status": "sent"}
        raise ValueError(target_app)

    async with factory() as session:
        uid, eid, bid = await _seed_temp_booking(session, status="confirmed")
        coord = JourneyCoordinator(session, adapter_dispatcher=dispatcher)

        # 1. Prepare journey idempotently (twice -> no duplicate actions)
        d1 = await coord.prepare_journey_for_booking(
            booking_id=bid,
            origin_label="Park Street, Kolkata",
            origin_lat=22.5535,
            origin_lng=88.3525,
        )
        d2 = await coord.prepare_journey_for_booking(booking_id=bid)
        assert d1["journey"]["id"] == d2["journey"]["id"]
        assert len(d2["actions"]) == 5

        jid = d1["journey"]["id"]

        # 2. Ownership isolation
        with pytest.raises(HTTPException) as exc_own:
            await coord.get_journey_detail(jid, "other-user-id")
        assert exc_own.value.status_code == 404

        # 3. Consolidated approval -> Notes fails once (RETRY_PENDING), others COMPLETED
        exec_res = await coord.approve_and_execute_journey(journey_id=jid, user_id=uid, decision="approved_all")
        assert exec_res["journey"]["status"] == "PARTIAL_ATTENTION"
        by_app = {a["target_app"]: a for a in exec_res["actions"]}
        assert by_app["calendar"]["status"] == "COMPLETED"
        assert by_app["reminders"]["status"] == "COMPLETED"
        assert by_app["maps"]["status"] == "COMPLETED"
        assert by_app["gmail"]["status"] == "COMPLETED"
        assert by_app["notes"]["status"] == "RETRY_PENDING"

        # 4. Retry retries ONLY Notes (Calendar/Reminders/Maps/Gmail NOT duplicated)
        cal_count_before = sum(1 for app, op, _ in dispatch_calls if app == "calendar" and op == "create")
        retry_res = await coord.retry_failed_actions(journey_id=jid, user_id=uid)
        cal_count_after = sum(1 for app, op, _ in dispatch_calls if app == "calendar" and op == "create")
        assert cal_count_before == cal_count_after == 1
        assert retry_res["journey"]["status"] == "SYNCHRONIZED"
        assert retry_res["journey"]["calendar_external_id"] is not None
        assert retry_res["journey"]["notes_external_id"] is not None

        # 5. Event schedule & venue change updates existing Calendar, Reminders, Notes, Maps
        sync_list = await coord.sync_event_changes(
            event_id=eid,
            new_date="2026-12-21",
            new_time="8:30 PM",
            new_venue_name="Heritage Mill Loft",
            new_venue_address="12 Mill Road, Kolkata",
            change_reason="Moved to 8:30 PM at Heritage Mill Loft",
        )
        assert len(sync_list) == 1
        assert any(app == "calendar" and op == "update" for app, op, _ in dispatch_calls)
        assert any(app == "reminders" and op == "reschedule" for app, op, _ in dispatch_calls)
        assert any(app == "notes" and op == "update" for app, op, _ in dispatch_calls)

        # 6. Booking cancellation cleans up STAGE-owned tasks
        cancel_res = await coord.cancel_journey(booking_id=bid, reason="User cancelled booking")
        assert cancel_res["journey"]["status"] == "CANCELLED"
        assert any(app == "calendar" and op == "cancel" for app, op, _ in dispatch_calls)
        assert any(app == "reminders" and op == "cancel" for app, op, _ in dispatch_calls)

        # Cleanup temporary test rows
        await session.execute(text("DELETE FROM event_journeys WHERE id = :jid"), {"jid": jid})
        await session.execute(text("DELETE FROM bookings WHERE id = :bid"), {"bid": bid})
        await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        await session.commit()


@pytest.mark.asyncio
async def test_m25_failed_booking_blocked_and_tamper_rejected():
    url = _require_pg()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(url)
    factory = pg.get_session_factory()
    assert factory is not None

    async with factory() as session:
        uid_fail, eid_fail, bid_fail = await _seed_temp_booking(session, status="cancelled")
        coord = JourneyCoordinator(session)

        with pytest.raises(HTTPException) as exc_fail:
            await coord.prepare_journey_for_booking(booking_id=bid_fail)
        assert exc_fail.value.status_code == 400

        # Tamper rejection + selective approval
        uid, eid, bid = await _seed_temp_booking(session, status="confirmed")
        d = await coord.prepare_journey_for_booking(booking_id=bid)
        jid = d["journey"]["id"]
        cal_act = next(a for a in d["actions"] if a["target_app"] == "calendar")
        maps_act = next(a for a in d["actions"] if a["target_app"] == "maps")

        # Tamper calendar payload without updating payload_hash
        await session.execute(
            text("UPDATE journey_actions SET payload_json = '{\"tampered\": true}'::jsonb WHERE id = :aid"),
            {"aid": cal_act["id"]},
        )
        res = await coord.approve_and_execute_journey(
            journey_id=jid,
            user_id=uid,
            decision="approved_selected",
            selected_action_ids=[cal_act["id"], maps_act["id"]],
        )
        by_app = {a["target_app"]: a for a in res["actions"]}
        assert by_app["calendar"]["status"] == "FAILED"
        assert "tamper" in (by_app["calendar"]["error_message"] or "").lower() or "mismatch" in (by_app["calendar"]["error_message"] or "").lower()
        assert by_app["maps"]["status"] == "COMPLETED"
        assert by_app["gmail"]["status"] == "SKIPPED"

        await session.execute(text("DELETE FROM event_journeys WHERE id = :jid"), {"jid": jid})
        await session.execute(text("DELETE FROM bookings WHERE id IN (:b1, :b2)"), {"b1": bid, "b2": bid_fail})
        await session.execute(text("DELETE FROM events WHERE id IN (:e1, :e2)"), {"e1": eid, "e2": eid_fail})
        await session.execute(text("DELETE FROM users WHERE id IN (:u1, :u2)"), {"u1": uid, "u2": uid_fail})
        await session.commit()
