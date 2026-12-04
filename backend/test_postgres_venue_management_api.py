from __future__ import annotations

import os
import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.main import app as main_app
from app.repositories import EventsRepository, StageVenuesRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_venues import router as v3_venues_router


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
    test_app.include_router(v3_venues_router)
    test_app.include_router(v3_discovery_router)
    return test_app


def _venue_payload(name: str, *, image_url: str = "") -> dict:
    return {
        "name": name,
        "venueType": "Amphitheater",
        "location": {
            "address": "14 Promenade Road",
            "neighborhood": "Mylapore",
            "city": "Chennai",
        },
        "capacity": {
            "seated": 120,
            "standing": 180,
            "formatted": "120 seated / 180 standing",
        },
        "suitableCategories": ["Carnatic", "Acoustic"],
        "amenities": ["Stage Lighting", "Acoustic Shell"],
        "availabilityNotice": "Open for Weekend Dusk slots",
        "availabilityStatus": "open_slots",
        "host": {
            "name": "Meera Host",
            "role": "Venue Host",
            "policy": "Respect acoustic curfew after 10 PM",
        },
        "imageUrl": image_url,
    }


def test_main_app_registers_v3_venue_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    assert "/api/v3/venues/my" in paths
    assert "post" in paths["/api/v3/venues"]
    assert "put" in paths["/api/v3/venues/{venue_id}"]
    assert "patch" in paths["/api/v3/venues/{venue_id}/availability"]
    assert "post" in paths["/api/v3/venues/{venue_id}/publish"]
    assert "post" in paths["/api/v3/venues/{venue_id}/unpublish"]

    # Ensure /api/v3/venues/my is not shadowed by /api/v3/venues/{venue_id} on main_app
    client_main = TestClient(main_app)
    res_my = client_main.get("/api/v3/venues/my")
    assert res_my.status_code in (401, 503)

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.post("/api/v3/venues", json=_venue_payload("Fail Closed"), headers=headers).status_code == 503
    assert client.get("/api/v3/venues/my", headers=headers).status_code == 503
    assert client.put("/api/v3/venues/v1", json={"name": "X"}, headers=headers).status_code == 503
    assert (
        client.patch(
            "/api/v3/venues/v1/availability",
            json={"availabilityStatus": "limited"},
            headers=headers,
        ).status_code
        == 503
    )
    assert client.post("/api/v3/venues/v1/publish", headers=headers).status_code == 503
    assert client.post("/api/v3/venues/v1/unpublish", headers=headers).status_code == 503


@pytest.mark.asyncio
async def test_live_venue_management_crud_ownership_availability_and_lifecycle() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_name_a = f"Mylapore Courtyard {suffix}"
    venue_name_b = f"Adyar Loft {suffix}"
    venue_name_renamed = f"Mylapore Heritage Courtyard {suffix}"
    active_event_id = _unique_id("evt-active")
    cancelled_event_id = _unique_id("evt-cancel")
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
                data = r.json()
                created_user_ids.append(data["user"]["id"])
                return data["token"], data["user"]["id"]

            prov_a_tok, prov_a_id = await _reg("Provider A", f"prova-{suffix}@example.test", "provider")
            prov_b_tok, prov_b_id = await _reg("Provider B", f"provb-{suffix}@example.test", "provider")
            aud_tok, _ = await _reg("Audience", f"aud-{suffix}@example.test", "audience")
            org_tok, org_id = await _reg("Organiser", f"org-{suffix}@example.test", "organiser")
            admin_tok, admin_id = await _reg("Admin", f"admin-{suffix}@example.test", "provider")
            async with factory() as session:
                await session.execute(
                    text("UPDATE users SET role = 'admin' WHERE id = :uid"),
                    {"uid": admin_id},
                )
                await session.commit()

            h_a = {"Authorization": f"Bearer {prov_a_tok}"}
            h_b = {"Authorization": f"Bearer {prov_b_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}
            h_org = {"Authorization": f"Bearer {org_tok}"}
            h_admin = {"Authorization": f"Bearer {admin_tok}"}

            # 1. Auth & role guards
            assert (await client.post("/api/v3/venues", json=_venue_payload(venue_name_a))).status_code == 401
            assert (await client.get("/api/v3/venues/my")).status_code == 401
            assert (await client.post("/api/v3/venues", json=_venue_payload(venue_name_a), headers=h_aud)).status_code == 403
            assert (await client.post("/api/v3/venues", json=_venue_payload(venue_name_a), headers=h_org)).status_code == 403
            assert (await client.get("/api/v3/venues/my", headers=h_aud)).status_code == 403

            # 2. Create venue by Provider A (auto-resolves imageUrl when empty)
            r_create = await client.post("/api/v3/venues", json=_venue_payload(venue_name_a), headers=h_a)
            assert r_create.status_code == 201, r_create.text
            created_a = r_create.json()
            venue_a_id = created_a["id"]
            created_venue_ids.append(venue_a_id)
            assert created_a["name"] == venue_name_a
            assert created_a["providerId"] == prov_a_id
            assert created_a["isPublished"] is True
            assert created_a["status"] == "published"
            assert created_a["imageUrl"].startswith("https://")

            # Duplicate name (case-insensitive) -> 409
            r_dup = await client.post("/api/v3/venues", json=_venue_payload(venue_name_a.lower()), headers=h_b)
            assert r_dup.status_code == 409

            # Provider B creates another venue
            r_create_b = await client.post("/api/v3/venues", json=_venue_payload(venue_name_b), headers=h_b)
            assert r_create_b.status_code == 201
            venue_b_id = r_create_b.json()["id"]
            created_venue_ids.append(venue_b_id)

            # 3. GET /api/v3/venues/my returns only Provider A's venues
            r_my_a = await client.get("/api/v3/venues/my", headers=h_a)
            assert r_my_a.status_code == 200
            my_a_ids = {v["id"] for v in r_my_a.json()}
            assert venue_a_id in my_a_ids
            assert venue_b_id not in my_a_ids

            # 4. Ownership & 404 checks on update/availability/publish/unpublish
            assert (
                await client.put(f"/api/v3/venues/{venue_a_id}", json={"name": venue_name_renamed}, headers=h_b)
            ).status_code == 403
            assert (
                await client.put("/api/v3/venues/nonexistent-venue", json={"name": venue_name_renamed}, headers=h_a)
            ).status_code == 404
            assert (
                await client.patch(
                    f"/api/v3/venues/{venue_a_id}/availability",
                    json={"availabilityStatus": "limited"},
                    headers=h_b,
                )
            ).status_code == 403
            assert (await client.post(f"/api/v3/venues/{venue_a_id}/unpublish", headers=h_b)).status_code == 403
            assert (await client.post(f"/api/v3/venues/{venue_a_id}/publish", headers=h_b)).status_code == 403

            # 5. Update venue (partial + duplicate name check)
            r_dup_upd = await client.put(
                f"/api/v3/venues/{venue_a_id}",
                json={"name": venue_name_b},
                headers=h_a,
            )
            assert r_dup_upd.status_code == 409

            r_upd = await client.put(
                f"/api/v3/venues/{venue_a_id}",
                json={"name": venue_name_renamed, "availabilityNotice": "Updated Evening Slots"},
                headers=h_a,
            )
            assert r_upd.status_code == 200, r_upd.text
            assert r_upd.json()["name"] == venue_name_renamed
            assert r_upd.json()["availabilityNotice"] == "Updated Evening Slots"

            # 6. Availability & blocked-date conflict check
            async with factory() as session:
                ev_repo = EventsRepository(session)
                await ev_repo.create_event(
                    event_id=active_event_id,
                    title=f"Booked Show {suffix}",
                    performer_id=prov_a_id,
                    performer_name="Performer",
                    performer_handle="@performer",
                    venue_id=venue_a_id,
                    venue_name=venue_name_renamed,
                    art_form="Carnatic",
                    sub_genre="Classical",
                    date="2026-12-20",
                    time_str="18:30",
                    date_time_iso="2026-12-20T18:30:00Z",
                    city="Chennai",
                    neighborhood="Mylapore",
                    total_seats=100,
                    available_seats=100,
                    price_label="Free",
                    image_url="https://example.test/show.jpg",
                    description="Active scheduled show",
                    ticketing_type="paid_pass",
                    event_model="model_1_commercial",
                    status="scheduled",
                    organiser_id=org_id,
                )
                await ev_repo.create_event(
                    event_id=cancelled_event_id,
                    title=f"Cancelled Show {suffix}",
                    performer_id=prov_a_id,
                    performer_name="Performer",
                    performer_handle="@performer",
                    venue_id=venue_a_id,
                    venue_name=venue_name_renamed,
                    art_form="Carnatic",
                    sub_genre="Classical",
                    date="2026-12-21",
                    time_str="18:30",
                    date_time_iso="2026-12-21T18:30:00Z",
                    city="Chennai",
                    neighborhood="Mylapore",
                    total_seats=100,
                    available_seats=100,
                    price_label="Free",
                    image_url="https://example.test/show.jpg",
                    description="Cancelled show",
                    ticketing_type="paid_pass",
                    event_model="model_1_commercial",
                    status="cancelled",
                    organiser_id=org_id,
                )
                created_event_ids.extend([active_event_id, cancelled_event_id])
                await session.commit()

            r_conflict = await client.patch(
                f"/api/v3/venues/{venue_a_id}/availability",
                json={"availabilityStatus": "limited", "blockedDates": ["2026-12-20"]},
                headers=h_a,
            )
            assert r_conflict.status_code == 409

            # Blocking a date with only a cancelled event succeeds
            r_avail = await client.patch(
                f"/api/v3/venues/{venue_a_id}/availability",
                json={
                    "availabilityStatus": "limited",
                    "availabilityNotice": "Limited to acoustic sets",
                    "blockedDates": ["2026-12-21"],
                },
                headers=h_a,
            )
            assert r_avail.status_code == 200, r_avail.text
            assert r_avail.json()["availabilityStatus"] == "limited"
            assert r_avail.json()["availabilityNotice"] == "Limited to acoustic sets"

            # 7. Unpublish + idempotency + discovery visibility
            r_unpub = await client.post(
                f"/api/v3/venues/{venue_a_id}/unpublish",
                json={"reason": "Seasonal maintenance"},
                headers=h_a,
            )
            assert r_unpub.status_code == 200, r_unpub.text
            assert r_unpub.json()["isPublished"] is False
            assert r_unpub.json()["status"] == "unpublished"
            assert r_unpub.json()["statusReason"] == "Seasonal maintenance"

            # Idempotent repeat unpublish
            r_unpub_2 = await client.post(
                f"/api/v3/venues/{venue_a_id}/unpublish",
                json={"reason": "Should not duplicate"},
                headers=h_a,
            )
            assert r_unpub_2.status_code == 200
            assert r_unpub_2.json()["statusReason"] == "Seasonal maintenance"

            # Hidden from public discovery, visible to owner on /my and /{venue_id}
            assert (await client.get(f"/api/v3/venues/{venue_a_id}")).status_code == 404
            assert (await client.get(f"/api/v3/venues/{venue_a_id}", headers=h_a)).status_code == 200
            r_my_after_unpub = await client.get("/api/v3/venues/my", headers=h_a)
            assert r_my_after_unpub.status_code == 200
            assert any(v["id"] == venue_a_id and v["isPublished"] is False for v in r_my_after_unpub.json())

            # 8. Publish via admin override + idempotency
            r_pub = await client.post(
                f"/api/v3/venues/{venue_a_id}/publish",
                json={"reason": "Maintenance complete"},
                headers=h_admin,
            )
            assert r_pub.status_code == 200, r_pub.text
            assert r_pub.json()["isPublished"] is True
            assert r_pub.json()["status"] == "published"
            assert r_pub.json()["statusReason"] == "Maintenance complete"

            r_pub_2 = await client.post(f"/api/v3/venues/{venue_a_id}/publish", headers=h_a)
            assert r_pub_2.status_code == 200
            assert r_pub_2.json()["status"] == "published"
            assert (await client.get(f"/api/v3/venues/{venue_a_id}")).status_code == 200

            # 9. Verify persisted outbox events, notifications, and status_history
            async with factory() as session:
                repo = StageVenuesRepository(session)
                rec = await repo.get_by_id(venue_a_id)
                assert rec is not None
                assert len(rec.status_history) == 2
                assert [h["action"] for h in rec.status_history] == ["unpublish", "publish"]

                outbox_rows = (
                    await session.execute(
                        text(
                            "SELECT event_type FROM event_outbox "
                            "WHERE aggregate_type = 'venue' AND aggregate_id = :vid "
                            "ORDER BY created_at ASC"
                        ),
                        {"vid": venue_a_id},
                    )
                ).scalars().all()
                assert outbox_rows == [
                    "venue.created",
                    "venue.modified",
                    "venue.availability_updated",
                    "venue.unpublished",
                    "venue.published",
                ]

                notif_count = (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM notifications "
                            "WHERE source_entity_type = 'venue' AND source_entity_id = :vid"
                        ),
                        {"vid": venue_a_id},
                    )
                ).scalar_one()
                assert notif_count == 2
    finally:
        async with factory() as session:
            if created_venue_ids:
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_type = 'venue' AND aggregate_id = ANY(:vids)"),
                    {"vids": created_venue_ids},
                )
                await session.execute(
                    text("DELETE FROM notifications WHERE source_entity_type = 'venue' AND source_entity_id = ANY(:vids)"),
                    {"vids": created_venue_ids},
                )
            if created_event_ids:
                await session.execute(
                    text("DELETE FROM events WHERE id = ANY(:eids)"),
                    {"eids": created_event_ids},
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
