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
    FinancialSettlementsRepository,
    StageVenuesRepository,
)
from app.repositories.financial_settlements import FinancialSettlementCreate
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_causes import router as v3_causes_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_financial import router as v3_financial_router
from app.services.pg_cause_management import PostgresCauseManagementService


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
    test_app.include_router(v3_causes_router)
    test_app.include_router(v3_discovery_router)
    test_app.include_router(v3_financial_router)
    return test_app


def _cause_payload(title: str, *, target_amount: float = 50000.0) -> dict:
    return {
        "title": title,
        "tagline": "Preserving neighborhood heritage arts",
        "description": "Supports community classical and folk residencies.",
        "targetAmount": target_amount,
        "currency": "₹",
        "focusArea": "Heritage Arts",
        "organizer": {
            "name": "Mylapore Trust",
            "type": "Cultural NGO",
            "verified": True,
        },
        "imageUrl": "https://example.test/cause.jpg",
    }


def test_main_app_registers_v3_cause_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    assert "/api/v3/causes/my" in paths
    assert "post" in paths["/api/v3/causes"]
    assert "put" in paths["/api/v3/causes/{cause_id}"]
    assert "post" in paths["/api/v3/causes/{cause_id}/pause"]
    assert "post" in paths["/api/v3/causes/{cause_id}/resume"]
    assert "post" in paths["/api/v3/causes/{cause_id}/withdraw"]
    assert "get" in paths["/api/v3/causes/{cause_id}/history"]

    # Ensure /api/v3/causes/my is not shadowed by /api/v3/causes/{cause_id} on main_app
    client_main = TestClient(main_app)
    assert client_main.get("/api/v3/causes/my").status_code in (401, 503)

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.post("/api/v3/causes", json=_cause_payload("Fail Closed"), headers=headers).status_code == 503
    assert client.get("/api/v3/causes/my", headers=headers).status_code == 503
    assert client.put("/api/v3/causes/c1", json={"tagline": "X"}, headers=headers).status_code == 503
    assert client.post("/api/v3/causes/c1/pause", headers=headers).status_code == 503
    assert client.post("/api/v3/causes/c1/resume", headers=headers).status_code == 503
    assert client.post("/api/v3/causes/c1/withdraw", headers=headers).status_code == 503
    assert client.get("/api/v3/causes/c1/history").status_code == 503


@pytest.mark.asyncio
async def test_live_cause_management_lifecycle_financial_safeguards_and_rollback() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    title_a = f"Heritage Arts Fund {suffix}"
    title_b = f"Folk Residency {suffix}"
    title_a_updated = f"Heritage Arts & Music Fund {suffix}"
    venue_id = _unique_id("ven-cause")
    event_id = _unique_id("evt-cause")
    settlement_id = _unique_id("stl-cause")
    created_user_ids: list[str] = []
    created_cause_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_event_ids: list[str] = []
    created_settlement_ids: list[str] = []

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
            org_b_tok, org_b_id = await _reg("Org B", f"orgb-{suffix}@example.test", "organiser")
            aud_tok, _ = await _reg("Audience", f"aud-{suffix}@example.test", "audience")
            prov_tok, _ = await _reg("Provider", f"prov-{suffix}@example.test", "provider")
            admin_tok, admin_id = await _reg("Admin", f"admin-{suffix}@example.test", "organiser")
            async with factory() as session:
                await session.execute(
                    text("UPDATE users SET role = 'admin' WHERE id = :uid"),
                    {"uid": admin_id},
                )
                await session.commit()

            h_a = {"Authorization": f"Bearer {org_a_tok}"}
            h_b = {"Authorization": f"Bearer {org_b_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}
            h_prov = {"Authorization": f"Bearer {prov_tok}"}
            h_admin = {"Authorization": f"Bearer {admin_tok}"}

            # 1. Auth & role checks
            assert (await client.post("/api/v3/causes", json=_cause_payload(title_a))).status_code == 401
            assert (await client.get("/api/v3/causes/my")).status_code == 401
            assert (await client.post("/api/v3/causes", json=_cause_payload(title_a), headers=h_aud)).status_code == 403
            assert (await client.post("/api/v3/causes", json=_cause_payload(title_a), headers=h_prov)).status_code == 403
            assert (await client.get("/api/v3/causes/my", headers=h_aud)).status_code == 403

            # Validation: targetAmount <= 0
            assert (
                await client.post("/api/v3/causes", json=_cause_payload(title_a, target_amount=0), headers=h_a)
            ).status_code == 400

            # 2. Create cause A & B
            r_create_a = await client.post("/api/v3/causes", json=_cause_payload(title_a), headers=h_a)
            assert r_create_a.status_code == 201, r_create_a.text
            cause_a = r_create_a.json()
            cause_a_id = cause_a["id"]
            created_cause_ids.append(cause_a_id)
            assert cause_a["organizerId"] == org_a_id
            assert cause_a["status"] == "active"

            # Duplicate title -> 409
            assert (
                await client.post("/api/v3/causes", json=_cause_payload(title_a.lower()), headers=h_b)
            ).status_code == 409

            r_create_b = await client.post("/api/v3/causes", json=_cause_payload(title_b), headers=h_b)
            assert r_create_b.status_code == 201
            cause_b_id = r_create_b.json()["id"]
            created_cause_ids.append(cause_b_id)

            # 3. GET /api/v3/causes/my returns only Org A's causes
            r_my_a = await client.get("/api/v3/causes/my", headers=h_a)
            assert r_my_a.status_code == 200
            my_ids = {c["id"] for c in r_my_a.json()}
            assert cause_a_id in my_ids
            assert cause_b_id not in my_ids

            # 4. Ownership & update guards
            assert (
                await client.put(f"/api/v3/causes/{cause_a_id}", json={"tagline": "Hijack"}, headers=h_b)
            ).status_code == 403
            assert (
                await client.put("/api/v3/causes/nonexistent-cause", json={"tagline": "X"}, headers=h_a)
            ).status_code == 404
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/pause", headers=h_b)).status_code == 403
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/withdraw", headers=h_b)).status_code == 403

            # Non-admin cannot change organizer.verified
            r_ver_forbid = await client.put(
                f"/api/v3/causes/{cause_a_id}",
                json={"organizer": {"name": "Mylapore Trust", "type": "Cultural NGO", "verified": False}},
                headers=h_a,
            )
            assert r_ver_forbid.status_code == 403

            # Duplicate title on update -> 409
            assert (
                await client.put(f"/api/v3/causes/{cause_a_id}", json={"title": title_b}, headers=h_a)
            ).status_code == 409

            # Update title & targetAmount
            r_upd = await client.put(
                f"/api/v3/causes/{cause_a_id}",
                json={"title": title_a_updated, "targetAmount": 75000.0, "reason": "Expanded scope"},
                headers=h_a,
            )
            assert r_upd.status_code == 200, r_upd.text
            assert r_upd.json()["title"] == title_a_updated
            assert r_upd.json()["targetAmount"] == 75000.0

            # 5. Create venue + event, then test Model 3 voluntary contribution (100% to cause)
            async with factory() as session:
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=venue_id,
                    name=f"Cause Venue {suffix}",
                    venue_type="Hall",
                    address="1 St",
                    neighborhood="Central",
                    city="Chennai",
                    seated_capacity=50,
                    standing_capacity=80,
                    formatted_capacity="50",
                    suitable_categories=["Music"],
                    amenities=[],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=org_a_id,
                )
                created_venue_ids.append(venue_id)

                ev_repo = EventsRepository(session)
                await ev_repo.create_event(
                    event_id=event_id,
                    title=f"Benefit Concert {suffix}",
                    performer_id=org_a_id,
                    performer_name="Performer",
                    performer_handle="@perf",
                    art_form="Music",
                    sub_genre="Classical",
                    date="2026-12-22",
                    time_str="19:00",
                    date_time_iso="2026-12-22T19:00:00Z",
                    venue_id=venue_id,
                    venue_name=f"Cause Venue {suffix}",
                    neighborhood="Central",
                    city="Chennai",
                    total_seats=50,
                    price_label="Free",
                    image_url="https://example.test/e.jpg",
                    description="Benefit event",
                    cause_id=cause_a_id,
                    cause_name=title_a_updated,
                    cause_percentage=Decimal("70.00"),
                    organiser_id=org_a_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                    status="scheduled",
                )
                created_event_ids.append(event_id)
                await session.commit()

            r_contrib = await client.post(
                f"/api/v3/causes/{cause_a_id}/contribute",
                json={"amount": 1500.0, "eventId": event_id},
                headers=h_aud,
            )
            assert r_contrib.status_code == 201, r_contrib.text
            contrib_data = r_contrib.json()
            assert contrib_data["contribution"]["pledgedPercentage"] == 100.0
            assert contrib_data["settlement"]["cause_share"] == "1500.00"
            assert contrib_data["settlement"]["performer_share"] == "0.00"
            assert contrib_data["settlement"]["venue_share"] == "0.00"

            # 6. Pause / Resume lifecycle + public visibility restriction + verification check
            r_pause = await client.post(
                f"/api/v3/causes/{cause_a_id}/pause",
                json={"reason": "Mid-campaign audit"},
                headers=h_a,
            )
            assert r_pause.status_code == 200, r_pause.text
            assert r_pause.json()["status"] == "paused"
            assert r_pause.json()["pausedAt"] is not None

            # Idempotent pause
            r_pause_2 = await client.post(
                f"/api/v3/causes/{cause_a_id}/pause",
                json={"reason": "Duplicate pause"},
                headers=h_a,
            )
            assert r_pause_2.status_code == 200
            assert r_pause_2.json()["statusReason"] == "Mid-campaign audit"

            # Paused cause hidden from public discovery & history, visible to owner
            assert (await client.get(f"/api/v3/causes/{cause_a_id}")).status_code == 404
            assert (await client.get(f"/api/v3/causes/{cause_a_id}/history")).status_code == 404
            assert (await client.get(f"/api/v3/causes/{cause_a_id}", headers=h_a)).status_code == 200
            assert (await client.get(f"/api/v3/causes/{cause_a_id}/history", headers=h_a)).status_code == 200
            pub_list = await client.get(f"/api/v3/causes?search={suffix}")
            assert pub_list.status_code == 200
            assert cause_a_id not in {c["id"] for c in pub_list.json()}

            # Admin marks organizer_verified=False -> resume fails with 400
            r_unver = await client.put(
                f"/api/v3/causes/{cause_a_id}",
                json={"organizer": {"name": "Mylapore Trust", "type": "Cultural NGO", "verified": False}},
                headers=h_admin,
            )
            assert r_unver.status_code == 200
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/resume", headers=h_a)).status_code == 400

            # Admin restores verification -> resume succeeds
            assert (
                await client.put(
                    f"/api/v3/causes/{cause_a_id}",
                    json={"organizer": {"name": "Mylapore Trust", "type": "Cultural NGO", "verified": True}},
                    headers=h_admin,
                )
            ).status_code == 200

            r_resume = await client.post(
                f"/api/v3/causes/{cause_a_id}/resume",
                json={"reason": "Audit cleared"},
                headers=h_a,
            )
            assert r_resume.status_code == 200, r_resume.text
            assert r_resume.json()["status"] == "active"
            assert r_resume.json()["pausedAt"] is None
            assert (await client.get(f"/api/v3/causes/{cause_a_id}")).status_code == 200

            # 7. Withdrawal safeguards: active event and pending settlement block withdrawal
            stl_id = contrib_data["settlement"]["id"]
            async with factory() as session:
                await session.execute(
                    text("UPDATE financial_settlements SET status = 'pending' WHERE id = :sid"),
                    {"sid": stl_id},
                )
                await session.commit()

            # Blocked by active event -> 409
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/withdraw", headers=h_a)).status_code == 409

            # Complete event, still blocked by pending settlement -> 409
            async with factory() as session:
                await EventsRepository(session).transition_status(event_id=event_id, status="completed")
                await session.commit()
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/withdraw", headers=h_a)).status_code == 409

            # Mark settlement settled -> withdraw succeeds, and historical contribution/settlement preserved
            async with factory() as session:
                await FinancialSettlementsRepository(session).transition_status(
                    settlement_id=stl_id,
                    status="settled",
                )
                await session.commit()

            r_wd = await client.post(
                f"/api/v3/causes/{cause_a_id}/withdraw",
                json={"reason": "Campaign completed and reconciled"},
                headers=h_a,
            )
            assert r_wd.status_code == 200, r_wd.text
            assert r_wd.json()["status"] == "withdrawn"
            assert r_wd.json()["withdrawnAt"] is not None

            # Idempotent repeat withdraw
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/withdraw", headers=h_a)).status_code == 200

            # Withdrawn cause cannot be edited, paused, or resumed
            assert (await client.put(f"/api/v3/causes/{cause_a_id}", json={"tagline": "Nope"}, headers=h_a)).status_code == 400
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/pause", headers=h_a)).status_code == 400
            assert (await client.post(f"/api/v3/causes/{cause_a_id}/resume", headers=h_a)).status_code == 400

            # 8. History, outbox, and financial preservation checks
            r_hist = await client.get(f"/api/v3/causes/{cause_a_id}/history", headers=h_a)
            assert r_hist.status_code == 200
            history_entries = r_hist.json()
            assert len(history_entries) >= 6

            async with factory() as session:
                outbox_types = (
                    await session.execute(
                        text(
                            "SELECT event_type FROM event_outbox "
                            "WHERE aggregate_id = :cid ORDER BY created_at ASC"
                        ),
                        {"cid": cause_a_id},
                    )
                ).scalars().all()
                assert "campaign.created" in outbox_types
                assert "cause.modified" in outbox_types
                assert "cause.paused" in outbox_types
                assert "cause.active" in outbox_types
                assert "cause.withdrawn" in outbox_types

                # Historical contribution and settlement rows remain intact
                contrib_cnt = (
                    await session.execute(
                        text("SELECT COUNT(*) FROM contributions WHERE cause_id = :cid"),
                        {"cid": cause_a_id},
                    )
                ).scalar_one()
                assert contrib_cnt == 1

                stl_cnt = (
                    await session.execute(
                        text("SELECT COUNT(*) FROM financial_settlements WHERE campaign_id = :cid"),
                        {"cid": cause_a_id},
                    )
                ).scalar_one()
                assert stl_cnt == 1

            # 9. Transaction rollback verification
            rollback_title = f"Rollback Cause {suffix}"
            async with factory() as session:
                svc = PostgresCauseManagementService(session)
                from app.schemas.cause import CauseCreate
                from app.repositories.users import UserRepository

                org_user = await UserRepository(session).get_by_id(org_a_id)
                assert org_user is not None
                await svc.create_cause(
                    payload=CauseCreate(**_cause_payload(rollback_title)),
                    current_user=org_user,
                )
                await session.rollback()

            async with factory() as session:
                assert await CausesRepository(session).get_by_title_ci(rollback_title) is None
    finally:
        async with factory() as session:
            if created_cause_ids:
                await session.execute(
                    text("DELETE FROM settlement_ledger WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE campaign_id = ANY(:cids))"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM settlement_allocations WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE campaign_id = ANY(:cids))"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM financial_settlements WHERE campaign_id = ANY(:cids)"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM contributions WHERE cause_id = ANY(:cids)"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM cause_change_history WHERE cause_id = ANY(:cids)"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM notifications WHERE source_entity_type = 'cause' AND source_entity_id = ANY(:cids)"),
                    {"cids": created_cause_ids},
                )
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:cids)"),
                    {"cids": created_cause_ids},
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
            if created_cause_ids:
                await session.execute(
                    text("DELETE FROM causes WHERE id = ANY(:cids)"),
                    {"cids": created_cause_ids},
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
