from __future__ import annotations

import asyncio
import math
import os
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.main import app as main_app
from app.repositories import EventsRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_venues import router as v3_venues_router
from app.routers.v3_venueview import router as v3_venueview_router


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
    test_app.include_router(v3_venueview_router)
    return test_app


def _venue_payload(name: str) -> dict:
    return {
        "name": name,
        "venueType": "Concert Hall",
        "location": {
            "address": "42 Cathedral Road",
            "neighborhood": "Gopalapuram",
            "city": "Chennai",
        },
        "capacity": {
            "seated": 500,
            "standing": 200,
            "formatted": "500 seated / 200 standing",
        },
        "suitableCategories": ["Classical", "Contemporary"],
        "amenities": ["Acoustic Shell", "Stage Lighting"],
        "availabilityNotice": "Available for evening concerts",
        "availabilityStatus": "open_slots",
        "host": {
            "name": "Venue Owner",
            "role": "Venue Host",
            "policy": "Standard venue policy",
        },
        "imageUrl": "https://example.com/venue.jpg",
    }


def test_main_app_registers_v3_venueview_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    assert "/api/v3/venueview/layouts" in paths
    assert "/api/v3/venueview/venues/{venue_id}/layouts" in paths
    assert "/api/v3/venueview/venues/{venue_id}/published-layout" in paths
    assert "/api/v3/venueview/layouts/{layout_id}" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/levels" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/sections" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/zones" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/rows" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/seats" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/assets" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/features" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/sightlines" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/capacity" in paths
    assert "/api/v3/venueview/layouts/{layout_id}/publish" in paths
    assert "/api/v3/venueview/events/{event_id}/associate-layout/{layout_id}" in paths
    assert "/api/v3/venueview/events/{event_id}/inventory" in paths

    client_main = TestClient(main_app)
    assert client_main.get("/api/v3/venueview/layouts/nonexistent").status_code in (401, 503)

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.post("/api/v3/venueview/layouts", json={"venue_id": "v1", "name": "Test"}, headers=headers).status_code == 503
    assert client.get("/api/v3/venueview/layouts/l1", headers=headers).status_code == 503


@pytest.mark.asyncio
async def test_live_venueview_versioning_immutability_capacity_and_event_inventory() -> None:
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
                data = r.json()
                created_user_ids.append(data["user"]["id"])
                return data["token"], data["user"]["id"]

            prov_a_tok, prov_a_id = await _reg("VV Provider A", f"vv-prova-{suffix}@example.test", "provider")
            prov_b_tok, _ = await _reg("VV Provider B", f"vv-provb-{suffix}@example.test", "provider")
            aud_tok, _ = await _reg("VV Audience", f"vv-aud-{suffix}@example.test", "audience")
            org_tok, org_id = await _reg("VV Organiser", f"vv-org-{suffix}@example.test", "organiser")

            h_a = {"Authorization": f"Bearer {prov_a_tok}"}
            h_b = {"Authorization": f"Bearer {prov_b_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}
            h_org = {"Authorization": f"Bearer {org_tok}"}

            # Create venue owned by Provider A
            r_venue = await client.post("/api/v3/venues", json=_venue_payload(f"VV Hall {suffix}"), headers=h_a)
            assert r_venue.status_code == 201, r_venue.text
            venue_id = r_venue.json()["id"]
            created_venue_ids.append(venue_id)

            # 1. Ownership & auth guards
            assert (await client.post("/api/v3/venueview/layouts", json={"venue_id": venue_id, "name": "NoAuth"})).status_code == 401
            assert (
                await client.post(
                    "/api/v3/venueview/layouts",
                    json={"venue_id": venue_id, "name": "OtherProv"},
                    headers=h_b,
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v3/venueview/layouts",
                    json={"venue_id": venue_id, "name": "Aud"},
                    headers=h_aud,
                )
            ).status_code == 403

            # 2. Create draft v1 (hybrid mode) & edit draft
            r_v1 = await client.post(
                "/api/v3/venueview/layouts",
                json={
                    "venue_id": venue_id,
                    "name": "Concert Hybrid Layout",
                    "admission_mode": "hybrid",
                    "calibration_status": "architectural_plan",
                    "bounds_json": {"width_m": 40.0, "depth_m": 50.0, "height_m": 15.0},
                },
                headers=h_a,
            )
            assert r_v1.status_code == 201, r_v1.text
            v1 = r_v1.json()
            v1_id = v1["id"]
            assert v1["version_number"] == 1
            assert v1["status"] == "DRAFT"
            assert v1["unit"] == "meters"
            assert v1["coordinate_system"] == "right_handed_y_up"

            r_patch = await client.patch(
                f"/api/v3/venueview/layouts/{v1_id}",
                json={"name": "Concert Hybrid Layout Updated", "calibration_status": "calibrated_lidar"},
                headers=h_a,
            )
            assert r_patch.status_code == 200, r_patch.text
            assert r_patch.json()["name"] == "Concert Hybrid Layout Updated"
            assert r_patch.json()["calibration_status"] == "calibrated_lidar"

            # 3. Add level, sections, standing zone, rows, seats, spatial feature, sightline, asset
            r_lvl = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/levels",
                json={"name": "Orchestra", "level_index": 0, "elevation_m": 0.0},
                headers=h_a,
            )
            assert r_lvl.status_code == 201, r_lvl.text
            level_id = r_lvl.json()["id"]

            r_sec_res = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/sections",
                json={
                    "name": "Orchestra Center",
                    "code": "ORCH-C",
                    "admission_type": "reserved_seating",
                    "capacity": 2,
                    "level_id": level_id,
                    "pricing_tier": "gold",
                    "default_price": "1500.00",
                    "dimensions_json": {"width_m": 12.0, "depth_m": 10.0, "height_m": 4.0},
                },
                headers=h_a,
            )
            assert r_sec_res.status_code == 201, r_sec_res.text
            sec_res_id = r_sec_res.json()["id"]

            # Duplicate section code -> 409
            r_sec_dup = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/sections",
                json={"name": "Dup", "code": "ORCH-C", "admission_type": "reserved_seating", "capacity": 1},
                headers=h_a,
            )
            assert r_sec_dup.status_code == 409

            r_sec_ga = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/sections",
                json={
                    "name": "Pit Standing",
                    "code": "PIT-GA",
                    "admission_type": "general_admission",
                    "capacity": 50,
                    "level_id": level_id,
                    "pricing_tier": "silver",
                    "default_price": "750.00",
                },
                headers=h_a,
            )
            assert r_sec_ga.status_code == 201, r_sec_ga.text
            sec_ga_id = r_sec_ga.json()["id"]

            # Standing zone density check (> 4.0/sqm rejected)
            r_zone_bad = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/zones",
                json={
                    "section_id": sec_ga_id,
                    "name": "Overcrowded Pit",
                    "zone_type": "standing",
                    "capacity": 100,
                    "area_sqm": 10.0,
                },
                headers=h_a,
            )
            assert r_zone_bad.status_code == 400

            r_zone_ok = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/zones",
                json={
                    "section_id": sec_ga_id,
                    "name": "Front Pit",
                    "zone_type": "standing",
                    "capacity": 50,
                    "area_sqm": 25.0,
                },
                headers=h_a,
            )
            assert r_zone_ok.status_code == 201, r_zone_ok.text

            r_row = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/rows",
                json={"section_id": sec_res_id, "row_label": "A", "row_order": 1, "elevation_m": 0.2},
                headers=h_a,
            )
            assert r_row.status_code == 201, r_row.text
            row_id = r_row.json()["id"]

            # Duplicate row label -> 409
            assert (
                await client.post(
                    f"/api/v3/venueview/layouts/{v1_id}/rows",
                    json={"section_id": sec_res_id, "row_label": "A", "row_order": 2},
                    headers=h_a,
                )
            ).status_code == 409

            r_seat_1 = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/seats",
                json={
                    "section_id": sec_res_id,
                    "row_id": row_id,
                    "seat_label": "1",
                    "seat_code": "ORCH-C-A-1",
                    "x_m": -0.6,
                    "y_m": 0.2,
                    "z_m": 4.5,
                },
                headers=h_a,
            )
            assert r_seat_1.status_code == 201, r_seat_1.text
            seat_1_id = r_seat_1.json()["id"]

            r_seat_2 = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/seats",
                json={
                    "section_id": sec_res_id,
                    "row_id": row_id,
                    "seat_label": "2",
                    "seat_code": "ORCH-C-A-2",
                    "x_m": 0.6,
                    "y_m": 0.2,
                    "z_m": 4.5,
                    "is_accessible": True,
                },
                headers=h_a,
            )
            assert r_seat_2.status_code == 201, r_seat_2.text

            # Duplicate seat code -> 409
            assert (
                await client.post(
                    f"/api/v3/venueview/layouts/{v1_id}/seats",
                    json={
                        "section_id": sec_res_id,
                        "row_id": row_id,
                        "seat_label": "3",
                        "seat_code": "ORCH-C-A-2",
                        "x_m": 1.8,
                        "y_m": 0.2,
                        "z_m": 4.5,
                    },
                    headers=h_a,
                )
            ).status_code == 409

            # Invalid asset format -> 400; valid GLB -> 201
            assert (
                await client.post(
                    f"/api/v3/venueview/layouts/{v1_id}/assets",
                    json={
                        "asset_type": "shell_mesh",
                        "storage_uri": "s3://stage-assets/venue.exe",
                        "format_name": "exe",
                        "size_bytes": 1024,
                        "checksum_sha256": "a" * 64,
                    },
                    headers=h_a,
                )
            ).status_code == 400

            r_asset = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/assets",
                json={
                    "asset_type": "shell_mesh",
                    "storage_uri": f"s3://stage-assets/{venue_id}/v1.glb",
                    "format_name": "glb",
                    "size_bytes": 245760,
                    "checksum_sha256": "b" * 64,
                },
                headers=h_a,
            )
            assert r_asset.status_code == 201, r_asset.text

            r_feat = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/features",
                json={
                    "feature_type": "stage",
                    "name": "Main Stage",
                    "x_m": 0.0,
                    "y_m": 1.0,
                    "z_m": -4.0,
                    "level_id": level_id,
                    "dimensions_json": {"width_m": 16.0, "depth_m": 8.0, "height_m": 1.0},
                },
                headers=h_a,
            )
            assert r_feat.status_code == 201, r_feat.text

            r_sight = await client.post(
                f"/api/v3/venueview/layouts/{v1_id}/sightlines",
                json={
                    "seat_id": seat_1_id,
                    "stage_focal_distance_m": 8.5,
                    "visibility_score": 0.98,
                    "eye_height_m": 1.15,
                    "obstruction_level": "none",
                },
                headers=h_a,
            )
            assert r_sight.status_code == 201, r_sight.text

            # 4. Deterministic capacity calculation (hybrid: 2 seats + 50 GA zone = 52)
            r_cap = await client.get(f"/api/v3/venueview/layouts/{v1_id}/capacity", headers=h_a)
            assert r_cap.status_code == 200, r_cap.text
            cap = r_cap.json()
            assert cap["reserved_capacity"] == 2
            assert cap["general_admission_capacity"] == 50
            assert cap["total_capacity"] == 52

            # 5. Publish v1 & verify immutability (409)
            r_pub = await client.post(f"/api/v3/venueview/layouts/{v1_id}/publish", headers=h_a)
            assert r_pub.status_code == 200, r_pub.text
            pub_v1 = r_pub.json()
            assert pub_v1["status"] == "PUBLISHED"
            assert pub_v1["validated_capacity"] == 52

            # Published layout cannot be modified
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{v1_id}",
                    json={"name": "Should Fail"},
                    headers=h_a,
                )
            ).status_code == 409
            assert (
                await client.post(
                    f"/api/v3/venueview/layouts/{v1_id}/levels",
                    json={"name": "Balcony", "level_index": 1},
                    headers=h_a,
                )
            ).status_code == 409

            # 6. Version 2 draft & latest published lookup
            r_v2 = await client.post(
                "/api/v3/venueview/layouts",
                json={"venue_id": venue_id, "name": "Layout v2 GA", "admission_mode": "general_admission"},
                headers=h_a,
            )
            assert r_v2.status_code == 201, r_v2.text
            assert r_v2.json()["version_number"] == 2

            r_pub_get = await client.get(f"/api/v3/venueview/venues/{venue_id}/published-layout", headers=h_a)
            assert r_pub_get.status_code == 200, r_pub_get.text
            assert r_pub_get.json()["layout"]["id"] == v1_id

            # 7. Event-to-layout association, concurrent initialization, and inventory isolation
            evt_1_id = _unique_id("evt-vv-1")
            evt_2_id = _unique_id("evt-vv-2")
            created_event_ids.extend([evt_1_id, evt_2_id])

            async with factory() as session:
                events_repo = EventsRepository(session)
                for eid, title in [(evt_1_id, "Symphony Night 1"), (evt_2_id, "Symphony Night 2")]:
                    await events_repo.create_event(
                        event_id=eid,
                        title=title,
                        performer_name="Test Performer",
                        performer_handle=f"@perf-{suffix}",
                        art_form="Music",
                        sub_genre="Classical",
                        date="2026-12-20",
                        time_str="18:00",
                        date_time_iso=datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc).isoformat(),
                        venue_id=venue_id,
                        venue_name=f"VV Hall {suffix}",
                        neighborhood="Gopalapuram",
                        city="Chennai",
                        total_seats=52,
                        available_seats=52,
                        price_label="₹1,500",
                        image_url="https://example.com/event.jpg",
                        description="VenueView Test Event",
                        event_model="model_1_commercial",
                        ticketing_type="paid_pass",
                        organiser_id=org_id,
                        status="scheduled",
                    )
                await session.commit()

            # Other provider cannot associate layout for an event they don't own/host
            assert (
                await client.post(
                    f"/api/v3/venueview/events/{evt_1_id}/associate-layout/{v1_id}",
                    headers=h_b,
                )
            ).status_code == 403

            # Concurrent initialization on evt_1_id (one succeeds or both idempotently return 2 seats + 2 sections)
            res_concurrent = await asyncio.gather(
                client.post(f"/api/v3/venueview/events/{evt_1_id}/associate-layout/{v1_id}", headers=h_org),
                client.post(f"/api/v3/venueview/events/{evt_1_id}/associate-layout/{v1_id}", headers=h_org),
            )
            assert all(r.status_code == 200 for r in res_concurrent), [r.text for r in res_concurrent]
            for r in res_concurrent:
                payload = r.json()
                assert payload["seats_count"] == 2
                assert payload["sections_count"] == 2

            # Associate same layout with evt_2_id -> isolated inventory
            r_assoc_2 = await client.post(
                f"/api/v3/venueview/events/{evt_2_id}/associate-layout/{v1_id}",
                headers=h_org,
            )
            assert r_assoc_2.status_code == 200, r_assoc_2.text

            r_inv_1 = await client.get(f"/api/v3/venueview/events/{evt_1_id}/inventory", headers=h_org)
            r_inv_2 = await client.get(f"/api/v3/venueview/events/{evt_2_id}/inventory", headers=h_org)
            assert r_inv_1.status_code == 200 and r_inv_2.status_code == 200
            inv_1 = r_inv_1.json()
            inv_2 = r_inv_2.json()
            assert inv_1["available_seats"] == 2
            assert inv_2["available_seats"] == 2
            assert {s["id"] for s in inv_1["sections"]}.isdisjoint({s["id"] for s in inv_2["sections"]})
    finally:
        async with factory() as session:
            for eid in created_event_ids:
                await session.execute(text("DELETE FROM event_seat_inventory WHERE event_id = :eid"), {"eid": eid})
                await session.execute(text("DELETE FROM event_inventory_sections WHERE event_id = :eid"), {"eid": eid})
                await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
            for vid in created_venue_ids:
                await session.execute(
                    text(
                        "DELETE FROM venue_sightline_metadata WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
                await session.execute(
                    text(
                        "DELETE FROM venue_spatial_features WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
                await session.execute(
                    text(
                        "DELETE FROM venue_geometry_assets WHERE layout_version_id IN "
                        "(SELECT id FROM venue_layout_versions WHERE venue_id = :vid)"
                    ),
                    {"vid": vid},
                )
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
                        "DELETE FROM venue_zones WHERE layout_version_id IN "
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
                await session.execute(
                    text(
                        "DELETE FROM venue_levels WHERE layout_version_id IN "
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


@pytest.mark.asyncio
async def test_live_venueview_invalid_dimensions_and_rollback() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    try:
        v3_app = _build_v3_app()
        transport = httpx.ASGITransport(app=v3_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_reg = await client.post(
                "/api/v3/auth/register",
                json={"name": "Rollback Prov", "email": f"vv-rb-{suffix}@example.test", "password": "Password123!", "role": "provider"},
            )
            assert r_reg.status_code == 201
            tok = r_reg.json()["token"]
            created_user_ids.append(r_reg.json()["user"]["id"])
            h = {"Authorization": f"Bearer {tok}"}

            r_v = await client.post("/api/v3/venues", json=_venue_payload(f"RB Hall {suffix}"), headers=h)
            assert r_v.status_code == 201
            vid = r_v.json()["id"]
            created_venue_ids.append(vid)

            # Negative bounds rejected (400) and no draft persisted
            r_bad = await client.post(
                "/api/v3/venueview/layouts",
                json={"venue_id": vid, "name": "Bad Bounds", "bounds_json": {"width_m": -5.0, "depth_m": 10.0}},
                headers=h,
            )
            assert r_bad.status_code == 400

            r_list = await client.get(f"/api/v3/venueview/venues/{vid}/layouts", headers=h)
            assert r_list.status_code == 200
            assert r_list.json() == []
    finally:
        async with factory() as session:
            for vid in created_venue_ids:
                await session.execute(text("DELETE FROM venue_layout_versions WHERE venue_id = :vid"), {"vid": vid})
                await session.execute(text("DELETE FROM stage_venues WHERE id = :vid"), {"vid": vid})
            for uid in created_user_ids:
                await session.execute(text("DELETE FROM user_sessions WHERE user_id = :uid"), {"uid": uid})
                await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
            await session.commit()
        await pg.dispose_postgres_engine()
