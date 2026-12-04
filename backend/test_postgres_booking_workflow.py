from __future__ import annotations

import asyncio
from decimal import Decimal
import os
import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.main import app as main_app
from app.repositories import (
    CausesRepository,
    EventsRepository,
    StageVenuesRepository,
)
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.schemas.booking import BookingCreate as BookingCreateRequest
from app.services.pass_service import verify_token_signature
from app.services.pg_booking_workflow import PostgresBookingWorkflowService


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _build_v3_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(v3_auth_router)
    test_app.include_router(v3_bookings_router)
    test_app.include_router(v3_discovery_router)
    return test_app


def test_main_app_registers_v3_booking_routes_and_fails_closed(monkeypatch) -> None:
    paths = set(main_app.openapi()["paths"].keys())
    assert "/api/v3/events" in paths
    assert "/api/v3/bookings" in paths
    assert "/api/v3/bookings/{booking_id}/cancel" in paths
    assert "/api/v3/passes/check-in" in paths

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    resp = client.get("/api/v3/events", headers={"Authorization": "Bearer stg_tok_fake"})
    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_live_end_to_end_booking_passes_cancel_checkin_and_isolation() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    org_email = f"org-{suffix}@example.test"
    prov_email = f"prov-{suffix}@example.test"
    ua_email = f"ua-{suffix}@example.test"
    ub_email = f"ub-{suffix}@example.test"
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")

    created_user_ids: list[str] = []
    created_booking_ids: list[str] = []

    try:
        v3_app = _build_v3_app()
        transport = httpx.ASGITransport(app=v3_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Register users via /api/v3/auth/register
            async def _register(name: str, email: str, role: str) -> tuple[str, str]:
                r = await client.post(
                    "/api/v3/auth/register",
                    json={
                        "name": name,
                        "email": email,
                        "password": "Password123!",
                        "role": role,
                    },
                )
                assert r.status_code == 201, r.text
                data = r.json()
                created_user_ids.append(data["user"]["id"])
                return data["token"], data["user"]["id"]

            org_tok, org_id = await _register("Organiser", org_email, "organiser")
            prov_tok, prov_id = await _register("Provider", prov_email, "provider")
            ua_tok, ua_id = await _register("User A", ua_email, "audience")
            ub_tok, ub_id = await _register("User B", ub_email, "audience")

            # Seed venue, cause, and Model 1 event (total_seats=5) in PostgreSQL
            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Venue {suffix}",
                    venue_type="Loft",
                    address="100 Civic Plaza",
                    neighborhood="Central",
                    city="Bengaluru",
                    seated_capacity=100,
                    standing_capacity=150,
                    formatted_capacity="100/150",
                    suitable_categories=["Music"],
                    amenities=["PA"],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=prov_id,
                )
                await CausesRepository(session).create_cause(
                    cause_id=cause_id,
                    title=f"Cause {suffix}",
                    tagline="Civic Music",
                    description="Support music",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Organiser",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_id,
                )
                await EventsRepository(session).create_event(
                    event_id=event_id,
                    title=f"Jazz Night {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Singer",
                    art_form="Music",
                    sub_genre="Jazz",
                    date="2026-12-28",
                    time_str="19:00",
                    date_time_iso="2026-12-28T19:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Venue {suffix}",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=5,
                    price_label="₹500",
                    image_url="https://example.test/e.jpg",
                    description="Live jazz showcase",
                    cause_id=cause_id,
                    cause_name=f"Cause {suffix}",
                    cause_percentage=Decimal("70.00"),
                    organiser_id=org_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                )
                await session.commit()

            # 2. Invalid Bearer token rejected (401); authenticated event access returns camelCase EventResponse
            unauth = await client.get(
                f"/api/v3/events/{event_id}",
                headers={"Authorization": "Bearer stg_tok_invalid"},
            )
            assert unauth.status_code == 401

            ev_resp = await client.get(
                f"/api/v3/events/{event_id}",
                headers={"Authorization": f"Bearer {ua_tok}"},
            )
            assert ev_resp.status_code == 200
            assert ev_resp.json()["seats"]["available"] == 5

            # 3. Simulated payment failure -> 402, zero seats decremented
            fail_pay = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "eventId": event_id,
                    "ticketCount": 2,
                    "attendeeName": "User A",
                    "attendeeEmail": ua_email,
                    "paymentMethod": "upi",
                    "simulatedOutcome": "failed",
                },
            )
            assert fail_pay.status_code == 402

            # 4. Successful booking with 3 tickets -> 3 passes issued + outbox + settlement
            idem_key = _unique_id("idem")
            bk_resp = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "eventId": event_id,
                    "ticketCount": 3,
                    "attendeeName": "User A",
                    "attendeeEmail": ua_email,
                    "attendees": [
                        {"fullName": "User A", "age": 28},
                        {"fullName": "Guest Two", "age": 25},
                        {"fullName": "Guest Three", "age": 30},
                    ],
                    "paymentMethod": "upi",
                    "paymentAmount": 1500.0,
                    "idempotencyKey": idem_key,
                    "simulatedOutcome": "successful",
                },
            )
            assert bk_resp.status_code == 201, bk_resp.text
            bk_data = bk_resp.json()
            booking_id = bk_data["booking"]["id"]
            created_booking_ids.append(booking_id)
            assert bk_data["booking"]["ticketCount"] == 3
            assert bk_data["booking"]["totalPaid"] == 1500.0
            assert bk_data["booking"]["userId"] == ua_id
            passes = bk_data["passes"]
            assert len(passes) == 3
            assert [p["pass_index"] for p in passes] == [1, 2, 3]
            for p in passes:
                assert verify_token_signature(
                    p["verification_token"],
                    p["booking_code"],
                    p["event_id"],
                    p["token_signature"],
                )

            # 5. Payment idempotency -> 409 on duplicate idempotencyKey
            dup_pay = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "eventId": event_id,
                    "ticketCount": 1,
                    "attendeeName": "User A",
                    "attendeeEmail": ua_email,
                    "paymentMethod": "upi",
                    "paymentAmount": 500.0,
                    "idempotencyKey": idem_key,
                    "simulatedOutcome": "successful",
                },
            )
            assert dup_pay.status_code == 409

            # 6. Insufficient capacity -> 400 (only 2 seats remain)
            too_many = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ub_tok}"},
                json={
                    "eventId": event_id,
                    "ticketCount": 3,
                    "attendeeName": "User B",
                    "attendeeEmail": ub_email,
                    "paymentMethod": "upi",
                },
            )
            assert too_many.status_code == 400

            # 7. User ownership isolation (User B cannot access or cancel User A's booking)
            assert (
                await client.get(
                    f"/api/v3/bookings/{booking_id}",
                    headers={"Authorization": f"Bearer {ub_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/api/v3/bookings/{booking_id}/passes",
                    headers={"Authorization": f"Bearer {ub_tok}"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v3/bookings/{booking_id}/cancel",
                    headers={"Authorization": f"Bearer {ub_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v3/passes/my-passes",
                    headers={"Authorization": f"Bearer {ub_tok}"},
                )
            ).json() == []

            # 8. Check-in & duplicate admission by provider
            tok_1 = passes[0]["verification_token"]
            chk_1 = await client.post(
                "/api/v3/passes/check-in",
                headers={"Authorization": f"Bearer {prov_tok}"},
                json={"token": tok_1, "device_info": "gate-1"},
            )
            assert chk_1.status_code == 200, chk_1.text
            assert chk_1.json()["passDetails"]["status"] == "used"

            chk_dup = await client.post(
                "/api/v3/passes/check-in",
                headers={"Authorization": f"Bearer {prov_tok}"},
                json={"token": tok_1, "device_info": "gate-1"},
            )
            assert chk_dup.status_code == 409

            # 9. Booking cancellation -> restores seats, revokes remaining passes, reverses settlement
            cancel_resp = await client.post(
                f"/api/v3/bookings/{booking_id}/cancel",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={"reason": "Cannot attend"},
            )
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"
            assert cancel_resp.json()["refundStatus"] == "completed"
            assert cancel_resp.json()["refundAmount"] == 1500.0

            # Remaining valid pass 2 is now cancelled and rejected at check-in
            chk_cancelled = await client.post(
                "/api/v3/passes/check-in",
                headers={"Authorization": f"Bearer {prov_tok}"},
                json={"token": passes[1]["verification_token"]},
            )
            assert chk_cancelled.status_code == 400

            # Attendance summary reflects 1 admitted, 2 cancelled, 1 duplicate_rejected, 1 cancelled_rejected
            att_resp = await client.get(
                f"/api/v3/events/{event_id}/attendance",
                headers={"Authorization": f"Bearer {org_tok}"},
            )
            assert att_resp.status_code == 200
            att = att_resp.json()
            assert att["total_passes"] == 3
            assert att["admitted_count"] == 1
            assert att["cancelled_or_revoked_count"] == 2
            assert att["duplicate_rejected_count"] == 1
            assert att["revoked_or_cancelled_rejected_count"] == 1

            # Verify outbox events exist in PostgreSQL
            async with factory() as session:
                outbox_types = (
                    await session.execute(
                        text(
                            """
                            SELECT event_type
                            FROM event_outbox
                            WHERE aggregate_id = :bid OR payload->>'booking_id' = :bid
                            """
                        ),
                        {"bid": booking_id},
                    )
                ).scalars().all()
                assert "booking.created" in outbox_types
                assert "booking.cancelled" in outbox_types
                assert "payment.simulated_transaction" in outbox_types
                assert "payment.refund_simulated" in outbox_types
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text(
                    "DELETE FROM event_outbox WHERE aggregate_id = :eid OR payload->>'event_id' = :eid"
                ),
                {"eid": event_id},
            )
            await cleanup.execute(
                text(
                    """
                    DELETE FROM settlement_ledger
                    WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE event_id = :eid)
                    """
                ),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM financial_settlements WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM contributions WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text(
                    """
                    DELETE FROM pass_checkins
                    WHERE pass_id IN (SELECT id FROM digital_passes WHERE event_id = :eid)
                    """
                ),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM digital_passes WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM bookings WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :cid"),
                {"cid": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :vid"),
                {"vid": venue_id},
            )
            if created_user_ids:
                await cleanup.execute(
                    text("DELETE FROM notifications WHERE recipient_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await cleanup.execute(
                    text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await cleanup.execute(
                    text("DELETE FROM users WHERE id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            await cleanup.commit()
        await pg.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_live_concurrent_bookings_no_oversell_and_rollback() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    created_user_ids: list[str] = []

    try:
        v3_app = _build_v3_app()
        transport = httpx.ASGITransport(app=v3_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def _reg(name: str, email: str, role: str) -> tuple[str, str]:
                r = await client.post(
                    "/api/v3/auth/register",
                    json={"name": name, "email": email, "password": "Password123!", "role": role},
                )
                assert r.status_code == 201
                d = r.json()
                created_user_ids.append(d["user"]["id"])
                return d["token"], d["user"]["id"]

            org_tok, org_id = await _reg("Org", f"org-{suffix}@example.test", "organiser")
            del org_tok
            u1_tok, u1_id = await _reg("U1", f"u1-{suffix}@example.test", "audience")
            u2_tok, u2_id = await _reg("U2", f"u2-{suffix}@example.test", "audience")
            u3_tok, u3_id = await _reg("U3", f"u3-{suffix}@example.test", "audience")

            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Venue {suffix}",
                    venue_type="Loft",
                    address="100 Civic Plaza",
                    neighborhood="Central",
                    city="Bengaluru",
                    seated_capacity=10,
                    standing_capacity=10,
                    formatted_capacity="10",
                    suitable_categories=["Theatre"],
                    amenities=[],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=org_id,
                )
                # Model 2 free RSVP event with 3 seats
                await EventsRepository(session).create_event(
                    event_id=event_id,
                    title=f"Open Mic {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="STAGE",
                    performer_handle="@stage",
                    performer_bio="Open",
                    art_form="Theatre",
                    sub_genre="Improv",
                    date="2026-12-29",
                    time_str="20:00",
                    date_time_iso="2026-12-29T20:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Venue {suffix}",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=3,
                    price_label="Free",
                    image_url="https://example.test/e.jpg",
                    description="Open mic",
                    organiser_id=org_id,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                await session.commit()

            # Rollback test: service call followed by session.rollback() leaves 3 seats & 0 bookings
            async with factory() as raw_session:
                svc = PostgresBookingWorkflowService(raw_session)
                user_rec = await svc.events.session.execute(
                    text("SELECT * FROM users WHERE id = :id"), {"id": u1_id}
                )
                from app.repositories import UserRecord
                u_obj = UserRecord.model_validate(dict(user_rec.mappings().first()))
                await svc.create_booking_and_issue_passes(
                    payload=BookingCreateRequest(
                        eventId=event_id,
                        ticketCount=2,
                        attendeeName="Rollback",
                        attendeeEmail=f"rb-{suffix}@example.test",
                    ),
                    authenticated_user=u_obj,
                )
                await raw_session.rollback()

            async with factory() as session:
                ev_after_rb = await EventsRepository(session).get_by_id(event_id)
                assert ev_after_rb is not None and ev_after_rb.available_seats == 3

            # Concurrent bookings: 3 users each request 2 seats (total 6) on a 3-seat event -> 1 wins, 2 fail
            async def _book(tok: str, email: str) -> httpx.Response:
                return await client.post(
                    "/api/v3/bookings",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "eventId": event_id,
                        "ticketCount": 2,
                        "attendeeName": "Concurrent",
                        "attendeeEmail": email,
                    },
                )

            responses = await asyncio.gather(
                _book(u1_tok, f"u1-{suffix}@example.test"),
                _book(u2_tok, f"u2-{suffix}@example.test"),
                _book(u3_tok, f"u3-{suffix}@example.test"),
            )
            statuses = [r.status_code for r in responses]
            assert statuses.count(201) == 1
            assert statuses.count(400) == 2

            async with factory() as session:
                ev_final = await EventsRepository(session).get_by_id(event_id)
                assert ev_final is not None and ev_final.available_seats == 1
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text(
                    "DELETE FROM event_outbox WHERE aggregate_id = :eid OR payload->>'event_id' = :eid"
                ),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM digital_passes WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM bookings WHERE event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :vid"),
                {"vid": venue_id},
            )
            if created_user_ids:
                await cleanup.execute(
                    text("DELETE FROM notifications WHERE recipient_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await cleanup.execute(
                    text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await cleanup.execute(
                    text("DELETE FROM users WHERE id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            await cleanup.commit()
        await pg.dispose_postgres_engine()
