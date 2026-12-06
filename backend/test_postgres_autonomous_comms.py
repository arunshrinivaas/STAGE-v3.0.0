"""PostgreSQL + Gmail OAuth2 Autonomous Communications Acceptance Tests (Task 21C)."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import (
    AutonomousCommsService,
    GmailHistoryExpiredError,
    classify_incoming_reply,
    decrypt_secret,
)


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM communication_followups WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_contacts WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_accounts WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


class _MockGmailProvider:
    def __init__(self, *, fail_send: bool = False, expire_history: bool = False) -> None:
        self.fail_send = fail_send
        self.expire_history = expire_history
        self.sent_calls: List[Dict[str, Any]] = []
        self.refresh_calls: int = 0
        self.revoked_tokens: List[str] = []
        self.mock_history_entries: List[Dict[str, Any]] = []
        self.mock_messages: Dict[str, Dict[str, Any]] = {}

    async def exchange_code(self, *, code: str, redirect_uri: str) -> Dict[str, Any]:
        return {
            "access_token": f"mock-acc-{code}",
            "refresh_token": "mock-ref-token",
            "expires_in": 3600,
        }

    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]:
        self.refresh_calls += 1
        return {"access_token": f"mock-acc-refreshed-{self.refresh_calls}", "expires_in": 3600}

    async def get_profile(self, *, access_token: str) -> Dict[str, Any]:
        return {"emailAddress": "organiser.test@gmail.com", "historyId": "1000"}

    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]:
        if self.expire_history:
            raise GmailHistoryExpiredError("Simulated HTTP 404 expired historyId")
        return {"historyId": "1050", "history": self.mock_history_entries}

    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]:
        return self.mock_messages[message_id]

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
        if self.fail_send:
            raise RuntimeError("Gmail API 503 Service Unavailable")
        self.sent_calls.append(
            {"access_token": access_token, "to": to_email, "subject": subject, "thread_id": thread_id}
        )
        idx = len(self.sent_calls)
        return {"id": f"gmail-msg-{idx}", "threadId": thread_id or f"gmail-thr-{idx}"}

    async def revoke_token(self, *, token: str) -> None:
        self.revoked_tokens.append(token)


def test_incoming_reply_classification_safety():
    q = classify_incoming_reply("Could you share the expected audience size and sound curfew?")
    assert q["classification"] == "REQUEST_FOR_INFO"
    assert q["requires_human_attention"] is True
    assert len(q["questions"]) == 1

    neg = classify_incoming_reply("We need to discuss the performer fee and contract terms.")
    assert neg["classification"] == "NEGOTIATION"
    assert neg["requires_human_attention"] is True

    conf = classify_incoming_reply("We are available and happy to join on 2026-12-20.")
    assert conf["classification"] == "CONFIRMED"
    assert conf["requires_human_attention"] is False


@pytest.mark.asyncio
async def test_e2e_comms_oauth_approval_dispatch_reply_and_followup_cancel(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL comms tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "test-stage-comms-encryption-key-25-7-2")
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    provider = _MockGmailProvider()
    uid = f"usr-comm-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=uid,
                name="Comms Test Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            comms = AutonomousCommsService(session, provider=provider)

            # 1. OAuth connect -> encrypted tokens at rest, public record hides tokens
            await comms.comms_repo.create_oauth_state(
                state="state-e2e-1",
                user_id=uid,
                provider="gmail",
                redirect_uri="http://localhost:3000/callback",
            )
            acct = await comms.complete_gmail_oauth(
                user_id=uid,
                code="auth-code-123",
                redirect_uri="http://localhost:3000/callback",
                state="state-e2e-1",
            )
            assert acct.account_email == "organiser.test@gmail.com"
            assert not hasattr(acct, "encrypted_access_token")
            internal = await comms.comms_repo.get_account_internal(acct.id)
            assert internal is not None and internal.encrypted_access_token is not None
            assert internal.encrypted_access_token != "mock-acc-auth-code-123"
            assert decrypt_secret(internal.encrypted_access_token) == "mock-acc-auth-code-123"

            # Force token expiry to verify refresh flow
            await comms.comms_repo.update_account_tokens(
                account_id=acct.id,
                token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )

            # 2. Run E2E orchestrator scenario (Part 11)
            orch = AgenticOrchestratorService(session, email_provider=provider)
            task, steps = await orch.create_and_plan_task(
                current_user=user,
                objective=(
                    "Organise a fundraising concert in Chennai for a verified child welfare cause. "
                    "Identify three suitable performers and two venues. Prepare personalised collaboration emails. "
                    "Research the relevant civic authority contact and prepare a permission enquiry."
                ),
                instructions="Do not send any external communication until I approve it.",
                context={"civic_authority_email": "permits.chennai@gov.example.org"},
            )
            task = await orch.run_task_cycle(task_id=task.id)
            assert task.status == "AWAITING_APPROVAL"
            # Zero emails sent before user approval
            assert len(provider.sent_calls) == 0

            # 3. Approve pending steps -> dispatch executes with token refresh + provider IDs + follow-ups
            pending = await orch.repo.list_approvals_for_user(user_id=uid, task_id=task.id, status="PENDING")
            assert len(pending) >= 1
            for appr in pending:
                await orch.decide_approval(
                    approval_id=appr.id,
                    approved=True,
                    decision_note="Approved outreach dispatch",
                    current_user=user,
                )

            assert provider.refresh_calls >= 1
            assert len(provider.sent_calls) >= 1
            msgs = await comms.comms_repo.list_messages_for_user(user_id=uid, task_id=task.id)
            sent_msgs = [m for m in msgs if m.status == "SENT"]
            assert len(sent_msgs) >= 1
            assert all(m.provider_message_id is not None for m in sent_msgs)

            # Idempotent re-dispatch does NOT duplicate send
            before_sent = len(provider.sent_calls)
            await comms.dispatch_message(message_id=sent_msgs[0].id, current_user=user)
            assert len(provider.sent_calls) == before_sent

            # Follow-ups scheduled -> cancelled when incoming reply arrives
            followups_before = await comms.comms_repo.list_followups_for_user(uid)
            assert any(f.thread_id == sent_msgs[0].thread_id and f.status == "SCHEDULED" for f in followups_before)

            inbound = await comms.process_incoming_reply(
                thread_id=sent_msgs[0].thread_id,
                sender_email=sent_msgs[0].recipient_email or "reply@example.com",
                subject=f"Re: {sent_msgs[0].subject}",
                body_text="Could you confirm the stage dimensions and sound curfew?",
                provider_message_id="gmail-in-999",
                current_user=user,
            )
            assert inbound.classification == "REQUEST_FOR_INFO"
            followups_after = await comms.comms_repo.list_followups_for_user(uid)
            assert all(
                f.status == "CANCELLED"
                for f in followups_after
                if f.thread_id == sent_msgs[0].thread_id
            )

            # Revoke account
            revoked = await comms.revoke_account(account_id=acct.id, current_user=user)
            assert revoked.status == "REVOKED"
            await session.commit()
    finally:
        await _cleanup_user(uid)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_comms_security_attachments_policy_revocation_failure_and_isolation(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL comms tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "test-stage-comms-encryption-key-25-7-2")
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    owner_id = f"usr-cown-{uuid.uuid4().hex[:8]}"
    other_id = f"usr-coth-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            owner = await users_repo.create(
                user_id=owner_id,
                name="Comms Owner",
                email=f"{owner_id}@example.com",
                password_hash="x",
                role="organiser",
                username=owner_id,
            )
            other = await users_repo.create(
                user_id=other_id,
                name="Other User",
                email=f"{other_id}@example.com",
                password_hash="x",
                role="organiser",
                username=other_id,
            )

            failing_provider = _MockGmailProvider(fail_send=True)
            comms = AutonomousCommsService(session, provider=failing_provider)
            await comms.comms_repo.create_oauth_state(
                state="state-sec-1",
                user_id=owner_id,
                provider="gmail",
                redirect_uri="http://localhost:3000/cb",
            )
            await comms.complete_gmail_oauth(
                user_id=owner_id,
                code="c1",
                redirect_uri="http://localhost:3000/cb",
                state="state-sec-1",
            )

            # Unsafe attachment path traversal blocked (403)
            with pytest.raises(HTTPException) as exc_att:
                await comms.prepare_draft(
                    current_user=owner,
                    recipient_type="performer",
                    recipient_name="Test",
                    recipient_email="test@example.com",
                    subject="Rider",
                    body_text="Attached",
                    attachments=[{"name": "passwd", "source_ref": "../../etc/passwd", "size_bytes": 100}],
                )
            assert exc_att.value.status_code == 403

            task = await comms.agentic_repo.create_task(
                user_id=owner_id,
                title="Comms Security Task",
                objective="Send concert invite",
            )
            step = await comms.agentic_repo.create_step(
                task_id=task.id,
                step_order=1,
                title="Send Invite",
                description="Send invite email",
                specialist_agent="communications",
                action_category="external_email_send",
            )
            draft = await comms.prepare_draft(
                current_user=owner,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Concert Invite",
                body_text="Join us",
                task_id=task.id,
                step_id=step.id,
            )
            assert draft.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=draft.approval_id,
                status="APPROVED",
                decided_by=owner_id,
                decision_note="Approved for dispatch",
            )

            # Cross-user dispatch blocked (403)
            with pytest.raises(HTTPException) as exc_403:
                await comms.dispatch_message(
                    message_id=draft.id, current_user=other
                )
            assert exc_403.value.status_code == 403

            # Provider failure recorded cleanly
            failed = await comms.dispatch_message(
                message_id=draft.id, current_user=owner
            )
            assert failed.status == "FAILED"
            assert "503" in (failed.last_error or "")

            # Policy revocation -> DENY cancels dispatch
            policies = await PolicyEngineService(session).get_or_create_default_policies(owner_id)
            em_pol = next(p for p in policies if p.action_category == "external_email_send")
            await comms.agentic_repo.update_policy(
                policy_id=em_pol.id,
                user_id=owner_id,
                autonomy_level="DENY",
                requires_approval=False,
                enabled=True,
            )
            cancelled = await comms.dispatch_message(
                message_id=draft.id, current_user=owner
            )
            assert cancelled.status == "CANCELLED"
            await session.commit()
    finally:
        await _cleanup_user(owner_id)
        await _cleanup_user(other_id)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_oauth_csrf_state_redirect_validation_and_incremental_history_sync(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL comms tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "test-stage-comms-encryption-key-25-7-2")
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-sync-{uuid.uuid4().hex[:8]}"
    other_uid = f"usr-syncoth-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.create(
                user_id=uid,
                name="History Sync Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            await users_repo.create(
                user_id=other_uid,
                name="Other",
                email=f"{other_uid}@example.com",
                password_hash="x",
                role="organiser",
                username=other_uid,
            )

            provider = _MockGmailProvider()
            comms = AutonomousCommsService(session, provider=provider)

            # 1. Untrusted redirect_uri rejected (400)
            with pytest.raises(HTTPException) as exc_redir:
                await comms.complete_gmail_oauth(
                    user_id=uid,
                    code="c1",
                    redirect_uri="https://evil.example.com/steal",
                    state="any",
                )
            assert exc_redir.value.status_code == 400

            # 2. Cross-user or replayed CSRF state rejected (403)
            await comms.comms_repo.create_oauth_state(
                state="csrf-valid-1",
                user_id=uid,
                provider="gmail",
                redirect_uri="http://localhost:3000/dashboard/command",
            )
            with pytest.raises(HTTPException) as exc_csrf_other:
                await comms.complete_gmail_oauth(
                    user_id=other_uid,
                    code="c1",
                    redirect_uri="http://localhost:3000/dashboard/command",
                    state="csrf-valid-1",
                )
            assert exc_csrf_other.value.status_code == 403

            # Valid user consumes state once
            acct = await comms.complete_gmail_oauth(
                user_id=uid,
                code="c1",
                redirect_uri="http://localhost:3000/dashboard/command",
                state="csrf-valid-1",
            )
            assert acct.history_cursor == "1000"

            # Replay of same state fails (403)
            with pytest.raises(HTTPException) as exc_replay:
                await comms.complete_gmail_oauth(
                    user_id=uid,
                    code="c1",
                    redirect_uri="http://localhost:3000/dashboard/command",
                    state="csrf-valid-1",
                )
            assert exc_replay.value.status_code == 403

            # 3. Send outbound message -> creates provider_thread_id="gmail-thr-1" + followup
            task = await comms.agentic_repo.create_task(
                user_id=uid,
                title="Chennai Concert Outreach",
                objective="Invite performer",
            )
            step = await comms.agentic_repo.create_step(
                task_id=task.id,
                step_order=1,
                title="Send Outreach",
                description="Send concert outreach email",
                specialist_agent="communications",
                action_category="external_email_send",
            )
            draft = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Chennai Concert",
                body_text="Interested in performing?",
                task_id=task.id,
                step_id=step.id,
            )
            assert draft.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=draft.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="Approved",
            )
            sent = await comms.dispatch_message(
                message_id=draft.id, current_user=user
            )
            assert sent.provider_thread_id == "gmail-thr-1"

            # 4. Incremental Gmail History sync picks up reply and cancels follow-up
            import base64
            encoded_body = base64.urlsafe_b64encode(
                b"Happy to join! Count us in for the concert."
            ).decode("utf-8")
            provider.mock_history_entries = [
                {"messagesAdded": [{"message": {"id": "gmail-in-501", "threadId": "gmail-thr-1"}}]}
            ]
            provider.mock_messages["gmail-in-501"] = {
                "id": "gmail-in-501",
                "threadId": "gmail-thr-1",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "aarav@example.com"},
                        {"name": "Subject", "value": "Re: Chennai Concert"},
                    ],
                    "body": {"data": encoded_body},
                },
            }
            sync_res = await comms.sync_incoming_gmail(current_user=user, account_id=acct.id)
            assert sync_res["status"] == "synced"
            assert sync_res["history_cursor"] == "1050"
            assert sync_res["processed_replies"] == 1

            # Follow-up cancelled
            fups = await comms.comms_repo.list_followups_for_user(uid)
            assert all(f.status == "CANCELLED" for f in fups if f.thread_id == sent.thread_id)

            # Re-syncing same history message is idempotent (no duplicate inbound message)
            sync_res_2 = await comms.sync_incoming_gmail(current_user=user, account_id=acct.id)
            assert sync_res_2["processed_replies"] == 1  # idempotent upsert returns same record id
            all_msgs = await comms.comms_repo.list_messages_for_user(user_id=uid)
            inbound_msgs = [m for m in all_msgs if m.direction == "INBOUND"]
            assert len(inbound_msgs) == 1

            # 5. Expired history cursor (HTTP 404) resets cursor cleanly
            provider.expire_history = True
            expired_res = await comms.sync_incoming_gmail(current_user=user, account_id=acct.id)
            assert expired_res["status"] == "cursor_reset_after_expiry"
            assert expired_res["history_cursor"] == "1000"
            await session.commit()
    finally:
        await _cleanup_user(uid)
        await _cleanup_user(other_uid)
        await pg_mod.dispose_postgres_engine()
