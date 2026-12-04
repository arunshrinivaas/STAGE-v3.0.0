from __future__ import annotations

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
from app.repositories.users import UserRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_events import router as v3_events_router
from app.schemas.event import EventCreate
from app.services.pg_event_management import PostgresEventManagementService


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
    test_app.include_router(v3_events_router)
    test_app.include_router(v3_discovery_router)
    test_app.include_router(v3_bookings_router)
    return test_app


def _event_payload(
    title: str,
    *,
    venue_id: str,
    cause_id: str | None = None,
    event_model: str = "model_1_commercial",
    ticketing_type: str = "paid_pass",
    total_seats: int = 50,
    cause_pct: float = 70.0,
    perf_pct: float = 15.0,
    venue_pct: float = 15.0,
) -> dict:
    payload: dict = {
        "title": title,
        "artForm": "Carnatic",
        "subGenre": "Vocal",
        "date": "2026-12-28",
        "time": "19:00",
        "venueId": venue_id,
        "city": "Chennai",
        "totalSeats": total_seats,
        "description": "Evening concert.",
        "eventModel": event_model,
        "ticketingType": ticketing_type,
    }
    if event_model == "model_1_commercial":
        payload["ticketPrice"] = 500.0
        payload["causePercentage"] = cause_pct
        payload["performerPercentage"] = perf_pct
        payload["venuePercentage"] = venue_pct
    if cause_id is not None:
        payload["causeId"] = cause_id
    return payload


def test_main_app_registers_v3_event_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    assert "/api/v3/events/my" in paths
    assert "post" in paths["/api/v3/events"]
    assert "put" in paths["/api/v3/events/{event_id}"]
    assert "post" in paths["/api/v3/events/{event_id}/publish"]
    assert "post" in paths["/api/v3/events/{event_id}/unpublish"]
    assert "post" in paths["/api/v3/events/{event_id}/apply-standard-allocation"]
    assert "post" in paths["/api/v3/events/{event_id}/cancel"]
    assert "get" in paths["/api/v3/events/{event_id}/history"]

    client_main = TestClient(main_app)
    assert client_main.get("/api/v3/events/my").status_code in (401, 503)

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.post("/api/v3/events", json=_event_payload("X", venue_id="v1"), headers=headers).status_code == 503
    assert client.get("/api/v3/events/my", headers=headers).status_code == 503
    assert client.put("/api/v3/events/e1", json={"title": "Y"}, headers=headers).status_code == 503
    assert client.post("/api/v3/events/e1/publish", headers=headers).status_code == 503
    assert client.post("/api/v3/events/e1/unpublish", headers=headers).status_code == 503
    assert client.post("/api/v3/events/e1/apply-standard-allocation", headers=headers).status_code == 503
    assert client.post("/api/v3/events/e1/cancel", headers=headers).status_code == 503
    assert client.get("/api/v3/events/e1/history").status_code == 503


@pytest.mark.asyncio
async def test_live_event_management_models_lifecycle_cancel_cascade_and_rollback() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    pub_venue_id = _unique_id("ven-pub")
    unpub_venue_id = _unique_id("ven-unpub")
    act_cause_id = _unique_id("cause-act")
    paused_cause_id = _unique_id("cause-pause")
    legacy_inc_event_id = _unique_id("evt-legacy-inc")
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_cause_ids: list[str] = []
    created_event_ids: list[str] = []
    created_booking_ids: list[str] = []

    try:
        v3_app = _build_v3_app()
        transport = httpx.ASGITransport(app=v3_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def _reg(name: str, email: str, role: str) -> tuple[str, str]:
                r = await client.post(
                    "/api/v3/auth/register",
                    json={"name": name, "email": email, "password": "Password123!", "role": role},
                )
                assert r.status_code == 201, r.text
                data = r.json()
                created_user_ids.append(data["user"]["id"])
                return data["token"], data["user"]["id"]

            org_a_tok, org_a_id = await _reg("Org A", f"orga-{suffix}@example.test", "organiser")
            org_b_tok, _ = await _reg("Org B", f"orgb-{suffix}@example.test", "organiser")
            prov_tok, prov_id = await _reg("Provider", f"prov-{suffix}@example.test", "provider")
            aud_tok, _ = await _reg("Audience", f"aud-{suffix}@example.test", "audience")

            h_a = {"Authorization": f"Bearer {org_a_tok}"}
            h_b = {"Authorization": f"Bearer {org_b_tok}"}
            h_prov = {"Authorization": f"Bearer {prov_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}

            # Seed published/unpublished venues and active/paused causes
            async with factory() as session:
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=pub_venue_id,
                    name=f"Published Hall {suffix}",
                    venue_type="Hall",
                    address="1 Main",
                    neighborhood="Mylapore",
                    city="Chennai",
                    seated_capacity=100,
                    standing_capacity=150,
                    formatted_capacity="100",
                    suitable_categories=["Carnatic"],
                    amenities=[],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/vp.jpg",
                    provider_id=prov_id,
                    is_published=True,
                    status="published",
                )
                await v_repo.create_venue(
                    venue_id=unpub_venue_id,
                    name=f"Unpublished Hall {suffix}",
                    venue_type="Hall",
                    address="2 Side",
                    neighborhood="Adyar",
                    city="Chennai",
                    seated_capacity=50,
                    standing_capacity=80,
                    formatted_capacity="50",
                    suitable_categories=["Carnatic"],
                    amenities=[],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/vu.jpg",
                    provider_id=prov_id,
                    is_published=False,
                    status="unpublished",
                )
                created_venue_ids.extend([pub_venue_id, unpub_venue_id])

                c_repo = CausesRepository(session)
                await c_repo.create_cause(
                    cause_id=act_cause_id,
                    title=f"Active Cause {suffix}",
                    tagline="Support arts",
                    description="Active cause",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Org A",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/ca.jpg",
                    organizer_id=org_a_id,
                    organizer_verified=True,
                    status="active",
                )
                await c_repo.create_cause(
                    cause_id=paused_cause_id,
                    title=f"Paused Cause {suffix}",
                    tagline="Paused arts",
                    description="Paused cause",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Org A",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/cp.jpg",
                    organizer_id=org_a_id,
                    organizer_verified=True,
                    status="paused",
                )
                created_cause_ids.extend([act_cause_id, paused_cause_id])

                # Seed unpublished incomplete Model 1 event for apply-standard-allocation
                await EventsRepository(session).create_event(
                    event_id=legacy_inc_event_id,
                    title=f"Incomplete M1 {suffix}",
                    performer_id=org_a_id,
                    performer_name="Performer",
                    performer_handle="@perf",
                    art_form="Carnatic",
                    sub_genre="Vocal",
                    date="2026-12-29",
                    time_str="19:00",
                    date_time_iso="2026-12-29T19:00:00",
                    venue_id=pub_venue_id,
                    venue_name=f"Published Hall {suffix}",
                    neighborhood="Mylapore",
                    city="Chennai",
                    total_seats=40,
                    price_label="₹500",
                    image_url="https://example.test/inc.jpg",
                    description='Legacy event.\n<!-- STAGE_MODEL: {"event_model": "model_1_commercial", "opportunity_status": "unpublished"} -->',
                    cause_id=act_cause_id,
                    cause_name=f"Active Cause {suffix}",
                    cause_percentage=Decimal("0.00"),
                    organiser_id=org_a_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                    status="scheduled",
                )
                created_event_ids.append(legacy_inc_event_id)
                await session.commit()

            # 1. Auth, role, matrix, venue & cause validation
            assert (await client.post("/api/v3/events", json=_event_payload("Unauth", venue_id=pub_venue_id))).status_code == 401
            assert (await client.post("/api/v3/events", json=_event_payload("Aud", venue_id=pub_venue_id), headers=h_aud)).status_code == 403
            assert (
                await client.post(
                    "/api/v3/events",
                    json=_event_payload("Prov M1", venue_id=pub_venue_id, event_model="model_1_commercial", ticketing_type="paid_pass"),
                    headers=h_prov,
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v3/events",
                    json=_event_payload("Bad Matrix", venue_id=pub_venue_id, event_model="model_2_open_talent", ticketing_type="paid_pass"),
                    headers=h_a,
                )
            ).status_code == 400
            assert (
                await client.post(
                    "/api/v3/events",
                    json=_event_payload("Unpub Venue", venue_id=unpub_venue_id, cause_id=act_cause_id),
                    headers=h_a,
                )
            ).status_code == 400
            assert (
                await client.post(
                    "/api/v3/events",
                    json=_event_payload("Paused Cause", venue_id=pub_venue_id, cause_id=paused_cause_id),
                    headers=h_a,
                )
            ).status_code == 400
            assert (
                await client.post(
                    "/api/v3/events",
                    json=_event_payload("Bad Split", venue_id=pub_venue_id, cause_id=act_cause_id, cause_pct=50.0, perf_pct=10.0, venue_pct=10.0),
                    headers=h_a,
                )
            ).status_code == 400

            # 2. Create Model 1, Model 2, and Model 3 events
            r_m1 = await client.post(
                "/api/v3/events",
                json=_event_payload(f"M1 Concert {suffix}", venue_id=pub_venue_id, cause_id=act_cause_id),
                headers=h_a,
            )
            assert r_m1.status_code == 201, r_m1.text
            m1_id = r_m1.json()["id"]
            created_event_ids.append(m1_id)
            assert r_m1.json()["causePercentage"] == 70.0
            assert r_m1.json()["performerPercentage"] == 15.0
            assert r_m1.json()["venuePercentage"] == 15.0

            r_m2 = await client.post(
                "/api/v3/events",
                json=_event_payload(
                    f"M2 Open Mic {suffix}",
                    venue_id=pub_venue_id,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                ),
                headers=h_prov,
            )
            assert r_m2.status_code == 201, r_m2.text
            m2_id = r_m2.json()["id"]
            created_event_ids.append(m2_id)
            assert r_m2.json()["eventModel"] == "model_2_open_talent"

            r_m3 = await client.post(
                "/api/v3/events",
                json=_event_payload(
                    f"M3 Community {suffix}",
                    venue_id=pub_venue_id,
                    cause_id=act_cause_id,
                    event_model="model_3_cause_driven",
                    ticketing_type="free_rsvp",
                ),
                headers=h_a,
            )
            assert r_m3.status_code == 201, r_m3.text
            m3_id = r_m3.json()["id"]
            created_event_ids.append(m3_id)
            assert r_m3.json()["causePercentage"] == 100.0

            # 3. GET /api/v3/events/my returns Org A's events
            r_my = await client.get("/api/v3/events/my", headers=h_a)
            assert r_my.status_code == 200
            my_ids = {e["id"] for e in r_my.json()}
            assert m1_id in my_ids and m3_id in my_ids and m2_id not in my_ids

            # 4. Ownership & update guards
            assert (await client.put(f"/api/v3/events/{m1_id}", json={"title": "Hijack"}, headers=h_b)).status_code == 403
            r_upd = await client.put(
                f"/api/v3/events/{m1_id}",
                json={"title": f"M1 Grand Concert {suffix}", "totalSeats": 60, "reason": "Expanded hall"},
                headers=h_a,
            )
            assert r_upd.status_code == 200, r_upd.text
            assert r_upd.json()["title"] == f"M1 Grand Concert {suffix}"
            assert r_upd.json()["seats"]["total"] == 60
            assert r_upd.json()["seats"]["available"] == 60

            # 5. Unpublish / Publish lifecycle & discovery visibility
            r_unpub = await client.post(f"/api/v3/events/{m1_id}/unpublish", headers=h_a)
            assert r_unpub.status_code == 200
            assert (await client.get(f"/api/v3/events/{m1_id}")).status_code == 404
            assert (await client.get(f"/api/v3/events/{m1_id}", headers=h_a)).status_code == 200
            assert (await client.post(f"/api/v3/events/{m1_id}/unpublish", headers=h_a)).status_code == 200

            r_pub = await client.post(f"/api/v3/events/{m1_id}/publish", headers=h_a)
            assert r_pub.status_code == 200
            assert (await client.get(f"/api/v3/events/{m1_id}")).status_code == 200
            assert (await client.post(f"/api/v3/events/{m1_id}/publish", headers=h_a)).status_code == 200

            # 6. Apply standard 70/15/15 allocation on unpublished incomplete Model 1 event
            r_alloc = await client.post(
                f"/api/v3/events/{legacy_inc_event_id}/apply-standard-allocation",
                headers=h_a,
            )
            assert r_alloc.status_code == 200, r_alloc.text
            assert r_alloc.json()["causePercentage"] == 70.0
            assert r_alloc.json()["performerPercentage"] == 15.0
            assert r_alloc.json()["venuePercentage"] == 15.0
            # Re-applying when complete -> 400
            assert (
                await client.post(
                    f"/api/v3/events/{legacy_inc_event_id}/apply-standard-allocation",
                    headers=h_a,
                )
            ).status_code == 400

            # 7. Book Model 1 event, verify seat reduction guard, then cancel event and verify cascade
            r_book = await client.post(
                "/api/v3/bookings",
                json={
                    "eventId": m1_id,
                    "ticketCount": 2,
                    "attendeeName": "Patron",
                    "attendeeEmail": f"aud-{suffix}@example.test",
                    "paymentMethod": "upi",
                    "paymentAmount": 1000.0,
                    "idempotencyKey": _unique_id("bk"),
                    "simulatedOutcome": "successful",
                },
                headers=h_aud,
            )
            assert r_book.status_code == 201, r_book.text
            booking_id = r_book.json()["booking"]["id"]
            created_booking_ids.append(booking_id)

            # Cannot reduce totalSeats below booked (2)
            assert (
                await client.put(f"/api/v3/events/{m1_id}", json={"totalSeats": 1}, headers=h_a)
            ).status_code == 400

            # Cancel event -> cascades to booking, digital passes, settlement reversal, and attendee notification
            r_cancel = await client.post(
                f"/api/v3/events/{m1_id}/cancel",
                json={"reason": "Artist indisposed"},
                headers=h_a,
            )
            assert r_cancel.status_code == 200, r_cancel.text
            assert r_cancel.json()["status"] == "cancelled"
            assert r_cancel.json()["seats"]["available"] == 0
            # Idempotent repeat cancel
            assert (await client.post(f"/api/v3/events/{m1_id}/cancel", headers=h_a)).status_code == 200

            # History endpoint
            r_hist = await client.get(f"/api/v3/events/{m1_id}/history", headers=h_a)
            assert r_hist.status_code == 200
            assert len(r_hist.json()) >= 4

            async with factory() as session:
                b_stat = (
                    await session.execute(
                        text("SELECT status, refund_status FROM bookings WHERE id = :bid"),
                        {"bid": booking_id},
                    )
                ).mappings().one()
                assert b_stat["status"] == "cancelled"
                assert b_stat["refund_status"] == "completed"

                p_statuses = (
                    await session.execute(
                        text("SELECT status FROM digital_passes WHERE booking_id = :bid"),
                        {"bid": booking_id},
                    )
                ).scalars().all()
                assert len(p_statuses) == 2
                assert all(s == "cancelled" for s in p_statuses)

                stl_stat = (
                    await session.execute(
                        text("SELECT status FROM financial_settlements WHERE event_id = :eid"),
                        {"eid": m1_id},
                    )
                ).scalars().one()
                assert stl_stat == "reversed"

            # 8. Transaction rollback check
            rb_title = f"Rollback Event {suffix}"
            async with factory() as session:
                org_user = await UserRepository(session).get_by_id(org_a_id)
                assert org_user is not None
                svc = PostgresEventManagementService(session)
                created_rb = await svc.create_event(
                    payload=EventCreate(**_event_payload(rb_title, venue_id=pub_venue_id, cause_id=act_cause_id)),
                    current_user=org_user,
                )
                await session.rollback()

            async with factory() as session:
                assert await EventsRepository(session).get_by_id(created_rb.id) is None
    finally:
        async with factory() as session:
            if created_event_ids:
                await session.execute(
                    text("DELETE FROM settlement_ledger WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE event_id = ANY(:eids))"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM settlement_allocations WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE event_id = ANY(:eids))"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM financial_settlements WHERE event_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM contributions WHERE event_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM pass_checkins WHERE pass_id IN (SELECT id FROM digital_passes WHERE event_id = ANY(:eids))"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM digital_passes WHERE event_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM bookings WHERE event_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM notifications WHERE source_entity_type = 'event' AND source_entity_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM events WHERE id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
            if created_cause_ids:
                await session.execute(
                    text("DELETE FROM causes WHERE id = ANY(:cids)"),
                    {"cids": created_cause_ids},
                )
            if created_venue_ids:
                await session.execute(
                    text("DELETE FROM stage_venues WHERE id = ANY(:vids)"),
                    {"vids": created_venue_ids},
                )
            if created_user_ids:
                await session.execute(
                    text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM users WHERE id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            await session.commit()
        await pg.dispose_postgres_engine()
