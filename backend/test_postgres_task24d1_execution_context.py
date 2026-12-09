"""PostgreSQL Task 24D.1 tests: Execution Context, Output Validation, Specialist Registration & Repo Integrity."""

from __future__ import annotations

import ast
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict

import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.orchestrator import ORCHESTRATOR_INSTRUCTION, create_stage_orchestrator
from app.repositories.agentic import AgenticRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.schemas.agentic_execution import EXECUTION_CONTRACT_VERSION, validate_step_output
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user_data(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM stage_venues WHERE provider_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


def test_output_validation_contracts_and_legacy_handling() -> None:
    # Valid output -> accepted and stamped
    valid = validate_step_output(
        "pg_discover_performers_and_venues",
        {
            "city": "Chennai",
            "venues_found": 1,
            "venues": [{"id": "v-1", "name": "Kalakshetra Hall", "seated_capacity": 250}],
            "performers_found": 0,
            "performers": [],
        },
    )
    assert valid.valid is True
    assert valid.normalized_output["schema_version"] == EXECUTION_CONTRACT_VERSION

    # Invalid field types -> rejected
    bad_type = validate_step_output(
        "pg_discover_performers_and_venues",
        {
            "city": "Chennai",
            "venues_found": -1,
            "venues": "not-a-list",
            "performers_found": 0,
            "performers": [],
        },
    )
    assert bad_type.valid is False
    assert bad_type.error_message is not None

    # Non-dict malformed output -> rejected safely
    bad_shape = validate_step_output("civic_research_and_checklist", ["malformed"])
    assert bad_shape.valid is False


@pytest.mark.asyncio
async def test_communications_specialist_registered_once_and_no_unrestricted_dispatch() -> None:
    orch = create_stage_orchestrator()
    names = [a.name for a in orch.sub_agents]
    assert names.count("communications") == 1
    assert "communications" in ORCHESTRATOR_INSTRUCTION
    comms_agent = next(a for a in orch.sub_agents if a.name == "communications")
    expected_names = [s.metadata.tool_name for s in COMMUNICATIONS_PG_TOOLS]
    assert [t.name for t in comms_agent.tools] == expected_names
    # No unrestricted email dispatch tool is registered; draft tool requires confirmation
    assert all("send" not in t.name for t in comms_agent.tools)
    draft_tool = next(t for t in comms_agent.tools if t.name == "pg_prepare_message_draft")
    assert getattr(draft_tool, "_require_confirmation", False) is True
    # Invoking without an authenticated ctx_provider must fail closed
    with pytest.raises(PermissionError):
        await draft_tool.func(
            recipient_type="venue",
            recipient_name="Test Host",
            recipient_email="host@example.com",
            subject="Test Subject",
            body_text="Test body text.",
        )


def test_agentic_repository_has_no_duplicate_lease_methods() -> None:
    repo_path = Path(__file__).resolve().parent / "app" / "repositories" / "agentic.py"
    tree = ast.parse(repo_path.read_text(encoding="utf-8"))
    repo_cls = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AgenticRepository"
    )
    method_names = [
        n.name for n in repo_cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for m in ("claim_runnable_task", "renew_lease", "release_lease", "reclaim_expired_leases"):
        assert method_names.count(m) == 1, f"Expected 1 definition of {m}, found {method_names.count(m)}"


@pytest.mark.asyncio
async def test_live_context_propagation_isolation_recovery_and_validation(monkeypatch) -> None:
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 24D.1 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_a = f"usr-24d1a-{uuid.uuid4().hex[:8]}"
    uid_b = f"usr-24d1b-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users = UserRepository(session)
            user_a = await users.create(
                user_id=uid_a,
                name="Organiser A",
                email=f"{uid_a}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_a,
            )
            await users.create(
                user_id=uid_b,
                name="Organiser B",
                email=f"{uid_b}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_b,
            )

            # Create a real published venue in Chennai so StageMatch discovers it
            venues_repo = StageVenuesRepository(session)
            venue = await venues_repo.create_venue(
                provider_id=uid_a,
                name="Narada Gana Sabha Main Hall",
                venue_type="Acoustic Hall",
                city="Chennai",
                neighborhood="Alwarpet",
                address="314 TTK Road, Alwarpet, Chennai",
                seated_capacity=320,
                standing_capacity=400,
                formatted_capacity="320 Seated / 400 Standing",
                suitable_categories=["Music", "Carnatic"],
                amenities=["Acoustic Panels", "Green Room"],
                host_name="Organiser A",
                host_role="Venue Host",
                host_policy="Standard acoustic curfew 10 PM",
                image_url="https://example.org/venue.jpg",
                is_published=True,
                availability_status="open_slots",
            )

            repo = AgenticRepository(session)
            # 1. Task for User A with Step 1 (discover) -> Step 2 (civic) -> Step 3 (comms drafts)
            task_a = await repo.create_task(
                user_id=uid_a,
                title="24D1 Context Test",
                objective="Plan fundraising concert in Chennai",
            )
            task_a = await repo.transition_task(task_id=task_a.id, new_status="PLANNING")
            s1 = await repo.create_step(
                task_id=task_a.id,
                step_order=1,
                title="Discover Venues",
                description="StageMatch",
                specialist_agent="stage_match",
                action_category="discovery_read",
                tool_name="pg_discover_performers_and_venues",
                status="READY",
                input_payload={"city": "Chennai", "expected_attendance": 250},
            )
            s2 = await repo.create_step(
                task_id=task_a.id,
                step_order=2,
                title="Civic Checklist",
                description="CivicAssist",
                specialist_agent="civic_assist",
                action_category="compliance_research",
                tool_name="civic_research_and_checklist",
                depends_on_step_ids=[s1.id],
                status="PENDING",
                input_payload={"city": "Chennai"},
            )
            s_failed = await repo.create_step(
                task_id=task_a.id,
                step_order=3,
                title="Failed Optional Step",
                description="Failed step",
                specialist_agent="impact_flow",
                action_category="impact_analysis",
                tool_name="pg_evaluate_causes_and_allocation",
                status="FAILED",
            )
            await repo.update_step(
                step_id=s_failed.id,
                status="FAILED",
                output_payload={"verified_causes": [{"title": "UNTRUSTED_FAILED_CAUSE"}]},
            )
            s_malformed = await repo.create_step(
                task_id=task_a.id,
                step_order=4,
                title="Legacy Malformed Step",
                description="Malformed output",
                specialist_agent="local_operator",
                action_category="discovery_read",
                tool_name="ucg_inspect_workspace",
                status="COMPLETED",
            )
            await repo.update_step(
                step_id=s_malformed.id,
                status="COMPLETED",
                output_payload={"bad": "missing_device_status"},
            )
            s3 = await repo.create_step(
                task_id=task_a.id,
                step_order=5,
                title="Prepare Comms",
                description="Communications",
                specialist_agent="communications",
                action_category="contact_discovery",
                tool_name="pg_prepare_communications_drafts",
                depends_on_step_ids=[s1.id, s2.id, s_failed.id, s_malformed.id],
                status="PENDING",
                input_payload={"city": "Chennai"},
            )
            task_a = await repo.transition_task(task_id=task_a.id, new_status="READY")

            # Also create a task for User B to verify cross-user isolation
            task_b = await repo.create_task(
                user_id=uid_b,
                title="User B Task",
                objective="Plan in Mumbai",
            )
            s_b = await repo.create_step(
                task_id=task_b.id,
                step_order=1,
                title="User B Step",
                description="Other user",
                specialist_agent="stage_match",
                action_category="discovery_read",
                tool_name="pg_discover_performers_and_venues",
                status="COMPLETED",
            )
            await repo.update_step(
                step_id=s_b.id,
                status="COMPLETED",
                output_payload={
                    "city": "Mumbai",
                    "venues_found": 1,
                    "venues": [{"id": "vb-1", "name": "USER_B_SECRET_VENUE", "seated_capacity": 999}],
                    "performers_found": 0,
                    "performers": [],
                },
            )
            await session.commit()

            # Execute s1 & s2 via orchestrator
            orch = AgenticOrchestratorService(session)
            s1_out = await orch._execute_step_tool(task=task_a, step=s1, steps_so_far=[s1])
            await repo.update_step(step_id=s1.id, status="COMPLETED", output_payload=s1_out)
            await session.commit()

        # Simulate worker recovery with a BRAND NEW session & orchestrator instance
        async with factory() as recovery_session:
            orch2 = AgenticOrchestratorService(recovery_session)
            repo2 = AgenticRepository(recovery_session)
            task_a_rec = await repo2.get_task(task_a.id)
            assert task_a_rec is not None
            s2_rec = await repo2.get_step(s2.id)
            assert s2_rec is not None

            ctx_s2 = await orch2._build_step_execution_context(task=task_a_rec, step=s2_rec)
            assert ctx_s2.selected_venue_id == venue.id
            assert ctx_s2.selected_venue_name == "Narada Gana Sabha Main Hall"
            assert ctx_s2.selected_venue_capacity == 320
            assert "USER_B_SECRET_VENUE" not in str(ctx_s2.model_dump())

            # Execute s2 with recovered context -> must NOT use "Selected Chennai Venue"
            s2_out = await orch2._execute_step_tool(
                task=task_a_rec, step=s2_rec, steps_so_far=[], upstream_context=ctx_s2
            )
            assert s2_out["resolved_venue_name"] == "Narada Gana Sabha Main Hall"
            assert s2_out["resolved_expected_audience"] == 320
            assert s2_out["checklist"]["venue_name"] == "Narada Gana Sabha Main Hall"
            await repo2.update_step(step_id=s2.id, status="COMPLETED", output_payload=s2_out)

            # Build context for s3: s1 + s2 included, s_failed + s_malformed excluded!
            s3_rec = await repo2.get_step(s3.id)
            assert s3_rec is not None
            ctx_s3 = await orch2._build_step_execution_context(task=task_a_rec, step=s3_rec)
            included_ids = {u.step_id for u in ctx_s3.upstream_steps}
            assert s1.id in included_ids and s2.id in included_ids
            assert s_failed.id in ctx_s3.excluded_dependency_ids
            assert s_malformed.id in ctx_s3.excluded_dependency_ids
            assert "UNTRUSTED_FAILED_CAUSE" not in ctx_s3.verified_cause_titles
            assert ctx_s3.civic_case_id == s2_out["civic_case_id"]

            # Missing upstream values test: step with no upstream dependencies
            s_no_deps = await repo2.create_step(
                task_id=task_a.id,
                step_order=6,
                title="No Upstream",
                description="Missing context",
                specialist_agent="civic_assist",
                action_category="compliance_research",
                tool_name="civic_research_and_checklist",
                depends_on_step_ids=[],
                status="READY",
                input_payload={"city": "Chennai"},
            )
            no_dep_out = await orch2._execute_step_tool(task=task_a_rec, step=s_no_deps, steps_so_far=[])
            assert no_dep_out["resolved_venue_name"] is None
            assert "selected_venue_name" in no_dep_out["missing_upstream_fields"]
            assert "expected_attendance" in no_dep_out["missing_upstream_fields"]
            assert "Selected Chennai Venue" not in no_dep_out["checklist"]["venue_name"]

            # Cross-user isolation check: even if s_b.id were injected into depends_on_step_ids
            s_cross = await repo2.create_step(
                task_id=task_a.id,
                step_order=7,
                title="Cross User Probe",
                description="Should ignore user B",
                specialist_agent="civic_assist",
                action_category="compliance_research",
                tool_name="civic_research_and_checklist",
                depends_on_step_ids=[s_b.id],
                status="READY",
                input_payload={"city": "Chennai"},
            )
            ctx_cross = await orch2._build_step_execution_context(task=task_a_rec, step=s_cross)
            assert ctx_cross.upstream_steps == []
            assert ctx_cross.selected_venue_name is None
            await recovery_session.commit()
    finally:
        await _cleanup_user_data(uid_a)
        await _cleanup_user_data(uid_b)
        await pg_mod.dispose_postgres_engine()
