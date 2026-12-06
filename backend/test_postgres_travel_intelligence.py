"""Task 25.6 / 25.6.2 Travel Intelligence, OSRM Default Provider & Origin Consent Tests (PostgreSQL + Mocked Provider)."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from app.postgres import dispose_postgres_engine, get_session_factory, init_postgres_engine
from app.services.pg_journey_coordinator import JourneyCoordinator
from app.services.travel_intelligence import (
    GoogleMapsRoutesProvider,
    OSRMProvider,
    TravelIntelligenceService,
    get_default_routing_provider,
)
from daemon.adapters.macos_maps import AppleMapsAdapter


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class _FakeHttpClient:
    def __init__(self, *, response: _FakeHttpResponse | None = None, exc: Exception | None = None) -> None:
        self._response = response
        self._exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url: str, json: dict, headers: dict):
        if self._exc is not None:
            raise self._exc
        return self._response

    async def get(self, url: str, params: dict | None = None, headers: dict | None = None):
        if self._exc is not None:
            raise self._exc
        return self._response


def _make_osrm_service(
    *,
    status_code: int = 200,
    payload: dict | None = None,
    exc: Exception | None = None,
) -> TravelIntelligenceService:
    resp = _FakeHttpResponse(status_code, payload or {}) if exc is None else None
    provider = OSRMProvider(
        base_url="https://router.project-osrm.org",
        timeout_seconds=2.0,
        http_client_factory=lambda timeout=2.0: _FakeHttpClient(response=resp, exc=exc),
    )
    return TravelIntelligenceService(provider=provider)


def _make_google_service(
    *,
    status_code: int = 200,
    payload: dict | None = None,
    exc: Exception | None = None,
    api_key: str = "test-key",
) -> TravelIntelligenceService:
    resp = _FakeHttpResponse(status_code, payload or {}) if exc is None else None
    provider = GoogleMapsRoutesProvider(
        api_key=api_key,
        timeout_seconds=2.0,
        http_client_factory=lambda timeout=2.0: _FakeHttpClient(response=resp, exc=exc),
    )
    return TravelIntelligenceService(provider=provider)


async def _seed_fixtures(db, suffix: str):
    uid1 = f"usr-t256-a-{suffix}"
    uid2 = f"usr-t256-b-{suffix}"
    eid = f"evt-t256-{suffix}"
    bid = f"book-t256-{suffix}"
    bcode = f"STG-{suffix.upper()}-256"

    for uid, em in ((uid1, f"t256a-{suffix}@example.test"), (uid2, f"t256b-{suffix}@example.test")):
        await db.execute(
            text("INSERT INTO users (id, name, email, role, password_hash) VALUES (:id, :n, :e, 'audience', 'x')"),
            {"id": uid, "n": uid, "e": em},
        )
    v_row = (await db.execute(text("SELECT id FROM stage_venues LIMIT 1"))).fetchone()
    vid = v_row[0] if v_row else None
    await db.execute(
        text(
            """
            INSERT INTO events (
                id, title, performer_id, performer_name, performer_handle,
                art_form, sub_genre, date, time, date_time_iso,
                venue_id, venue_name, neighborhood, city, total_seats, available_seats, price_label,
                seat_status, image_url, description, status, event_model, ticketing_type
            )
            VALUES (
                :eid, 'Task 25.6 Concert', 'perf-1', 'Artist', '@artist',
                'Music', 'Classical', '2026-12-28', '19:00', '2026-12-28T19:00:00',
                :vid, 'Vault Hall', 'Park Street', 'Kolkata',
                100, 99, '₹500', 'available', '/images/events/evt-01-sitar-cello.svg',
                'Task 25.6 test concert', 'scheduled', 'model_1_commercial', 'paid_pass'
            )
            """
        ),
        {"eid": eid, "vid": vid},
    )
    await db.execute(
        text(
            """
            INSERT INTO bookings (
                id, booking_code, event_id, user_id, event_title, event_art_form,
                event_date, event_time, venue_name, city, ticket_count,
                total_paid, currency, attendee_name, attendee_email, qr_code_placeholder, status, booked_at
            )
            VALUES (
                :id, :bc, :eid, :uid, 'Task 25.6 Concert', 'Music',
                '2026-12-28', '19:00', 'Vault Hall', 'Kolkata',
                1, 500.00, 'INR', 'User A', :em, :bc, 'confirmed', NOW()
            )
            """
        ),
        {"id": bid, "bc": bcode, "eid": eid, "uid": uid1, "em": f"t256a-{suffix}@example.test"},
    )
    await db.commit()
    return uid1, uid2, vid, eid, bid, bcode


async def _cleanup_fixtures(db, uid1: str, uid2: str, vid: str | None, eid: str, bid: str):
    await db.execute(text("DELETE FROM user_travel_origins WHERE user_id IN (:u1, :u2)"), {"u1": uid1, "u2": uid2})
    await db.execute(text("DELETE FROM journey_audit_logs WHERE user_id IN (:u1, :u2)"), {"u1": uid1, "u2": uid2})
    await db.execute(text("DELETE FROM journey_approvals WHERE booking_id = :bid"), {"bid": bid})
    await db.execute(text("DELETE FROM journey_actions WHERE booking_id = :bid"), {"bid": bid})
    await db.execute(text("DELETE FROM event_journeys WHERE booking_id = :bid"), {"bid": bid})
    await db.execute(text("DELETE FROM bookings WHERE id = :bid"), {"bid": bid})
    await db.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
    await db.execute(text("DELETE FROM users WHERE id IN (:u1, :u2)"), {"u1": uid1, "u2": uid2})
    await db.commit()


@pytest.mark.asyncio
async def test_t256_osrm_default_provider_and_edge_cases():
    # Default provider is zero-cost OSRM without API keys or billing
    default_provider = get_default_routing_provider()
    assert default_provider.provider_name == "osrm"
    assert default_provider.supports_traffic is False

    event_start = datetime(2026, 12, 28, 19, 0, tzinfo=timezone.utc)

    # 1. Valid OSRM response parsing + departure math (traffic unsupported)
    osrm_ok = _make_osrm_service(
        payload={"code": "Ok", "routes": [{"distance": 6420.5, "duration": 1080.0}]}
    )
    r_ok = await osrm_ok.calculate(
        origin_label="Park Street, Kolkata",
        origin_lat=22.5519,
        origin_lng=88.3532,
        dest_name="Vault Hall",
        dest_address="14 River Heritage Way, Kolkata",
        dest_lat=22.5726,
        dest_lng=88.3639,
        travel_mode="driving",
        event_start=event_start,
        arrival_buffer_min=30,
    )
    assert r_ok.provenance_status == "LIVE"
    assert r_ok.travel_provider == "osrm"
    assert r_ok.road_distance_km == Decimal("6.42")
    assert r_ok.travel_duration_min == 18
    assert r_ok.traffic_duration_min is None
    assert r_ok.traffic_supported is False
    assert r_ok.recommended_arrival_iso == "2026-12-28T18:30:00+00:00"
    assert r_ok.recommended_departure_iso == "2026-12-28T18:12:00+00:00"

    # 2. Missing origin -> no fabricated departure time
    r_no_orig = await osrm_ok.calculate(
        origin_label=None, origin_lat=None, origin_lng=None,
        dest_name="Vault Hall", dest_address="14 River Heritage Way", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_no_orig.provenance_status == "AWAITING_ORIGIN"
    assert r_no_orig.recommended_departure_iso is None
    assert r_no_orig.travel_duration_min is None

    # 3. Missing destination coordinates -> UNAVAILABLE
    r_no_dest = await osrm_ok.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River Heritage Way", dest_lat=None, dest_lng=None,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_no_dest.provenance_status == "UNAVAILABLE"
    assert r_no_dest.recommended_departure_iso is None

    # 4. Invalid coordinates -> UNAVAILABLE
    r_bad_coords = await osrm_ok.calculate(
        origin_label="Invalid", origin_lat=95.0, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_bad_coords.provenance_status == "UNAVAILABLE"
    assert "invalid" in (r_bad_coords.failure_reason or "").lower()

    # 5. No-route response -> UNAVAILABLE
    osrm_noroute = _make_osrm_service(payload={"code": "NoRoute", "routes": []})
    r_noroute = await osrm_noroute.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_noroute.provenance_status == "UNAVAILABLE"
    assert "no route" in (r_noroute.failure_reason or "").lower()

    # 6. HTTP 500 failure -> UNAVAILABLE
    osrm_500 = _make_osrm_service(status_code=500, payload={})
    r_500 = await osrm_500.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_500.provenance_status == "UNAVAILABLE"

    # 7. Timeout -> UNAVAILABLE
    osrm_to = _make_osrm_service(exc=httpx.ReadTimeout("timed out"))
    r_to = await osrm_to.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_to.provenance_status == "UNAVAILABLE"
    assert "timed out" in (r_to.failure_reason or "").lower()

    # 8. Transit unsupported on OSRM -> UNAVAILABLE (no silent fallback to Google)
    r_transit = await osrm_ok.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="transit", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_transit.provenance_status == "UNAVAILABLE"

    # 9. Existing Google provider edge case (auth failure) still handled cleanly if explicitly selected
    g_auth = _make_google_service(status_code=403, payload={"error": "forbidden"})
    r_gauth = await g_auth.calculate(
        origin_label="Park Street", origin_lat=22.5519, origin_lng=88.3532,
        dest_name="Vault Hall", dest_address="14 River", dest_lat=22.5726, dest_lng=88.3639,
        travel_mode="driving", event_start=event_start, arrival_buffer_min=30,
    )
    assert r_gauth.provenance_status == "UNAVAILABLE"

    # 10. Existing AppleMapsAdapter URL preparation still works
    urls = AppleMapsAdapter.build_route_urls(destination_name="Vault Hall", destination_address="14 River", travel_mode="driving")
    assert "daddr=14+River" in urls["apple_maps_url"]
    assert "saddr=" not in urls["apple_maps_url"]


@pytest.mark.asyncio
async def test_t256_osrm_pg_lifecycle_ownership_refresh_and_invalidation():
    db_url = os.getenv("DATABASE_URL") or "postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test"
    init_postgres_engine(db_url)
    factory = get_session_factory()
    suffix = uuid.uuid4().hex[:6]

    async with factory() as db:
        uid1, uid2, vid, eid, bid, _ = await _seed_fixtures(db, suffix)
        try:
            osrm_ok = _make_osrm_service(
                payload={"code": "Ok", "routes": [{"distance": 8500.0, "duration": 1200.0}]}
            )

            async def _fake_dispatch(user_id, target_app, op, payload):
                return {"status": "ok", "external_id": f"{target_app}-ext-{suffix}"}

            coord = JourneyCoordinator(db, adapter_dispatcher=_fake_dispatch, travel_service=osrm_ok)

            # Origin consent + per-user ownership isolation
            with pytest.raises(ValueError):
                await coord.repo.upsert_origin(uid1, {"label": "Home", "address": "Park St", "consent_granted": False})

            saved = await coord.repo.upsert_origin(
                uid1,
                {"origin_type": "home", "label": "Home", "address": "Park Street, Kolkata", "lat": 22.5519, "lng": 88.3532, "is_default": True, "consent_granted": True},
            )
            assert await coord.repo.get_origin(saved["id"], uid2) is None
            assert await coord.repo.delete_origin(saved["id"], uid2) is False

            # Prepare journey (passes explicit destination coords via refresh right after, or checks unavailable without venue coords)
            detail = await coord.prepare_journey_for_booking(booking_id=bid)
            j = detail["journey"]
            assert j["travel_provenance_status"] == "UNAVAILABLE"  # stage_venues has no lat/lng

            # Set verified venue coords on journey & refresh via OSRM -> LIVE persistence
            await coord.repo.update_journey(j["id"], {"venue_lat": 22.5726, "venue_lng": 88.3639})
            refreshed = await coord.refresh_travel_estimate(journey_id=j["id"], user_id=uid1, origin_id=saved["id"])
            jr = refreshed["journey"]
            assert jr["travel_provenance_status"] == "LIVE"
            assert jr["travel_provider"] == "osrm"
            assert float(jr["road_distance_km"]) == 8.50
            assert jr["travel_duration_min"] == 20
            assert jr["traffic_duration_min"] is None
            assert jr["departure_iso"].startswith("2026-12-28T18:10:00")

            # Repeated refresh does NOT duplicate maps actions
            maps_count_before = sum(1 for a in refreshed["actions"] if a["target_app"] == "maps")
            refreshed2 = await coord.refresh_travel_estimate(journey_id=j["id"], user_id=uid1, origin_id=saved["id"])
            maps_count_after = sum(1 for a in refreshed2["actions"] if a["target_app"] == "maps")
            assert maps_count_before == maps_count_after == 1

            # Consolidated approval
            approved = await coord.approve_and_execute_journey(journey_id=j["id"], user_id=uid1, decision="approved_all")
            assert approved["journey"]["status"] == "SYNCHRONIZED"

            # Event time change -> recalculates arrival & departure using persisted OSRM duration
            await coord.sync_event_changes(event_id=eid, new_date="2026-12-28", new_time="20:30")
            after_time = await coord.get_journey_detail(j["id"], uid1)
            assert after_time["journey"]["recommended_arrival_iso"].startswith("2026-12-28T20:00:00")
            assert after_time["journey"]["departure_iso"].startswith("2026-12-28T19:40:00")

            # Venue change -> invalidates old route & prepares new route
            await coord.sync_event_changes(event_id=eid, new_venue_name="22 Symphony Hall", new_venue_address="22 Symphony Hall, Kolkata")
            after_venue = await coord.get_journey_detail(j["id"], uid1)
            assert "22+Symphony+Hall" in after_venue["journey"]["maps_url"]
            assert after_venue["journey"]["travel_provenance_status"] == "STALE"
            maps_acts = [a for a in after_venue["actions"] if a["target_app"] == "maps"]
            assert any(a["status"] == "CANCELLED" for a in maps_acts)

            # Cancellation -> invalidates travel data
            cancelled = await coord.cancel_journey(booking_id=bid)
            assert cancelled["journey"]["status"] == "CANCELLED"
            assert cancelled["journey"]["travel_provenance_status"] == "INVALIDATED"
            assert cancelled["journey"]["maps_url"] is None
            assert cancelled["journey"]["departure_iso"] is None
        finally:
            await _cleanup_fixtures(db, uid1, uid2, vid, eid, bid)
    await dispose_postgres_engine()
