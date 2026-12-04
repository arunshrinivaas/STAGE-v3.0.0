"""PostgreSQL + ADK Durability, Lease Recovery, Concurrency, and Policy Acceptance Tests (Task 21A.1)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path
from typing import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.main import app
from app.repositories.agentic import AgenticRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import (
    AgenticOrchestratorService,
    PgAgenticWorker,
)
from app.services.pg_agentic_policy import PolicyEngineService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user_agentic_data(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.commit()


class _FakeAdkEvent:
    def __init__(self, author: str, *, text_val: str | None = None, transfer_to: str | None = None) -> None:
        self.author = author
        parts = []
        if transfer_to:
            class _FC:
                def __init__(self, target: str) -> None:
                    self.name = "transfer_to_agent"
                    self.args = {"agent_name": target}

            class _PartFC:
                def __init__(self, target: str) -> None:
                    self.function_call = _FC(target)
                    self.text = None

            parts.append(_PartFC(transfer_to))
        if text_val is not None:
            class _PartText:
                def __init__(self, txt: str) -> None:
                    self.function_call = None
                    self.text = txt

            parts.append(_PartText(text_val))

        class _Content:
            def __init__(self, p: list) -> None:
                self.parts = p

        self.content = _Content(parts)


class _ScriptedAdkRunner:
    """Exercises the real ADK event-streaming + InMemorySessionService contract."""

    async def run_async(
        self, *, user_id: str, session_id: str, new_message: object
    ) -> AsyncGenerator[_FakeAdkEvent, None]:
        yield _FakeAdkEvent("stage_orchestrator", transfer_to="stage_match")
        yield _FakeAdkEvent("stage_match", text_val="Identified Chennai acoustic venues and performers.")
        yield _FakeAdkEvent("stage_orchestrator", transfer_to="civic_assist")
        yield _FakeAdkEvent("civic_assist", text_val="Prepared Chennai sound curfew & permission checklist.")
        plan_json = json.dumps(
            [
                {
                    "key": "discover",
                    "title": "Discover performers & venues in Chennai",
                    "description": "StageMatch discovery",
                    "specialist_agent": "stage_match",
                    "action_category": "discovery_read",
                    "tool_name": "pg_discover_performers_and_venues",
                    "depends_on_keys": [],
                    "input_payload": {"city": "Chennai"},
                },
                {
                    "key": "civic",
                    "title": "Research civic permissions & preparation checklist",
                    "description": "CivicAssist compliance",
                    "specialist_agent": "civic_assist",
                    "action_category": "compliance_research",
                    "tool_name": "civic_research_and_checklist",
                    "depends_on_keys": ["discover"],
                    "input_payload": {"city": "Chennai"},
                },
                {
                    "key": "outreach",
                    "title": "Prepare external outreach & official submission packets",
                    "description": "Gated outreach packet",
                    "specialist_agent": "civic_assist",
                    "action_category": "external_communication",
                    "tool_name": "draft_outreach_and_submissions",
                    "depends_on_keys": ["civic"],
                    "input_payload": {"city": "Chennai"},
                },
            ]
        )
        yield _FakeAdkEvent("stage_orchestrator", text_val=f"```json\n{plan_json}\n```")


@pytest.mark.asyncio
async def test_adk_runner_delegation_and_fallback_distinction(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL durability tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    test_uid = f"usr-adk-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.create(
                user_id=test_uid,
                name="ADK Test Organiser",
                email=f"{test_uid}@example.com",
                password_hash="not-a-real-login-hash",
                role="organiser",
                username=test_uid,
            )

            # 1. With ADK Runner factory -> adk_gemini_live + real delegation audit trail
            from google.adk.sessions import InMemorySessionService

            def _runner_factory():
                return _ScriptedAdkRunner(), InMemorySessionService(), "stage_test"

            svc = AgenticOrchestratorService(session, adk_runner_factory=_runner_factory)
            task, steps = await svc.create_and_plan_task(
                current_user=user,
                objective="Plan a fundraising event in Chennai for a verified child welfare cause.",
                instructions="Do not contact anyone without approval.",
            )
            assert task.execution_mode == "adk_gemini_live"
            assert len(steps) == 3

            logs = await svc.repo.list_audit_logs(task.id)
            event_types = [l.event_type for l in logs]
            assert "adk.transfer_to_agent" in event_types
            assert "adk.specialist_delegation" in event_types
            assert "adk.plan_synthesized" in event_types

            # Run cycle: must execute discover + civic and gate outreach on approval
            task = await svc.run_task_cycle(task_id=task.id)
            assert task.status == "AWAITING_APPROVAL"

            # 2. Without GEMINI_API_KEY and without runner_factory -> explicit deterministic fallback
            svc_det = AgenticOrchestratorService(session)
            task2, _ = await svc_det.create_and_plan_task(
                current_user=user,
                objective="Plan a fundraising event in Chennai for child welfare.",
                instructions="Do not submit without approval.",
            )
            assert task2.execution_mode == "deterministic_adk_tools"
            logs2 = await svc_det.repo.list_audit_logs(task2.id)
            assert any(l.event_type == "adk.fallback" for l in logs2)
            await session.commit()
    finally:
        await _cleanup_user_agentic_data(test_uid)
        async with factory() as session:
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": test_uid})
            await session.commit()
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_durable_lease_expiry_crash_recovery_and_concurrency(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL durability tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    test_uid = f"usr-lease-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=test_uid,
                name="Lease Test User",
                email=f"{test_uid}@example.com",
                password_hash="not-a-real-login-hash",
                role="organiser",
                username=test_uid,
            )
            svc = AgenticOrchestratorService(session)
            task, steps = await svc.create_and_plan_task(
                current_user=user,
                objective="Find venues in Chennai and create preparation reminders.",
                instructions="Do not contact anyone without approval.",
            )
            # Simulate crashed worker mid-execution:
            # Step 1 already COMPLETED, Step 2 stuck in RUNNING with expired lease
            await svc.repo.transition_task(task_id=task.id, new_status="RUNNING")
            await svc.repo.update_step(
                step_id=steps[0].id,
                status="COMPLETED",
                output_payload={"already_completed": True, "venues_found": 2},
            )
            await svc.repo.update_step(step_id=steps[1].id, status="RUNNING")
            await session.execute(
                text(
                    """
                    UPDATE agentic_tasks
                    SET locked_by = 'crashed-worker-dead',
                        lease_expires_at = NOW() - INTERVAL '15 seconds'
                    WHERE id = :tid
                    """
                ),
                {"tid": task.id},
            )
            await session.commit()

        # Run startup lease recovery + 3 concurrent workers racing to claim the recovered task
        worker = PgAgenticWorker(worker_id="recovery-worker-1", lease_seconds=30)
        reclaimed_count = await worker.recover_abandoned_tasks()
        assert reclaimed_count >= 1

        results = await asyncio.gather(
            worker.process_once(worker_id="concurrent-w1", task_id=task.id),
            worker.process_once(worker_id="concurrent-w2", task_id=task.id),
            worker.process_once(worker_id="concurrent-w3", task_id=task.id),
        )
        claimed_results = [r for r in results if r is not None]
        assert len(claimed_results) == 1, f"Expected exactly 1 worker claim, got {results}"

        async with factory() as session:
            repo = AgenticRepository(session)
            recovered_task = await repo.get_task(task.id)
            assert recovered_task is not None
            assert recovered_task.locked_by is None
            assert recovered_task.status == "AWAITING_APPROVAL"

            final_steps = await repo.list_steps(task.id)
            # Step 1 must retain its original output_payload (never duplicated)
            assert final_steps[0].output_payload == {"already_completed": True, "venues_found": 2}
            assert final_steps[0].status == "COMPLETED"
            assert final_steps[1].status == "COMPLETED"
            assert final_steps[2].status == "AWAITING_APPROVAL"

            logs = await repo.list_audit_logs(task.id)
            ev_types = [l.event_type for l in logs]
            assert "lease.reclaimed" in ev_types
            assert "step.recovered_requeued" in ev_types
    finally:
        await _cleanup_user_agentic_data(test_uid)
        async with factory() as session:
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": test_uid})
            await session.commit()
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_policy_revocation_rejection_and_ownership_isolation(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL durability tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    owner_id = f"usr-own-{uuid.uuid4().hex[:8]}"
    other_id = f"usr-oth-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            owner = await users_repo.create(
                user_id=owner_id,
                name="Policy Owner",
                email=f"{owner_id}@example.com",
                password_hash="not-a-real-login-hash",
                role="organiser",
                username=owner_id,
            )
            other = await users_repo.create(
                user_id=other_id,
                name="Other User",
                email=f"{other_id}@example.com",
                password_hash="not-a-real-login-hash",
                role="organiser",
                username=other_id,
            )
            svc = AgenticOrchestratorService(session)
            task, steps = await svc.create_and_plan_task(
                current_user=owner,
                objective="Plan a fundraising event in Chennai and contact venues.",
                instructions="Require approval before external outreach.",
            )
            task = await svc.run_task_cycle(task_id=task.id)
            assert task.status == "AWAITING_APPROVAL"

            approvals = await svc.repo.list_approvals_for_user(user_id=owner.id, task_id=task.id)
            assert len(approvals) == 1
            approval_id = approvals[0].id

            # Cross-user approval attempt MUST fail with 403
            with pytest.raises(Exception) as exc_info:
                await svc.decide_approval(
                    approval_id=approval_id,
                    approved=True,
                    decision_note="Unauthorized approve",
                    current_user=other,
                )
            assert getattr(exc_info.value, "status_code", None) == 403

            # Policy revocation: change external_communication policy to DENY, then approve -> step MUST be denied
            policies = await PolicyEngineService(session).get_or_create_default_policies(owner.id)
            ext_pol = next(p for p in policies if p.action_category == "external_communication")
            await svc.repo.update_policy(
                policy_id=ext_pol.id,
                user_id=owner.id,
                autonomy_level="DENY",
                requires_approval=False,
                enabled=True,
            )

            _, task_after = await svc.decide_approval(
                approval_id=approval_id,
                approved=True,
                decision_note="Approved by owner after policy revoked",
                current_user=owner,
            )
            steps_after = await svc.repo.list_steps(task.id)
            outreach_step = next(s for s in steps_after if s.action_category == "external_communication")
            assert outreach_step.status == "CANCELLED"
            logs = await svc.repo.list_audit_logs(task.id)
            assert any(l.event_type == "step.denied" for l in logs)
            assert task_after.status == "COMPLETED"
            await session.commit()
    finally:
        await _cleanup_user_agentic_data(owner_id)
        await _cleanup_user_agentic_data(other_id)
        async with factory() as session:
            await session.execute(
                text("DELETE FROM users WHERE id IN (:u1, :u2)"),
                {"u1": owner_id, "u2": other_id},
            )
            await session.commit()
        await pg_mod.dispose_postgres_engine()
