"""End-to-End Autonomous Event Lifecycle Orchestration Acceptance Tests (Task 21E)."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.agentic_schedules import AgenticSchedulesRepository
from app.repositories.civic_cases import CivicCasesRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService, PgAgenticWorker
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import AutonomousCommsService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM civic_permission_cases WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_followups WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_contacts WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_accounts WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_schedule_items WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_schedules WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


class _MockEmailProvider:
    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []

    async def exchange_code(self, *, code: str, redirect_uri: str) -> Dict[str, Any]:
        return {"access_token": "tok-e2e", "refresh_token": "ref-e2e", "expires_in": 3600}

    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]:
        return {"access_token": "tok-e2e-ref", "expires_in": 3600}

    async def get_profile(self, *, access_token: str) -> Dict[str, Any]:
        return {"emailAddress": "organiser.e2e@gmail.com", "historyId": "2000"}

    async def send_email(
        self,
        *,
        access_token: str,
        to_email: str,
        subject: str,
        body_text: str,
        thread_id: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        self.sent.append({"to": to_email, "subject": subject})
        idx = len(self.sent)
        return {"id": f"e2e-msg-{idx}", "threadId": thread_id or f"e2e-thr-{idx}"}

    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]:
        return {"historyId": start_history_id, "history": []}

    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]:
        return {}

    async def revoke_token(self, *, token: str) -> None:
        return None


@pytest.mark.asyncio
async def test_e2e_autonomous_event_lifecycle_all_specialists_and_recovery(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL E2E lifecycle tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-21e-{uuid.uuid4().hex[:8]}"
    other_uid = f"usr-21e-oth-{uuid.uuid4().hex[:8]}"
    email_provider = _MockEmailProvider()

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.create(
                user_id=uid,
                name="E2E Charity Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            other = await users_repo.create(
                user_id=other_uid,
                name="Unauthorized User",
                email=f"{other_uid}@example.com",
                password_hash="x",
                role="organiser",
                username=other_uid,
            )

            # Connect mocked Gmail OAuth account
            comms_svc = AutonomousCommsService(session, provider=email_provider)
            await comms_svc.comms_repo.create_oauth_state(
                state="e2e-state-1",
                user_id=uid,
                provider="gmail",
                redirect_uri="http://localhost:3000/dashboard/command",
            )
            await comms_svc.complete_gmail_oauth(
                user_id=uid,
                code="e2e-code",
                redirect_uri="http://localhost:3000/dashboard/command",
                state="e2e-state-1",
            )

            # 1. Objective creation + idempotency
            orch = AgenticOrchestratorService(session, email_provider=email_provider)
            objective = (
                "Organise a charity music event in Chennai for 500 attendees next month. "
                "Find a suitable venue and performer, coordinate permissions, prepare the event "
                "budget and revenue allocation, schedule the milestones, and coordinate the required communications."
            )
            task, steps = await orch.create_and_plan_task(
                current_user=user,
                objective=objective,
                instructions="Do not send any external communication until I approve it.",
                idempotency_key="21e-lifecycle-idem",
                context={"timezone": "Asia/Kolkata", "civic_authority_email": "permits@chennai.example.org"},
            )
            task_dup, _ = await orch.create_and_plan_task(
                current_user=user,
                objective=objective,
                idempotency_key="21e-lifecycle-idem",
            )
            assert task.id == task_dup.id

            # Verify dependency-aware specialist assignments
            specialists = {s.specialist_agent for s in steps}
            assert {"stage_match", "civic_assist", "impact_flow", "local_operator", "communications"}.issubset(specialists)
            root_steps = [s for s in steps if not s.depends_on_step_ids]
            assert len(root_steps) >= 3  # parallel discovery, civic, impact

            # 2. Pause & Resume test
            paused = await orch.pause_task(task_id=task.id, current_user=user)
            assert paused.status == "PAUSED"
            with pytest.raises(HTTPException) as exc_403:
                await orch.resume_task(task_id=task.id, current_user=other)
            assert exc_403.value.status_code == 403

            resumed = await orch.resume_task(task_id=task.id, current_user=user)
            assert resumed.status == "AWAITING_APPROVAL"
            # Zero external emails sent before approval
            assert len(email_provider.sent) == 0

            # 3. Verify all specialist artifacts persisted in PostgreSQL
            steps_now = await orch.repo.list_steps(task.id)
            disc = next(s for s in steps_now if s.tool_name == "pg_discover_performers_and_venues")
            assert disc.status == "COMPLETED"
            assert disc.output_payload is not None

            civ = next(s for s in steps_now if s.tool_name == "civic_research_and_checklist")
            assert civ.status == "COMPLETED"
            assert civ.output_payload is not None and civ.output_payload.get("civic_case_id")
            civic_cases = await CivicCasesRepository(session).list_cases_for_user(user_id=uid)
            assert len(civic_cases) >= 1

            fin = next(s for s in steps_now if s.tool_name == "pg_evaluate_causes_and_allocation")
            assert fin.status == "COMPLETED"
            assert fin.output_payload is not None
            assert fin.output_payload["model_1_allocation_sample"]["gross_amount"] == "250000.00"

            scheds = await AgenticSchedulesRepository(session).list_schedules_for_user(
                user_id=uid, task_id=task.id
            )
            assert len(scheds) == 1

            # 4. Approve pending communications -> dispatch executes
            pending = await orch.repo.list_approvals_for_user(
                user_id=uid, task_id=task.id, status="PENDING"
            )
            assert len(pending) >= 1
            for appr in pending:
                await orch.decide_approval(
                    approval_id=appr.id,
                    approved=True,
                    decision_note="Approved in Task 21E",
                    current_user=user,
                )

            final_task = await orch.repo.get_task(task.id)
            assert final_task is not None
            assert final_task.status == "COMPLETED"
            assert len(email_provider.sent) >= 1

            # 5. Incoming reply -> follow-up cancelled
            msgs = await AgenticCommsRepository(session).list_messages_for_user(
                user_id=uid, task_id=task.id
            )
            sent_msg = next(m for m in msgs if m.status == "SENT")
            inbound = await comms_svc.process_incoming_reply(
                thread_id=sent_msg.thread_id,
                sender_email=sent_msg.recipient_email or "reply@example.com",
                subject=f"Re: {sent_msg.subject}",
                body_text="Happy to join! Count us in for the charity concert.",
                provider_message_id="21e-inbound-1",
                current_user=user,
            )
            assert inbound.classification == "CONFIRMED"

            # 6. Simulate expired lease recovery on a fresh task
            task_rec, steps_rec = await orch.create_and_plan_task(
                current_user=user,
                objective="Find venues in Chennai and prepare reminders.",
            )
            await orch.repo.transition_task(task_id=task_rec.id, new_status="RUNNING")
            await orch.repo.update_step(
                step_id=steps_rec[0].id,
                status="COMPLETED",
                output_payload={"preserved": True},
            )
            await session.execute(
                text(
                    "UPDATE agentic_tasks SET locked_by = 'dead-worker', "
                    "lease_expires_at = NOW() - INTERVAL '10 seconds' WHERE id = :tid"
                ),
                {"tid": task_rec.id},
            )
            await session.commit()

        worker = PgAgenticWorker(worker_id="21e-recovery-worker")
        assert await worker.recover_abandoned_tasks() >= 1
        claimed_id = await worker.process_once(task_id=task_rec.id)
        assert claimed_id == task_rec.id

        async with factory() as session:
            rec_steps = await orch.repo.__class__(session).list_steps(task_rec.id)
            assert rec_steps[0].output_payload == {"preserved": True}
            logs = await orch.repo.__class__(session).list_audit_logs(task.id)
            assert len(logs) >= 6
    finally:
        await _cleanup_user(uid)
        await _cleanup_user(other_uid)
        await pg_mod.dispose_postgres_engine()
