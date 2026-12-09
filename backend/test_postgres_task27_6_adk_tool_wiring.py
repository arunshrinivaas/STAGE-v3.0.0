"""ADK Specialist Tool Wiring & Runtime Integration Tests (Task 27.6)."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.communications.agent import create_communications_agent
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.performer_ops.agent import create_performer_ops_agent
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import TrustedToolContext
from app.agents.provider_ops.agent import create_provider_ops_agent
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.repositories.agentic import AgenticRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


def test_task27_6_affected_agents_have_non_empty_adk_tools_and_fail_closed_default():
    orch = create_stage_orchestrator()
    by_name = {sa.name: sa for sa in orch.sub_agents}

    assert "stage_provider_ops" in by_name
    assert "performer_ops" in by_name
    assert "communications" in by_name

    prov_agent = by_name["stage_provider_ops"]
    perf_agent = by_name["performer_ops"]
    comm_agent = by_name["communications"]

    assert [t.name for t in prov_agent.tools] == [s.metadata.tool_name for s in PROVIDER_OPS_PG_TOOLS]
    assert [t.name for t in perf_agent.tools] == [s.metadata.tool_name for s in PERFORMER_OPS_PG_TOOLS]
    assert [t.name for t in comm_agent.tools] == [s.metadata.tool_name for s in COMMUNICATIONS_PG_TOOLS]

    # Standalone constructors also wire tools and fail closed when no ctx_provider is given
    standalone_prov = create_provider_ops_agent()
    assert len(standalone_prov.tools) == len(PROVIDER_OPS_PG_TOOLS)
    standalone_perf = create_performer_ops_agent()
    assert len(standalone_perf.tools) == len(PERFORMER_OPS_PG_TOOLS)
    standalone_comm = create_communications_agent()
    assert len(standalone_comm.tools) == len(COMMUNICATIONS_PG_TOOLS)


@pytest.mark.asyncio
async def test_task27_6_fail_closed_without_ctx_provider():
    prov_agent = create_provider_ops_agent()
    read_tool = next(t for t in prov_agent.tools if t.name == "pg_get_venue_operations_profile")
    with pytest.raises(PermissionError):
        await read_tool.func(venue_id="ven-nonexistent")


@pytest.mark.asyncio
async def test_task27_6_orchestrator_context_propagation_isolation_and_approvals(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.6 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_prov1 = f"usr-276-pr1-{uuid.uuid4().hex[:8]}"
    uid_prov2 = f"usr-276-pr2-{uuid.uuid4().hex[:8]}"
    uid_perf = f"usr-276-pf-{uuid.uuid4().hex[:8]}"
    uid_org = f"usr-276-org-{uuid.uuid4().hex[:8]}"
    vid = f"ven-276-{uuid.uuid4().hex[:8]}"

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            prov1 = await users_repo.create(
                user_id=uid_prov1,
                name="Provider 27.6",
                email=f"{uid_prov1}@example.com",
                password_hash="x",
                role="provider",
                username=uid_prov1,
            )
            prov2 = await users_repo.create(
                user_id=uid_prov2,
                name="Other Provider 27.6",
                email=f"{uid_prov2}@example.com",
                password_hash="x",
                role="provider",
                username=uid_prov2,
            )
            perf = await users_repo.create(
                user_id=uid_perf,
                name="Performer 27.6",
                email=f"{uid_perf}@example.com",
                password_hash="x",
                role="performer",
                username=uid_perf,
            )
            org = await users_repo.create(
                user_id=uid_org,
                name="Organiser 27.6",
                email=f"{uid_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_org,
            )

            await StageVenuesRepository(session).create_venue(
                venue_id=vid,
                name="ADK Wired Hall",
                venue_type="Acoustic Hall",
                address="10 ADK Way",
                neighborhood="Central",
                city="Chennai",
                seated_capacity=120,
                standing_capacity=150,
                formatted_capacity="120 seated",
                suitable_categories=["Classical Music"],
                amenities=["PA System"],
                availability_notice="Open",
                host_name="Provider 27.6",
                host_role="Host",
                host_policy="Approval required",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                provider_id=prov1.id,
                is_published=True,
                status="published",
            )

            # 1. Orchestrator wired for prov1 invokes stage_provider_ops read tool
            orch_prov1 = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=prov1, task_id="tsk-276-1")
            )
            prov_agent = next(sa for sa in orch_prov1.sub_agents if sa.name == "stage_provider_ops")
            get_prof_tool = next(t for t in prov_agent.tools if t.name == "pg_get_venue_operations_profile")
            res_ok = await get_prof_tool.func(venue_id=vid)
            assert res_ok["success"] is True
            assert res_ok["data"]["venue_id"] == vid

            # 2. Cross-user isolation via ADK tool fails without fabricating success
            orch_prov2 = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=prov2, task_id="tsk-276-2")
            )
            prov_agent_2 = next(sa for sa in orch_prov2.sub_agents if sa.name == "stage_provider_ops")
            get_prof_tool_2 = next(t for t in prov_agent_2.tools if t.name == "pg_get_venue_operations_profile")
            res_forbidden = await get_prof_tool_2.func(venue_id=vid)
            assert res_forbidden["success"] is False
            assert "403" in str(res_forbidden.get("error", "")) or "Forbidden" in str(res_forbidden.get("error", ""))

            # 3. Performer agent read-only tool & approval-gated mutation tool
            orch_perf = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=perf, task_id="tsk-276-3")
            )
            perf_agent = next(sa for sa in orch_perf.sub_agents if sa.name == "performer_ops")
            perf_prof_tool = next(t for t in perf_agent.tools if t.name == "pg_get_performer_operations_profile")
            perf_res = await perf_prof_tool.func()
            assert perf_res["success"] is True
            assert perf_res["data"]["user_id"] == perf.id

            submit_tool = next(t for t in perf_agent.tools if t.name == "pg_submit_performer_application")
            submit_fail = await submit_tool.func(workflow_id="wf-missing", approval_id=None)
            assert submit_fail["success"] is False

            # 4. Communications agent read-only & approval-gated draft tools + role enforcement
            comm_denied = next(sa for sa in orch_prov1.sub_agents if sa.name == "communications")
            disc_denied = next(t for t in comm_denied.tools if t.name == "pg_discover_verified_contacts")
            denied_res = await disc_denied.func(city="Chennai")
            assert denied_res["success"] is False

            orch_org = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(session=session, current_user=org, task_id=None)
            )
            comm_agent = next(sa for sa in orch_org.sub_agents if sa.name == "communications")
            disc_tool = next(t for t in comm_agent.tools if t.name == "pg_discover_verified_contacts")
            comm_res = await disc_tool.func(city="Chennai")
            assert comm_res["success"] is True

            draft_tool = next(t for t in comm_agent.tools if t.name == "pg_prepare_message_draft")
            # Without approval_reference, approval-gated draft tool fails closed
            draft_denied = await draft_tool.func(
                recipient_type="venue",
                recipient_name="Test Venue Host",
                recipient_email="host@example.com",
                subject="Schedule Confirmation",
                body_text="Please confirm schedule.",
            )
            assert draft_denied["success"] is False

            # With persisted APPROVED agentic_approvals record + approval_reference, draft tool succeeds
            arepo = AgenticRepository(session)
            t_draft = await arepo.create_task(
                user_id=org.id,
                title="Approve message draft",
                objective="Approve message draft",
            )
            s_draft = await arepo.create_step(
                task_id=t_draft.id,
                step_order=1,
                specialist_agent="communications",
                title="Draft message",
                description="Draft message",
                action_category="communications_dispatch",
                requires_approval=True,
            )
            a_draft = await arepo.create_approval(
                task_id=t_draft.id,
                step_id=s_draft.id,
                user_id=org.id,
                action_category="communications_dispatch",
                specialist_agent="communications",
                title="Approve message draft",
                reason="Test approval",
                consequence="Creates draft message",
                proposed_payload={
                    "recipient_type": "venue",
                    "recipient_name": "Test Venue Host",
                    "recipient_email": "host@example.com",
                    "subject": "Schedule Confirmation",
                    "body_text": "Please confirm schedule.",
                },
            )
            await arepo.decide_approval(approval_id=a_draft.id, status="APPROVED", decided_by=org.id)
            orch_org_appr = create_stage_orchestrator(
                ctx_provider=lambda: TrustedToolContext(
                    session=session,
                    current_user=org,
                    task_id=t_draft.id,
                    step_id=s_draft.id,
                    approval_reference=a_draft.id,
                )
            )
            comm_agent_appr = next(sa for sa in orch_org_appr.sub_agents if sa.name == "communications")
            draft_tool_appr = next(t for t in comm_agent_appr.tools if t.name == "pg_prepare_message_draft")
            draft_res = await draft_tool_appr.func(
                recipient_type="venue",
                recipient_name="Test Venue Host",
                recipient_email="host@example.com",
                subject="Schedule Confirmation",
                body_text="Please confirm schedule.",
            )
            assert draft_res["success"] is True, draft_res.get("error")
            assert draft_res["data"]["dispatched"] is False
            assert draft_res["data"]["requires_explicit_approval"] is True

            await session.commit()
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM agentic_approvals WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :u"), {"u": uid_org})
            await session.execute(text("DELETE FROM stage_venues WHERE id = :v"), {"v": vid})
            for u in (uid_prov1, uid_prov2, uid_perf, uid_org):
                await session.execute(text("DELETE FROM users WHERE id = :u"), {"u": u})
            await session.commit()
