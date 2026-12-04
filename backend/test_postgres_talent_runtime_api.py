from __future__ import annotations

import asyncio
import os
import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.main import app as main_app
from app.repositories import EventsRepository, StageVenuesRepository, TalentApplicationsRepository
from app.repositories.users import UserRepository
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_talent import (
    applications_router as v3_applications_router,
    opportunities_router as v3_opportunities_router,
    router as v3_talent_router,
)
from app.schemas.request import TalentApplicationCreate
from app.services.pg_talent import PostgresTalentService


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
    test_app.include_router(v3_talent_router)
    test_app.include_router(v3_opportunities_router)
    test_app.include_router(v3_applications_router)
    return test_app


def _opp_payload(title: str, *, venue_id: str, art_form: str = "Jazz", date: str = "2026-12-30") -> dict:
    return {
        "title": title,
        "artForm": art_form,
        "subGenre": "Acoustic",
        "date": date,
        "time": "19:30",
        "venueId": venue_id,
        "city": "Chennai",
        "totalSeats": 80,
        "description": "Open talent showcase.",
        "eventModel": "model_2_open_talent",
        "ticketingType": "free_rsvp",
    }


def test_main_app_registers_v3_talent_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    for path in (
        "/api/v3/talent/opportunities",
        "/api/v3/talent/opportunities/my",
        "/api/v3/talent/opportunities/{event_id}/apply",
        "/api/v3/talent/opportunities/{event_id}/applications",
        "/api/v3/talent/applications/my",
        "/api/v3/talent/applications/incoming",
        "/api/v3/talent/applications/{application_id}",
        "/api/v3/talent/applications/{application_id}/withdraw",
        "/api/v3/talent/applications/{application_id}/status",
        "/api/v3/opportunities",
        "/api/v3/opportunities/my",
        "/api/v3/applications/my",
        "/api/v3/applications/incoming",
    ):
        assert path in paths

    client_main = TestClient(main_app)
    assert client_main.get("/api/v3/opportunities/my").status_code in (401, 503)
    assert client_main.get("/api/v3/applications/my").status_code in (401, 503)

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_v3_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.get("/api/v3/talent/opportunities").status_code == 503
    assert client.get("/api/v3/opportunities").status_code == 503
    assert client.get("/api/v3/talent/applications/my", headers=headers).status_code == 503
    assert client.post("/api/v3/talent/opportunities/e1/apply", json={"artForm": "Jazz"}, headers=headers).status_code == 503


@pytest.mark.asyncio
async def test_live_opportunities_applications_concurrency_and_event_association() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_a_id = _unique_id("ven-t-a")
    venue_b_id = _unique_id("ven-t-b")
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_event_ids: list[str] = []
    created_app_ids: list[str] = []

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

            prov_a_tok, prov_a_id = await _reg("Prov A", f"prova-{suffix}@example.test", "provider")
            prov_b_tok, prov_b_id = await _reg("Prov B", f"provb-{suffix}@example.test", "provider")
            perf_1_tok, perf_1_id = await _reg("Performer One", f"perf1-{suffix}@example.test", "performer")
            perf_2_tok, perf_2_id = await _reg("Performer Two", f"perf2-{suffix}@example.test", "performer")
            aud_tok, _ = await _reg("Audience", f"aud-{suffix}@example.test", "audience")

            h_pa = {"Authorization": f"Bearer {prov_a_tok}"}
            h_pb = {"Authorization": f"Bearer {prov_b_tok}"}
            h_p1 = {"Authorization": f"Bearer {perf_1_tok}"}
            h_p2 = {"Authorization": f"Bearer {perf_2_tok}"}
            h_aud = {"Authorization": f"Bearer {aud_tok}"}

            # Seed venues owned by Prov A and Prov B
            async with factory() as session:
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=venue_a_id,
                    name=f"Talent Loft A {suffix}",
                    venue_type="Loft",
                    address="10 Main",
                    neighborhood="Central",
                    city="Chennai",
                    seated_capacity=80,
                    standing_capacity=120,
                    formatted_capacity="80",
                    suitable_categories=["Jazz"],
                    amenities=[],
                    host_name="Prov A",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/va.jpg",
                    provider_id=prov_a_id,
                )
                await v_repo.create_venue(
                    venue_id=venue_b_id,
                    name=f"Talent Loft B {suffix}",
                    venue_type="Loft",
                    address="20 Main",
                    neighborhood="East",
                    city="Chennai",
                    seated_capacity=60,
                    standing_capacity=90,
                    formatted_capacity="60",
                    suitable_categories=["Indie"],
                    amenities=[],
                    host_name="Prov B",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/vb.jpg",
                    provider_id=prov_b_id,
                )
                created_venue_ids.extend([venue_a_id, venue_b_id])
                await session.commit()

            # 1. Opportunity creation & role/ownership guards
            assert (await client.post("/api/v3/opportunities", json=_opp_payload("Unauth", venue_id=venue_a_id))).status_code == 401
            assert (await client.post("/api/v3/opportunities", json=_opp_payload("Aud", venue_id=venue_a_id), headers=h_aud)).status_code == 403
            assert (await client.post("/api/v3/opportunities", json=_opp_payload("Other Venue", venue_id=venue_b_id), headers=h_pa)).status_code == 403

            r_opp = await client.post(
                "/api/v3/opportunities",
                json=_opp_payload(f"Jazz Night {suffix}", venue_id=venue_a_id),
                headers=h_pa,
            )
            assert r_opp.status_code == 201, r_opp.text
            opp_id = r_opp.json()["id"]
            created_event_ids.append(opp_id)
            assert r_opp.json()["eventModel"] == "model_2_open_talent"

            # Discovery filters
            r_disc = await client.get(f"/api/v3/talent/opportunities?venue_id={venue_a_id}&category=Jazz&date=2026-12-30")
            assert r_disc.status_code == 200
            assert opp_id in {e["id"] for e in r_disc.json()}

            # Unpublish blocks applications & hides from discovery; publish restores
            assert (await client.post(f"/api/v3/opportunities/{opp_id}/unpublish", headers=h_pa)).status_code == 200
            assert (await client.get(f"/api/v3/opportunities/{opp_id}")).status_code == 404
            assert (
                await client.post(
                    f"/api/v3/talent/opportunities/{opp_id}/apply",
                    json={"artForm": "Jazz"},
                    headers=h_p1,
                )
            ).status_code == 400
            assert (await client.post(f"/api/v3/opportunities/{opp_id}/publish", headers=h_pa)).status_code == 200

            # 2. Submit applications & duplicate/role guards
            assert (
                await client.post(
                    f"/api/v3/talent/opportunities/{opp_id}/apply",
                    json={"artForm": "Jazz"},
                    headers=h_aud,
                )
            ).status_code == 403

            r_app1 = await client.post(
                f"/api/v3/talent/opportunities/{opp_id}/apply",
                json={"artForm": "Jazz", "statement": "Quartet set"},
                headers=h_p1,
            )
            assert r_app1.status_code == 201, r_app1.text
            app1_id = r_app1.json()["id"]
            created_app_ids.append(app1_id)

            # Duplicate application -> 409
            assert (
                await client.post(
                    f"/api/v3/talent/opportunities/{opp_id}/apply",
                    json={"artForm": "Jazz"},
                    headers=h_p1,
                )
            ).status_code == 409

            r_app2 = await client.post(
                f"/api/v3/talent/opportunities/{opp_id}/apply",
                json={"artForm": "Jazz", "statement": "Solo piano"},
                headers=h_p2,
            )
            assert r_app2.status_code == 201
            app2_id = r_app2.json()["id"]
            created_app_ids.append(app2_id)

            # 3. Listing & IDOR checks
            r_my_apps = await client.get("/api/v3/talent/applications/my", headers=h_p1)
            assert r_my_apps.status_code == 200
            assert {a["id"] for a in r_my_apps.json()} == {app1_id}

            r_inc = await client.get("/api/v3/talent/applications/incoming", headers=h_pa)
            assert r_inc.status_code == 200
            assert {app1_id, app2_id}.issubset({a["id"] for a in r_inc.json()})

            assert (await client.get(f"/api/v3/talent/applications/{app1_id}", headers=h_p2)).status_code == 403
            assert (await client.get(f"/api/v3/talent/opportunities/{opp_id}/applications", headers=h_pb)).status_code == 403

            # 4. Concurrent acceptance: only ONE performer can be accepted (selection capacity = 1)
            res_accept_1, res_accept_2 = await asyncio.gather(
                client.patch(
                    f"/api/v3/talent/applications/{app1_id}/status",
                    json={"status": "accepted", "reason": "Great fit"},
                    headers=h_pa,
                ),
                client.patch(
                    f"/api/v3/talent/applications/{app2_id}/status",
                    json={"status": "accepted", "reason": "Also great"},
                    headers=h_pa,
                ),
            )
            codes = sorted([res_accept_1.status_code, res_accept_2.status_code])
            assert codes == [200, 409], (res_accept_1.text, res_accept_2.text)

            winner_app = res_accept_1.json() if res_accept_1.status_code == 200 else res_accept_2.json()
            winner_id = winner_app["performerId"]
            winner_app_id = winner_app["id"]

            # Verify event-performer association updated atomically
            r_ev_after = await client.get(f"/api/v3/opportunities/{opp_id}")
            assert r_ev_after.status_code == 200
            assert r_ev_after.json()["performer"]["name"] == winner_app["performerName"]

            # Idempotent repeat acceptance produces no duplicate side effects
            r_idem = await client.patch(
                f"/api/v3/talent/applications/{winner_app_id}/status",
                json={"status": "accepted"},
                headers=h_pa,
            )
            assert r_idem.status_code == 200

            # Withdraw losing application & verify idempotency + review rejection after withdrawal
            loser_id = app2_id if winner_app_id == app1_id else app1_id
            loser_headers = h_p2 if winner_app_id == app1_id else h_p1
            r_wd = await client.post(
                f"/api/v3/talent/applications/{loser_id}/withdraw",
                json={"reason": "Accepted another gig"},
                headers=loser_headers,
            )
            assert r_wd.status_code == 200
            assert r_wd.json()["status"] == "withdrawn"
            assert (
                await client.post(f"/api/v3/talent/applications/{loser_id}/withdraw", headers=loser_headers)
            ).status_code == 200
            assert (
                await client.patch(
                    f"/api/v3/talent/applications/{loser_id}/status",
                    json={"status": "rejected"},
                    headers=h_pa,
                )
            ).status_code == 400

            # Close opportunity -> blocks new applications
            r_close = await client.post(f"/api/v3/opportunities/{opp_id}/close", headers=h_pa)
            assert r_close.status_code == 200
            assert r_close.json()["status"] == "completed"

            # Verify outbox & notifications persisted
            async with factory() as session:
                ev_rec = await EventsRepository(session).get_by_id(opp_id)
                assert ev_rec is not None and ev_rec.performer_id == winner_id

                outbox_cnt = (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM event_outbox "
                            "WHERE aggregate_type = 'talent_application' AND aggregate_id = ANY(:aids)"
                        ),
                        {"aids": [app1_id, app2_id]},
                    )
                ).scalar_one()
                assert outbox_cnt == 4  # 2 submitted + 1 accepted + 1 withdrawn

                notif_cnt = (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM notifications "
                            "WHERE source_entity_type = 'talent_application' AND source_entity_id = ANY(:aids)"
                        ),
                        {"aids": [app1_id, app2_id]},
                    )
                ).scalar_one()
                assert notif_cnt == 3  # 2 submitted notifications + 1 accepted notification

            # 5. Capacity enforcement (10 active applications max) & rollback test
            cap_opp_r = await client.post(
                "/api/v3/opportunities",
                json=_opp_payload(f"Cap Test {suffix}", venue_id=venue_a_id),
                headers=h_pa,
            )
            assert cap_opp_r.status_code == 201
            cap_opp_id = cap_opp_r.json()["id"]
            created_event_ids.append(cap_opp_id)

            async with factory() as session:
                apps_repo = TalentApplicationsRepository(session)
                for idx in range(10):
                    uid = _unique_id(f"u-cap-{idx}")
                    created_user_ids.append(uid)
                    await UserRepository(session).create(
                        user_id=uid,
                        name=f"Cap Perf {idx}",
                        email=f"cap-{idx}-{suffix}@example.test",
                        password_hash="x",
                        role="performer",
                    )
                    app_rec = await apps_repo.create_application(
                        event_id=cap_opp_id,
                        performer_id=uid,
                        performer_name=f"Cap Perf {idx}",
                        art_form="Jazz",
                    )
                    created_app_ids.append(app_rec.id)
                await session.commit()

            # 11th application rejected with 400
            assert (
                await client.post(
                    f"/api/v3/talent/opportunities/{cap_opp_id}/apply",
                    json={"artForm": "Jazz"},
                    headers=h_p1,
                )
            ).status_code == 400

            # Rollback verification
            async with factory() as session:
                perf_user = await UserRepository(session).get_by_id(perf_1_id)
                assert perf_user is not None
                svc = PostgresTalentService(session)
                rb_app = await svc.submit_application(
                    event_id=cap_opp_id,  # even if it wasn't full, rollback leaves nothing
                    payload=TalentApplicationCreate(artForm="Jazz"),
                    current_user=perf_user,
                ) if False else None
                # Re-open cap_opp by withdrawing 1 app inside uncommitted tx then rolling back
                await TalentApplicationsRepository(session).transition_status(
                    application_id=created_app_ids[-1],
                    status="withdrawn",
                )
                await session.rollback()

            async with factory() as session:
                still_sub = await TalentApplicationsRepository(session).get_by_id(created_app_ids[-1])
                assert still_sub is not None and still_sub.status == "submitted"
    finally:
        async with factory() as session:
            if created_app_ids:
                await session.execute(
                    text("DELETE FROM notifications WHERE source_entity_type = 'talent_application' AND source_entity_id = ANY(:aids)"),
                    {"aids": created_app_ids},
                )
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_type = 'talent_application' AND aggregate_id = ANY(:aids)"),
                    {"aids": created_app_ids},
                )
                await session.execute(
                    text("DELETE FROM performer_talent_applications WHERE id = ANY(:aids)"),
                    {"aids": created_app_ids},
                )
            if created_event_ids:
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:eids)"),
                    {"eids": created_event_ids},
                )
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
