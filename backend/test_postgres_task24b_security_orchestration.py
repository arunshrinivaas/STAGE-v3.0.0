from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app import postgres as pg
from app.repositories.agentic import AgenticRepository
from app.repositories.users import UserRepository
from app.routers.v3_agentic import router as v3_agentic_router
from app.routers.v3_auth import router as v3_auth_router
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import AutonomousCommsService, encrypt_secret


def _require_live_postgres_url() -> str:
    url = os.environ.get("LIVE_POSTGRES_TEST_URL") or None
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v3_auth_router)
    app.include_router(v3_agentic_router)
    return app


async def _register(client: httpx.AsyncClient, role: str, label: str) -> tuple[str, str]:
    resp = await client.post(
        "/api/v3/auth/register",
        json={
            "name": f"T24B {label}",
            "email": f"t24b-{label}-{uuid.uuid4().hex[:8]}@stage.local",
            "password": "Password123!",
            "role": role,
        },
    )
    assert resp.status_code == 201, resp.text
    d = resp.json()
    return d["token"], d["user"]["id"]


class _StubEmailProvider:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent: List[Dict[str, Any]] = []

    async def exchange_code(self, *, code: str, redirect_uri: str) -> Dict[str, Any]:
        return {"access_token": "stub-at", "refresh_token": "stub-rt", "expires_in": 3600}

    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]:
        return {"access_token": "stub-at-2", "expires_in": 3600}

    async def get_profile(self, *, access_token: str) -> Dict[str, Any]:
        return {"emailAddress": "organiser@stage.local", "historyId": "100"}

    async def send_email(
        self,
        *,
        access_token: str,
        to_email: str,
        subject: str,
        body_text: str,
        sender_email: Optional[str] = None,
        thread_id: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if self.should_fail:
            raise RuntimeError("Simulated Gmail 503 outage")
        self.sent.append({"to": to_email, "subject": subject, "body": body_text})
        return {"id": f"gmail-msg-{len(self.sent)}", "threadId": thread_id or "thr-1"}

    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]:
        return {"history": [], "historyId": start_history_id}

    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]:
        return {}

    async def revoke_token(self, *, token: str) -> None:
        return None


@pytest.mark.asyncio
async def test_task24b_authorization_dependency_email_integrity_and_policies(monkeypatch) -> None:
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "test-stage-comms-encryption-key-25-7-2")
    pg_url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=pg_url)
    factory = pg.get_session_factory()
    assert factory is not None

    app = _build_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        aud_tok, _ = await _register(client, "audience", "aud")
        perf_tok, _ = await _register(client, "performer", "perf")
        org1_tok, org1_id = await _register(client, "organiser", "org1")
        org2_tok, _ = await _register(client, "organiser", "org2")

        # Scenario A: Non-organiser/non-admin users blocked (403) across agentic endpoints
        for bad_tok in (aud_tok, perf_tok):
            bh = {"Authorization": f"Bearer {bad_tok}"}
            assert (await client.post("/api/v3/agentic/tasks", json={"objective": "Plan concert"}, headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/tasks", headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/approvals", headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/policies", headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/schedules", headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/comms", headers=bh)).status_code == 403
            assert (await client.get("/api/v3/agentic/civic-cases", headers=bh)).status_code == 403

        # Ownership isolation between organiser 1 and organiser 2
        h1 = {"Authorization": f"Bearer {org1_tok}"}
        h2 = {"Authorization": f"Bearer {org2_tok}"}
        created = await client.post(
            "/api/v3/agentic/tasks",
            json={"objective": "Discover venues in Chennai", "runAsync": True},
            headers=h1,
        )
        assert created.status_code == 201, created.text
        t_id = created.json()["task"]["id"]
        assert (await client.get(f"/api/v3/agentic/tasks/{t_id}", headers=h2)).status_code == 403

    # Scenario B: Rejected prerequisite blocks multi-level dependent chain while independent steps run
    async with factory() as session:
        repo = AgenticRepository(session)
        orch = AgenticOrchestratorService(session)
        task = await repo.create_task(
            user_id=org1_id,
            title="Dependency Chain Test",
            objective="Test rejection propagation",
            instructions="Require approval",
            execution_mode="deterministic_adk_tools",
        )
        task = await repo.transition_task(task_id=task.id, new_status="PLANNING")
        task = await repo.transition_task(task_id=task.id, new_status="READY")
        s_indep = await repo.create_step(
            task_id=task.id,
            step_order=1,
            title="Independent Cause Evaluation",
            description="Independent step",
            specialist_agent="impact_flow",
            action_category="impact_analysis",
            tool_name="pg_evaluate_causes_and_allocation",
            depends_on_step_ids=[],
            status="READY",
        )
        s_gate = await repo.create_step(
            task_id=task.id,
            step_order=2,
            title="Outreach Approval Gate",
            description="Requires approval",
            specialist_agent="communications",
            action_category="external_communication",
            tool_name="pg_prepare_communications_drafts",
            depends_on_step_ids=[],
            status="READY",
        )
        s_dep1 = await repo.create_step(
            task_id=task.id,
            step_order=3,
            title="Dependent Step Level 1",
            description="Depends on Step 2",
            specialist_agent="communications",
            action_category="external_email_send",
            tool_name="pg_dispatch_approved_communications",
            depends_on_step_ids=[s_gate.id],
            status="PENDING",
        )
        s_dep2 = await repo.create_step(
            task_id=task.id,
            step_order=4,
            title="Dependent Step Level 2",
            description="Depends on Step 3",
            specialist_agent="local_operator",
            action_category="reminder_scheduling",
            tool_name="pg_schedule_reminders",
            depends_on_step_ids=[s_dep1.id],
            status="PENDING",
        )
        await session.commit()

        await orch.run_task_cycle(task_id=task.id, actor_id=org1_id)
        await session.commit()

        approvals = await repo.list_approvals_for_user(user_id=org1_id, task_id=task.id)
        assert len(approvals) == 1
        user1 = await UserRepository(session).get_by_id(org1_id)
        assert user1 is not None

        _, final_task = await orch.decide_approval(
            approval_id=approvals[0].id,
            approved=False,
            decision_note="Reject outreach",
            current_user=user1,
        )
        await session.commit()

        steps_after = {s.id: s for s in await repo.list_steps(task.id)}
        assert steps_after[s_indep.id].status == "COMPLETED"
        assert steps_after[s_gate.id].status == "SKIPPED"
        assert steps_after[s_dep1.id].status == "CANCELLED"
        assert steps_after[s_dep2.id].status == "CANCELLED"
        assert final_task.status == "REQUIRES_INPUT"

        # Scenario D: Mandatory policy enforcement (AUTO_ALLOW cannot bypass external_email_send or civic_authority_correspondence)
        pol_svc = PolicyEngineService(session)
        pols = await pol_svc.get_or_create_default_policies(org1_id)
        for p in pols:
            if p.action_category in ("external_email_send", "civic_authority_correspondence"):
                await repo.update_policy(
                    policy_id=p.id,
                    user_id=org1_id,
                    autonomy_level="AUTO_ALLOW",
                    requires_approval=False,
                    enabled=True,
                )
        for cat in ("external_email_send", "civic_authority_correspondence"):
            dec = await pol_svc.evaluate_action(user_id=org1_id, action_category=cat)
            assert dec.allowed is True
            assert dec.requires_approval is True
            assert dec.autonomy_level == "REQUIRE_APPROVAL"

        # Safe read-only category retains AUTO_ALLOW
        safe_dec = await pol_svc.evaluate_action(user_id=org1_id, action_category="discovery_read")
        assert safe_dec.allowed is True and safe_dec.requires_approval is False

        # Scenario C, E, F: Email approval preview, content-hash binding, duplicate dispatch, provider failure
        stub_ok = _StubEmailProvider(should_fail=False)
        comms_ok = AutonomousCommsService(session, provider=stub_ok)  # type: ignore[arg-type]
        oauth_state = f"t24b-state-{uuid.uuid4().hex[:8]}"
        await comms_ok.comms_repo.create_oauth_state(
            state=oauth_state,
            user_id=org1_id,
            provider="gmail",
            redirect_uri="http://localhost:3000/dashboard/command",
        )
        await comms_ok.complete_gmail_oauth(
            user_id=org1_id,
            code="stub-code",
            redirect_uri="http://localhost:3000/dashboard/command",
            state=oauth_state,
        )

        msg = await comms_ok.prepare_draft(
            current_user=user1,
            recipient_type="performer",
            recipient_name="Aarav Mehta",
            recipient_email="aarav@stage.local",
            subject="Concert Invitation",
            body_text="Original approved email body.",
            task_id=task.id,
            step_id=s_dep1.id,
            action_category="external_email_send",
            idempotency_key=f"t24b-{uuid.uuid4().hex[:8]}",
        )
        assert msg.status == "AWAITING_APPROVAL"
        assert msg.approval_id is not None
        appr = await repo.get_approval(msg.approval_id)
        assert appr is not None
        assert appr.proposed_payload["subject"] == "Concert Invitation"
        assert appr.proposed_payload["body_text"] == "Original approved email body."
        assert appr.proposed_payload["recipient_email"] == "aarav@stage.local"
        assert "content_hash" in appr.proposed_payload

        # Cannot send before approval
        with pytest.raises(Exception):
            await comms_ok.dispatch_message(message_id=msg.id, current_user=user1)
        assert len(stub_ok.sent) == 0

        # Approve, then tamper with body -> must reject (409)
        await repo.decide_approval(
            approval_id=appr.id,
            status="APPROVED",
            decided_by=org1_id,
            decision_note="Approved",
        )
        await session.execute(
            text("UPDATE communication_messages SET body_text = 'Tampered body!', status = 'APPROVED' WHERE id = :mid"),
            {"mid": msg.id},
        )
        with pytest.raises(Exception):
            await comms_ok.dispatch_message(message_id=msg.id, current_user=user1)
        assert len(stub_ok.sent) == 0

        # Restore original approved body -> Scenario E: duplicate dispatch sends only once
        await session.execute(
            text("UPDATE communication_messages SET body_text = 'Original approved email body.', status = 'APPROVED' WHERE id = :mid"),
            {"mid": msg.id},
        )
        sent1 = await comms_ok.dispatch_message(message_id=msg.id, current_user=user1)
        sent2 = await comms_ok.dispatch_message(message_id=msg.id, current_user=user1)
        assert sent1.status == "SENT"
        assert sent2.status == "SENT"
        assert len(stub_ok.sent) == 1

        # Scenario F: Provider failure records FAILED, never SENT
        stub_fail = _StubEmailProvider(should_fail=True)
        comms_fail = AutonomousCommsService(session, provider=stub_fail)  # type: ignore[arg-type]
        msg_fail = await comms_fail.prepare_draft(
            current_user=user1,
            recipient_type="performer",
            recipient_name="Zoya",
            recipient_email="zoya@stage.local",
            subject="Failure Test",
            body_text="Body for failure test",
            task_id=task.id,
            step_id=s_dep1.id,
            action_category="external_email_send",
            idempotency_key=f"t24b-fail-{uuid.uuid4().hex[:8]}",
        )
        assert msg_fail.approval_id is not None
        await repo.decide_approval(
            approval_id=msg_fail.approval_id,
            status="APPROVED",
            decided_by=org1_id,
            decision_note="Approved",
        )
        await comms_fail.comms_repo.update_message(message_id=msg_fail.id, status="APPROVED")
        res_fail = await comms_fail.dispatch_message(message_id=msg_fail.id, current_user=user1)
        assert res_fail.status == "FAILED"
        assert res_fail.last_error is not None
        await session.commit()

    await pg.dispose_postgres_engine()
