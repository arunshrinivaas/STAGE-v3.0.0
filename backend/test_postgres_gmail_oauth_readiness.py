"""Mocked tests for Gmail OAuth Readiness & Security Verification (no live Google API calls)."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.repositories.agentic_comms import CommunicationAccountPublicRecord
from app.repositories.users import UserRecord
from app.services.pg_comms_engine import (
    GMAIL_SCOPES,
    AutonomousCommsService,
    GmailAuthError,
    GmailOAuthProvider,
    GmailProviderError,
    validate_oauth_redirect_uri,
)


def _make_user(user_id: str = "usr-1", role: str = "organiser") -> UserRecord:
    return UserRecord(
        id=user_id,
        name="Test User",
        email=f"{user_id}@stage.test",
        role=role,
        password_hash="x",
        avatar_url=None,
        bio=None,
        timezone="Asia/Kolkata",
        created_at=datetime.now(timezone.utc),
        is_active=True,
    )


def test_gmail_provider_rejects_placeholder_credentials_and_exposes_least_privilege_scopes():
    """Placeholder OAuth credentials fail closed (503) and GMAIL_SCOPES is strictly read-only + identity."""
    assert "https://mail.google.com/" not in GMAIL_SCOPES
    assert "https://www.googleapis.com/auth/gmail.send" not in GMAIL_SCOPES
    assert "https://www.googleapis.com/auth/gmail.compose" not in GMAIL_SCOPES
    assert set(GMAIL_SCOPES) == {
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/userinfo.email",
    }

    p_placeholder = GmailOAuthProvider(
        client_id="your_google_oauth_client_id_here",
        client_secret="your_google_oauth_client_secret_here",
    )
    assert p_placeholder.is_configured() is False
    with pytest.raises(HTTPException) as exc:
        p_placeholder.build_authorization_url(
            state="st-1", redirect_uri="http://localhost:3000/auth/gmail/callback"
        )
    assert exc.value.status_code == 503
    assert "your_google_oauth_client_id_here" not in str(exc.value.detail)


@pytest.mark.asyncio
async def test_oauth_start_callback_state_isolation_and_no_partial_account(monkeypatch):
    """Verify OAuth initiation, invalid/replayed state rejection, and no partial account on exchange failure."""
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", "a-very-strong-test-encryption-key-32bytes")
    provider = GmailOAuthProvider(
        client_id="real-looking-client-id.apps.googleusercontent.com",
        client_secret="real-looking-client-secret-value",
    )
    mock_session = AsyncMock()
    svc = AutonomousCommsService(mock_session, provider=provider)
    svc.comms_repo = MagicMock()
    svc.comms_repo.create_oauth_state = AsyncMock()
    svc.comms_repo.consume_oauth_state = AsyncMock(return_value=None)
    svc.comms_repo.upsert_account = AsyncMock()

    # 1. Successful initiation
    res = await svc.start_gmail_oauth(
        user_id="usr-1", redirect_uri="http://localhost:3000/auth/gmail/callback"
    )
    assert "accounts.google.com/o/oauth2/v2/auth" in res["authorization_url"]
    assert "access_type=offline" in res["authorization_url"]
    assert len(res["state"]) >= 20
    svc.comms_repo.create_oauth_state.assert_awaited_once()

    # 2. Untrusted redirect URI rejected
    with pytest.raises(HTTPException) as exc_redir:
        validate_oauth_redirect_uri("https://evil.example.com/auth/gmail/callback")
    assert exc_redir.value.status_code == 400

    # 3. Invalid/expired/replayed state rejected (403)
    with pytest.raises(HTTPException) as exc_state:
        await svc.complete_gmail_oauth(
            user_id="usr-1",
            code="auth-code",
            redirect_uri="http://localhost:3000/auth/gmail/callback",
            state="replayed-or-invalid",
            require_state=True,
        )
    assert exc_state.value.status_code == 403
    svc.comms_repo.upsert_account.assert_not_called()

    # 4. Token exchange failure does NOT leave a partially connected account
    svc.comms_repo.consume_oauth_state = AsyncMock(
        return_value="http://localhost:3000/auth/gmail/callback"
    )
    with patch.object(
        provider,
        "exchange_code",
        new=AsyncMock(side_effect=GmailProviderError("Exchange failed", status_code=400, error_code="invalid_grant")),
    ):
        with pytest.raises(GmailProviderError):
            await svc.complete_gmail_oauth(
                user_id="usr-1",
                code="bad-code",
                redirect_uri="http://localhost:3000/auth/gmail/callback",
                state="valid-state",
                require_state=True,
            )
    svc.comms_repo.upsert_account.assert_not_called()


@pytest.mark.asyncio
async def test_revoke_ownership_public_schema_redaction_and_readonly_scope_guard():
    """Verify cross-user revoke rejection, public schema token redaction, and gmail.readonly enforcement."""
    mock_session = AsyncMock()
    provider = GmailOAuthProvider(client_id="cid", client_secret="csec")
    svc = AutonomousCommsService(mock_session, provider=provider)
    svc.comms_repo = MagicMock()

    alice = _make_user("usr-alice", "organiser")
    bob = _make_user("usr-bob", "organiser")

    alice_acct = SimpleNamespace(
        id="acct-1",
        user_id="usr-alice",
        provider="gmail",
        account_email="alice@gmail.com",
        status="CONNECTED",
        scopes_json=["https://www.googleapis.com/auth/gmail.send"],  # missing gmail.readonly
        encrypted_access_token="enc-access",
        encrypted_refresh_token="enc-refresh",
    )
    svc.comms_repo.get_account_internal = AsyncMock(return_value=alice_acct)
    svc.comms_repo.revoke_account = AsyncMock()

    # Bob cannot revoke Alice's account
    with pytest.raises(HTTPException) as exc_rev:
        await svc.revoke_account(account_id="acct-1", current_user=bob)
    assert exc_rev.value.status_code == 403
    svc.comms_repo.revoke_account.assert_not_called()

    # Sync inbox rejects account missing gmail.readonly scope
    with pytest.raises(HTTPException) as exc_scope:
        await svc.sync_incoming_gmail(current_user=alice, account_id="acct-1")
    assert exc_scope.value.status_code == 403

    # Public schema exposes zero token fields
    assert "encrypted_access_token" not in CommunicationAccountPublicRecord.model_fields
    assert "encrypted_refresh_token" not in CommunicationAccountPublicRecord.model_fields

    # Token refresh failure raises GmailAuthError without exposing secret
    with pytest.raises(GmailAuthError) as exc_ref:
        provider._raise_mapped_http_error(
            SimpleNamespace(status_code=400, json=lambda: {"error": "invalid_grant"}, headers={}),
            operation="refresh_access_token",
        )
    assert "csec" not in str(exc_ref.value)


@pytest.mark.asyncio
async def test_dispatch_message_rejected_under_readonly_gmail_scopes():
    """Unsupported outbound email sending is rejected (403) when connected account only has GMAIL_SCOPES."""
    mock_session = AsyncMock()
    provider = GmailOAuthProvider(client_id="cid", client_secret="csec")
    svc = AutonomousCommsService(mock_session, provider=provider)
    svc.comms_repo = MagicMock()
    svc.agentic_repo = MagicMock()
    svc.policy = MagicMock()

    alice = _make_user("usr-alice", "organiser")
    msg_rec = SimpleNamespace(
        id="msg-1",
        user_id="usr-alice",
        thread_id="thr-1",
        recipient_email="host@example.com",
        subject="Enquiry",
        body_text="Hello",
        status="APPROVED",
        action_category="external_communication",
        approval_id="app-1",
        step_id="step-1",
        content_hash=None,
        rfc_message_id=None,
        attachments_json=[],
    )
    readonly_acct = SimpleNamespace(
        id="acct-ro",
        user_id="usr-alice",
        provider="gmail",
        status="CONNECTED",
        scopes_json=list(GMAIL_SCOPES),
        encrypted_access_token="enc-tok",
        encrypted_refresh_token="enc-ref",
    )
    svc.comms_repo.get_message = AsyncMock(return_value=msg_rec)
    svc.comms_repo.list_attachments_for_message = AsyncMock(return_value=[])
    svc.comms_repo.get_active_account_for_user = AsyncMock(return_value=readonly_acct)
    svc.comms_repo.acquire_sending_lock = AsyncMock()
    svc.policy.evaluate_action = AsyncMock(return_value=SimpleNamespace(allowed=True, requires_approval=False))

    with pytest.raises(HTTPException) as exc_send:
        await svc.dispatch_message(message_id="msg-1", current_user=alice)
    assert exc_send.value.status_code == 403
    assert "gmail.send" in str(exc_send.value.detail)
    svc.comms_repo.acquire_sending_lock.assert_not_called()
