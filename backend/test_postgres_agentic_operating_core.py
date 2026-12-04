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
from app.repositories import CausesRepository, PerformerProfilesRepository, StageVenuesRepository
from app.repositories.agentic import AgenticRepository
from app.routers.v3_agentic import router as v3_agentic_router
from app.routers.v3_auth import router as v3_auth_router
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v3_auth_router)
    app.include_router(v3_agentic_router)
    return app


def test_main_app_registers_v3_agentic_routes_and_fails_closed(monkeypatch) -> None:
    paths = main_app.openapi()["paths"]
    for p in (
        "/api/v3/agentic/tasks",
        "/api/v3/agentic/tasks/{task_id}",
        "/api/v3/agentic/tasks/{task_id}/steps",
        "/api/v3/agentic/tasks/{task_id}/activity",
        "/api/v3/agentic/tasks/{task_id}/pause",
        "/api/v3/agentic/tasks/{task_id}/resume",
        "/api/v3/agentic/tasks/{task_id}/cancel",
        "/api/v3/agentic/approvals",
        "/api/v3/agentic/approvals/{approval_id}/decision",
        "/api/v3/agentic/policies",
        "/api/v3/agentic/policies/{policy_id}",
    ):
        assert p in paths

    monkeypatch.setattr(pg, "_session_factory", None)
    client = TestClient(_build_app())
    headers = {"Authorization": "Bearer test-token"}
    assert client.post("/api/v3/agentic/tasks", json={"objective": "Plan concert"}, headers=headers).status_code == 503
    assert client.get("/api/v3/agentic/tasks", headers=headers).status_code == 503
    assert client.get("/api/v3/agentic/policies", headers=headers).status_code == 503


@pytest.mark.asyncio
async def test_live_agentic_chennai_fundraising_scenario_policies_approvals_and_retry(monkeypatch) -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:10]
    venue_id = _unique_id("ven-ag")
    cause_id = _unique_id("cause-ag")
    profile_id = _unique_id("prof-ag")
    created_user_ids: list[str] = []
    created_venue_ids: list[str] = []
    created_cause_ids: list[str] = []
    created_profile_ids: list[str] = []

    try:
        app = _build_app()
        transport = httpx.ASGITransport(app=app)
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

            org_tok, org_id = await _reg("Org A", f"orga-{suffix}@example.test", "organiser")
            other_tok, _ = await _reg("Other", f"other-{suffix}@example.test", "organiser")
            h_org = {"Authorization": f"Bearer {org_tok}"}
            h_other = {"Authorization": f"Bearer {other_tok}"}

            # Seed Chennai venue, verified child-welfare cause, and performer profile
            async with factory() as session:
                await StageVenuesRepository(session).create_venue(
                    venue_id=venue_id,
                    name=f"Mylapore Acoustic Hall {suffix}",
                    venue_type="Acoustic Hall",
                    address="12 Luz Church Rd",
                    neighborhood="Mylapore",
                    city="Chennai",
                    seated_capacity=120,
                    standing_capacity=160,
                    formatted_capacity="120",
                    suitable_categories=["Music", "Carnatic"],
                    amenities=["Acoustic Shell"],
                    host_name="Priya",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="/avatars/priya.svg",
                    provider_id=org_id,
                )
                created_venue_ids.append(venue_id)

                await CausesRepository(session).create_cause(
                    cause_id=cause_id,
                    title=f"Chennai Child Welfare Fund {suffix}",
                    tagline="Supporting child welfare and music education",
                    description="Verified child welfare cause in Chennai.",
                    target_amount=Decimal("100000.00"),
                    organizer_name="Child Welfare Trust",
                    organizer_type="NGO",
                    focus_area="Child Welfare",
                    image_url="/avatars/delta-melody.svg",
                    organizer_id=org_id,
                    organizer_verified=True,
                )
                created_cause_ids.append(cause_id)

                await PerformerProfilesRepository(session).create_profile(
                    profile_id=profile_id,
                    user_id=org_id,
                    name=f"Ensemble {suffix}",
                    handle=f"@ens_{suffix}",
                    avatar_url="/avatars/aarav.svg",
                    bio="Carnatic acoustic ensemble",
                    art_form="Music",
                    sub_genre="Carnatic",
                    verified=True,
                )
                created_profile_ids.append(profile_id)
                await session.commit()

            # 1. Auth guard
            assert (await client.post("/api/v3/agentic/tasks", json={"objective": "Plan event"})).status_code == 401

            # 2. Execute Part G scenario
            scenario_obj = (
                "Plan a fundraising event in Chennai for a verified child welfare cause. "
                "Find suitable performers and venues, research civic permissions, create a "
                "preparation checklist, identify important deadlines and prepare reminders."
            )
            scenario_inst = "Do not contact anyone or submit any application without my approval."
            idem = _unique_id("ag-idem")

            r_create = await client.post(
                "/api/v3/agentic/tasks",
                json={
                    "objective": scenario_obj,
                    "instructions": scenario_inst,
                    "idempotencyKey": idem,
                    "runAsync": False,
                },
                headers=h_org,
            )
            assert r_create.status_code == 201, r_create.text
            detail = r_create.json()
            task = detail["task"]
            task_id = task["id"]
            assert task["status"] == "AWAITING_APPROVAL", (task["error_message"], [(s["title"], s["status"], s["error_message"]) for s in detail["steps"]])

            # Idempotent re-submission returns the exact same task
            r_idem = await client.post(
                "/api/v3/agentic/tasks",
                json={"objective": scenario_obj, "idempotencyKey": idem, "runAsync": False},
                headers=h_org,
            )
            assert r_idem.status_code == 201
            assert r_idem.json()["task"]["id"] == task_id

            # Ownership isolation: other user cannot inspect/pause/decide
            assert (await client.get(f"/api/v3/agentic/tasks/{task_id}", headers=h_other)).status_code == 403
            assert (await client.post(f"/api/v3/agentic/tasks/{task_id}/pause", headers=h_other)).status_code == 403

            # Verify specialist steps executed & reminders created in PostgreSQL
            steps = detail["steps"]
            agents_used = {s["specialist_agent"] for s in steps}
            assert {"stage_match", "civic_assist", "impact_flow", "stage_orchestrator"}.issubset(agents_used)

            stage_step = next(s for s in steps if s["specialist_agent"] == "stage_match")
            assert stage_step["status"] == "COMPLETED"
            assert any(v["id"] == venue_id for v in stage_step["output_payload"]["venues"])

            civic_step = next(s for s in steps if s["tool_name"] == "civic_research_and_checklist")
            assert civic_step["status"] == "COMPLETED"
            assert "checklist" in civic_step["output_payload"]

            impact_step = next(s for s in steps if s["specialist_agent"] == "impact_flow")
            assert impact_step["status"] == "COMPLETED"
            assert any(c["id"] == cause_id for c in impact_step["output_payload"]["verified_causes"])

            rem_step = next(s for s in steps if s["tool_name"] == "pg_schedule_reminders")
            assert rem_step["status"] == "COMPLETED"
            assert rem_step["output_payload"]["reminders_created"] == 3

            # External outreach step is gated in AWAITING_APPROVAL
            assert len(detail["approvals"]) == 1
            approval_id = detail["approvals"][0]["id"]
            assert detail["approvals"][0]["status"] == "PENDING"
            assert (
                await client.post(
                    f"/api/v3/agentic/approvals/{approval_id}/decision",
                    json={"approved": True},
                    headers=h_other,
                )
            ).status_code == 403

            # 3. Approve external outreach draft -> task completes cleanly
            r_decide = await client.post(
                f"/api/v3/agentic/approvals/{approval_id}/decision",
                json={"approved": True, "decisionNote": "Reviewed and approved draft."},
                headers=h_org,
            )
            assert r_decide.status_code == 200, r_decide.text
            assert r_decide.json()["approval"]["status"] == "APPROVED"
            assert r_decide.json()["task"]["status"] == "COMPLETED"

            # Invalid lifecycle transition: COMPLETED -> PAUSED returns 400
            assert (await client.post(f"/api/v3/agentic/tasks/{task_id}/pause", headers=h_org)).status_code == 400

            # 4. Policy management & rejection flow
            r_pols = await client.get("/api/v3/agentic/policies", headers=h_org)
            assert r_pols.status_code == 200 and len(r_pols.json()) >= 7
            pol_id = r_pols.json()[0]["id"]
            r_pol_upd = await client.patch(
                f"/api/v3/agentic/policies/{pol_id}",
                json={"enabled": False},
                headers=h_org,
            )
            assert r_pol_upd.status_code == 200 and r_pol_upd.json()["enabled"] is False
            await client.patch(f"/api/v3/agentic/policies/{pol_id}", json={"enabled": True}, headers=h_org)

            # Rejection skips external outreach and still completes task
            r_rej_task = await client.post(
                "/api/v3/agentic/tasks",
                json={"objective": scenario_obj, "instructions": scenario_inst, "runAsync": False},
                headers=h_org,
            )
            assert r_rej_task.status_code == 201
            rej_app_id = r_rej_task.json()["approvals"][0]["id"]
            r_rej_dec = await client.post(
                f"/api/v3/agentic/approvals/{rej_app_id}/decision",
                json={"approved": False, "decisionNote": "Keep internal only."},
                headers=h_org,
            )
            assert r_rej_dec.status_code == 200
            assert r_rej_dec.json()["approval"]["status"] == "REJECTED"
            assert r_rej_dec.json()["task"]["status"] == "COMPLETED"

            # 5. Pause / Resume / Cancel + Retry/Failure behavior
            r_plan_only = await client.post(
                "/api/v3/agentic/tasks",
                json={"objective": "Discover venues in Chennai", "runAsync": True},
                headers=h_org,
            )
            assert r_plan_only.status_code == 201
            p_task_id = r_plan_only.json()["task"]["id"]
            assert (await client.post(f"/api/v3/agentic/tasks/{p_task_id}/cancel", headers=h_org)).status_code == 200

            # Failure & retry test via mocked tool exception
            async def _boom(*args, **kwargs):
                raise RuntimeError("Simulated specialist timeout")

            monkeypatch.setattr(AgenticOrchestratorService, "_execute_step_tool", _boom)
            r_fail = await client.post(
                "/api/v3/agentic/tasks",
                json={"objective": "Discover venues in Chennai", "runAsync": False},
                headers=h_org,
            )
            assert r_fail.status_code == 201
            assert r_fail.json()["task"]["status"] == "FAILED"
            assert any(st["retry_count"] >= 2 for st in r_fail.json()["steps"])
    finally:
        async with factory() as session:
            if created_user_ids:
                await session.execute(
                    text("DELETE FROM user_reminders WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM notifications WHERE recipient_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM event_outbox WHERE aggregate_type = 'agentic_task' AND aggregate_id IN (SELECT id FROM agentic_tasks WHERE user_id = ANY(:uids))"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM agentic_tasks WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            if created_profile_ids:
                await session.execute(
                    text("DELETE FROM performer_profiles WHERE id = ANY(:pids)"),
                    {"pids": created_profile_ids},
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
                    text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                await session.execute(
                    text("DELETE FROM users WHERE id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            await session.commit()
        await pg.dispose_postgres_engine()
