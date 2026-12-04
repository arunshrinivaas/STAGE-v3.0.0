from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app import postgres as pg
from app.repositories import EventsRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_venues import router as v3_venues_router
from app.routers.v3_venueview import router as v3_venueview_router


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
    test_app.include_router(v3_venues_router)
    test_app.include_router(v3_venueview_router)
    test_app.include_router(v3_bookings_router)
    return test_app


def _venue_payload(name: str) -> dict:
    return {
        "name": name,
        "venueType": "Concert Hall",
        "location": {"address": "10 Music Rd", "neighborhood": "Mylapore", "city": "Chennai"},
        "capacity": {"seated": 100, "standing": 50, "formatted": "100 seated / 50 standing"},
        "suitableCategories": ["Classical", "Music"],
        "amenities": ["Acoustic Shell"],
        "availabilityNotice": "Open",
        "availabilityStatus": "open_slots",
        "host": {"name": "VV Booking Owner", "role": "Venue Host", "policy": "Standard"},
        "imageUrl": "https://example.com/hall.jpg",
    }


@pytest.mark.asyncio
async def test_live_venueview_holds_concurrency_expiry_booking_cancel_and_ga() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_event_ids: list[str] = []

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
                d = r.json()
                created_user_ids.append(d["user"]["id"])
                return d["token"], d["user"]["id"]

            prov_tok, _ = await _reg("VV22C Prov", f"vv22c-prov-{suffix}@example.test", "provider")
            org_tok, org_id = await _reg("VV22C Org", f"vv22c-org-{suffix}@example.test", "organiser")
            aud1_tok, aud1_id = await _reg("VV22C Aud1", f"vv22c-aud1-{suffix}@example.test", "audience")
            aud2_tok, _ = await _reg("VV22C Aud2", f"vv22c-aud2-{suffix}@example.test", "audience")

            h_prov = {"Authorization": f"Bearer {prov_tok}"}
            h_org = {"Authorization": f"Bearer {org_tok}"}
            h_aud1 = {"Authorization": f"Bearer {aud1_tok}"}
            h_aud2 = {"Authorization": f"Bearer {aud2_tok}"}

            # 1. Create venue, hybrid layout (2 reserved seats + 1 restricted seat + 5 GA), publish
            rv = await client.post("/api/v3/venues", json=_venue_payload(f"VV22C Hall {suffix}"), headers=h_prov)
            assert rv.status_code == 201
            vid = rv.json()["id"]
            created_venue_ids.append(vid)

            rl = await client.post(
                "/api/v3/venueview/layouts",
                json={"venue_id": vid, "name": "Hybrid 22C", "admission_mode": "hybrid"},
                headers=h_prov,
            )
            assert rl.status_code == 201
            lid = rl.json()["id"]

            r_sec_res = await client.post(
                f"/api/v3/venueview/layouts/{lid}/sections",
                json={
                    "name": "Reserved",
                    "code": "RES",
                    "admission_type": "reserved_seating",
                    "capacity": 3,
                    "default_price": "500.00",
                },
                headers=h_prov,
            )
            assert r_sec_res.status_code == 201
            sec_res_id = r_sec_res.json()["id"]

            r_sec_ga = await client.post(
                f"/api/v3/venueview/layouts/{lid}/sections",
                json={
                    "name": "Standing GA",
                    "code": "GA",
                    "admission_type": "general_admission",
                    "capacity": 5,
                    "default_price": "300.00",
                },
                headers=h_prov,
            )
            assert r_sec_ga.status_code == 201
            sec_ga_id = r_sec_ga.json()["id"]

            r_row = await client.post(
                f"/api/v3/venueview/layouts/{lid}/rows",
                json={"section_id": sec_res_id, "row_label": "A", "row_order": 1},
                headers=h_prov,
            )
            assert r_row.status_code == 201
            row_id = r_row.json()["id"]

            s1 = (
                await client.post(
                    f"/api/v3/venueview/layouts/{lid}/seats",
                    json={"section_id": sec_res_id, "row_id": row_id, "seat_label": "1", "seat_code": "RES-A-1", "x_m": -1.0, "y_m": 0.0, "z_m": 4.0},
                    headers=h_prov,
                )
            ).json()["id"]
            s2 = (
                await client.post(
                    f"/api/v3/venueview/layouts/{lid}/seats",
                    json={"section_id": sec_res_id, "row_id": row_id, "seat_label": "2", "seat_code": "RES-A-2", "x_m": 0.0, "y_m": 0.0, "z_m": 4.0},
                    headers=h_prov,
                )
            ).json()["id"]
            s_restr = (
                await client.post(
                    f"/api/v3/venueview/layouts/{lid}/seats",
                    json={"section_id": sec_res_id, "row_id": row_id, "seat_label": "3", "seat_code": "RES-A-3", "x_m": 1.0, "y_m": 0.0, "z_m": 4.0, "restricted_view": True},
                    headers=h_prov,
                )
            ).json()["id"]

            assert (await client.post(f"/api/v3/venueview/layouts/{lid}/publish", headers=h_prov)).status_code == 200

            # 2. Create Model 1 event (with 70/15/15 split) and associate published layout
            evt_id = _unique_id("evt-22c")
            created_event_ids.append(evt_id)
            async with factory() as session:
                ev_repo = EventsRepository(session)
                await ev_repo.create_event(
                    event_id=evt_id,
                    title=f"VV22C Concert {suffix}",
                    performer_name="Test Artist",
                    performer_handle=f"@art-{suffix}",
                    art_form="Music",
                    sub_genre="Classical",
                    date="2026-12-25",
                    time_str="19:00",
                    date_time_iso=datetime(2026, 12, 25, 19, 0, tzinfo=timezone.utc).isoformat(),
                    venue_id=vid,
                    venue_name=f"VV22C Hall {suffix}",
                    neighborhood="Mylapore",
                    city="Chennai",
                    total_seats=8,
                    available_seats=8,
                    price_label="₹500",
                    image_url="https://example.com/ev.jpg",
                    description="<!--STAGE_META:{\"cause_percentage\":70,\"performer_percentage\":15,\"venue_percentage\":15}--> Concert",
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                    cause_percentage="70.00",
                    organiser_id=org_id,
                    status="scheduled",
                )
                await session.commit()

            assert (
                await client.post(f"/api/v3/venueview/events/{evt_id}/associate-layout/{lid}", headers=h_org)
            ).status_code == 200

            # 3. Viewer endpoint returns geometry + availability + restricted designation
            r_view = await client.get(f"/api/v3/venueview/events/{evt_id}/viewer", headers=h_aud1)
            assert r_view.status_code == 200
            vdata = r_view.json()
            assert vdata["has_venue_layout"] is True
            restr_inv = next(i for i in vdata["seat_inventory"] if i["seat_id"] == s_restr)
            assert restr_inv["display_status"] == "restricted"
            assert restr_inv["is_bookable"] is False

            # Restricted seat cannot be held
            assert (
                await client.post(
                    f"/api/v3/venueview/events/{evt_id}/holds",
                    json={"section_id": sec_res_id, "seat_ids": [s_restr]},
                    headers=h_aud1,
                )
            ).status_code == 409

            # 4. Concurrent attempts by aud1 & aud2 to hold s1 -> 1 succeeds (201), 1 conflicts (409)
            r_conc = await asyncio.gather(
                client.post(
                    f"/api/v3/venueview/events/{evt_id}/holds",
                    json={"section_id": sec_res_id, "seat_ids": [s1], "idempotency_key": "k-aud1-1"},
                    headers=h_aud1,
                ),
                client.post(
                    f"/api/v3/venueview/events/{evt_id}/holds",
                    json={"section_id": sec_res_id, "seat_ids": [s1], "idempotency_key": "k-aud2-1"},
                    headers=h_aud2,
                ),
            )
            statuses = sorted(r.status_code for r in r_conc)
            assert statuses == [201, 409], [r.text for r in r_conc]
            win_resp = next(r for r in r_conc if r.status_code == 201)
            win_hold = win_resp.json()
            win_headers = h_aud1 if win_hold["user_id"] == aud1_id else h_aud2
            lose_headers = h_aud2 if win_hold["user_id"] == aud1_id else h_aud1

            # Cross-user hold release rejected (403)
            assert (
                await client.delete(f"/api/v3/venueview/holds/{win_hold['id']}", headers=lose_headers)
            ).status_code == 403

            # Owner can release hold -> s1 becomes available again
            assert (
                await client.delete(f"/api/v3/venueview/holds/{win_hold['id']}", headers=win_headers)
            ).status_code == 200

            # 5. Idempotency & Hold Expiration
            r_h1 = await client.post(
                f"/api/v3/venueview/events/{evt_id}/holds",
                json={"section_id": sec_res_id, "seat_ids": [s1], "idempotency_key": "idem-exp"},
                headers=h_aud1,
            )
            r_h1_dup = await client.post(
                f"/api/v3/venueview/events/{evt_id}/holds",
                json={"section_id": sec_res_id, "seat_ids": [s1], "idempotency_key": "idem-exp"},
                headers=h_aud1,
            )
            assert r_h1.status_code == 201 and r_h1_dup.status_code == 201
            assert r_h1.json()["id"] == r_h1_dup.json()["id"]

            # Backdate expires_at in DB -> next viewer/hold call expires it and frees s1
            async with factory() as session:
                await session.execute(
                    text("UPDATE venueview_holds SET expires_at = now() - interval '5 minutes' WHERE id = :hid"),
                    {"hid": r_h1.json()["id"]},
                )
                await session.commit()

            r_h2 = await client.post(
                f"/api/v3/venueview/events/{evt_id}/holds",
                json={"section_id": sec_res_id, "seat_ids": [s1, s2], "idempotency_key": "idem-book"},
                headers=h_aud1,
            )
            assert r_h2.status_code == 201, r_h2.text
            hold_id = r_h2.json()["id"]
            assert float(r_h2.json()["total_amount"]) == 1000.0

            # 6. Simulated payment failure -> 402, no pass issued, seats NOT reserved
            r_fail = await client.post(
                "/api/v3/bookings",
                json={
                    "eventId": evt_id,
                    "ticketCount": 2,
                    "attendeeName": "VV22C Aud1",
                    "attendeeEmail": f"vv22c-aud1-{suffix}@example.test",
                    "paymentMethod": "upi",
                    "paymentAmount": 1000.0,
                    "simulatedOutcome": "failed",
                    "holdId": hold_id,
                },
                headers=h_aud1,
            )
            assert r_fail.status_code == 402

            # 7. Confirmed booking -> digital passes issued & seats become 'booked'
            r_ok = await client.post(
                "/api/v3/bookings",
                json={
                    "eventId": evt_id,
                    "ticketCount": 2,
                    "attendeeName": "VV22C Aud1",
                    "attendeeEmail": f"vv22c-aud1-{suffix}@example.test",
                    "paymentMethod": "upi",
                    "paymentAmount": 1000.0,
                    "simulatedOutcome": "successful",
                    "idempotencyKey": f"bk-ok-{suffix}",
                    "holdId": hold_id,
                },
                headers=h_aud1,
            )
            assert r_ok.status_code == 201, r_ok.text
            bk_data = r_ok.json()
            assert len(bk_data["passes"]) == 2
            booking_id = bk_data["booking"]["id"]

            r_view_after = await client.get(f"/api/v3/venueview/events/{evt_id}/viewer", headers=h_aud2)
            s1_inv = next(i for i in r_view_after.json()["seat_inventory"] if i["seat_id"] == s1)
            assert s1_inv["display_status"] == "booked"

            # 8. Cancel booking -> seats restored to 'available'
            assert (
                await client.post(
                    f"/api/v3/bookings/{booking_id}/cancel",
                    json={"reason": "Test cancel"},
                    headers=h_aud1,
                )
            ).status_code == 200
            r_view_cancel = await client.get(f"/api/v3/venueview/events/{evt_id}/viewer", headers=h_aud2)
            s1_inv_c = next(i for i in r_view_cancel.json()["seat_inventory"] if i["seat_id"] == s1)
            assert s1_inv_c["display_status"] == "available"

            # 9. GA capacity enforcement (5 total, requesting 6 -> 409; requesting 3 -> 201)
            assert (
                await client.post(
                    f"/api/v3/venueview/events/{evt_id}/holds",
                    json={"section_id": sec_ga_id, "quantity": 6},
                    headers=h_aud2,
                )
            ).status_code == 409
            assert (
                await client.post(
                    f"/api/v3/venueview/events/{evt_id}/holds",
                    json={"section_id": sec_ga_id, "quantity": 3},
                    headers=h_aud2,
                )
            ).status_code == 201
    finally:
        async with factory() as session:
            for eid in created_event_ids:
                await session.execute(text("DELETE FROM venueview_holds WHERE event_id = :eid"), {"eid": eid})
                await session.execute(text("DELETE FROM event_seat_inventory WHERE event_id = :eid"), {"eid": eid})
                await session.execute(text("DELETE FROM event_inventory_sections WHERE event_id = :eid"), {"eid": eid})
                await session.execute(
                    text("DELETE FROM digital_passes WHERE booking_id IN (SELECT id FROM bookings WHERE event_id = :eid)"),
                    {"eid": eid},
                )
                await session.execute(text("DELETE FROM bookings WHERE event_id = :eid"), {"eid": eid})
                await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
            for vid in created_venue_ids:
                await session.execute(
                    text(
                        "DELETE FROM venue_seats WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
                await session.execute(
                    text(
                        "DELETE FROM venue_seating_rows WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
                await session.execute(
                    text(
                        "DELETE FROM venue_sections WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
                await session.execute(text("DELETE FROM venue_layout_versions WHERE venue_id = :vid"), {"vid": vid})
                await session.execute(text("DELETE FROM stage_venues WHERE id = :vid"), {"vid": vid})
            for uid in created_user_ids:
                await session.execute(text("DELETE FROM user_sessions WHERE user_id = :uid"), {"uid": uid})
                await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
            await session.commit()
        await pg.dispose_postgres_engine()
