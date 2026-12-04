from __future__ import annotations

import asyncio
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
    test_app = FastAPI()
    test_app.include_router(v3_auth_router)
    test_app.include_router(v3_discovery_router)
    test_app.include_router(v3_venues_router)
    test_app.include_router(v3_venueview_router)
    test_app.include_router(v3_events_router)
    test_app.include_router(v3_causes_router)
    test_app.include_router(v3_bookings_router)
    test_app.include_router(v3_financial_router)
    return test_app


async def _register_audience_headers(
    client: httpx.AsyncClient, label: str
) -> Dict[str, str]:
    email = f"{label}-{uuid.uuid4().hex[:10]}@stage.local"
    resp = await client.post(
        "/api/v3/auth/register",
        json={
            "name": f"Audience {label}",
            "email": email,
            "password": "Password123!",
            "role": "audience",
            "phone": "+91-9876543210",
            "city": "Chennai",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_task23a_synthetic_seed_and_three_model_journeys() -> None:
    pg_url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=pg_url)
    factory = pg.get_session_factory()
    assert factory is not None

    app = _build_v3_app()
    # 1. Seed twice to verify strict idempotency
    async with factory() as session:
        first = await seed_postgres_synthetic_data(session)
        await session.commit()
        second = await seed_postgres_synthetic_data(session)
        await session.commit()

    assert first["published_layout_id"]
    assert second["published_layout_id"] == first["published_layout_id"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
            # 2. Verify discovery endpoints return canonical synthetic data with valid models
            events_resp = await client.get("/api/v3/events")
            assert events_resp.status_code == 200, events_resp.text
            events_by_id = {e["id"]: e for e in events_resp.json()}

            for eid in ("evt-01", "evt-02", "evt-03", "evt-06"):
                assert eid in events_by_id
                ev = events_by_id[eid]
                assert ev["eventModel"] == "model_1_commercial"
                assert ev["ticketingType"] == "paid_pass"
                assert ev["linkedCause"]["percentageContribution"] == 70.0

            assert events_by_id["evt-04"]["eventModel"] == "model_2_open_talent"
            assert events_by_id["evt-04"]["ticketingType"] == "free_rsvp"
            assert events_by_id["evt-05"]["eventModel"] == "model_3_cause_driven"
            assert events_by_id["evt-05"]["ticketingType"] == "open_walkin"
            assert events_by_id["evt-05"]["linkedCause"]["percentageContribution"] == 100.0

            headers = await _register_audience_headers(client, "task23a")

            # 3. Model 1 (evt-01): VenueView seat selection -> hold -> booking -> settlement + passes
            viewer_resp = await client.get(
                "/api/v3/venueview/events/evt-01/viewer", headers=headers
            )
            assert viewer_resp.status_code == 200, viewer_resp.text
            viewer_data = viewer_resp.json()
            assert viewer_data["layout"]["status"].lower() == "published"
            available_seats = [
                s
                for s in viewer_data["seat_inventory"]
                if s["display_status"] == "available"
            ]
            assert len(available_seats) >= 1
            chosen_seat = available_seats[0]
            chosen_seat_id = chosen_seat["seat_id"]

            hold_resp = await client.post(
                "/api/v3/venueview/events/evt-01/holds",
                headers=headers,
                json={
                    "section_id": chosen_seat["section_id"],
                    "seat_ids": [chosen_seat_id],
                    "hold_token": _unique_id("holdtok"),
                    "ttl_seconds": 300,
                },
            )
            assert hold_resp.status_code == 201, hold_resp.text
            hold_id = hold_resp.json()["id"]

            m1_resp = await client.post(
                "/api/v3/bookings",
                headers=headers,
                json={
                    "eventId": "evt-01",
                    "ticketCount": 1,
                    "attendeeName": "Task23A Audience",
                    "attendeeEmail": "audience23a@stage.local",
                    "purchaserPhone": "+91-9876543210",
                    "attendees": [{"fullName": "Task23A Audience", "age": 29}],
                    "holdId": hold_id,
                    "paymentMethod": "upi",
                    "paymentStatus": "successful",
                    "simulatedOutcome": "successful",
                    "idempotencyKey": _unique_id("idem-m1"),
                },
            )
            assert m1_resp.status_code == 201, m1_resp.text
            m1_body = m1_resp.json()
            assert m1_body["booking"]["status"] == "confirmed"
            assert len(m1_body["passes"]) == 1

            async with factory() as session:
                s_row = (
                    await session.execute(
                        text(
                            "SELECT gross_amount, cause_share, venue_share, performer_share "
                            "FROM financial_settlements WHERE event_id = 'evt-01' "
                            "ORDER BY created_at DESC LIMIT 1"
                        )
                    )
                ).mappings().first()
            assert s_row is not None
            gross = float(s_row["gross_amount"])
            assert gross > 0
            assert float(s_row["cause_share"]) == pytest.approx(gross * 0.70, abs=0.01)
            assert float(s_row["venue_share"]) == pytest.approx(gross * 0.15, abs=0.01)
            assert float(s_row["performer_share"]) == pytest.approx(gross * 0.15, abs=0.01)

            # Seat must now be booked
            viewer_after = await client.get(
                "/api/v3/venueview/events/evt-01/viewer", headers=headers
            )
            assert viewer_after.status_code == 200
            booked_ids = {
                s["seat_id"]
                for s in viewer_after.json()["seat_inventory"]
                if s["display_status"] == "booked"
            }
            assert chosen_seat_id in booked_ids

            # 4. Model 2 (evt-04): Free RSVP -> pass issued, no financial settlement
            rsvp_email = f"rsvp-{uuid.uuid4().hex[:8]}@stage.local"
            m2_resp = await client.post(
                "/api/v3/bookings",
                headers=headers,
                json={
                    "eventId": "evt-04",
                    "ticketCount": 2,
                    "attendeeName": "Task23A RSVP",
                    "attendeeEmail": rsvp_email,
                    "purchaserPhone": "+91-9876543210",
                    "attendees": [
                        {"fullName": "Task23A RSVP 1", "age": 27},
                        {"fullName": "Task23A RSVP 2", "age": 31},
                    ],
                    "idempotencyKey": _unique_id("idem-m2"),
                },
            )
            assert m2_resp.status_code == 201, m2_resp.text
            m2_body = m2_resp.json()
            assert m2_body["booking"]["status"] == "confirmed"
            assert (m2_body["booking"].get("paymentAmount") or 0.0) == 0.0
            assert len(m2_body["passes"]) == 2
            async with factory() as session:
                m2_s = (
                    await session.execute(
                        text("SELECT id FROM financial_settlements WHERE event_id = 'evt-04'")
                    )
                ).first()
            assert m2_s is None

            # 5. Model 3 (evt-05): Open walk-in free pass + 100% cause donation
            async with factory() as session:
                m3_before = (
                    await session.execute(
                        text("SELECT COUNT(*) FROM financial_settlements WHERE event_id = 'evt-05'")
                    )
                ).scalar_one()

            walkin_email = f"walkin-{uuid.uuid4().hex[:8]}@stage.local"
            m3_resp = await client.post(
                "/api/v3/bookings",
                headers=headers,
                json={
                    "eventId": "evt-05",
                    "ticketCount": 1,
                    "attendeeName": "Task23A Walkin",
                    "attendeeEmail": walkin_email,
                    "purchaserPhone": "+91-9876543210",
                    "attendees": [{"fullName": "Task23A Walkin", "age": 24}],
                    "idempotencyKey": _unique_id("idem-m3"),
                },
            )
            assert m3_resp.status_code == 201, m3_resp.text
            m3_body = m3_resp.json()
            assert m3_body["booking"]["status"] == "confirmed"
            assert len(m3_body["passes"]) == 1
            async with factory() as session:
                m3_after = (
                    await session.execute(
                        text("SELECT COUNT(*) FROM financial_settlements WHERE event_id = 'evt-05'")
                    )
                ).scalar_one()
            assert m3_after == m3_before

            donate_resp = await client.post(
                "/api/v3/causes/cause-01/contribute",
                headers=headers,
                json={
                    "amount": 500.0,
                    "eventId": "evt-05",
                    "paymentMethod": "upi",
                    "note": "Model 3 voluntary 100% cause contribution",
                },
            )
            assert donate_resp.status_code == 201, donate_resp.text
            d_body = donate_resp.json()
            assert d_body["contribution"]["grossProceeds"] == 500.0
            assert d_body["contribution"]["impactAmount"] == 500.0
            assert float(d_body["settlement"]["cause_share"]) == 500.0
            assert float(d_body["settlement"]["venue_share"]) == 0.0
            assert float(d_body["settlement"]["performer_share"]) == 0.0

        # Clean up test-created seat hold/booking/contribution if desired? No, leave DB consistent or check seat count.
        # Note: evt-01 has 10 seats; tests only use 1 seat per run.
    await pg.dispose_postgres_engine()
