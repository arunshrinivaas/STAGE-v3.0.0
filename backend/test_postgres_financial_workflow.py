from __future__ import annotations

import asyncio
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
    FinancialSettlementCreate,
    FinancialSettlementsRepository,
    StageVenuesRepository,
    UserRecord,
)
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_financial import router as v3_financial_router
from app.schemas.contribution import VoluntaryContributionCreate
from app.services.pg_financial_workflow import PostgresFinancialWorkflowService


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
    test_app.include_router(v3_bookings_router)
    test_app.include_router(v3_financial_router)
    return test_app


def test_main_app_registers_v3_financial_routes_and_fails_closed(monkeypatch) -> None:
    paths = set(main_app.openapi()["paths"].keys())
    assert "/api/v3/causes/{cause_id}/contribute" in paths
    assert "/api/v3/contributions" in paths
    assert "/api/v3/causes/{cause_id}/contributions/summary" in paths
    assert "/api/v3/settlements/calculate-preview" in paths
    assert "/api/v3/events/{event_id}/settlements" in paths
    assert "/api/v3/settlements/{settlement_id}/execute" in paths

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    resp = client.get(
        "/api/v3/contributions",
        headers={"Authorization": "Bearer stg_tok_fake"},
    )
    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_live_voluntary_donation_model1_model2_isolation_and_ledger() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_m1_id = _unique_id("evtm1")
    event_m2_id = _unique_id("evtm2")
    created_user_ids: list[str] = []

    try:
        v3_app = _build_v3_app()
        transport = httpx.ASGITransport(app=v3_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def _register(name: str, email: str, role: str) -> tuple[str, str]:
                r = await client.post(
                    "/api/v3/auth/register",
                    json={
                        "name": name,
                        "email": email,
                        "password": "Password123!",
                        "role": role,
                    },
                )
                assert r.status_code == 201, r.text
                d = r.json()
                created_user_ids.append(d["user"]["id"])
                return d["token"], d["user"]["id"]

            org_a_tok, org_a_id = await _register("Org A", f"orga-{suffix}@example.test", "organiser")
            org_b_tok, org_b_id = await _register("Org B", f"orgb-{suffix}@example.test", "organiser")
            ua_tok, ua_id = await _register("User A", f"ua-{suffix}@example.test", "audience")
            ub_tok, ub_id = await _register("User B", f"ub-{suffix}@example.test", "audience")
            del ub_id

            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Venue {suffix}",
                    venue_type="Loft",
                    address="100 Civic Plaza",
                    neighborhood="Central",
                    city="Bengaluru",
                    seated_capacity=100,
                    standing_capacity=150,
                    formatted_capacity="100/150",
                    suitable_categories=["Music"],
                    amenities=["PA"],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=org_a_id,
                )
                await CausesRepository(session).create_cause(
                    cause_id=cause_id,
                    title=f"Cause {suffix}",
                    tagline="Civic Music",
                    description="Support music",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Org A",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_a_id,
                    organizer_verified=True,
                )
                # Model 1 event with ₹100.01 ticket price to test Decimal rounding remainder
                await EventsRepository(session).create_event(
                    event_id=event_m1_id,
                    title=f"M1 Showcase {suffix}",
                    performer_id=f"perf-{suffix}",
                    performer_name="Aria",
                    performer_handle="@aria",
                    performer_bio="Singer",
                    art_form="Music",
                    sub_genre="Jazz",
                    date="2026-12-28",
                    time_str="19:00",
                    date_time_iso="2026-12-28T19:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Venue {suffix}",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=10,
                    price_label="₹100.01",
                    image_url="https://example.test/e1.jpg",
                    description="Model 1 showcase",
                    cause_id=cause_id,
                    cause_name=f"Cause {suffix}",
                    cause_percentage=Decimal("70.00"),
                    organiser_id=org_a_id,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                )
                # Model 2 event (no financial settlements)
                await EventsRepository(session).create_event(
                    event_id=event_m2_id,
                    title=f"M2 Open Mic {suffix}",
                    performer_id=f"perf2-{suffix}",
                    performer_name="STAGE",
                    performer_handle="@stage",
                    performer_bio="Open",
                    art_form="Theatre",
                    sub_genre="Improv",
                    date="2026-12-29",
                    time_str="20:00",
                    date_time_iso="2026-12-29T20:00:00+05:30",
                    venue_id=venue_id,
                    venue_name=f"Venue {suffix}",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=10,
                    price_label="Free",
                    image_url="https://example.test/e2.jpg",
                    description="Model 2 open mic",
                    organiser_id=org_a_id,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                await session.commit()

            # 1. Decimal rounding preview endpoint
            prev_resp = await client.post(
                "/api/v3/settlements/calculate-preview",
                headers={"Authorization": f"Bearer {org_a_tok}"},
                json={"gross_amount": "100.01"},
            )
            assert prev_resp.status_code == 200
            alloc_prev = prev_resp.json()["allocation"]
            assert alloc_prev["cause_share"] == "70.01"
            assert alloc_prev["performer_share"] == "15.00"
            assert alloc_prev["venue_share"] == "15.00"
            assert alloc_prev["rounding_remainder"] == "0.01"

            # 2. Authenticated Model 3 voluntary donation (100% cause allocation)
            idem_key = _unique_id("donidem")
            don_resp = await client.post(
                f"/api/v3/causes/{cause_id}/contribute",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "amount": 250.50,
                    "donorName": "User A",
                    "donorEmail": f"ua-{suffix}@example.test",
                    "eventId": event_m1_id,
                    "paymentMethod": "upi",
                    "paymentAmount": 250.50,
                    "idempotencyKey": idem_key,
                    "simulatedOutcome": "successful",
                },
            )
            assert don_resp.status_code == 201, don_resp.text
            don_data = don_resp.json()
            assert don_data["contribution"]["impactAmount"] == 250.5
            assert don_data["contribution"]["pledgedPercentage"] == 100.0
            assert don_data["contribution"]["contributionType"] == "voluntary_donation"
            assert don_data["settlement"]["cause_share"] == "250.50"
            assert don_data["settlement"]["performer_share"] == "0.00"
            assert don_data["settlement"]["venue_share"] == "0.00"
            assert don_data["settlement"]["status"] == "settled"

            # 3. Duplicate donation idempotency -> 409
            dup_don = await client.post(
                f"/api/v3/causes/{cause_id}/contribute",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "amount": 250.50,
                    "eventId": event_m1_id,
                    "paymentMethod": "upi",
                    "idempotencyKey": idem_key,
                },
            )
            assert dup_don.status_code == 409

            # 4. Concurrent duplicate requests with a shared idempotencyKey -> 1 succeeds, 2 blocked
            conc_key = _unique_id("conc")
            async def _conc_donate() -> httpx.Response:
                return await client.post(
                    f"/api/v3/causes/{cause_id}/contribute",
                    headers={"Authorization": f"Bearer {ua_tok}"},
                    json={
                        "amount": 100.00,
                        "eventId": event_m1_id,
                        "paymentMethod": "upi",
                        "idempotencyKey": conc_key,
                    },
                )

            conc_resps = await asyncio.gather(_conc_donate(), _conc_donate(), _conc_donate())
            conc_codes = [r.status_code for r in conc_resps]
            assert conc_codes.count(201) == 1
            assert conc_codes.count(409) == 2

            # 5. Model 1 booking -> creates pending Model 1 settlement (70/15/15)
            bk_m1 = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "eventId": event_m1_id,
                    "ticketCount": 1,
                    "attendeeName": "User A",
                    "attendeeEmail": f"ua-{suffix}@example.test",
                    "paymentMethod": "upi",
                },
            )
            assert bk_m1.status_code == 201, bk_m1.text

            # Model 2 free RSVP booking -> creates zero settlements
            bk_m2 = await client.post(
                "/api/v3/bookings",
                headers={"Authorization": f"Bearer {ua_tok}"},
                json={
                    "eventId": event_m2_id,
                    "ticketCount": 1,
                    "attendeeName": "User A",
                    "attendeeEmail": f"ua-{suffix}@example.test",
                },
            )
            assert bk_m2.status_code == 201
            m2_stls = await client.get(
                f"/api/v3/events/{event_m2_id}/settlements",
                headers={"Authorization": f"Bearer {org_a_tok}"},
            )
            assert m2_stls.status_code == 200
            assert m2_stls.json() == []

            # Model 2 direct settlement rejection
            async with factory() as session:
                with pytest.raises(ValueError, match="Model 2 Open Talent"):
                    await FinancialSettlementsRepository(session).create_settlement(
                        FinancialSettlementCreate(
                            contribution_id="any",
                            campaign_id=cause_id,
                            event_id=event_m2_id,
                            gross_amount=Decimal("100.00"),
                            event_model="model_2_open_talent",
                        )
                    )

            # 6. Ownership isolation: Org B & User A cannot access Org A's settlements
            stls_resp = await client.get(
                f"/api/v3/events/{event_m1_id}/settlements",
                headers={"Authorization": f"Bearer {org_a_tok}"},
            )
            assert stls_resp.status_code == 200
            pending_stls = [s for s in stls_resp.json() if s["status"] == "pending"]
            assert len(pending_stls) == 1
            m1_stl_id = pending_stls[0]["id"]

            assert (
                await client.get(
                    f"/api/v3/events/{event_m1_id}/settlements",
                    headers={"Authorization": f"Bearer {org_b_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/api/v3/settlements/{m1_stl_id}",
                    headers={"Authorization": f"Bearer {org_b_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/api/v3/settlements/{m1_stl_id}",
                    headers={"Authorization": f"Bearer {ua_tok}"},
                )
            ).status_code == 403

            # User isolation on /api/v3/contributions
            ua_contribs = await client.get(
                "/api/v3/contributions",
                headers={"Authorization": f"Bearer {ua_tok}"},
            )
            ub_contribs = await client.get(
                "/api/v3/contributions",
                headers={"Authorization": f"Bearer {ub_tok}"},
            )
            assert len(ua_contribs.json()) >= 1
            assert ub_contribs.json() == []

            # 7. Execute Model 1 settlement disbursement -> settled + balanced ledger + immutable
            exec_resp = await client.post(
                f"/api/v3/settlements/{m1_stl_id}/execute",
                headers={"Authorization": f"Bearer {org_a_tok}"},
            )
            assert exec_resp.status_code == 200, exec_resp.text
            assert exec_resp.json()["status"] == "settled"

            ledger_resp = await client.get(
                f"/api/v3/settlements/{m1_stl_id}/ledger",
                headers={"Authorization": f"Bearer {org_a_tok}"},
            )
            assert ledger_resp.status_code == 200
            entries = ledger_resp.json()
            assert [e["entry_type"] for e in entries] == [
                "credit",
                "debit",
                "allocation",
                "allocation",
                "allocation",
            ]

            # Completed historical settlement cannot be mutated back to pending
            bad_trans = await client.post(
                f"/api/v3/settlements/{m1_stl_id}/transition",
                headers={"Authorization": f"Bearer {org_a_tok}"},
                json={"status": "pending"},
            )
            assert bad_trans.status_code == 400

            # Cause summary reflects voluntary + ticket pledges accurately
            sum_resp = await client.get(
                f"/api/v3/causes/{cause_id}/contributions/summary",
                headers={"Authorization": f"Bearer {ua_tok}"},
            )
            assert sum_resp.status_code == 200
            summary = sum_resp.json()
            assert summary["voluntary_donation_count"] == 2
            assert summary["voluntary_donation_amount"] == "350.50"
            assert summary["ticket_pledge_count"] == 1

            # 8. Rollback verification: rolled-back donation leaves cause & ledger unchanged
            async with factory() as raw_session:
                u_row = (
                    await raw_session.execute(
                        text("SELECT * FROM users WHERE id = :id"), {"id": ua_id}
                    )
                ).mappings().first()
                svc = PostgresFinancialWorkflowService(raw_session)
                await svc.make_voluntary_contribution(
                    cause_id=cause_id,
                    payload=VoluntaryContributionCreate(
                        amount=999.00, eventId=event_m1_id
                    ),
                    authenticated_user=UserRecord.model_validate(dict(u_row)),
                )
                await raw_session.rollback()

            sum_after_rb = await client.get(
                f"/api/v3/causes/{cause_id}/contributions/summary",
                headers={"Authorization": f"Bearer {ua_tok}"},
            )
            assert sum_after_rb.json()["voluntary_donation_amount"] == "350.50"
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text(
                    """
                    DELETE FROM event_outbox
                    WHERE aggregate_id IN (:cid, :em1, :em2)
                       OR payload->>'cause_id' = :cid
                       OR payload->>'event_id' IN (:em1, :em2)
                    """
                ),
                {"cid": cause_id, "em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text(
                    """
                    DELETE FROM settlement_ledger
                    WHERE settlement_id IN (
                        SELECT id FROM financial_settlements WHERE campaign_id = :cid OR event_id IN (:em1, :em2)
                    )
                    """
                ),
                {"cid": cause_id, "em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM financial_settlements WHERE campaign_id = :cid OR event_id IN (:em1, :em2)"
                ),
                {"cid": cause_id, "em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM contributions WHERE cause_id = :cid OR event_id IN (:em1, :em2)"
                ),
                {"cid": cause_id, "em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text("DELETE FROM digital_passes WHERE event_id IN (:em1, :em2)"),
                {"em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text("DELETE FROM bookings WHERE event_id IN (:em1, :em2)"),
                {"em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id IN (:em1, :em2)"),
                {"em1": event_m1_id, "em2": event_m2_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :cid"),
                {"cid": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :vid"),
                {"vid": venue_id},
            )
            if created_user_ids:
                await cleanup.execute(
                    text("DELETE FROM notifications WHERE recipient_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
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
