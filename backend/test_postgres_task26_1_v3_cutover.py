from __future__ import annotations

import os
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.main import app as main_app
from app.repositories import CausesRepository, EventsRepository, StageVenuesRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_causes import router as v3_causes_router
from app.routers.v3_events import router as v3_events_router
from app.routers.v3_financial import router as v3_financial_router
from app.routers.v3_journeys import router as v3_journeys_router
from app.routers.v3_reminders import router as v3_reminders_router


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
    test_app.include_router(v3_causes_router)
    test_app.include_router(v3_events_router)
    test_app.include_router(v3_financial_router)
    test_app.include_router(v3_journeys_router)
    test_app.include_router(v3_reminders_router)
    return test_app


def test_main_app_registers_task26_1_v3_routes_and_fails_closed(monkeypatch) -> None:
    paths = set(main_app.openapi()["paths"].keys())
    expected_routes = {
        "/api/v3/auth/demo-login",
        "/api/v3/users/me/reminders",
        "/api/v3/reminders",
        "/api/v3/reminders/{reminder_id}/reschedule",
        "/api/v3/reminders/{reminder_id}/status",
        "/api/v3/reminders/{reminder_id}",
        "/api/v3/passes/my-passes/details",
    }
    missing = expected_routes - paths
    assert not missing, f"Missing Task 26.1 v3 routes: {missing}"

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    resp = client.get("/api/v3/reminders", headers={"Authorization": "Bearer stg_tok_fake"})
    assert resp.status_code == 503

    pass_resp = client.get(
        "/api/v3/passes/my-passes/details",
        headers={"Authorization": "Bearer stg_tok_fake"},
    )
    assert pass_resp.status_code == 503


def test_v3_demo_login_respects_synthetic_seeding_guard(monkeypatch) -> None:
    from app.services.pg_auth import get_pg_auth_service

    monkeypatch.setattr("app.routers.v3_auth.is_synthetic_seeding_allowed", lambda: False)
    test_app = _build_v3_app()
    test_app.dependency_overrides[get_pg_auth_service] = lambda: object()
    client = TestClient(test_app)
    resp = client.post("/api/v3/auth/demo-login", json={"role": "audience"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_v3_cutover_reminders_passes_and_models_live_postgres(monkeypatch) -> None:
    url = _require_live_postgres_url()
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    audience_email = f"aud-{suffix}@stage.test"
    org_email = f"org-{suffix}@stage.test"
    cause_id = _unique_id("cause")
    venue_id = _unique_id("venue")
    event1_id = _unique_id("evt-m1")
    event2_id = _unique_id("evt-m2")
    event3_id = _unique_id("evt-m3")

    try:
        test_app = _build_v3_app()
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            aud_reg = await client.post(
                "/api/v3/auth/register",
                json={
                    "name": f"Audience {suffix}",
                    "email": audience_email,
                    "password": "password123",
                    "role": "audience",
                },
            )
            assert aud_reg.status_code == 201, aud_reg.text
            aud_data = aud_reg.json()
            aud_token = aud_data["token"]
            aud_user_id = aud_data["user"]["id"]
            aud_headers = {"Authorization": f"Bearer {aud_token}"}

            org_reg = await client.post(
                "/api/v3/auth/register",
                json={
                    "name": f"Organizer {suffix}",
                    "email": org_email,
                    "password": "password123",
                    "role": "organiser",
                },
            )
            assert org_reg.status_code == 201, org_reg.text
            org_data = org_reg.json()
            org_token = org_data["token"]
            org_user_id = org_data["user"]["id"]
            org_headers = {"Authorization": f"Bearer {org_token}"}

            # Demo login succeeds in test env for an existing audience user
            demo_resp = await client.post(
                "/api/v3/auth/demo-login",
                json={"role": "audience", "userId": aud_user_id},
            )
            assert demo_resp.status_code == 200, demo_resp.text
            assert demo_resp.json()["user"]["id"] == aud_user_id

            # Seed venue, cause, and Model 1 / 2 / 3 events in PostgreSQL
            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Cutover Hall {suffix}",
                    venue_type="Loft",
                    address="100 Civic Plaza",
                    neighborhood="Central",
                    city="Mumbai",
                    seated_capacity=100,
                    standing_capacity=120,
                    formatted_capacity="100/120",
                    suitable_categories=["Music", "Theatre"],
                    amenities=["PA"],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=org_user_id,
                )
                await CausesRepository(session).create_cause(
                    cause_id=cause_id,
                    title=f"Cutover Cause {suffix}",
                    tagline="Arts for all",
                    description="Test cause for Task 26.1 cutover.",
                    target_amount=Decimal("50000.00"),
                    organizer_name="STAGE Foundation",
                    organizer_type="NGO",
                    focus_area="arts",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_user_id,
                )
                events_repo = EventsRepository(session)
                await events_repo.create_event(
                    event_id=event1_id,
                    title=f"Commercial Show {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Musician",
                    art_form="Music",
                    sub_genre="Classical",
                    date="2026-12-20",
                    time_str="19:00",
                    date_time_iso="2026-12-20T19:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Cutover Hall {suffix}",
                    neighborhood="Central",
                    city="Mumbai",
                    total_seats=50,
                    price_label="₹500",
                    image_url="https://example.test/e1.jpg",
                    description="Commercial showcase",
                    cause_id=cause_id,
                    cause_name=f"Cutover Cause {suffix}",
                    cause_percentage=Decimal("70.00"),
                    organiser_id=org_user_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                )
                await events_repo.create_event(
                    event_id=event2_id,
                    title=f"Open Talent {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Poet",
                    art_form="Poetry",
                    sub_genre="Spoken Word",
                    date="2026-12-21",
                    time_str="18:00",
                    date_time_iso="2026-12-21T18:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Cutover Hall {suffix}",
                    neighborhood="Central",
                    city="Mumbai",
                    total_seats=40,
                    price_label="Free RSVP",
                    image_url="https://example.test/e2.jpg",
                    description="Open talent evening",
                    cause_id=cause_id,
                    cause_name=f"Cutover Cause {suffix}",
                    cause_percentage=Decimal("0.00"),
                    organiser_id=org_user_id,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                await events_repo.create_event(
                    event_id=event3_id,
                    title=f"Cause Showcase {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Actor",
                    art_form="Theatre",
                    sub_genre="Drama",
                    date="2026-12-22",
                    time_str="20:00",
                    date_time_iso="2026-12-22T20:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Cutover Hall {suffix}",
                    neighborhood="Central",
                    city="Mumbai",
                    total_seats=40,
                    price_label="Free RSVP",
                    image_url="https://example.test/e3.jpg",
                    description="Cause showcase",
                    cause_id=cause_id,
                    cause_name=f"Cutover Cause {suffix}",
                    cause_percentage=Decimal("100.00"),
                    organiser_id=org_user_id,
                    event_model="model_3_cause_driven",
                    ticketing_type="free_rsvp",
                )
                await session.commit()

            # Reminders CRUD via /api/v3/reminders and /api/v3/users/me/reminders
            rem_create = await client.post(
                "/api/v3/reminders",
                headers=aud_headers,
                json={
                    "title": f"Attend Show {suffix}",
                    "target_date": "2026-12-20",
                    "target_time": "18:00",
                    "venue": f"Cutover Hall {suffix}",
                    "category": "event",
                    "advance_hours": 2,
                },
            )
            assert rem_create.status_code == 201, rem_create.text
            reminder_id = rem_create.json()["id"]

            rem_list = await client.get("/api/v3/reminders", headers=aud_headers)
            assert rem_list.status_code == 200
            assert rem_list.json()["total"] == 1
            assert rem_list.json()["pending"][0]["id"] == reminder_id

            me_rems = await client.get("/api/v3/users/me/reminders", headers=aud_headers)
            assert me_rems.status_code == 200
            assert me_rems.json()["total"] == 1
            assert me_rems.json()["reminders"][0]["title"] == f"Attend Show {suffix}"

            resched = await client.patch(
                f"/api/v3/reminders/{reminder_id}/reschedule",
                headers=aud_headers,
                json={"new_date": "2026-12-21", "new_time": "17:30"},
            )
            assert resched.status_code == 200

            complete = await client.patch(
                f"/api/v3/reminders/{reminder_id}/status",
                headers=aud_headers,
                json={"status": "completed"},
            )
            assert complete.status_code == 200

            # Ownership isolation: org_user cannot mutate or see aud_user's reminder
            org_rems = await client.get("/api/v3/reminders", headers=org_headers)
            assert org_rems.status_code == 200
            assert all(r["id"] != reminder_id for r in org_rems.json()["pending"] + org_rems.json()["completed"])
            org_resched = await client.patch(
                f"/api/v3/reminders/{reminder_id}/reschedule",
                headers=org_headers,
                json={"new_date": "2026-12-25", "new_time": "10:00"},
            )
            assert org_resched.status_code == 404
            org_del = await client.delete(f"/api/v3/reminders/{reminder_id}", headers=org_headers)
            assert org_del.status_code == 404

            rem_del = await client.delete(f"/api/v3/reminders/{reminder_id}", headers=aud_headers)
            assert rem_del.status_code == 200

            # Model 1 Booking + DigitalPassItem details + Outbox + Cancellation
            m1_book = await client.post(
                "/api/v3/bookings",
                headers=aud_headers,
                json={
                    "eventId": event1_id,
                    "ticketCount": 1,
                    "attendeeName": f"Audience {suffix}",
                    "attendeeEmail": audience_email,
                    "paymentMethod": "upi",
                    "paymentAmount": 500,
                    "simulatedOutcome": "successful",
                },
            )
            assert m1_book.status_code == 201, m1_book.text
            m1_booking_id = m1_book.json()["booking"]["id"]

            pass_details = await client.get("/api/v3/passes/my-passes/details", headers=aud_headers)
            assert pass_details.status_code == 200, pass_details.text
            items = pass_details.json()
            assert len(items) == 1
            assert items[0]["bookingId"] == m1_booking_id
            assert items[0]["eventTitle"] == f"Commercial Show {suffix}"
            assert items[0]["verificationUrl"].endswith(items[0]["verificationToken"])

            # Ownership isolation: org_user does not see aud_user's passes
            org_passes = await client.get("/api/v3/passes/my-passes/details", headers=org_headers)
            assert org_passes.status_code == 200
            assert all(p["bookingId"] != m1_booking_id for p in org_passes.json())

            # Journey creation for Model 1 booking + revocation/cancellation
            j_prep = await client.post(f"/api/v3/journeys/prepare/{m1_booking_id}", headers=aud_headers)
            assert j_prep.status_code in (200, 201), j_prep.text
            journey_id = j_prep.json()["journey"]["id"]
            j_revoke = await client.post(f"/api/v3/journeys/{journey_id}/revoke", headers=aud_headers)
            assert j_revoke.status_code == 200, j_revoke.text

            # Model 2 free RSVP + Model 3 free RSVP + voluntary contribution
            m2_book = await client.post(
                "/api/v3/bookings",
                headers=aud_headers,
                json={
                    "eventId": event2_id,
                    "ticketCount": 1,
                    "attendeeName": f"Audience {suffix}",
                    "attendeeEmail": audience_email,
                },
            )
            assert m2_book.status_code == 201, m2_book.text
            assert m2_book.json()["booking"]["totalPaid"] == 0

            m3_book = await client.post(
                "/api/v3/bookings",
                headers=aud_headers,
                json={
                    "eventId": event3_id,
                    "ticketCount": 1,
                    "attendeeName": f"Audience {suffix}",
                    "attendeeEmail": audience_email,
                },
            )
            assert m3_book.status_code == 201, m3_book.text

            contrib = await client.post(
                f"/api/v3/causes/{cause_id}/contribute",
                headers=aud_headers,
                json={
                    "amount": 250,
                    "donorName": f"Audience {suffix}",
                    "donorEmail": audience_email,
                    "eventId": event3_id,
                    "paymentMethod": "upi",
                    "paymentAmount": 250,
                    "simulatedOutcome": "successful",
                },
            )
            assert contrib.status_code == 201, contrib.text
            assert contrib.json()["contribution"]["impactAmount"] == 250
            assert contrib.json()["contribution"]["pledgedPercentage"] == 100

            # Cancel Model 1 booking
            cancel_resp = await client.post(
                f"/api/v3/bookings/{m1_booking_id}/cancel",
                headers=aud_headers,
                json={"reason": "Task 26.1 test cancellation"},
            )
            assert cancel_resp.status_code == 200, cancel_resp.text
            assert cancel_resp.json()["status"] == "cancelled"

            # Verify outbox events were recorded in PostgreSQL (booking created + cancelled)
            async with factory() as session:
                outbox_count = (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM event_outbox WHERE aggregate_id IN (:b1, :e1)"
                        ),
                        {"b1": m1_booking_id, "e1": event1_id},
                    )
                ).scalar_one()
                assert int(outbox_count) >= 2
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM journey_audit_logs WHERE journey_id IN (SELECT id FROM event_journeys WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2)))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM journey_approvals WHERE journey_id IN (SELECT id FROM event_journeys WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2)))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM journey_actions WHERE journey_id IN (SELECT id FROM event_journeys WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2)))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM event_journeys WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM user_reminders WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM digital_passes WHERE event_id IN (:e1, :e2, :e3)"), {"e1": event1_id, "e2": event2_id, "e3": event3_id})
            await session.execute(text("DELETE FROM bookings WHERE event_id IN (:e1, :e2, :e3)"), {"e1": event1_id, "e2": event2_id, "e3": event3_id})
            await session.execute(text("DELETE FROM settlement_ledger WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE contribution_id IN (SELECT id FROM contributions WHERE cause_id = :cid))"), {"cid": cause_id})
            await session.execute(text("DELETE FROM settlement_allocations WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE contribution_id IN (SELECT id FROM contributions WHERE cause_id = :cid))"), {"cid": cause_id})
            await session.execute(text("DELETE FROM financial_settlements WHERE contribution_id IN (SELECT id FROM contributions WHERE cause_id = :cid)"), {"cid": cause_id})
            await session.execute(text("DELETE FROM contributions WHERE cause_id = :cid"), {"cid": cause_id})
            await session.execute(text("DELETE FROM events WHERE id IN (:e1, :e2, :e3)"), {"e1": event1_id, "e2": event2_id, "e3": event3_id})
            await session.execute(text("DELETE FROM causes WHERE id = :cid"), {"cid": cause_id})
            await session.execute(text("DELETE FROM stage_venues WHERE id = :vid"), {"vid": venue_id})
            await session.execute(text("DELETE FROM user_sessions WHERE user_id IN (SELECT id FROM users WHERE email IN (:e1, :e2))"), {"e1": audience_email, "e2": org_email})
            await session.execute(text("DELETE FROM users WHERE email IN (:e1, :e2)"), {"e1": audience_email, "e2": org_email})
            await session.commit()
        await pg.dispose_postgres_engine()
