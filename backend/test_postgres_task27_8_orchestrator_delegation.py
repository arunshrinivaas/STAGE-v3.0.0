"""Task 27.8 — Autonomous Orchestrator Delegation & Specialist Reachability Tests."""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.civic_assist.agent import create_civic_assist_agent
from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS
from app.agents.communications.agent import create_communications_agent
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.impact_flow.agent import create_impact_flow_agent
from app.agents.impact_flow.pg_tools import IMPACT_FLOW_PG_TOOLS
from app.agents.local_operator.agent import create_local_operator_agent
from app.agents.local_operator.pg_tools import LOCAL_OPERATOR_PG_TOOLS
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.performer_ops.agent import create_performer_ops_agent
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import TrustedToolContext
from app.agents.provider_ops.agent import create_provider_ops_agent
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.agents.stage_match.agent import create_stage_match_agent
from app.agents.stage_match.pg_tools import STAGE_MATCH_PG_TOOLS
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import (
    _ALLOWED_AGENTS,
    _SPECIALIST_ALLOWED_ROLES,
    AgenticOrchestratorService,
)


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


# ---------------------------------------------------------------------------
# A. Agent Registration & Fail-Closed Defaults
# ---------------------------------------------------------------------------


def test_task27_8_all_seven_specialists_registered_with_pg_tools():
    orch = create_stage_orchestrator()
    names = [sa.name for sa in orch.sub_agents]
    expected_names = [
        "stage_match",
        "civic_assist",
        "impact_flow",
        "local_operator",
        "communications",
        "stage_provider_ops",
        "performer_ops",
    ]
    assert names == expected_names
    assert len(set(names)) == 7

    by_name = {sa.name: sa for sa in orch.sub_agents}
    expected_specs = {
        "stage_match": STAGE_MATCH_PG_TOOLS,
        "civic_assist": CIVIC_ASSIST_PG_TOOLS,
        "impact_flow": IMPACT_FLOW_PG_TOOLS,
        "local_operator": LOCAL_OPERATOR_PG_TOOLS,
        "communications": COMMUNICATIONS_PG_TOOLS,
        "stage_provider_ops": PROVIDER_OPS_PG_TOOLS,
        "performer_ops": PERFORMER_OPS_PG_TOOLS,
    }
    for agent_name, specs in expected_specs.items():
        tools = by_name[agent_name].tools
        assert len(tools) == len(specs)
        assert [t.name for t in tools] == [s.metadata.tool_name for s in specs]


@pytest.mark.asyncio
async def test_task27_8_all_specialists_fail_closed_without_ctx_provider():
    cases = [
        (create_stage_match_agent(), "pg_search_venues", {"city": "Chennai"}),
        (create_civic_assist_agent(), "pg_search_civic_guidance", {"query": "sound curfew"}),
        (create_impact_flow_agent(), "pg_search_verified_causes", {}),
        (create_local_operator_agent(), "pg_list_ucg_adapters", {}),
        (create_communications_agent(), "pg_discover_verified_contacts", {"city": "Chennai"}),
        (create_provider_ops_agent(), "pg_get_venue_operations_profile", {"venue_id": "v-1"}),
        (create_performer_ops_agent(), "pg_get_performer_operations_profile", {}),
    ]
    for agent, tool_name, kwargs in cases:
        tool = next(t for t in agent.tools if t.name == tool_name)
        with pytest.raises(PermissionError):
            await tool.func(**kwargs)


# ---------------------------------------------------------------------------
# B. Planner Selection, Allowlist Validation & Role Restrictions
# ---------------------------------------------------------------------------


def test_task27_8_planner_allowlist_and_role_validation():
    assert {"stage_provider_ops", "performer_ops"}.issubset(_ALLOWED_AGENTS)
    assert "provider" in _SPECIALIST_ALLOWED_ROLES["stage_provider_ops"]
    assert "performer" not in _SPECIALIST_ALLOWED_ROLES["stage_provider_ops"]
    assert "performer" in _SPECIALIST_ALLOWED_ROLES["performer_ops"]
    assert "provider" not in _SPECIALIST_ALLOWED_ROLES["performer_ops"]

    svc = AgenticOrchestratorService.__new__(AgenticOrchestratorService)

    # 1. Unregistered specialist must be rejected, NOT silently rewritten to stage_orchestrator
    bad_agent_json = json.dumps(
        [
            {
                "key": "k1",
                "title": "Bad",
                "description": "Unregistered",
                "specialist_agent": "rogue_agent",
                "action_category": "discovery_read",
                "tool_name": "pg_search_venues",
                "depends_on_keys": [],
                "input_payload": {"city": "Chennai"},
            }
        ]
    )
    assert svc._parse_adk_plan_json(bad_agent_json, objective="Find venue", user_role="organiser") == []

    # 2. Cross-role specialist selection must be rejected for unauthorized roles
    provider_plan = json.dumps(
        [
            {
                "key": "p1",
                "title": "Check venue profile",
                "description": "Read provider venue profile",
                "specialist_agent": "stage_provider_ops",
                "action_category": "discovery_read",
                "tool_name": "pg_get_venue_operations_profile",
                "depends_on_keys": [],
                "input_payload": {"venue_id": "ven-1"},
            }
        ]
    )
    assert svc._parse_adk_plan_json(provider_plan, objective="Venue profile", user_role="performer") == []
    assert len(svc._parse_adk_plan_json(provider_plan, objective="Venue profile", user_role="provider")) == 1

    performer_plan = json.dumps(
        [
            {
                "key": "pf1",
                "title": "Get performer profile",
                "description": "Read performer ops profile",
                "specialist_agent": "performer_ops",
                "action_category": "discovery_read",
                "tool_name": "pg_get_performer_operations_profile",
                "depends_on_keys": [],
                "input_payload": {},
            }
        ]
    )
    assert svc._parse_adk_plan_json(performer_plan, objective="Performer profile", user_role="provider") == []
    assert len(svc._parse_adk_plan_json(performer_plan, objective="Performer profile", user_role="performer")) == 1


# ---------------------------------------------------------------------------
# C & D. End-to-End PostgreSQL ADK Tool Execution, Dispatch & Security
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_task27_8_newly_wired_specialists_and_orchestrator_dispatch(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.8 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_org = f"usr-278-org-{uuid.uuid4().hex[:8]}"
    uid_prov = f"usr-278-prv-{uuid.uuid4().hex[:8]}"
    uid_perf = f"usr-278-prf-{uuid.uuid4().hex[:8]}"
    vid = f"ven-278-{uuid.uuid4().hex[:8]}"
    created_task_ids: list[str] = []

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            org = await users_repo.create(
                user_id=uid_org,
                name="Organiser 27.8",
                email=f"{uid_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_org,
            )
            prov = await users_repo.create(
                user_id=uid_prov,
                name="Provider 27.8",
                email=f"{uid_prov}@example.com",
                password_hash="x",
                role="provider",
                username=uid_prov,
            )
            perf = await users_repo.create(
                user_id=uid_perf,
                name="Performer 27.8",
                email=f"{uid_perf}@example.com",
                password_hash="x",
                role="performer",
                username=uid_perf,
            )

            await StageVenuesRepository(session).create_venue(
                venue_id=vid,
                name="Delegation Concert Hall",
                venue_type="Acoustic Hall",
                address="27.8 Main Rd",
                neighborhood="Central",
                city="Chennai",
                seated_capacity=180,
                standing_capacity=220,
                formatted_capacity="180 seated",
                suitable_categories=["Classical Music"],
                amenities=["PA System"],
                availability_notice="Open",
                host_name="Provider 27.8",
                host_role="Host",
                host_policy="Approval required",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                provider_id=prov.id,
                is_published=True,
                status="published",
            )

            # 1. Execute safe read-only ADK FunctionTools on the 4 newly wired specialists
            orch_org = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=org, task_id=None)
            )
            by_name = {sa.name: sa for sa in orch_org.sub_agents}

            sm_search = next(t for t in by_name["stage_match"].tools if t.name == "pg_search_venues")
            sm_res = await sm_search.func(city="Chennai")
            assert sm_res["success"] is True
            assert any(v["id"] == vid for v in sm_res["data"]["venues"])

            sm_missing = next(t for t in by_name["stage_match"].tools if t.name == "pg_get_venue_details")
            sm_err = await sm_missing.func(venue_id="ven-does-not-exist")
            assert sm_err["success"] is False

            ca_search = next(t for t in by_name["civic_assist"].tools if t.name == "pg_search_civic_guidance")
            ca_res = await ca_search.func(query="sound curfew", city="Chennai")
            assert ca_res["success"] is True

            if_calc = next(t for t in by_name["impact_flow"].tools if t.name == "pg_calculate_proposed_allocation")
            if_res = await if_calc.func(event_model="model_1_commercial", gross_amount="100.00")
            assert if_res["success"] is True, if_res.get("error")
            assert if_res["data"]["cause_share"] == "70.00"
            assert if_res["data"]["performer_share"] == "15.00"
            assert if_res["data"]["venue_share"] == "15.00"

            lo_adapters = next(t for t in by_name["local_operator"].tools if t.name == "pg_list_ucg_adapters")
            lo_res = await lo_adapters.func()
            assert lo_res["success"] is True
            assert len(lo_res["data"]["adapters"]) >= 1

            # 2. Mocked ADK Runner dispatching stage_provider_ops for provider
            class _FakeSessionSvc:
                async def create_session(self, **kwargs):
                    return None

            def _make_runner_factory(plan_payload: list[dict]):
                def _factory():
                    class _FakeRunner:
                        async def run_async(self, **kwargs):
                            yield SimpleNamespace(
                                author="stage_orchestrator",
                                content=SimpleNamespace(
                                    parts=[SimpleNamespace(function_call=None, text=json.dumps(plan_payload))]
                                ),
                            )

                    return _FakeRunner(), _FakeSessionSvc(), "stage_test"

                return _factory

            prov_plan = [
                {
                    "key": "prov_prof",
                    "title": "Read owned venue operations profile",
                    "description": "Dispatch stage_provider_ops tool",
                    "specialist_agent": "stage_provider_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_get_venue_operations_profile",
                    "depends_on_keys": [],
                    "input_payload": {"venue_id": vid},
                }
            ]
            orch_svc_prov = AgenticOrchestratorService(
                session,
                adk_runner_factory=_make_runner_factory(prov_plan),
            )
            task_p, steps_p = await orch_svc_prov.create_and_plan_task(
                current_user=prov,
                objective="Inspect my venue operations profile",
            )
            created_task_ids.append(task_p.id)
            assert steps_p[0].specialist_agent == "stage_provider_ops"
            done_task_p = await orch_svc_prov.run_task_cycle(task_id=task_p.id)
            assert done_task_p.status == "COMPLETED", f"error={done_task_p.error_message}"
            done_steps_p = await orch_svc_prov.repo.list_steps(task_p.id)
            assert done_steps_p[0].output_payload["venue_id"] == vid

            # 3. Mocked ADK Runner dispatching performer_ops (read + approval-gated mutation)
            perf_plan = [
                {
                    "key": "perf_prof",
                    "title": "Read performer ops profile",
                    "description": "Dispatch performer_ops read tool",
                    "specialist_agent": "performer_ops",
                    "action_category": "discovery_read",
                    "tool_name": "pg_get_performer_operations_profile",
                    "depends_on_keys": [],
                    "input_payload": {},
                },
                {
                    "key": "perf_submit",
                    "title": "Submit performer application",
                    "description": "Approval-gated mutation",
                    "specialist_agent": "performer_ops",
                    "action_category": "event_mutation",
                    "tool_name": "pg_submit_performer_application",
                    "depends_on_keys": ["perf_prof"],
                    "input_payload": {"workflow_id": "wf-missing"},
                },
            ]
            orch_svc_perf = AgenticOrchestratorService(
                session,
                adk_runner_factory=_make_runner_factory(perf_plan),
            )
            task_pf, steps_pf = await orch_svc_perf.create_and_plan_task(
                current_user=perf,
                objective="Inspect profile and submit application",
            )
            created_task_ids.append(task_pf.id)
            assert steps_pf[0].specialist_agent == "performer_ops"
            assert steps_pf[1].requires_approval is True
            paused_pf = await orch_svc_perf.run_task_cycle(task_id=task_pf.id)
            assert paused_pf.status == "AWAITING_APPROVAL"
            pf_steps_after = await orch_svc_perf.repo.list_steps(task_pf.id)
            assert pf_steps_after[0].status == "COMPLETED"
            assert pf_steps_after[0].output_payload["user_id"] == perf.id
            assert pf_steps_after[1].status == "AWAITING_APPROVAL"

            # 4. Dispatcher rejects unregistered agent, unauthorized role, and unknown tool
            bad_step = SimpleNamespace(
                id="st-bad",
                step_order=1,
                specialist_agent="unregistered_agent",
                tool_name="pg_search_venues",
                input_payload={"city": "Chennai"},
                depends_on_step_ids=[],
            )
            with pytest.raises(HTTPException):
                await orch_svc_prov._execute_step_tool(task=task_p, step=bad_step, steps_so_far=[])

            unauth_step = SimpleNamespace(
                id="st-unauth",
                step_order=1,
                specialist_agent="performer_ops",
                tool_name="pg_get_performer_operations_profile",
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(PermissionError):
                await orch_svc_prov._execute_step_tool(task=task_p, step=unauth_step, steps_so_far=[])

            unknown_tool_step = SimpleNamespace(
                id="st-unk",
                step_order=1,
                specialist_agent="stage_provider_ops",
                tool_name="nonexistent_tool",
                input_payload={},
                depends_on_step_ids=[],
            )
            with pytest.raises(ValueError):
                await orch_svc_prov._execute_step_tool(task=task_p, step=unknown_tool_step, steps_so_far=[])

            await session.commit()
    finally:
        async with factory() as session:
            for tid in created_task_ids:
                await session.execute(text("DELETE FROM agentic_audit_logs WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_approvals WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_task_steps WHERE task_id = :t"), {"t": tid})
                await session.execute(text("DELETE FROM agentic_tasks WHERE id = :t"), {"t": tid})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id IN (:u1, :u2, :u3)"), {"u1": uid_org, "u2": uid_prov, "u3": uid_perf})
            await session.execute(text("DELETE FROM venue_operations_profiles WHERE venue_id = :v"), {"v": vid})
            await session.execute(text("DELETE FROM performer_operations_profiles WHERE user_id = :u"), {"u": uid_perf})
            await session.execute(text("DELETE FROM stage_venues WHERE id = :v"), {"v": vid})
            for u in (uid_org, uid_prov, uid_perf):
                await session.execute(text("DELETE FROM users WHERE id = :u"), {"u": u})
            await session.commit()
