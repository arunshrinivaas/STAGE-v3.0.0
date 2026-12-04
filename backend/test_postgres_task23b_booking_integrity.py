from __future__ import annotations

import os
import uuid
from typing import Dict

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app import postgres as pg
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_causes import router as v3_causes_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_events import router as v3_events_router
from app.routers.v3_financial import router as v3_financial_router
from app.routers.v3_venues import router as v3_venues_router
from app.routers.v3_venueview import router as v3_venueview_router
from app.services.pg_seed_data import seed_postgres_synthetic_data


def _require_live_postgres_url() -> str:
    url = os.environ.get("LIVE_POSTGRES_TEST_URL") or None
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _build_v3_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v3_auth_router)
    app.include_router(v3_discovery_router)
    app.include_router(v3_venues_router)
    app.include_router(v3_venueview_router)
    app.include_router(v3_events_router)
    app.include_router(v3_causes_router)
    app.include_router(v3_bookings_router)
    app.include_router(v3_financial_router)
    return app


async def _register_audience(client: httpx.AsyncClient, label: str) -> Dict[str, str]:
    resp = await client.post(
        "/api/v3/auth/register",
        json={
            "name": f"Task23B {label}",
            "email": f"t23b-{label}-{uuid.uuid4().hex[:8]}@stage.local",
            "password": "Password123!",
            "role": "audience",
        },
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.mark.asyncio
async def test_task23b_unified_venueview_booking_and_gates() -> None:
    pg_url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=pg_url)
    factory = pg.get_session_factory()
    assert factory is not None

    async with factory() as s:
        await seed_postgres_synthetic_data(s)
        await s.commit()

    app = _build_v3_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        h1 = await _register_audience(client, "u1")
        h2 = await _register_audience(client, "u2")

        # 1. Discovery shows Model 1 events with complete 70/15/15 allocation and evt-val-01 as incomplete
        ev_res = await client.get("/api/v3/events")
        assert ev_res.status_code == 200
        by_id = {e["id"]: e for e in ev_res.json()}
        for eid in ("evt-01", "evt-02", "evt-03", "evt-06"):
            assert by_id[eid]["allocationComplete"] is True
        assert by_id["evt-val-01"]["allocationComplete"] is False

        # 2. Invalid Model 1 (evt-val-01) is blocked before payment or pass issuance
        bad_viewer = await client.get("/api/v3/venueview/events/evt-val-01/viewer", headers=h1)
        assert bad_viewer.status_code == 200
        assert bad_viewer.json()["pricing"]["is_bookable"] is False

        bad_book = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-val-01",
                "ticketCount": 1,
                "attendeeName": "Blocked User",
                "attendeeEmail": "blocked@stage.local",
                "paymentMethod": "upi",
                "paymentStatus": "successful",
                "simulatedOutcome": "successful",
                "idempotencyKey": _unique_id("idem-bad"),
            },
        )
        assert bad_book.status_code == 400

        # 3. Model 1 (evt-02) cannot bypass VenueView hold
        bypass_book = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-02",
                "ticketCount": 1,
                "attendeeName": "Bypass User",
                "attendeeEmail": "bypass@stage.local",
                "paymentMethod": "upi",
                "paymentStatus": "successful",
                "simulatedOutcome": "successful",
                "idempotencyKey": _unique_id("idem-bypass"),
            },
        )
        assert bypass_book.status_code == 400
        assert "VenueView" in bypass_book.text

        # 4. Valid Model 1 (evt-02 reserved seating): hold + concurrent hold block + booking + 70/15/15 settlement
        v_m1 = (await client.get("/api/v3/venueview/events/evt-02/viewer", headers=h1)).json()
        assert v_m1["has_venue_layout"] is True
        m1_seat = next(s for s in v_m1["seat_inventory"] if s["display_status"] == "available")

        hold_m1 = await client.post(
            "/api/v3/venueview/events/evt-02/holds",
            headers=h1,
            json={"section_id": m1_seat["section_id"], "seat_ids": [m1_seat["seat_id"]], "hold_token": _unique_id("hm1")},
        )
        assert hold_m1.status_code == 201, hold_m1.text
        hold_m1_id = hold_m1.json()["id"]

        # Concurrent user h2 cannot hold the same seat
        conc_hold = await client.post(
            "/api/v3/venueview/events/evt-02/holds",
            headers=h2,
            json={"section_id": m1_seat["section_id"], "seat_ids": [m1_seat["seat_id"]], "hold_token": _unique_id("hconc")},
        )
        assert conc_hold.status_code == 409

        book_m1 = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-02",
                "ticketCount": 1,
                "attendeeName": "Model1 User",
                "attendeeEmail": f"m1-{uuid.uuid4().hex[:6]}@stage.local",
                "attendees": [{"fullName": "Model1 User", "age": 30}],
                "holdId": hold_m1_id,
                "paymentMethod": "upi",
                "paymentStatus": "successful",
                "simulatedOutcome": "successful",
                "idempotencyKey": _unique_id("idem-m1"),
            },
        )
        assert book_m1.status_code == 201, book_m1.text
        assert len(book_m1.json()["passes"]) == 1

        # 5. Model 2 reserved seating (evt-04): seat selection + free RSVP + duplicate RSVP block
        v_m2r = (await client.get("/api/v3/venueview/events/evt-04/viewer", headers=h1)).json()
        assert v_m2r["has_venue_layout"] is True
        m2_seat = next(s for s in v_m2r["seat_inventory"] if s["display_status"] == "available")
        hold_m2r = await client.post(
            "/api/v3/venueview/events/evt-04/holds",
            headers=h1,
            json={"section_id": m2_seat["section_id"], "seat_ids": [m2_seat["seat_id"]], "hold_token": _unique_id("hm2r")},
        )
        assert hold_m2r.status_code == 201, hold_m2r.text
        rsvp_email = f"m2r-{uuid.uuid4().hex[:6]}@stage.local"
        book_m2r = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-04",
                "ticketCount": 1,
                "attendeeName": "M2 Reserved",
                "attendeeEmail": rsvp_email,
                "holdId": hold_m2r.json()["id"],
                "idempotencyKey": _unique_id("idem-m2r"),
            },
        )
        assert book_m2r.status_code == 201, book_m2r.text
        assert book_m2r.json()["booking"]["totalPaid"] == 0.0
        assert len(book_m2r.json()["passes"]) == 1

        # Duplicate RSVP on same email -> 409
        m2_seat2 = next(s for s in v_m2r["seat_inventory"] if s["display_status"] == "available" and s["seat_id"] != m2_seat["seat_id"])
        hold_dup = await client.post(
            "/api/v3/venueview/events/evt-04/holds",
            headers=h2,
            json={"section_id": m2_seat2["section_id"], "seat_ids": [m2_seat2["seat_id"]], "hold_token": _unique_id("hdup")},
        )
        assert hold_dup.status_code == 201
        dup_rsvp = await client.post(
            "/api/v3/bookings",
            headers=h2,
            json={
                "eventId": "evt-04",
                "ticketCount": 1,
                "attendeeName": "M2 Dup",
                "attendeeEmail": rsvp_email,
                "holdId": hold_dup.json()["id"],
                "idempotencyKey": _unique_id("idem-dup"),
            },
        )
        assert dup_rsvp.status_code == 409
        await client.delete(f"/api/v3/venueview/holds/{hold_dup.json()['id']}", headers=h2)

        # 6. Model 2 open-air GA (evt-07): GA zone capacity hold (no artificial seats) + free RSVP
        v_m2ga = (await client.get("/api/v3/venueview/events/evt-07/viewer", headers=h1)).json()
        assert v_m2ga["has_venue_layout"] is True
        assert len(v_m2ga["seats"]) == 0
        ga_sec = v_m2ga["section_inventory"][0]
        assert ga_sec["admission_type"] == "general_admission"

        hold_m2ga = await client.post(
            "/api/v3/venueview/events/evt-07/holds",
            headers=h1,
            json={"section_id": ga_sec["section_id"], "quantity": 2, "hold_token": _unique_id("hm2ga")},
        )
        assert hold_m2ga.status_code == 201, hold_m2ga.text
        book_m2ga = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-07",
                "ticketCount": 2,
                "attendeeName": "M2 OpenAir",
                "attendeeEmail": f"m2ga-{uuid.uuid4().hex[:6]}@stage.local",
                "attendees": [{"fullName": "Guest 1", "age": 25}, {"fullName": "Guest 2", "age": 27}],
                "holdId": hold_m2ga.json()["id"],
                "idempotencyKey": _unique_id("idem-m2ga"),
            },
        )
        assert book_m2ga.status_code == 201, book_m2ga.text
        assert len(book_m2ga.json()["passes"]) == 2

        # 7. Model 3 reserved seating (evt-08): seat selection + free admission + 0 settlement
        v_m3r = (await client.get("/api/v3/venueview/events/evt-08/viewer", headers=h1)).json()
        m3_seat = next(s for s in v_m3r["seat_inventory"] if s["display_status"] == "available")
        hold_m3r = await client.post(
            "/api/v3/venueview/events/evt-08/holds",
            headers=h1,
            json={"section_id": m3_seat["section_id"], "seat_ids": [m3_seat["seat_id"]], "hold_token": _unique_id("hm3r")},
        )
        assert hold_m3r.status_code == 201
        book_m3r = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-08",
                "ticketCount": 1,
                "attendeeName": "M3 Reserved",
                "attendeeEmail": f"m3r-{uuid.uuid4().hex[:6]}@stage.local",
                "holdId": hold_m3r.json()["id"],
                "idempotencyKey": _unique_id("idem-m3r"),
            },
        )
        assert book_m3r.status_code == 201, book_m3r.text
        assert book_m3r.json()["booking"]["totalPaid"] == 0.0
        assert len(book_m3r.json()["passes"]) == 1

        # 8. Model 3 open-air GA (evt-05): GA zone hold + free admission + separate 100% cause donation
        v_m3ga = (await client.get("/api/v3/venueview/events/evt-05/viewer", headers=h1)).json()
        assert len(v_m3ga["seats"]) == 0
        ga3_sec = v_m3ga["section_inventory"][0]
        hold_m3ga = await client.post(
            "/api/v3/venueview/events/evt-05/holds",
            headers=h1,
            json={"section_id": ga3_sec["section_id"], "quantity": 1, "hold_token": _unique_id("hm3ga")},
        )
        assert hold_m3ga.status_code == 201
        book_m3ga = await client.post(
            "/api/v3/bookings",
            headers=h1,
            json={
                "eventId": "evt-05",
                "ticketCount": 1,
                "attendeeName": "M3 OpenAir",
                "attendeeEmail": f"m3ga-{uuid.uuid4().hex[:6]}@stage.local",
                "holdId": hold_m3ga.json()["id"],
                "idempotencyKey": _unique_id("idem-m3ga"),
            },
        )
        assert book_m3ga.status_code == 201, book_m3ga.text
        assert len(book_m3ga.json()["passes"]) == 1

        don_res = await client.post(
            "/api/v3/causes/cause-04/contribute",
            headers=h1,
            json={"amount": 250.0, "eventId": "evt-05", "paymentMethod": "upi"},
        )
        assert don_res.status_code == 201, don_res.text
        assert float(don_res.json()["settlement"]["cause_share"]) == 250.0
        assert float(don_res.json()["settlement"]["venue_share"]) == 0.0
        assert float(don_res.json()["settlement"]["performer_share"]) == 0.0

    # Verify zero financial settlements on Model 2 (evt-04, evt-07) and Model 3 free admission (evt-08)
    async with factory() as s:
        m2_sett = (
            await s.execute(
                text("SELECT COUNT(*) FROM financial_settlements WHERE event_id IN ('evt-04', 'evt-07', 'evt-08')")
            )
        ).scalar_one()
        assert m2_sett == 0

    await pg.dispose_postgres_engine()
