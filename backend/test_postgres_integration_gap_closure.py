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
from app.repositories import CausesRepository, NotificationRepository, StageVenuesRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_causes import router as v3_causes_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_events import router as v3_events_router
from app.routers.v3_financial import router as v3_financial_router
from app.routers.v3_notifications import router as v3_notifications_router
from app.routers.v3_requests import router as v3_requests_router
from app.routers.v3_talent import (
    applications_router as v3_applications_router,
    opportunities_router as v3_opportunities_router,
    router as v3_talent_router,
)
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


def _build_full_v3_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(v3_auth_router)
    test_app.include_router(v3_bookings_router)
    test_app.include_router(v3_causes_router)
    test_app.include_router(v3_events_router)
    test_app.include_router(v3_venues_router)
    test_app.include_router(v3_discovery_router)
    test_app.include_router(v3_financial_router)
    test_app.include_router(v3_notifications_router)
    test_app.include_router(v3_requests_router)
    test_app.include_router(v3_talent_router)
    test_app.include_router(v3_opportunities_router)
    test_app.include_router(v3_applications_router)
    return test_app


def test_main_app_registers_gap_closure_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    for p in (
        "/api/v3/notifications",
        "/api/v3/notifications/{notification_id}/read",
        "/api/v3/notifications/mark-all-read",
        "/api/v3/users/me/settings",
        "/api/v3/requests",
        "/api/v3/requests/{request_id}",
        "/api/v3/requests/{request_id}/withdraw",
        "/api/v3/requests/{request_id}/resubmit",
        "/api/v3/requests/{request_id}/status",
        "/api/v3/passes/booking/{booking_id}",
        "/api/v3/passes/verify/{token}",
        "/api/v3/passes/audit/check-ins",
        "/api/v3/settlements",
        "/api/v3/events/outbox/stats",
        "/api/v3/events/outbox/dead-letter",
        "/api/v3/events/outbox/{event_id}/redrive",
    ):
        assert p in paths

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_full_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.get("/api/v3/notifications", headers=headers).status_code == 503
    assert client.get("/api/v3/users/me/settings", headers=headers).status_code == 503
    assert client.get("/api/v3/requests", headers=headers).status_code == 503
    assert client.get("/api/v3/passes/verify/tok123").status_code == 503
    assert client.get("/api/v3/settlements", headers=headers).status_code == 503
    assert client.get("/api/v3/events/outbox/stats", headers=headers).status_code == 503


@pytest.mark.asyncio
async def test_live_gap_closure_end_to_end_notifications_settings_requests_passes_and_settlements() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_id = _unique_id("ven-gap")
    cause_id = _unique_id("cause-gap")
    notif_id = _unique_id("notif-gap")
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_cause_ids: list[str] = []
    created_event_ids: list[str] = []
    created_request_ids: list[str] = []

    try:
        v3_app = _build_full_v3_app()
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

            org_tok, org_id = await _reg("Org", f"org-{suffix}@example.test", "organiser")
            prov_tok, prov_id = await _reg("Prov", f"prov-{suffix}@example.test", "provider")
            perf_tok, perf_id = await _reg("Perf", f"perf-{suffix}@example.test", "performer")
            aud_tok, aud_id = await _reg("Aud", f"aud-{suffix}@example.test", "audience")
            admin_tok, admin_id = await _reg("Admin", f"admin-{suffix}@example.test", "organiser")
            async with factory() as session:
                await session.execute(
                    text("UPDATE users SET role = 'admin' WHERE id = :uid"),
                    {"uid": admin_id},
                )
                await session.commit()

            h_org = {"Authorization": f"Bearer {org_tok}"}
            h_prov = {"Authorization": f"Bearer {prov_tok}"}
            h_perf = {"Authorization": f"Bearer {perf_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}
            h_admin = {"Authorization": f"Bearer {admin_tok}"}

            # 1. User settings GET (auto-create defaults) & PUT
            r_set_get = await client.get("/api/v3/users/me/settings", headers=h_aud)
            assert r_set_get.status_code == 200, r_set_get.text
            assert r_set_get.json()["theme"] == "system"

            r_set_put = await client.put(
                "/api/v3/users/me/settings",
                json={"theme": "dark", "reminder_advance_hours": 12},
                headers=h_aud,
            )
            assert r_set_put.status_code == 200, r_set_put.text
            assert r_set_put.json()["theme"] == "dark"
            assert r_set_put.json()["reminder_advance_hours"] == 12

            # 2. Notifications list, POST/PATCH read, mark-all-read
            async with factory() as session:
                await NotificationRepository(session).create_notification(
                    notification_id=notif_id,
                    role="audience",
                    recipient_id=aud_id,
                    title="Welcome",
                    message="Welcome to STAGE v3",
                    notif_type="system",
                    dedup_key=f"gap:{aud_id}:{notif_id}",
                )
                await session.commit()

            r_notifs = await client.get("/api/v3/notifications", headers=h_aud)
            assert r_notifs.status_code == 200
            assert any(n["id"] == notif_id and n["read"] is False for n in r_notifs.json())

            r_read = await client.post(f"/api/v3/notifications/{notif_id}/read", headers=h_aud)
            assert r_read.status_code == 200 and r_read.json()["read"] is True
            assert (await client.post(f"/api/v3/notifications/{notif_id}/read", headers=h_perf)).status_code == 404

            r_all_read = await client.post("/api/v3/notifications/mark-all-read", headers=h_aud)
            assert r_all_read.status_code == 200

            # 3. Performance Requests lifecycle
            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Gap Venue {suffix}",
                    venue_type="Hall",
                    address="1 St",
                    neighborhood="Central",
                    city="Chennai",
                    seated_capacity=80,
                    standing_capacity=100,
                    formatted_capacity="80",
                    suitable_categories=["Music"],
                    amenities=[],
                    host_name="Prov",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=prov_id,
                )
                created_venue_ids.append(venue_id)
                from decimal import Decimal
                await CausesRepository(session).create_cause(
                    cause_id=cause_id,
                    title=f"Gap Cause {suffix}",
                    tagline="Support",
                    description="Gap cause",
                    target_amount=Decimal("25000.00"),
                    organizer_name="Org",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_id,
                    organizer_verified=True,
                )
                created_cause_ids.append(cause_id)
                await session.commit()

            r_req = await client.post(
                "/api/v3/requests",
                json={
                    "performerId": perf_id,
                    "performerName": "Perf",
                    "performerHandle": "@perf",
                    "title": f"Tabla Solo {suffix}",
                    "artForm": "Classical",
                    "preferredLocation": "Chennai",
                    "venueId": venue_id,
                    "venueName": f"Gap Venue {suffix}",
                    "date": "2026-12-27",
                    "time": "18:00",
                    "expectedAudienceSize": 60,
                    "budget": 5000.0,
                    "description": "Evening tabla solo.",
                },
                headers=h_perf,
            )
            assert r_req.status_code == 201, r_req.text
            req_id = r_req.json()["id"]
            created_request_ids.append(req_id)

            # Provider lists & returns -> performer updates & resubmits -> provider approves
            assert any(r["id"] == req_id for r in (await client.get("/api/v3/requests", headers=h_prov)).json())
            assert (
                await client.patch(
                    f"/api/v3/requests/{req_id}/status",
                    json={"status": "returned", "reviewNote": "Need mic count"},
                    headers=h_prov,
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v3/requests/{req_id}/resubmit",
                    json={"technicalRider": "2 condenser mics"},
                    headers=h_perf,
                )
            ).status_code == 200
            r_app = await client.patch(
                f"/api/v3/requests/{req_id}/status",
                json={"status": "approved", "reviewNote": "Approved"},
                headers=h_prov,
            )
            assert r_app.status_code == 200 and r_app.json()["status"] == "approved"

            # 4. Event + Booking + Pass verify + Check-in audit + Settlements listing
            r_ev = await client.post(
                "/api/v3/events",
                json={
                    "title": f"Gap Show {suffix}",
                    "artForm": "Music",
                    "subGenre": "Jazz",
                    "date": "2026-12-29",
                    "time": "19:00",
                    "venueId": venue_id,
                    "causeId": cause_id,
                    "city": "Chennai",
                    "totalSeats": 40,
                    "description": "Gap test show.",
                    "eventModel": "model_1_commercial",
                    "ticketingType": "paid_pass",
                    "ticketPrice": 400.0,
                },
                headers=h_org,
            )
            assert r_ev.status_code == 201, r_ev.text
            ev_id = r_ev.json()["id"]
            created_event_ids.append(ev_id)

            r_bk = await client.post(
                "/api/v3/bookings",
                json={
                    "eventId": ev_id,
                    "ticketCount": 1,
                    "attendeeName": "Aud",
                    "attendeeEmail": f"aud-{suffix}@example.test",
                    "paymentMethod": "upi",
                    "paymentAmount": 400.0,
                    "idempotencyKey": _unique_id("bk-gap"),
                    "simulatedOutcome": "successful",
                },
                headers=h_aud,
            )
            assert r_bk.status_code == 201, r_bk.text
            bk_id = r_bk.json()["booking"]["id"]
            pass_tok = r_bk.json()["passes"][0]["verification_token"]

            r_bk_pass = await client.get(f"/api/v3/passes/booking/{bk_id}", headers=h_aud)
            assert r_bk_pass.status_code == 200
            assert len(r_bk_pass.json()["passes"]) == 1

            r_verify = await client.get(f"/api/v3/passes/verify/{pass_tok}")
            assert r_verify.status_code == 200 and r_verify.json()["valid"] is True

            assert (await client.get("/api/v3/passes/verify/nonexistent-token")).json()["valid"] is False

            r_ci = await client.post("/api/v3/passes/check-in", json={"token": pass_tok}, headers=h_prov)
            assert r_ci.status_code == 200

            r_audit = await client.get("/api/v3/passes/audit/check-ins", headers=h_prov)
            assert r_audit.status_code == 200 and len(r_audit.json()) >= 1

            # Settlements list for organiser
            r_stls = await client.get("/api/v3/settlements", headers=h_org)
            assert r_stls.status_code == 200
            assert any(s["event_id"] == ev_id for s in r_stls.json())

            # 5. Admin outbox stats & dead-letter
            assert (await client.get("/api/v3/events/outbox/stats", headers=h_aud)).status_code == 403
            r_ob_stats = await client.get("/api/v3/events/outbox/stats", headers=h_admin)
            assert r_ob_stats.status_code == 200 and "total_count" in r_ob_stats.json()
            assert (await client.get("/api/v3/events/outbox/dead-letter", headers=h_admin)).status_code == 200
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
                    text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
                await session.execute(
                    text("DELETE FROM events WHERE id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
            if created_request_ids:
                await session.execute(
                    text("DELETE FROM notifications WHERE source_entity_type = 'performance_request' AND source_entity_id = ANY(:rids)"),
                    {"rids": created_request_ids},
                )
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:rids)"),
                    {"rids": created_request_ids},
                )
                await session.execute(
                    text("DELETE FROM performance_requests WHERE id = ANY(:rids)"),
                    {"rids": created_request_ids},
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
                    text("DELETE FROM user_notification_reads WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM notifications WHERE id = :nid OR recipient_id = ANY(:uids)"),
                    {"nid": notif_id, "uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM user_settings WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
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
