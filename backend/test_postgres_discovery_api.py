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
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_discovery import router as v3_discovery_router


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
    test_app.include_router(v3_discovery_router)
    return test_app


def test_main_app_registers_v3_discovery_routes_and_fails_closed(monkeypatch) -> None:
    paths = set(main_app.openapi()["paths"].keys())
    assert "/api/v3/events" in paths
    assert "/api/v3/events/{event_id}" in paths
    assert "/api/v3/venues" in paths
    assert "/api/v3/venues/{venue_id}" in paths
    assert "/api/v3/causes" in paths
    assert "/api/v3/causes/{cause_id}" in paths

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    assert client.get("/api/v3/events").status_code == 503
    assert client.get("/api/v3/venues").status_code == 503
    assert client.get("/api/v3/causes").status_code == 503


@pytest.mark.asyncio
async def test_live_discovery_endpoints_visibility_filters_and_camelcase() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    city_tag = f"City-{suffix}"
    pub_venue_id = _unique_id("ven-pub")
    unpub_venue_id = _unique_id("ven-unpub")
    act_cause_id = _unique_id("cause-act")
    withdrawn_cause_id = _unique_id("cause-wd")
    pub_event_id = _unique_id("evt-pub")
    cancel_event_id = _unique_id("evt-can")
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
            prov_tok, prov_id = await _reg("Prov", f"prov-{suffix}@example.test", "provider")
            aud_tok, _ = await _reg("Aud", f"aud-{suffix}@example.test", "audience")

            async with factory() as session:
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=pub_venue_id,
                    name=f"Published Loft {suffix}",
                    venue_type="Loft",
                    address="10 Main St",
                    neighborhood="Central",
                    city=city_tag,
                    seated_capacity=80,
                    standing_capacity=120,
                    formatted_capacity="80 seated / 120 standing",
                    suitable_categories=["Music"],
                    amenities=["PA"],
                    host_name="Prov",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/vp.jpg",
                    provider_id=prov_id,
                    is_published=True,
                    status="published",
                )
                await v_repo.create_venue(
                    venue_id=unpub_venue_id,
                    name=f"Unpublished Loft {suffix}",
                    venue_type="Studio",
                    address="20 Side St",
                    neighborhood="East",
                    city=city_tag,
                    seated_capacity=40,
                    standing_capacity=60,
                    formatted_capacity="40",
                    suitable_categories=["Theatre"],
                    amenities=[],
                    host_name="Prov",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/vu.jpg",
                    provider_id=prov_id,
                    is_published=False,
                    status="unpublished",
                )

                c_repo = CausesRepository(session)
                await c_repo.create_cause(
                    cause_id=act_cause_id,
                    title=f"Active Cause {suffix}",
                    tagline="Music for all",
                    description="Active civic cause",
                    target_amount=Decimal("25000.00"),
                    organizer_name="Org",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/ca.jpg",
                    organizer_id=org_id,
                    status="active",
                )
                await c_repo.create_cause(
                    cause_id=withdrawn_cause_id,
                    title=f"Withdrawn Cause {suffix}",
                    tagline="Closed",
                    description="Withdrawn civic cause",
                    target_amount=Decimal("10000.00"),
                    organizer_name="Org",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/cw.jpg",
                    organizer_id=org_id,
                    status="withdrawn",
                )

                e_repo = EventsRepository(session)
                await e_repo.create_event(
                    event_id=pub_event_id,
                    title=f"Public Jazz {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Vocalist",
                    art_form="Music",
                    sub_genre="Jazz",
                    date="2026-12-28",
                    time_str="19:00",
                    date_time_iso="2026-12-28T19:00:00+05:30",
                    venue_id=pub_venue_id,
                    venue_name=f"Published Loft {suffix}",
                    neighborhood="Central",
                    city=city_tag,
                    total_seats=80,
                    price_label="₹500",
                    image_url="https://example.test/ep.jpg",
                    description='Great jazz.\n<!-- STAGE_MODEL: {"performer_percentage": 15, "venue_percentage": 15} -->',
                    cause_id=act_cause_id,
                    cause_name=f"Active Cause {suffix}",
                    cause_percentage=Decimal("70.00"),
                    organiser_id=org_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                    status="scheduled",
                )
                await e_repo.create_event(
                    event_id=cancel_event_id,
                    title=f"Cancelled Jazz {suffix}",
                    performer_id=f"perf2-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Vocalist",
                    art_form="Music",
                    sub_genre="Jazz",
                    date="2026-12-29",
                    time_str="19:00",
                    date_time_iso="2026-12-29T19:00:00+05:30",
                    venue_id=pub_venue_id,
                    venue_name=f"Published Loft {suffix}",
                    neighborhood="Central",
                    city=city_tag,
                    total_seats=50,
                    price_label="Free",
                    image_url="https://example.test/ec.jpg",
                    description="Cancelled show",
                    organiser_id=org_id,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                    status="cancelled",
                )
                await session.commit()

            # 1. Invalid Bearer token rejected with 401
            assert (
                await client.get(
                    "/api/v3/events",
                    headers={"Authorization": "Bearer stg_tok_invalid"},
                )
            ).status_code == 401

            # 2. Public (unauthenticated) discovery returns camelCase & hides restricted resources
            ev_list = await client.get(f"/api/v3/events?city={city_tag}")
            assert ev_list.status_code == 200
            ev_items = ev_list.json()
            assert [e["id"] for e in ev_items] == [pub_event_id]
            ev0 = ev_items[0]
            assert ev0["artForm"] == "Music"
            assert ev0["seats"]["total"] == 80
            assert ev0["seats"]["available"] == 80
            assert ev0["location"]["city"] == city_tag
            assert ev0["linkedCause"]["id"] == act_cause_id
            assert ev0["eventModel"] == "model_1_commercial"
            assert ev0["ticketingType"] == "paid_pass"
            assert ev0["description"] == "Great jazz."

            assert (await client.get(f"/api/v3/events/{pub_event_id}")).status_code == 200
            assert (await client.get(f"/api/v3/events/{cancel_event_id}")).status_code == 404
            assert (await client.get("/api/v3/events/nonexistent")).status_code == 404

            # Owning organiser CAN view their own cancelled event
            assert (
                await client.get(
                    f"/api/v3/events/{cancel_event_id}",
                    headers={"Authorization": f"Bearer {org_tok}"},
                )
            ).status_code == 200
            # Non-owner audience CANNOT view cancelled event
            assert (
                await client.get(
                    f"/api/v3/events/{cancel_event_id}",
                    headers={"Authorization": f"Bearer {aud_tok}"},
                )
            ).status_code == 404

            # 3. Venues discovery: camelCase + hides unpublished unless owning provider
            ven_list = await client.get(f"/api/v3/venues?city={city_tag}")
            assert ven_list.status_code == 200
            assert [v["id"] for v in ven_list.json()] == [pub_venue_id]
            assert ven_list.json()[0]["venueType"] == "Loft"
            assert ven_list.json()[0]["capacity"]["seated"] == 80

            assert (await client.get(f"/api/v3/venues/{unpub_venue_id}")).status_code == 404
            assert (
                await client.get(
                    f"/api/v3/venues/{unpub_venue_id}",
                    headers={"Authorization": f"Bearer {prov_tok}"},
                )
            ).status_code == 200

            # 4. Causes discovery: camelCase + hides withdrawn unless owning organiser
            c_list = await client.get(f"/api/v3/causes?search={suffix}")
            assert c_list.status_code == 200
            assert [c["id"] for c in c_list.json()] == [act_cause_id]
            assert c_list.json()[0]["targetAmount"] == 25000.0
            assert c_list.json()[0]["focusArea"] == "Music"

            assert (await client.get(f"/api/v3/causes/{withdrawn_cause_id}")).status_code == 404
            assert (
                await client.get(
                    f"/api/v3/causes/{withdrawn_cause_id}",
                    headers={"Authorization": f"Bearer {org_tok}"},
                )
            ).status_code == 200

            # 5. Pagination check
            paged = await client.get(f"/api/v3/events?city={city_tag}&limit=1&offset=1")
            assert paged.status_code == 200
            assert paged.json() == []
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text("DELETE FROM events WHERE id IN (:e1, :e2)"),
                {"e1": pub_event_id, "e2": cancel_event_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id IN (:c1, :c2)"),
                {"c1": act_cause_id, "c2": withdrawn_cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id IN (:v1, :v2)"),
                {"v1": pub_venue_id, "v2": unpub_venue_id},
            )
            if created_user_ids:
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
