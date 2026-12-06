"""Task 25.7.2: Gmail Security, Reliability & Provider Hardening Tests.

Uses httpx.MockTransport against the real GmailOAuthProvider and PostgreSQL
stage_v3_mig_test (with full cleanup). Never sends real emails.
"""
from __future__ import annotations

import asyncio
import base64
import email
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.users import UserRepository
from app.services.pg_comms_engine import (
    AutonomousCommsService,
    GmailAuthError,
    GmailOAuthProvider,
    GmailPermissionError,
    GmailProviderError,
    GmailRateLimitError,
    GmailUncertainOutcomeError,
    TokenEncryptionConfigError,
    decrypt_secret,
    encrypt_secret,
    validate_oauth_redirect_uri,
)

TEST_ENC_KEY = "stage-task-25-7-2-test-encryption-key-high-entropy"


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL") or os.getenv("DATABASE_URL")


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
        await session.execute(text("DELETE FROM communication_oauth_states WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_approvals WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


def test_token_encryption_fail_closed_and_compat(monkeypatch):
    monkeypatch.delenv("STAGE_TOKEN_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(TokenEncryptionConfigError):
        encrypt_secret("ya29.secret-token")

    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "replace_with_high_entropy_random_secret")
    with pytest.raises(TokenEncryptionConfigError):
        encrypt_secret("ya29.secret-token")

    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "short")
    with pytest.raises(TokenEncryptionConfigError):
        encrypt_secret("ya29.secret-token")

    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", TEST_ENC_KEY)
    ct = encrypt_secret("ya29.real-secret-token")
    assert ct != "ya29.real-secret-token"
    assert decrypt_secret(ct) == "ya29.real-secret-token"


def test_redirect_uri_validation_exact_origin():
    assert validate_oauth_redirect_uri("http://localhost:3000/dashboard/command") == "http://localhost:3000/dashboard/command"
    assert validate_oauth_redirect_uri("http://127.0.0.1:8000/cb") == "http://127.0.0.1:8000/cb"

    for bad in [
        "",
        "http://localhost:3000.evil.com/dashboard/command",
        "https://localhost:3000/dashboard/command",  # scheme mismatch (default allowed is http)
        "http://user:pass@localhost:3000/cb",
        "javascript:alert(1)",
        "not-a-url",
        "http://evil.example.org/cb",
    ]:
        with pytest.raises(HTTPException) as exc:
            validate_oauth_redirect_uri(bad)
        assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_gmail_provider_mock_transport_http_flows():
    calls: List[Dict[str, Any]] = []
    send_attempts = {"count": 0}
    rate_limit_attempts = {"count": 0}
    server_err_attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append({"method": request.method, "url": url, "body": request.content.decode("utf-8", errors="ignore")})

        if url == GmailOAuthProvider.TOKEN_URL:
            form = parse_qs(request.content.decode("utf-8"))
            gt = form.get("grant_type", [""])[0]
            if gt == "authorization_code":
                return httpx.Response(
                    200,
                    json={"access_token": "acc-1", "refresh_token": "ref-1", "expires_in": 3600},
                )
            if gt == "refresh_token":
                rt = form.get("refresh_token", [""])[0]
                if rt == "revoked-ref":
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
                return httpx.Response(200, json={"access_token": "acc-refreshed", "expires_in": 3600})

        if url == GmailOAuthProvider.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": "stage.test@gmail.com", "historyId": "9001"})

        if url == GmailOAuthProvider.REVOKE_URL:
            assert "token=" not in request.url.query.decode("utf-8")
            form = parse_qs(request.content.decode("utf-8"))
            assert form.get("token") == ["acc-to-revoke"]
            return httpx.Response(200, json={})

        if url == GmailOAuthProvider.SEND_URL:
            body_json = json.loads(request.content.decode("utf-8"))
            raw_bytes = base64.urlsafe_b64decode(body_json["raw"] + "==")
            parsed = email.message_from_bytes(raw_bytes)
            subj = parsed["Subject"]
            if subj == "HTTP-403":
                return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "Insufficient Permission"}})
            if subj == "HTTP-429":
                rate_limit_attempts["count"] += 1
                if rate_limit_attempts["count"] == 1:
                    return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"error": {"message": "Rate Limit Exceeded"}})
                return httpx.Response(200, json={"id": "gm-429-ok", "threadId": "gt-429-ok"})
            if subj == "HTTP-5XX":
                server_err_attempts["count"] += 1
                return httpx.Response(503, json={"error": {"message": "Backend Error"}})
            send_attempts["count"] += 1
            assert parsed["Message-ID"] == "<stage-cmsg-1@stage.local>"
            return httpx.Response(200, json={"id": "gm-send-1", "threadId": "gt-send-1"})

        return httpx.Response(404, json={"error": "not_found"})

    transport = httpx.MockTransport(handler)
    provider = GmailOAuthProvider(
        client_id="cid-test",
        client_secret="csec-test",
        transport=transport,
        max_retries=2,
        backoff_base_seconds=0.01,
    )

    # 1. Code exchange
    tok = await provider.exchange_code(code="code-xyz", redirect_uri="http://localhost:3000/dashboard/command")
    assert tok["access_token"] == "acc-1"
    assert tok["refresh_token"] == "ref-1"

    # 2. Profile retrieval
    prof = await provider.get_profile(access_token="acc-1")
    assert prof["emailAddress"] == "stage.test@gmail.com"
    assert prof["historyId"] == "9001"

    # 3. Successful token refresh
    ref = await provider.refresh_access_token(refresh_token="ref-1")
    assert ref["access_token"] == "acc-refreshed"

    # 4. Revoked refresh token (invalid_grant)
    with pytest.raises(GmailAuthError) as exc_ig:
        await provider.refresh_access_token(refresh_token="revoked-ref")
    assert exc_ig.value.error_code == "invalid_grant"

    # 5. Successful send with RFC Message-ID
    sent = await provider.send_email(
        access_token="acc-1",
        to_email="patron@example.com",
        subject="Ticket Confirmed",
        body_text="Your seat is confirmed.",
        rfc_message_id="<stage-cmsg-1@stage.local>",
    )
    assert sent["id"] == "gm-send-1"
    assert sent["threadId"] == "gt-send-1"

    # 6. Attachment rejection before HTTP request
    pre_calls = len(calls)
    with pytest.raises(GmailProviderError) as exc_att:
        await provider.send_email(
            access_token="acc-1",
            to_email="patron@example.com",
            subject="With Attachment",
            body_text="See attached",
            attachments=[{"name": "pass.pdf", "source_ref": "pass.pdf", "size_bytes": 100}],
        )
    assert exc_att.value.error_code == "attachments_unsupported"
    assert len(calls) == pre_calls

    # 7. HTTP 403 does not retry
    with pytest.raises(GmailPermissionError) as exc_403:
        await provider.send_email(
            access_token="acc-1",
            to_email="patron@example.com",
            subject="HTTP-403",
            body_text="Denied",
        )
    assert exc_403.value.status_code == 403

    # 8. HTTP 429 honors Retry-After and retries
    res_429 = await provider.send_email(
        access_token="acc-1",
        to_email="patron@example.com",
        subject="HTTP-429",
        body_text="Rate limited once",
    )
    assert res_429["id"] == "gm-429-ok"
    assert rate_limit_attempts["count"] == 2

    # 9. HTTP 5xx bounded retries (1 initial + 2 retries = 3 attempts)
    with pytest.raises(GmailProviderError) as exc_5xx:
        await provider.send_email(
            access_token="acc-1",
            to_email="patron@example.com",
            subject="HTTP-5XX",
            body_text="Server outage",
        )
    assert exc_5xx.value.status_code == 503
    assert server_err_attempts["count"] == 3

    # 10. Revocation sends token in POST form body, not query string
    await provider.revoke_token(token="acc-to-revoke")


@pytest.mark.asyncio
async def test_postgres_dispatch_hardening_401_timeout_concurrency_and_reconnect(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set DATABASE_URL or LIVE_POSTGRES_TEST_URL to run PostgreSQL Gmail hardening tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", TEST_ENC_KEY)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-gmh-{uuid.uuid4().hex[:8]}"
    other_uid = f"usr-gmho-{uuid.uuid4().hex[:8]}"

    state_flags = {
        "force_401_once": False,
        "timeout_mode": None,  # None | "reconcile_found" | "reconcile_missing"
        "sent_count": 0,
        "refresh_count": 0,
        "fail_refresh_invalid_grant": False,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == GmailOAuthProvider.TOKEN_URL:
            form = parse_qs(request.content.decode("utf-8"))
            gt = form.get("grant_type", [""])[0]
            if gt == "authorization_code":
                code = form.get("code", [""])[0]
                if code == "reconsent-no-refresh":
                    return httpx.Response(200, json={"access_token": "acc-reconsent", "expires_in": 3600})
                return httpx.Response(200, json={"access_token": "acc-init", "refresh_token": "ref-keep", "expires_in": 3600})
            if gt == "refresh_token":
                state_flags["refresh_count"] += 1
                if state_flags["fail_refresh_invalid_grant"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={"access_token": f"acc-ref-{state_flags['refresh_count']}", "expires_in": 3600})

        if url == GmailOAuthProvider.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": "hardened@gmail.com", "historyId": "777"})

        if url == GmailOAuthProvider.SEND_URL:
            if state_flags["force_401_once"]:
                state_flags["force_401_once"] = False
                return httpx.Response(401, json={"error": {"status": "UNAUTHENTICATED"}})
            if state_flags["timeout_mode"] is not None:
                raise httpx.ReadTimeout("Simulated read timeout after send")
            state_flags["sent_count"] += 1
            return httpx.Response(200, json={"id": f"gm-{state_flags['sent_count']}", "threadId": f"gt-{state_flags['sent_count']}"})

        if url.startswith(GmailOAuthProvider.MESSAGE_URL) and ("rfc822msgid:" in url or "rfc822msgid%3A" in url):
            if state_flags["timeout_mode"] == "reconcile_found":
                return httpx.Response(200, json={"messages": [{"id": "gm-reconciled-99", "threadId": "gt-reconciled-99"}]})
            return httpx.Response(200, json={"messages": []})

        if url == GmailOAuthProvider.REVOKE_URL:
            return httpx.Response(200, json={})

        return httpx.Response(404, json={})

    provider = GmailOAuthProvider(
        client_id="cid-pg",
        client_secret="csec-pg",
        transport=httpx.MockTransport(handler),
        max_retries=1,
        backoff_base_seconds=0.01,
    )

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.create(
                user_id=uid,
                name="Hardened Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            other = await users_repo.create(
                user_id=other_uid,
                name="Other Organiser",
                email=f"{other_uid}@example.com",
                password_hash="x",
                role="organiser",
                username=other_uid,
            )
            comms = AutonomousCommsService(session, provider=provider)

            # 1. Connect Gmail account & reconnect preserving refresh_token when omitted
            s1 = await comms.start_gmail_oauth(user_id=uid, redirect_uri="http://localhost:3000/dashboard/command")
            acct1 = await comms.complete_gmail_oauth(
                user_id=uid,
                code="code-1",
                redirect_uri="http://localhost:3000/dashboard/command",
                state=s1["state"],
            )
            s2 = await comms.start_gmail_oauth(user_id=uid, redirect_uri="http://localhost:3000/dashboard/command")
            acct2 = await comms.complete_gmail_oauth(
                user_id=uid,
                code="reconsent-no-refresh",
                redirect_uri="http://localhost:3000/dashboard/command",
                state=s2["state"],
            )
            assert acct2.id == acct1.id
            internal = await comms.comms_repo.get_account_internal(acct2.id)
            assert internal is not None
            assert decrypt_secret(internal.encrypted_access_token or "") == "acc-reconsent"
            assert decrypt_secret(internal.encrypted_refresh_token or "") == "ref-keep"

            # Ownership isolation on account revoke
            with pytest.raises(HTTPException) as exc_own:
                await comms.revoke_account(account_id=acct2.id, current_user=other)
            assert exc_own.value.status_code == 403

            task = await comms.agentic_repo.create_task(user_id=uid, title="Hardening Task", objective="Test dispatch")
            step = await comms.agentic_repo.create_step(
                task_id=task.id,
                step_order=1,
                title="Dispatch",
                description="Send email",
                specialist_agent="communications",
                action_category="external_email_send",
            )

            # 2. Missing approval & auto_approved_by_step=True rejected
            no_appr_msg = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="No Approval",
                body_text="Should block",
            )
            with pytest.raises(HTTPException) as exc_no_appr:
                await comms.dispatch_message(message_id=no_appr_msg.id, current_user=user, auto_approved_by_step=True)
            assert exc_no_appr.value.status_code == 409

            # 3. Content-hash tampering rejected
            tamper_msg = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Approved Subject",
                body_text="Approved Body",
                task_id=task.id,
                step_id=step.id,
            )
            assert tamper_msg.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=tamper_msg.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            await session.execute(
                text("UPDATE communication_messages SET body_text = 'Modified Body' WHERE id = :mid"),
                {"mid": tamper_msg.id},
            )
            with pytest.raises(HTTPException) as exc_tamper:
                await comms.dispatch_message(message_id=tamper_msg.id, current_user=user)
            assert exc_tamper.value.status_code == 409

            # 4. Attachment rejection in dispatch_message
            att_msg = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Attachment Subject",
                body_text="Body with attachment",
                attachments=[{"name": "pass.pdf", "source_ref": "pass.pdf", "size_bytes": 512}],
                task_id=task.id,
                step_id=step.id,
            )
            assert att_msg.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=att_msg.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            att_res = await comms.dispatch_message(message_id=att_msg.id, current_user=user)
            assert att_res.status == "FAILED"
            assert "attachments are not supported" in (att_res.last_error or "").lower()

            # 5. HTTP 401 -> refreshes token once -> succeeds with 1 sent email
            msg_401 = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="401 Recovery",
                body_text="Recover 401 cleanly",
                task_id=task.id,
                step_id=step.id,
            )
            assert msg_401.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=msg_401.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            state_flags["force_401_once"] = True
            sent_401 = await comms.dispatch_message(message_id=msg_401.id, current_user=user)
            assert sent_401.status == "SENT"
            assert sent_401.provider_message_id == "gm-1"
            assert state_flags["refresh_count"] == 1
            assert state_flags["sent_count"] == 1

            # 6. Timeout after acceptance -> reconciled via rfc822msgid to SENT
            msg_rec = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Timeout Reconcile",
                body_text="Reconcile after timeout",
                task_id=task.id,
                step_id=step.id,
            )
            assert msg_rec.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=msg_rec.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            state_flags["timeout_mode"] = "reconcile_found"
            res_rec = await comms.dispatch_message(message_id=msg_rec.id, current_user=user)
            assert res_rec.status == "SENT"
            assert res_rec.provider_message_id == "gm-reconciled-99"

            # 7. Timeout without reconciliation match -> UNKNOWN_OUTCOME and blocks resend
            msg_unk = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Timeout Unknown",
                body_text="Should become UNKNOWN_OUTCOME",
                task_id=task.id,
                step_id=step.id,
            )
            assert msg_unk.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=msg_unk.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            state_flags["timeout_mode"] = "reconcile_missing"
            res_unk = await comms.dispatch_message(message_id=msg_unk.id, current_user=user)
            assert res_unk.status == "UNKNOWN_OUTCOME"
            with pytest.raises(HTTPException) as exc_unk:
                await comms.dispatch_message(message_id=msg_unk.id, current_user=user)
            assert exc_unk.value.status_code == 409
            state_flags["timeout_mode"] = None

            # 8. Concurrent dispatch protection (two concurrent sessions)
            msg_conc = await comms.prepare_draft(
                current_user=user,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Concurrency Test",
                body_text="Only send once",
                task_id=task.id,
                step_id=step.id,
            )
            assert msg_conc.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=msg_conc.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            await session.commit()

        # Run two concurrent dispatches on separate sessions
        async def _run_concurrent_dispatch():
            async with factory() as s_conc:
                u_rec = await UserRepository(s_conc).get_by_id(uid)
                assert u_rec is not None
                svc_c = AutonomousCommsService(s_conc, provider=provider)
                res = await svc_c.dispatch_message(message_id=msg_conc.id, current_user=u_rec)
                await s_conc.commit()
                return res

        pre_sent = state_flags["sent_count"]
        results = await asyncio.gather(
            _run_concurrent_dispatch(),
            _run_concurrent_dispatch(),
            return_exceptions=True,
        )
        assert state_flags["sent_count"] == pre_sent + 1
        statuses = [
            r.status if not isinstance(r, Exception) else getattr(r, "status_code", type(r).__name__)
            for r in results
        ]
        assert "SENT" in statuses

        # 9. Revoked refresh token (invalid_grant) marks account REVOKED and message FAILED
        async with factory() as session:
            u_rec = await UserRepository(session).get_by_id(uid)
            assert u_rec is not None
            comms = AutonomousCommsService(session, provider=provider)
            await session.execute(
                text(
                    "UPDATE communication_accounts SET token_expires_at = :exp WHERE id = :aid"
                ),
                {"exp": datetime.now(timezone.utc) - timedelta(seconds=10), "aid": acct2.id},
            )
            state_flags["fail_refresh_invalid_grant"] = True
            msg_ig = await comms.prepare_draft(
                current_user=u_rec,
                recipient_type="performer",
                recipient_name="Aarav",
                recipient_email="aarav@example.com",
                subject="Invalid Grant",
                body_text="Should fail cleanly",
                task_id=task.id,
                step_id=step.id,
            )
            assert msg_ig.approval_id is not None
            await comms.agentic_repo.decide_approval(
                approval_id=msg_ig.approval_id,
                status="APPROVED",
                decided_by=uid,
                decision_note="OK",
            )
            res_ig = await comms.dispatch_message(message_id=msg_ig.id, current_user=u_rec)
            assert res_ig.status == "FAILED"
            acct_after = await comms.comms_repo.get_account_internal(acct2.id)
            assert acct_after is not None and acct_after.status == "REVOKED"
            await session.commit()
    finally:
        await _cleanup_user(uid)
        await _cleanup_user(other_uid)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_oauth_start_encryption_preflight_and_state_security(monkeypatch):
    """Task 25.7.4.2: Preflight Fernet encryption key before creating OAuth state."""
    from cryptography.fernet import Fernet
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.repositories.user_sessions import UserSessionRepository
    from app.services.pg_auth import generate_opaque_token, hash_bearer_token

    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set DATABASE_URL or LIVE_POSTGRES_TEST_URL to run PostgreSQL preflight tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-pre-{uuid.uuid4().hex[:8]}"
    other_uid = f"usr-preo-{uuid.uuid4().hex[:8]}"
    redirect_uri = "http://localhost:3000/auth/gmail/callback"
    valid_fernet_key = Fernet.generate_key().decode("utf-8")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == GmailOAuthProvider.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "pre-acc-1", "refresh_token": "pre-ref-1", "expires_in": 3600})
        if url == GmailOAuthProvider.PROFILE_URL:
            return httpx.Response(200, json={"emailAddress": "preflight@gmail.com", "historyId": "321"})
        return httpx.Response(404, json={})

    monkeypatch.setattr(
        "app.services.pg_comms_engine.GmailOAuthProvider._client",
        lambda self, timeout=None: httpx.AsyncClient(timeout=timeout or 10.0, transport=httpx.MockTransport(mock_handler)),
    )

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            sess_repo = UserSessionRepository(session)
            user = await users_repo.create(user_id=uid, name="Preflight User", email=f"{uid}@example.com", password_hash="x", role="audience", username=uid)
            other = await users_repo.create(user_id=other_uid, name="Other User", email=f"{other_uid}@example.com", password_hash="x", role="audience", username=other_uid)
            tok = generate_opaque_token()
            other_tok = generate_opaque_token()
            exp = datetime.now(timezone.utc) + timedelta(days=1)
            await sess_repo.create_session(session_id=f"sess-{uuid.uuid4().hex[:8]}", user_id=user.id, role=user.role, token_hash=hash_bearer_token(tok), expires_at=exp)
            await sess_repo.create_session(session_id=f"sess-{uuid.uuid4().hex[:8]}", user_id=other.id, role=other.role, token_hash=hash_bearer_token(other_tok), expires_at=exp)
            await session.commit()

        async def _count_states() -> int:
            async with factory() as s_chk:
                res = await s_chk.execute(text("SELECT count(*) FROM communication_oauth_states WHERE user_id = :uid"), {"uid": uid})
                return int(res.scalar_one())

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # Test A: Missing encryption key -> HTTP 503, 0 states created
            monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid-pre-test")
            monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "csec-pre-test")
            monkeypatch.delenv("STAGE_TOKEN_ENCRYPTION_KEY", raising=False)
            r_a = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok}"},
                json={"redirectUri": redirect_uri},
            )
            assert r_a.status_code == 503
            assert "csec-pre-test" not in r_a.text
            assert await _count_states() == 0

            # Test B: Invalid / placeholder encryption key -> HTTP 503, 0 states created
            for bad_key in ["replace_with_high_entropy_random_secret", "too-short"]:
                monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", bad_key)
                r_b = await client.post(
                    "/api/v3/agentic/comms/oauth/gmail/start",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"redirectUri": redirect_uri},
                )
                assert r_b.status_code == 503
                assert bad_key not in r_b.text
                assert await _count_states() == 0

            # Test D: Valid encryption key, missing Google OAuth credentials -> HTTP 503, 0 states created
            monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", valid_fernet_key)
            monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
            monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_SECRET", raising=False)
            r_d = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok}"},
                json={"redirectUri": redirect_uri},
            )
            assert r_d.status_code == 503
            assert valid_fernet_key not in r_d.text
            assert await _count_states() == 0

            # Test C: Valid encryption key + valid OAuth credentials -> 200 + state persisted
            monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid-pre-test")
            monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "csec-pre-test")
            r_c = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok}"},
                json={"redirectUri": redirect_uri},
            )
            assert r_c.status_code == 200
            body_c = r_c.json()
            assert "accounts.google.com/o/oauth2/v2/auth" in body_c["authorization_url"]
            assert await _count_states() == 1
            state_val = body_c["state"]

            # Test E1: Wrong-user state consumption rejected (403)
            r_wrong_user = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {other_tok}"},
                json={"code": "c1", "redirectUri": redirect_uri, "state": state_val},
            )
            assert r_wrong_user.status_code == 403

            # Test E2: Redirect URI mismatch rejected (403)
            r_mismatch = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {tok}"},
                json={"code": "c1", "redirectUri": "http://127.0.0.1:3000/auth/gmail/callback", "state": state_val},
            )
            assert r_mismatch.status_code == 403

            # Start fresh valid state for Test E3 (single-use + encryption + persistence)
            r_c2 = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok}"},
                json={"redirectUri": redirect_uri},
            )
            assert r_c2.status_code == 200
            state_2 = r_c2.json()["state"]

            r_ok = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {tok}"},
                json={"code": "c2", "redirectUri": redirect_uri, "state": state_2},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["account_email"] == "preflight@gmail.com"

            # Single-use replay rejected (403)
            r_replay = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {tok}"},
                json={"code": "c2", "redirectUri": redirect_uri, "state": state_2},
            )
            assert r_replay.status_code == 403

            # Test E4: Expired state rejected (403)
            r_c3 = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/start",
                headers={"Authorization": f"Bearer {tok}"},
                json={"redirectUri": redirect_uri},
            )
            state_3 = r_c3.json()["state"]
            async with factory() as s_exp:
                await s_exp.execute(
                    text("UPDATE communication_oauth_states SET expires_at = NOW() - interval '5 minutes' WHERE state = :st"),
                    {"st": state_3},
                )
                await s_exp.commit()
            r_exp = await client.post(
                "/api/v3/agentic/comms/oauth/gmail/callback",
                headers={"Authorization": f"Bearer {tok}"},
                json={"code": "c3", "redirectUri": redirect_uri, "state": state_3},
            )
            assert r_exp.status_code == 403
    finally:
        await _cleanup_user(uid)
        await _cleanup_user(other_uid)
        await pg_mod.dispose_postgres_engine()
