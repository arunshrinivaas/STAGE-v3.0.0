from __future__ import annotations

import os
import uuid

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app import postgres as pg
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_venues import router as v3_venues_router
from app.routers.v3_venueview import router as v3_venueview_router


def _require_live_postgres_url() -> str:
    url = os.environ.get("LIVE_POSTGRES_TEST_URL") or None
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _build_v3_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(v3_auth_router)
    test_app.include_router(v3_venues_router)
    test_app.include_router(v3_venueview_router)
    return test_app


def _venue_payload(name: str) -> dict:
    return {
        "name": name,
        "venueType": "Theater",
        "location": {"address": "10 Stage Rd", "neighborhood": "Alwarpet", "city": "Chennai"},
        "capacity": {"seated": 300, "standing": 100, "formatted": "300 seated / 100 standing"},
        "suitableCategories": ["Theater", "Music"],
        "amenities": ["Acoustic Shell"],
        "availabilityNotice": "Open",
        "availabilityStatus": "open_slots",
        "host": {"name": "Editor Owner", "role": "Venue Host", "policy": "Standard"},
        "imageUrl": "https://example.com/theater.jpg",
    }


@pytest.mark.asyncio
async def test_live_venueview_editor_updates_deletes_seat_gen_bounds_and_clone() -> None:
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
            async def _reg(name: str, email: str, role: str) -> tuple[str, str]:
                r = await client.post(
                    "/api/v3/auth/register",
                    json={"name": name, "email": email, "password": "Password123!", "role": role},
                )
                assert r.status_code == 201, r.text
                d = r.json()
                created_user_ids.append(d["user"]["id"])
                return d["token"], d["user"]["id"]

            tok_a, _ = await _reg("Editor A", f"vved-a-{suffix}@example.test", "provider")
            tok_b, _ = await _reg("Editor B", f"vved-b-{suffix}@example.test", "provider")
            h_a = {"Authorization": f"Bearer {tok_a}"}
            h_b = {"Authorization": f"Bearer {tok_b}"}

            rv = await client.post("/api/v3/venues", json=_venue_payload(f"Editor Hall {suffix}"), headers=h_a)
            assert rv.status_code == 201, rv.text
            vid = rv.json()["id"]
            created_venue_ids.append(vid)

            # Create draft v1 with 20x20 bounds
            rl = await client.post(
                "/api/v3/venueview/layouts",
                json={
                    "venue_id": vid,
                    "name": "Editor Draft v1",
                    "admission_mode": "hybrid",
                    "bounds_json": {"width_m": 20.0, "depth_m": 20.0, "height_m": 10.0},
                },
                headers=h_a,
            )
            assert rl.status_code == 201, rl.text
            lid = rl.json()["id"]

            # Add + update level
            rlvl = await client.post(
                f"/api/v3/venueview/layouts/{lid}/levels",
                json={"name": "Main", "level_index": 0, "elevation_m": 0.0},
                headers=h_a,
            )
            assert rlvl.status_code == 201
            lvl_id = rlvl.json()["id"]
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/levels/{lvl_id}",
                    json={"name": "Orchestra Floor", "elevation_m": 0.5},
                    headers=h_a,
                )
            ).status_code == 200

            # Add + update section
            rsec = await client.post(
                f"/api/v3/venueview/layouts/{lid}/sections",
                json={
                    "name": "Center",
                    "code": "CTR",
                    "admission_type": "reserved_seating",
                    "capacity": 4,
                    "level_id": lvl_id,
                    "position_json": {"x": 0.0, "y": 0.0, "z": 4.0, "rotation_deg": 0},
                    "dimensions_json": {"width_m": 8.0, "depth_m": 6.0, "height_m": 3.0},
                },
                headers=h_a,
            )
            assert rsec.status_code == 201
            sec_id = rsec.json()["id"]

            # Cross-user update rejected (403)
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/sections/{sec_id}",
                    json={"name": "Hijack"},
                    headers=h_b,
                )
            ).status_code == 403

            # Generate 4 seats in Row A
            rgen = await client.post(
                f"/api/v3/venueview/layouts/{lid}/rows/generate-seats",
                json={
                    "section_id": sec_id,
                    "row_label": "A",
                    "seat_count": 4,
                    "starting_seat_number": 1,
                    "seat_spacing_m": 0.8,
                    "origin_x_m": 0.0,
                    "origin_z_m": 4.0,
                    "orientation_deg": 0.0,
                },
                headers=h_a,
            )
            assert rgen.status_code == 201, rgen.text
            seats = rgen.json()["seats"]
            assert len(seats) == 4

            # Duplicate seat generation for same row/numbers fails with 409
            assert (
                await client.post(
                    f"/api/v3/venueview/layouts/{lid}/rows/generate-seats",
                    json={
                        "section_id": sec_id,
                        "row_label": "A",
                        "seat_count": 2,
                        "starting_seat_number": 1,
                    },
                    headers=h_a,
                )
            ).status_code == 409

            # Deactivate 1 seat -> capacity drops from 4 to 3
            s0_id = seats[0]["id"]
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/seats/{s0_id}",
                    json={"is_active": False},
                    headers=h_a,
                )
            ).status_code == 200

            rcap1 = await client.get(f"/api/v3/venueview/layouts/{lid}/capacity", headers=h_a)
            assert rcap1.status_code == 200
            assert rcap1.json()["reserved_capacity"] == 3
            assert rcap1.json()["is_valid"] is True

            # Move seat[1] out of bounds (x_m = 25.0 > 10.0) -> validation fails
            s1_id = seats[1]["id"]
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/seats/{s1_id}",
                    json={"x_m": 25.0},
                    headers=h_a,
                )
            ).status_code == 200
            rcap_oob = await client.get(f"/api/v3/venueview/layouts/{lid}/capacity", headers=h_a)
            assert rcap_oob.status_code == 200
            assert rcap_oob.json()["is_valid"] is False
            assert len(rcap_oob.json()["out_of_bounds_items"]) == 1

            # Publish blocked when out-of-bounds
            assert (
                await client.post(f"/api/v3/venueview/layouts/{lid}/publish", headers=h_a)
            ).status_code == 400

            # Move seat[1] back in bounds and add+update+delete a spatial feature
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/seats/{s1_id}",
                    json={"x_m": 0.0},
                    headers=h_a,
                )
            ).status_code == 200

            rfeat = await client.post(
                f"/api/v3/venueview/layouts/{lid}/features",
                json={"feature_type": "stage", "name": "Main Stage", "x_m": 0.0, "y_m": 0.0, "z_m": -4.0},
                headers=h_a,
            )
            assert rfeat.status_code == 201
            feat_id = rfeat.json()["id"]
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/features/{feat_id}",
                    json={"name": "Thrust Stage"},
                    headers=h_a,
                )
            ).status_code == 200

            # Publish v1
            rpub = await client.post(f"/api/v3/venueview/layouts/{lid}/publish", headers=h_a)
            assert rpub.status_code == 200
            assert rpub.json()["validated_capacity"] == 3

            # Published seat cannot be edited or deleted (409)
            assert (
                await client.patch(
                    f"/api/v3/venueview/layouts/{lid}/seats/{s1_id}",
                    json={"x_m": 1.0},
                    headers=h_a,
                )
            ).status_code == 409
            assert (
                await client.delete(f"/api/v3/venueview/layouts/{lid}/features/{feat_id}", headers=h_a)
            ).status_code == 409

            # Clone published v1 into editable draft v2
            rclone = await client.post(f"/api/v3/venueview/layouts/{lid}/clone-draft", headers=h_a)
            assert rclone.status_code == 201, rclone.text
            v2_id = rclone.json()["id"]
            assert rclone.json()["version_number"] == 2
            assert rclone.json()["status"] == "DRAFT"

            rdet2 = await client.get(f"/api/v3/venueview/layouts/{v2_id}", headers=h_a)
            assert rdet2.status_code == 200
            assert len(rdet2.json()["seats"]) == 4
            assert len(rdet2.json()["spatial_features"]) == 1

            # Delete spatial feature in v2 draft succeeds
            v2_feat_id = rdet2.json()["spatial_features"][0]["id"]
            assert (
                await client.delete(f"/api/v3/venueview/layouts/{v2_id}/features/{v2_feat_id}", headers=h_a)
            ).status_code == 200
    finally:
        async with factory() as session:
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
