"""PostgreSQL + Gmail OAuth2 Autonomous Communications Engine (Task 21C)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import random
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Protocol
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_comms import (
    AgenticCommsRepository,
    CommunicationAccountPublicRecord,
    CommunicationContactRecord,
    CommunicationFollowupRecord,
    CommunicationMessageRecord,
)
from app.repositories.causes import CausesRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord, UserRepository
from app.services.attachment_validator import (
    ValidatedAttachment,
    sanitize_attachment_filename,
    validate_attachments as validate_attachment_batch,
    validate_header_value,
)
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_scheduling_engine import clamp_to_working_hours, validate_timezone

logger = logging.getLogger("stage.comms")

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


class TokenEncryptionConfigError(RuntimeError):
    """Raised when STAGE_TOKEN_ENCRYPTION_KEY is missing or invalid."""


def _get_fernet() -> Fernet:
    raw = (
        os.getenv("STAGE_TOKEN_ENCRYPTION_KEY")
        or settings.stage_token_encryption_key
        or ""
    ).strip()
    if not raw or raw == "replace_with_high_entropy_random_secret" or len(raw) < 16:
        raise TokenEncryptionConfigError(
            "STAGE_TOKEN_ENCRYPTION_KEY is missing or invalid. "
            "Configure a high-entropy secret (>=16 chars) for OAuth token encryption."
        )
    try:
        return Fernet(raw.encode("utf-8"))
    except Exception:
        digest = hashlib.sha256(raw.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise TokenEncryptionConfigError("Failed to decrypt stored OAuth token.") from exc


class GmailHistoryExpiredError(Exception):
    """Raised when Gmail History API returns 404 for an expired startHistoryId."""


class GmailProviderError(Exception):
    """Safe, structured Gmail/OAuth provider error (never includes raw tokens/URLs)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        retryable: bool = False,
        uncertain_outcome: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.retryable = retryable
        self.uncertain_outcome = uncertain_outcome


class GmailAuthError(GmailProviderError):
    """Raised for HTTP 401 or OAuth invalid_grant / revoked refresh token."""


class GmailPermissionError(GmailProviderError):
    """Raised for HTTP 403 insufficient scope or quota denial."""


class GmailRateLimitError(GmailProviderError):
    """Raised for HTTP 429 rate limiting."""

    def __init__(self, message: str, *, retry_after_seconds: Optional[float] = None) -> None:
        super().__init__(message, status_code=429, error_code="rate_limit", retryable=True)
        self.retry_after_seconds = retry_after_seconds


class GmailUncertainOutcomeError(GmailProviderError):
    """Raised when send outcome is unknown (timeout/network drop after request)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=None, error_code="uncertain_outcome", retryable=False, uncertain_outcome=True)


def _normalize_attachment_metadata(attachments: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for att in attachments or []:
        normalized.append(
            {
                "attachment_id": str(att.get("attachment_id") or ""),
                "filename": str(att.get("filename") or att.get("name") or ""),
                "mime_type": str(att.get("mime_type") or ""),
                "size_bytes": int(att.get("size_bytes") or 0),
                "sha256_digest": str(att.get("sha256_digest") or ""),
            }
        )
    return normalized


def compute_message_content_hash(
    *,
    recipient_email: Optional[str],
    subject: str,
    body_text: str,
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Compute a deterministic SHA-256 hash binding approval to exact email content."""
    canonical = json.dumps(
        {
            "recipient_email": (recipient_email or "").strip().lower(),
            "subject": subject or "",
            "body_text": body_text or "",
            "attachments": _normalize_attachment_metadata(attachments),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_mime_email(
    *,
    to_email: str,
    subject: str,
    body_text: str,
    body_html: Optional[str] = None,
    rfc_message_id: Optional[str] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> EmailMessage:
    """Construct a standards-compliant RFC 5322 / MIME email with optional attachments."""
    safe_to = validate_header_value(to_email.strip(), field_name="recipient_email")
    safe_subject = validate_header_value(subject, field_name="subject")

    msg = EmailMessage()
    msg["To"] = safe_to
    msg["Subject"] = safe_subject
    if rfc_message_id:
        msg["Message-ID"] = validate_header_value(rfc_message_id.strip(), field_name="Message-ID")

    msg.set_content(body_text or "")
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    for att in attachments or []:
        raw_bytes = att.get("content_bytes")
        if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
            raise GmailProviderError(
                "Attachment binary content is missing or invalid during MIME construction.",
                status_code=400,
                error_code="invalid_attachment_content",
                retryable=False,
            )
        filename = sanitize_attachment_filename(str(att.get("filename") or att.get("name") or "attachment"))
        mime_type = validate_header_value(
            str(att.get("mime_type") or att.get("detected_mime_type") or "application/octet-stream").strip().lower(),
            field_name="attachment mime_type",
        )
        if "/" not in mime_type:
            raise GmailProviderError(
                "Invalid MIME type for attachment.",
                status_code=400,
                error_code="invalid_attachment_mime",
                retryable=False,
            )
        maintype, subtype = mime_type.split("/", 1)
        msg.add_attachment(
            bytes(raw_bytes),
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )
    return msg


def _origin_key(url_str: str) -> Optional[tuple[str, str, int]]:
    try:
        parsed = urlsplit(url_str.strip())
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


def validate_oauth_redirect_uri(redirect_uri: str) -> str:
    clean = (redirect_uri or "").strip()
    if not clean:
        raise HTTPException(status_code=400, detail="redirect_uri is required.")
    target_key = _origin_key(clean)
    if target_key is None:
        raise HTTPException(status_code=400, detail="Malformed OAuth redirect_uri.")

    raw_allowed = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        *settings.allowed_oauth_redirect_uris,
    ]
    extra = os.getenv("ALLOWED_OAUTH_REDIRECT_URIS", "")
    for item in extra.split(","):
        if item.strip():
            raw_allowed.append(item.strip())

    allowed_keys = {k for item in raw_allowed if (k := _origin_key(item)) is not None}
    if target_key not in allowed_keys:
        raise HTTPException(
            status_code=400,
            detail="Untrusted OAuth redirect_uri. Must match an allowed callback origin.",
        )
    return clean


class EmailProviderProtocol(Protocol):
    async def exchange_code(self, *, code: str, redirect_uri: str) -> Dict[str, Any]: ...
    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]: ...
    async def get_profile(self, *, access_token: str) -> Dict[str, Any]: ...
    async def send_email(
        self,
        *,
        access_token: str,
        to_email: str,
        subject: str,
        body_text: str,
        thread_id: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
        rfc_message_id: Optional[str] = None,
    ) -> Dict[str, Any]: ...
    async def find_message_by_rfc_message_id(
        self, *, access_token: str, rfc_message_id: str
    ) -> Optional[Dict[str, Any]]: ...
    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]: ...
    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]: ...
    async def revoke_token(self, *, token: str) -> None: ...


class GmailOAuthProvider:
    """Google OAuth2 + Gmail API v1 client using httpx with hardened retries and error mapping."""

    AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    REVOKE_URL = "https://oauth2.googleapis.com/revoke"
    PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
    SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
    HISTORY_URL = "https://gmail.googleapis.com/gmail/v1/users/me/history"
    MESSAGE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

    def __init__(
        self,
        *,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        backoff_base_seconds: float = 0.5,
    ) -> None:
        self.client_id = (
            client_id
            or os.getenv("GOOGLE_OAUTH_CLIENT_ID")
            or settings.google_oauth_client_id
            or ""
        )
        self.client_secret = (
            client_secret
            or os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
            or settings.google_oauth_client_secret
            or ""
        )
        self._transport = transport
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.gmail_api_timeout_seconds
        )
        self.max_retries = max_retries if max_retries is not None else settings.gmail_max_retries
        self.backoff_base_seconds = max(0.0, backoff_base_seconds)

    def _client(self, timeout: Optional[float] = None) -> httpx.AsyncClient:
        kwargs: Dict[str, Any] = {"timeout": timeout or self.timeout_seconds}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    @staticmethod
    def _parse_retry_after(resp: httpx.Response) -> Optional[float]:
        raw = resp.headers.get("Retry-After")
        if not raw:
            return None
        try:
            return max(0.0, min(30.0, float(raw.strip())))
        except ValueError:
            return None

    def _compute_backoff(self, attempt: int, retry_after: Optional[float] = None) -> float:
        if retry_after is not None:
            return retry_after
        if self.backoff_base_seconds <= 0:
            return 0.0
        base = self.backoff_base_seconds * (2 ** attempt)
        jitter = random.uniform(0.0, min(0.25, base * 0.25))
        return min(15.0, base + jitter)

    @staticmethod
    def _safe_error_code(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict):
                if isinstance(body.get("error"), str):
                    return body["error"]
                if isinstance(body.get("error"), dict):
                    return str(body["error"].get("status") or body["error"].get("message") or "api_error")[:80]
        except Exception:
            pass
        return f"http_{resp.status_code}"

    def _raise_mapped_http_error(self, resp: httpx.Response, *, operation: str) -> None:
        code = self._safe_error_code(resp)
        sc = resp.status_code
        if sc == 401:
            raise GmailAuthError(
                f"Gmail authentication failed during {operation} (HTTP 401).",
                status_code=401,
                error_code=code,
                retryable=False,
            )
        if sc == 400 and code == "invalid_grant":
            raise GmailAuthError(
                "OAuth refresh token revoked or expired (invalid_grant).",
                status_code=400,
                error_code="invalid_grant",
                retryable=False,
            )
        if sc == 403:
            raise GmailPermissionError(
                f"Gmail permission or quota denied during {operation} (HTTP 403: {code}).",
                status_code=403,
                error_code=code,
                retryable=False,
            )
        if sc == 429:
            raise GmailRateLimitError(
                f"Gmail rate limit exceeded during {operation} (HTTP 429).",
                retry_after_seconds=self._parse_retry_after(resp),
            )
        if 500 <= sc < 600:
            raise GmailProviderError(
                f"Gmail temporary server error during {operation} (HTTP {sc}).",
                status_code=sc,
                error_code=code,
                retryable=True,
            )
        raise GmailProviderError(
            f"Gmail request failed during {operation} (HTTP {sc}: {code}).",
            status_code=sc,
            error_code=code,
            retryable=False,
        )

    @staticmethod
    def _is_non_placeholder_secret(value: str) -> bool:
        cleaned = (value or "").strip()
        if not cleaned:
            return False
        lower = cleaned.lower()
        return not any(
            lower.startswith(p)
            for p in ("your_", "replace_with_", "changeme", "placeholder")
        )

    def is_configured(self) -> bool:
        return self._is_non_placeholder_secret(self.client_id) and self._is_non_placeholder_secret(self.client_secret)

    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str:
        if not self.is_configured():
            raise HTTPException(
                status_code=503,
                detail="Gmail OAuth client credentials (GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET) are not configured.",
            )
        qs = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(GMAIL_SCOPES),
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"{self.AUTH_URL}?{qs}"

    async def exchange_code(self, *, code: str, redirect_uri: str) -> Dict[str, Any]:
        if not self.is_configured():
            raise GmailProviderError(
                "Gmail OAuth credentials are not configured.",
                status_code=503,
                error_code="oauth_not_configured",
                retryable=False,
            )
        try:
            async with self._client() as client:
                resp = await client.post(
                    self.TOKEN_URL,
                    data={
                        "code": code,
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "redirect_uri": redirect_uri,
                        "grant_type": "authorization_code",
                    },
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise GmailProviderError(
                f"OAuth code exchange network error: {type(exc).__name__}",
                error_code="network_error",
                retryable=True,
            ) from exc
        if resp.status_code >= 400:
            self._raise_mapped_http_error(resp, operation="exchange_code")
        return resp.json()

    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]:
        if not self.is_configured():
            raise GmailProviderError(
                "Gmail OAuth credentials are not configured.",
                status_code=503,
                error_code="oauth_not_configured",
                retryable=False,
            )
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with self._client() as client:
                    resp = await client.post(
                        self.TOKEN_URL,
                        data={
                            "refresh_token": refresh_token,
                            "client_id": self.client_id,
                            "client_secret": self.client_secret,
                            "grant_type": "refresh_token",
                        },
                    )
                if resp.status_code < 400:
                    return resp.json()
                self._raise_mapped_http_error(resp, operation="refresh_access_token")
            except (GmailRateLimitError, GmailProviderError) as exc:
                last_err = exc
                if not exc.retryable or attempt >= self.max_retries:
                    raise
                delay = self._compute_backoff(
                    attempt, getattr(exc, "retry_after_seconds", None)
                )
                if delay > 0:
                    await asyncio.sleep(delay)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = GmailProviderError(
                    f"OAuth token refresh network error: {type(exc).__name__}",
                    error_code="network_error",
                    retryable=True,
                )
                if attempt >= self.max_retries:
                    raise last_err from exc
                delay = self._compute_backoff(attempt)
                if delay > 0:
                    await asyncio.sleep(delay)
        assert last_err is not None
        raise last_err

    async def get_profile(self, *, access_token: str) -> Dict[str, Any]:
        try:
            async with self._client() as client:
                resp = await client.get(
                    self.PROFILE_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise GmailProviderError(
                f"Gmail profile network error: {type(exc).__name__}",
                error_code="network_error",
                retryable=True,
            ) from exc
        if resp.status_code >= 400:
            self._raise_mapped_http_error(resp, operation="get_profile")
        return resp.json()

    async def send_email(
        self,
        *,
        access_token: str,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        thread_id: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
        rfc_message_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            msg = build_mime_email(
                to_email=to_email,
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                rfc_message_id=rfc_message_id,
                attachments=attachments,
            )
        except HTTPException as exc:
            raise GmailProviderError(
                str(exc.detail),
                status_code=exc.status_code,
                error_code="invalid_mime_message",
                retryable=False,
            ) from exc

        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
        payload: Dict[str, Any] = {"raw": raw_b64}
        if thread_id:
            payload["threadId"] = thread_id

        for attempt in range(self.max_retries + 1):
            try:
                async with self._client() as client:
                    resp = await client.post(
                        self.SEND_URL,
                        headers={"Authorization": f"Bearer {access_token}"},
                        json=payload,
                    )
                if resp.status_code < 400:
                    return resp.json()
                self._raise_mapped_http_error(resp, operation="send_email")
            except (GmailRateLimitError, GmailProviderError) as exc:
                if not exc.retryable or attempt >= self.max_retries:
                    raise
                delay = self._compute_backoff(
                    attempt, getattr(exc, "retry_after_seconds", None)
                )
                if delay > 0:
                    await asyncio.sleep(delay)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                # Network timeout/drop on POST /messages/send may have succeeded remotely.
                # Never blindly retry; signal uncertain outcome for reconciliation.
                raise GmailUncertainOutcomeError(
                    f"Gmail send outcome uncertain after {type(exc).__name__}."
                ) from exc
        raise GmailProviderError("Gmail send failed after bounded retries.", retryable=False)

    async def find_message_by_rfc_message_id(
        self, *, access_token: str, rfc_message_id: str
    ) -> Optional[Dict[str, Any]]:
        clean_id = rfc_message_id.strip().strip("<>")
        if not clean_id:
            return None
        try:
            async with self._client() as client:
                resp = await client.get(
                    self.MESSAGE_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={"q": f"rfc822msgid:{clean_id}", "maxResults": 1},
                )
        except (httpx.TimeoutException, httpx.TransportError):
            return None
        if resp.status_code >= 400:
            return None
        data = resp.json()
        msgs = data.get("messages") or []
        if not msgs:
            return None
        first = msgs[0]
        if isinstance(first, dict) and first.get("id"):
            return {"id": str(first["id"]), "threadId": first.get("threadId")}
        return None

    async def revoke_token(self, *, token: str) -> None:
        async with self._client(timeout=10.0) as client:
            resp = await client.post(
                self.REVOKE_URL,
                data={"token": token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code >= 400 and resp.status_code != 400:
                self._raise_mapped_http_error(resp, operation="revoke_token")

    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]:
        try:
            async with self._client() as client:
                resp = await client.get(
                    self.HISTORY_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={"startHistoryId": start_history_id, "historyTypes": "messageAdded"},
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise GmailProviderError(
                f"Gmail history network error: {type(exc).__name__}",
                error_code="network_error",
                retryable=True,
            ) from exc
        if resp.status_code == 404:
            raise GmailHistoryExpiredError(
                f"Gmail historyId '{start_history_id}' expired (HTTP 404)."
            )
        if resp.status_code >= 400:
            self._raise_mapped_http_error(resp, operation="list_history")
        return resp.json()

    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]:
        try:
            async with self._client() as client:
                resp = await client.get(
                    f"{self.MESSAGE_URL}/{message_id}",
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={"format": "full"},
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise GmailProviderError(
                f"Gmail get_message network error: {type(exc).__name__}",
                error_code="network_error",
                retryable=True,
            ) from exc
        if resp.status_code >= 400:
            self._raise_mapped_http_error(resp, operation="get_message")
        return resp.json()


def classify_incoming_reply(body_text: str) -> Dict[str, Any]:
    """Deterministically classify an incoming email reply and extract commitments/questions."""
    lower = (body_text or "").lower()
    questions = [
        line.strip()
        for line in (body_text or "").splitlines()
        if "?" in line and line.strip()
    ]
    date_matches = re.findall(
        r"\b(?:20\d{2}-\d{2}-\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2})\b",
        lower,
    )

    if any(w in lower for w in ("unable to", "decline", "cannot attend", "not available", "rejected")):
        cls = "REJECTED"
        human_req = True
    elif any(w in lower for w in ("could you", "please share", "need more", "clarify", "what is")) or questions:
        cls = "REQUEST_FOR_INFO"
        human_req = True
    elif any(w in lower for w in ("fee", "budget", "negotiate", "counter", "terms", "contract")):
        cls = "NEGOTIATION"
        human_req = True
    elif any(w in lower for w in ("permission granted", "approved by", "noc issued")):
        cls = "APPROVAL_RECEIVED"
        human_req = True
    elif any(w in lower for w in ("confirm", "happy to join", "we are available", "count us in")) and not questions:
        cls = "CONFIRMED"
        human_req = False
    elif any(w in lower for w in ("pending", "reviewing", "get back to you")):
        cls = "PENDING_RESPONSE"
        human_req = False
    else:
        cls = "REQUIRES_HUMAN_DECISION"
        human_req = True

    return {
        "classification": cls,
        "requires_human_attention": human_req,
        "extracted_dates": date_matches,
        "questions": questions[:5],
        "summary": f"Classified as {cls}; {len(questions)} question(s), {len(date_matches)} date reference(s).",
    }


class AutonomousCommsService:
    """Server-side communications orchestrator with OAuth encryption, policies, and idempotency."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        provider: Optional[EmailProviderProtocol] = None,
    ) -> None:
        self.session = session
        self.comms_repo = AgenticCommsRepository(session)
        self.agentic_repo = AgenticRepository(session)
        self.users_repo = UserRepository(session)
        self.profiles_repo = PerformerProfilesRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.causes_repo = CausesRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.policy = PolicyEngineService(session)
        self.provider: EmailProviderProtocol = provider or GmailOAuthProvider()

    # --- OAuth2 Account Lifecycle ---
    async def start_gmail_oauth(self, *, user_id: str, redirect_uri: str) -> Dict[str, str]:
        if not isinstance(self.provider, GmailOAuthProvider):
            raise HTTPException(status_code=400, detail="Custom provider does not expose OAuth URL.")
        safe_redirect = validate_oauth_redirect_uri(redirect_uri)
        try:
            _get_fernet()
        except TokenEncryptionConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail="OAuth token encryption is not configured or invalid. Configure STAGE_TOKEN_ENCRYPTION_KEY before connecting Gmail.",
            ) from exc
        state = secrets.token_urlsafe(32)
        url = self.provider.build_authorization_url(state=state, redirect_uri=safe_redirect)
        await self.comms_repo.create_oauth_state(
            state=state, user_id=user_id, provider="gmail", redirect_uri=safe_redirect
        )
        return {"authorization_url": url, "state": state}

    async def complete_gmail_oauth(
        self,
        *,
        user_id: str,
        code: str,
        redirect_uri: str,
        state: Optional[str] = None,
        require_state: bool = True,
    ) -> CommunicationAccountPublicRecord:
        safe_redirect = validate_oauth_redirect_uri(redirect_uri)
        if require_state:
            if not state:
                raise HTTPException(status_code=400, detail="Missing OAuth CSRF state parameter.")
            expected_redirect = await self.comms_repo.consume_oauth_state(
                state=state, user_id=user_id, provider="gmail"
            )
            if expected_redirect is None or expected_redirect != safe_redirect:
                raise HTTPException(
                    status_code=403,
                    detail="Invalid, expired, or already-consumed OAuth state parameter.",
                )

        tokens = await self.provider.exchange_code(code=code, redirect_uri=safe_redirect)
        access_tok = tokens["access_token"]
        refresh_tok = tokens.get("refresh_token")
        expires_in = int(tokens.get("expires_in", 3600))
        profile = await self.provider.get_profile(access_token=access_tok)
        email_addr = profile.get("emailAddress")
        if not email_addr:
            raise HTTPException(status_code=400, detail="Failed to verify Gmail account email.")

        try:
            enc_access = encrypt_secret(access_tok)
            enc_refresh = encrypt_secret(refresh_tok) if refresh_tok else None
        except TokenEncryptionConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail="OAuth token encryption is not configured or invalid. Configure STAGE_TOKEN_ENCRYPTION_KEY before connecting Gmail.",
            ) from exc

        acct = await self.comms_repo.upsert_account(
            user_id=user_id,
            provider="gmail",
            account_email=email_addr,
            display_name=email_addr,
            scopes=GMAIL_SCOPES,
            encrypted_access_token=enc_access,
            encrypted_refresh_token=enc_refresh,
            token_expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        )
        if profile.get("historyId"):
            updated = await self.comms_repo.update_history_cursor(
                account_id=acct.id, history_cursor=str(profile["historyId"])
            )
            if updated is not None:
                acct = updated
        return acct

    async def revoke_account(
        self, *, account_id: str, current_user: UserRecord
    ) -> CommunicationAccountPublicRecord:
        acct = await self.comms_repo.get_account_internal(account_id)
        if acct is None:
            raise HTTPException(status_code=404, detail="Communication account not found.")
        if current_user.role != "admin" and acct.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this account.")
        if acct.encrypted_access_token:
            try:
                await self.provider.revoke_token(token=decrypt_secret(acct.encrypted_access_token))
            except Exception as exc:
                logger.warning("Remote OAuth revoke failed (%s); proceeding with local revoke.", type(exc).__name__)
        revoked = await self.comms_repo.revoke_account(account_id=account_id, user_id=acct.user_id)
        assert revoked is not None
        return revoked

    # --- Verified Contact Discovery ---
    async def discover_verified_contacts(
        self,
        *,
        user_id: str,
        city: Optional[str] = None,
    ) -> List[CommunicationContactRecord]:
        contacts: List[CommunicationContactRecord] = []
        profiles = await self.profiles_repo.list_profiles(verified=True, limit=10)
        for p in profiles[:3]:
            u = await self.users_repo.get_by_id(p.user_id)
            email = u.email if u else None
            contacts.append(
                await self.comms_repo.create_contact(
                    user_id=user_id,
                    contact_type="performer",
                    entity_id=p.id,
                    name=p.name,
                    email=email,
                    source="stage_registry",
                    verification_status="VERIFIED" if email else "MISSING_CONTACT",
                    metadata_json={"art_form": p.art_form},
                )
            )

        venues = await self.venues_repo.list_venues(city=city, is_published=True, limit=5)
        for v in venues[:2]:
            u = await self.users_repo.get_by_id(v.provider_id) if v.provider_id else None
            email = u.email if u else None
            contacts.append(
                await self.comms_repo.create_contact(
                    user_id=user_id,
                    contact_type="venue_provider",
                    entity_id=v.id,
                    name=v.name,
                    email=email,
                    source="stage_registry",
                    verification_status="VERIFIED" if email else "MISSING_CONTACT",
                    metadata_json={"city": v.city},
                )
            )
        return contacts

    def validate_attachments(self, attachments: List[Dict[str, Any]]) -> List[ValidatedAttachment]:
        return validate_attachment_batch(attachments)

    async def _create_message_approval(
        self,
        *,
        msg: CommunicationMessageRecord,
        task_id: str,
        step_id: str,
        user_id: str,
        action_category: str,
        recipient_type: str,
        recipient_name: str,
        recipient_email: Optional[str],
        subject: str,
        body_text: str,
        attachments_meta: List[Dict[str, Any]],
        reason: str,
    ) -> CommunicationMessageRecord:
        content_hash = compute_message_content_hash(
            recipient_email=recipient_email,
            subject=subject,
            body_text=body_text,
            attachments=attachments_meta,
        )
        appr = await self.agentic_repo.create_approval(
            task_id=task_id,
            step_id=step_id,
            user_id=user_id,
            action_category=action_category,
            specialist_agent="communications",
            title=f"Send {recipient_type} email: {subject[:60]}",
            reason=reason,
            consequence=(
                f"Approving authorizes dispatching email to {recipient_email or '(missing email)'}. "
                "Official civic submissions still require human review."
            ),
            proposed_payload={
                "message_id": msg.id,
                "task_id": task_id,
                "action": action_category,
                "recipient_name": recipient_name,
                "recipient_email": recipient_email,
                "subject": subject,
                "body_text": body_text,
                "attachments": attachments_meta,
                "content_hash": content_hash,
            },
        )
        updated = await self.comms_repo.update_message(message_id=msg.id, approval_id=appr.id)
        assert updated is not None
        return updated

    # --- Draft & Policy Gating ---
    async def prepare_draft(
        self,
        *,
        current_user: UserRecord,
        recipient_type: str,
        recipient_name: str,
        recipient_email: Optional[str],
        subject: str,
        body_text: str,
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        event_id: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
        action_category: str = "external_email_send",
        idempotency_key: Optional[str] = None,
    ) -> CommunicationMessageRecord:
        await self.policy.get_or_create_default_policies(current_user.id)
        if recipient_email:
            validate_header_value(recipient_email.strip(), field_name="recipient_email")
        validate_header_value(subject, field_name="subject")
        validated_atts = self.validate_attachments(attachments or [])

        decision = await self.policy.evaluate_action(
            user_id=current_user.id,
            action_category=action_category,
        )
        if validated_atts:
            att_dec = await self.policy.evaluate_action(
                user_id=current_user.id,
                action_category="external_attachment_send",
            )
            if not att_dec.allowed:
                decision = att_dec

        async with self.comms_repo.session.begin_nested():
            thread = await self.comms_repo.create_thread(
                user_id=current_user.id,
                task_id=task_id,
                event_id=event_id,
                subject=subject,
                recipient_type=recipient_type,
            )

            initial_status = "DRAFTED"
            if not decision.allowed:
                initial_status = "CANCELLED"
            elif decision.requires_approval or validated_atts:
                initial_status = "AWAITING_APPROVAL"

            msg = await self.comms_repo.create_message(
                thread_id=thread.id,
                user_id=current_user.id,
                task_id=task_id,
                step_id=step_id,
                direction="OUTBOUND",
                recipient_email=recipient_email,
                recipient_name=recipient_name,
                recipient_type=recipient_type,
                subject=subject,
                body_text=body_text,
                attachments_json=[],
                action_category=action_category,
                status=initial_status,  # type: ignore[arg-type]
                idempotency_key=idempotency_key,
            )

            attachments_meta: List[Dict[str, Any]] = []
            for v_att in validated_atts:
                att_id = f"att-{uuid.uuid4().hex[:12]}"
                await self.comms_repo.create_attachment(
                    attachment_id=att_id,
                    message_id=msg.id,
                    user_id=current_user.id,
                    filename=v_att.filename,
                    detected_mime_type=v_att.mime_type,
                    size_bytes=v_att.size_bytes,
                    sha256_digest=v_att.sha256_digest,
                    content_bytes=v_att.content_bytes,
                )
                attachments_meta.append(v_att.to_metadata(att_id))

            if attachments_meta:
                updated_with_atts = await self.comms_repo.update_message(
                    message_id=msg.id,
                    attachments_json=attachments_meta,
                )
                assert updated_with_atts is not None
                msg = updated_with_atts

            if initial_status == "AWAITING_APPROVAL" and task_id and step_id:
                msg = await self._create_message_approval(
                    msg=msg,
                    task_id=task_id,
                    step_id=step_id,
                    user_id=current_user.id,
                    action_category=action_category,
                    recipient_type=recipient_type,
                    recipient_name=recipient_name,
                    recipient_email=recipient_email,
                    subject=subject,
                    body_text=body_text,
                    attachments_meta=attachments_meta,
                    reason=decision.reason,
                )

        return msg

    async def remove_attachment(
        self,
        *,
        message_id: str,
        attachment_id: str,
        current_user: UserRecord,
    ) -> CommunicationMessageRecord:
        msg = await self.comms_repo.get_message(message_id)
        if msg is None:
            raise HTTPException(status_code=404, detail="Communication message not found.")
        if current_user.role != "admin" and msg.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this message.")
        if msg.status in ("SENDING", "SENT", "UNKNOWN_OUTCOME"):
            raise HTTPException(status_code=409, detail="Cannot modify attachments after dispatch.")

        deleted = await self.comms_repo.delete_attachment_for_user(
            attachment_id=attachment_id,
            message_id=msg.id,
            user_id=msg.user_id,
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Attachment not found.")

        remaining_meta = [
            a for a in (msg.attachments_json or []) if str(a.get("attachment_id") or "") != attachment_id
        ]
        new_status = "AWAITING_APPROVAL" if msg.status == "APPROVED" or msg.approval_id else msg.status
        updated = await self.comms_repo.update_message(
            message_id=msg.id,
            attachments_json=remaining_meta,
            status=new_status,
            last_error="Attachment removed; re-approval required." if msg.status == "APPROVED" else msg.last_error,
        )
        assert updated is not None
        if msg.task_id and msg.step_id and new_status == "AWAITING_APPROVAL":
            updated = await self._create_message_approval(
                msg=updated,
                task_id=msg.task_id,
                step_id=msg.step_id,
                user_id=msg.user_id,
                action_category=msg.action_category,
                recipient_type=msg.recipient_type,
                recipient_name=msg.recipient_name or "",
                recipient_email=msg.recipient_email,
                subject=msg.subject,
                body_text=msg.body_text,
                attachments_meta=remaining_meta,
                reason="Attachment removed; updated content requires approval.",
            )
        return updated

    async def _ensure_valid_access_token(
        self,
        acct: Any,
        *,
        force_refresh: bool = False,
    ) -> str:
        """Return a valid decrypted access token, refreshing proactively (60s skew) if needed."""
        if not acct.encrypted_access_token:
            raise GmailAuthError("No access token stored for account.", status_code=401, error_code="missing_access_token")

        access_tok = decrypt_secret(acct.encrypted_access_token)
        skew_cutoff = datetime.now(timezone.utc) + timedelta(seconds=60)
        needs_refresh = force_refresh or (acct.token_expires_at is not None and acct.token_expires_at <= skew_cutoff)
        if not needs_refresh:
            return access_tok

        if not acct.encrypted_refresh_token:
            await self.comms_repo.update_account_tokens(
                account_id=acct.id,
                status="EXPIRED",
                last_error="OAuth token expired and no refresh token is stored.",
            )
            raise GmailAuthError(
                "OAuth token expired and cannot refresh.",
                status_code=401,
                error_code="missing_refresh_token",
            )

        try:
            refreshed = await self.provider.refresh_access_token(
                refresh_token=decrypt_secret(acct.encrypted_refresh_token)
            )
        except GmailAuthError as exc:
            await self.comms_repo.update_account_tokens(
                account_id=acct.id,
                status="REVOKED",
                last_error="OAuth refresh token revoked or expired; reconnect Gmail.",
            )
            raise exc
        except Exception as exc:
            await self.comms_repo.update_account_tokens(
                account_id=acct.id,
                status="ERROR",
                last_error=f"OAuth token refresh failed ({type(exc).__name__}).",
            )
            raise GmailProviderError(
                f"OAuth token refresh failed ({type(exc).__name__}).",
                error_code="refresh_failed",
                retryable=False,
            ) from exc

        access_tok = refreshed["access_token"]
        exp_s = int(refreshed.get("expires_in", 3600))
        await self.comms_repo.update_account_tokens(
            account_id=acct.id,
            encrypted_access_token=encrypt_secret(access_tok),
            token_expires_at=datetime.now(timezone.utc) + timedelta(seconds=exp_s),
            status="CONNECTED",
        )
        return access_tok

    # --- Authorized Dispatch ---
    async def dispatch_message(
        self,
        *,
        message_id: str,
        current_user: UserRecord,
        auto_approved_by_step: bool = False,
    ) -> CommunicationMessageRecord:
        msg = await self.comms_repo.get_message(message_id)
        if msg is None:
            raise HTTPException(status_code=404, detail="Communication message not found.")
        if current_user.role != "admin" and msg.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this message.")

        # Idempotency & concurrency guards
        if msg.status == "SENT" and msg.provider_message_id:
            return msg
        if msg.status == "SENDING":
            raise HTTPException(status_code=409, detail="Message dispatch is already in progress.")
        if msg.status == "UNKNOWN_OUTCOME":
            raise HTTPException(
                status_code=409,
                detail="Previous send outcome is uncertain; automatic resend is blocked to prevent duplicate email.",
            )

        # Server-side policy evaluation immediately before dispatch
        decision = await self.policy.evaluate_action(
            user_id=msg.user_id,
            action_category=msg.action_category,
        )
        if not decision.allowed:
            cancelled = await self.comms_repo.update_message(
                message_id=msg.id, status="CANCELLED", last_error=decision.reason
            )
            assert cancelled is not None
            return cancelled

        # Verify owner-isolated stored attachments and integrity against metadata
        db_attachments = await self.comms_repo.list_attachments_for_message(
            message_id=msg.id,
            user_id=msg.user_id,
        )
        expected_meta = _normalize_attachment_metadata(msg.attachments_json)
        if len(db_attachments) != len(expected_meta):
            await self.comms_repo.update_message(
                message_id=msg.id,
                status="AWAITING_APPROVAL",
                last_error="Attachment set modified or missing; re-approval required.",
            )
            raise HTTPException(
                status_code=409,
                detail="Attachment integrity mismatch; new approval required.",
            )

        att_by_id = {a.id: a for a in db_attachments}
        verified_meta: List[Dict[str, Any]] = []
        dispatch_attachments: List[Dict[str, Any]] = []
        for meta in expected_meta:
            att_id = meta["attachment_id"]
            rec = att_by_id.get(att_id)
            if rec is None or rec.message_id != msg.id or rec.user_id != msg.user_id:
                await self.comms_repo.update_message(
                    message_id=msg.id,
                    status="AWAITING_APPROVAL",
                    last_error="Attachment ownership or reference mismatch; re-approval required.",
                )
                raise HTTPException(
                    status_code=409,
                    detail="Attachment integrity mismatch; new approval required.",
                )
            actual_digest = hashlib.sha256(rec.content_bytes).hexdigest()
            if (
                actual_digest != rec.sha256_digest
                or actual_digest != meta["sha256_digest"]
                or len(rec.content_bytes) != rec.size_bytes
                or len(rec.content_bytes) != meta["size_bytes"]
                or rec.filename != meta["filename"]
                or rec.detected_mime_type != meta["mime_type"]
            ):
                await self.comms_repo.update_message(
                    message_id=msg.id,
                    status="AWAITING_APPROVAL",
                    last_error="Attachment content modified after approval; re-approval required.",
                )
                raise HTTPException(
                    status_code=409,
                    detail="Attachment content modified after approval; new approval required.",
                )
            verified_meta.append(meta)
            dispatch_attachments.append(
                {
                    "filename": rec.filename,
                    "mime_type": rec.detected_mime_type,
                    "content_bytes": rec.content_bytes,
                }
            )

        # Mandatory approval + exact content-hash validation (auto_approved_by_step cannot bypass)
        requires_approval = (
            decision.requires_approval
            or bool(verified_meta)
            or msg.action_category in {
                "external_email_send",
                "civic_authority_correspondence",
                "thread_reply",
                "followup_message",
                "external_attachment_send",
            }
        )
        if requires_approval:
            if not msg.approval_id:
                await self.comms_repo.update_message(message_id=msg.id, status="AWAITING_APPROVAL")
                raise HTTPException(
                    status_code=409,
                    detail="Message requires an explicit approval record before dispatch.",
                )
            from app.agents.pg_tools_base import verify_persisted_approval

            try:
                appr = await verify_persisted_approval(
                    self.session,
                    approval_id=msg.approval_id,
                    authorized_user_ids=[msg.user_id],
                    expected_task_id=msg.task_id,
                    expected_step_id=msg.step_id,
                    expected_specialist_agent="communications",
                    expected_resource_keys={"message_id": msg.id} if msg.task_id and msg.step_id else None,
                    consume=False,
                )
            except HTTPException:
                await self.comms_repo.update_message(message_id=msg.id, status="AWAITING_APPROVAL")
                raise HTTPException(status_code=409, detail="Message requires valid unexpired user approval before dispatch.")
            expected_hash = (appr.proposed_payload or {}).get("content_hash")
            actual_hash = compute_message_content_hash(
                recipient_email=msg.recipient_email,
                subject=msg.subject,
                body_text=msg.body_text,
                attachments=verified_meta,
            )
            if not expected_hash or actual_hash != expected_hash:
                await self.comms_repo.update_message(
                    message_id=msg.id,
                    status="AWAITING_APPROVAL",
                    last_error="Message content modified after approval; re-approval required.",
                )
                raise HTTPException(
                    status_code=409,
                    detail="Message content modified after approval; new approval required.",
                )

        if not msg.recipient_email or not _EMAIL_RE.match(msg.recipient_email.strip()):
            failed = await self.comms_repo.update_message(
                message_id=msg.id,
                status="FAILED",
                last_error="Missing or invalid verified recipient email address.",
            )
            assert failed is not None
            return failed

        acct = await self.comms_repo.get_active_account_for_user(msg.user_id)
        if acct is None or acct.user_id != msg.user_id or not acct.encrypted_access_token:
            failed = await self.comms_repo.update_message(
                message_id=msg.id,
                status="FAILED",
                last_error="No connected Gmail OAuth account found for user.",
            )
            assert failed is not None
            return failed
        if "https://www.googleapis.com/auth/gmail.send" not in (acct.scopes_json or []):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Connected Gmail account is read-only and lacks 'gmail.send' permission.",
            )

        try:
            access_tok = await self._ensure_valid_access_token(acct)
        except Exception as exc:
            failed = await self.comms_repo.update_message(
                message_id=msg.id,
                status="FAILED",
                last_error=str(exc)[:300],
            )
            assert failed is not None
            return failed

        rfc_mid = msg.rfc_message_id or f"<stage-{msg.id}@stage.local>"
        attempt_id = f"datt-{uuid.uuid4().hex[:12]}"
        async with self.session.begin_nested():
            locked = await self.comms_repo.acquire_sending_lock(
                message_id=msg.id,
                user_id=msg.user_id,
                attempt_id=attempt_id,
                rfc_message_id=rfc_mid,
            )
            if locked is None:
                raise HTTPException(
                    status_code=409,
                    detail="Message dispatch is already in progress or ineligible for resend.",
                )

            if requires_approval:
                assert msg.approval_id is not None
                consumed_appr = await self.agentic_repo.consume_approval(
                    approval_id=msg.approval_id,
                    step_id=msg.step_id,
                )
                if consumed_appr is None:
                    raise HTTPException(
                        status_code=409,
                        detail="Approval expired or already consumed; re-approval required.",
                    )

        thread = await self.comms_repo.get_thread(locked.thread_id)
        try:
            try:
                res = await self._send_with_optional_rfc_id(
                    access_token=access_tok,
                    to_email=locked.recipient_email or "",
                    subject=locked.subject,
                    body_text=locked.body_text,
                    thread_id=thread.provider_thread_id if thread else None,
                    attachments=dispatch_attachments,
                    rfc_message_id=rfc_mid,
                )
            except GmailAuthError:
                # HTTP 401 from Gmail: refresh once and retry without creating duplicate send
                access_tok = await self._ensure_valid_access_token(acct, force_refresh=True)
                res = await self._send_with_optional_rfc_id(
                    access_token=access_tok,
                    to_email=locked.recipient_email or "",
                    subject=locked.subject,
                    body_text=locked.body_text,
                    thread_id=thread.provider_thread_id if thread else None,
                    attachments=dispatch_attachments,
                    rfc_message_id=rfc_mid,
                )

            pmid = res.get("id")
            ptid = res.get("threadId")
            return await self._finalize_sent_message(
                msg=locked, account_id=acct.id, provider_message_id=pmid, provider_thread_id=ptid
            )
        except GmailUncertainOutcomeError as u_exc:
            # Reconcile against Gmail Sent/Messages by rfc822msgid if scope permits
            reconciled: Optional[Dict[str, Any]] = None
            if (
                "https://www.googleapis.com/auth/gmail.readonly" in (acct.scopes_json or [])
                and hasattr(self.provider, "find_message_by_rfc_message_id")
            ):
                reconciled = await self.provider.find_message_by_rfc_message_id(
                    access_token=access_tok, rfc_message_id=rfc_mid
                )
            if reconciled and reconciled.get("id"):
                return await self._finalize_sent_message(
                    msg=locked,
                    account_id=acct.id,
                    provider_message_id=str(reconciled["id"]),
                    provider_thread_id=reconciled.get("threadId"),
                )
            uncertain = await self.comms_repo.update_message(
                message_id=locked.id,
                status="UNKNOWN_OUTCOME",
                last_error=(
                    f"{str(u_exc)[:200]} Automatic resend blocked until outcome is reconciled."
                ),
            )
            assert uncertain is not None
            return uncertain
        except Exception as exc:
            err_msg = str(exc)[:300]
            failed = await self.comms_repo.update_message(
                message_id=locked.id, status="FAILED", last_error=err_msg
            )
            await self.notifications_repo.create_notification(
                role="organiser",
                recipient_id=locked.user_id,
                title=f"Email Dispatch Failed: {locked.subject[:50]}",
                message=err_msg,
                notif_type="alert",
                source_entity_id=locked.id,
                source_entity_type="communication_message",
                dedup_key=f"agentic_comms.failed:{locked.id}:{locked.dispatch_attempts}",
                on_conflict_ignore=True,
            )
            assert failed is not None
            return failed

    async def _send_with_optional_rfc_id(
        self,
        *,
        access_token: str,
        to_email: str,
        subject: str,
        body_text: str,
        thread_id: Optional[str],
        attachments: Optional[List[Dict[str, Any]]],
        rfc_message_id: str,
    ) -> Dict[str, Any]:
        import inspect

        sig = inspect.signature(self.provider.send_email)
        kwargs: Dict[str, Any] = {
            "access_token": access_token,
            "to_email": to_email,
            "subject": subject,
            "body_text": body_text,
            "thread_id": thread_id,
            "attachments": attachments,
        }
        if "rfc_message_id" in sig.parameters:
            kwargs["rfc_message_id"] = rfc_message_id
        return await self.provider.send_email(**kwargs)

    async def _finalize_sent_message(
        self,
        *,
        msg: CommunicationMessageRecord,
        account_id: str,
        provider_message_id: Optional[str],
        provider_thread_id: Optional[str],
    ) -> CommunicationMessageRecord:
        sent = await self.comms_repo.update_message(
            message_id=msg.id,
            status="SENT",
            account_id=account_id,
            provider_message_id=provider_message_id,
            provider_thread_id=provider_thread_id,
            mark_sent=True,
            clear_error=True,
        )
        await self.comms_repo.update_thread(
            thread_id=msg.thread_id, status="ACTIVE", provider_thread_id=provider_thread_id
        )

        # Schedule follow-up within business hours (09:00-18:00) in the user's configured timezone
        from app.services.timezone_service import get_user_timezone

        user_tz_name = await get_user_timezone(self.comms_repo.session, msg.user_id)
        tz = validate_timezone(user_tz_name)
        due_local = clamp_to_working_hours(
            (datetime.now(timezone.utc) + timedelta(hours=48)).astimezone(tz),
            wh_start=9,
            wh_end=18,
            allow_outside=False,
        )
        await self.comms_repo.create_followup(
            thread_id=msg.thread_id,
            message_id=msg.id,
            user_id=msg.user_id,
            due_at=due_local.astimezone(timezone.utc),
            timezone_name=user_tz_name,
        )
        await self.outbox_repo.record_event(
            event_type="agentic_comms.message_sent",
            aggregate_type="communication_message",
            aggregate_id=msg.id,
            payload={
                "message_id": msg.id,
                "provider_message_id": provider_message_id,
                "thread_id": msg.thread_id,
            },
        )
        assert sent is not None
        return sent

    # --- Incoming Reply Processing ---
    async def process_incoming_reply(
        self,
        *,
        thread_id: str,
        sender_email: str,
        subject: str,
        body_text: str,
        provider_message_id: Optional[str] = None,
        current_user: UserRecord,
    ) -> CommunicationMessageRecord:
        thread = await self.comms_repo.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Communication thread not found.")
        if current_user.role != "admin" and thread.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this thread.")

        intel = classify_incoming_reply(body_text)
        inbound = await self.comms_repo.create_message(
            thread_id=thread.id,
            user_id=thread.user_id,
            account_id=thread.account_id,
            task_id=thread.task_id,
            direction="INBOUND",
            recipient_email=sender_email,
            recipient_type=thread.recipient_type,
            subject=subject,
            body_text=body_text,
            action_category="internal_notification",
            status="REPLY_RECEIVED",
            classification=intel["classification"],
            extracted_metadata=intel,
            response_summary=intel["summary"],
            idempotency_key=f"inbound:{provider_message_id}" if provider_message_id else None,
        )
        await self.comms_repo.update_thread(thread_id=thread.id, status="REPLIED")
        # Cancel pending follow-ups automatically when reply arrives
        cancelled_count = await self.comms_repo.cancel_followups_for_thread(
            thread_id=thread.id, user_id=thread.user_id
        )
        await self.reminders_repo.create_reminder(
            user_id=thread.user_id,
            title=f"Review reply ({intel['classification']}): {subject[:60]}",
            category="schedule",
            target_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            dedup_key=f"reply_review:{inbound.id}",
            metadata_json={"thread_id": thread.id, "cancelled_followups": cancelled_count},
            on_conflict_ignore=True,
        )
        await self.notifications_repo.create_notification(
            role="organiser",
            recipient_id=thread.user_id,
            title=f"Reply Received ({intel['classification']}): {subject[:45]}",
            message=intel["summary"],
            notif_type="alert" if intel["requires_human_attention"] else "system",
            source_entity_id=inbound.id,
            source_entity_type="communication_message",
            dedup_key=f"agentic_comms.reply:{inbound.id}",
            on_conflict_ignore=True,
        )
        return inbound

    @staticmethod
    def _extract_gmail_message_fields(msg_json: Dict[str, Any]) -> Dict[str, str]:
        payload = msg_json.get("payload") or {}
        headers = {
            str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in (payload.get("headers") or [])
            if isinstance(h, dict)
        }
        body_text = ""
        body_data = (payload.get("body") or {}).get("data")
        if body_data:
            try:
                body_text = base64.urlsafe_b64decode(body_data + "==").decode("utf-8", errors="replace")
            except Exception:
                body_text = ""
        if not body_text:
            for part in payload.get("parts") or []:
                if part.get("mimeType") == "text/plain" and (part.get("body") or {}).get("data"):
                    try:
                        body_text = base64.urlsafe_b64decode(
                            part["body"]["data"] + "=="
                        ).decode("utf-8", errors="replace")
                        break
                    except Exception:
                        continue
        if not body_text:
            body_text = str(msg_json.get("snippet") or "")
        return {
            "id": str(msg_json.get("id") or ""),
            "threadId": str(msg_json.get("threadId") or ""),
            "from": headers.get("from", ""),
            "subject": headers.get("subject", "(No Subject)"),
            "body": body_text,
        }

    async def sync_incoming_gmail(
        self,
        *,
        current_user: UserRecord,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Incrementally synchronize incoming Gmail replies using Gmail History API."""
        acct = (
            await self.comms_repo.get_account_internal(account_id)
            if account_id
            else await self.comms_repo.get_active_account_for_user(current_user.id)
        )
        if acct is None or not acct.encrypted_access_token:
            raise HTTPException(status_code=404, detail="No connected Gmail account found.")
        if current_user.role != "admin" and acct.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this account.")
        if acct.status != "CONNECTED":
            raise HTTPException(status_code=400, detail=f"Account status is '{acct.status}', not CONNECTED.")
        if "https://www.googleapis.com/auth/gmail.readonly" not in (acct.scopes_json or []):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Connected Gmail account lacks 'gmail.readonly' permission.",
            )

        try:
            access_tok = await self._ensure_valid_access_token(acct)
        except GmailAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except GmailProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        # Initialize cursor if missing without scanning full inbox
        if not acct.history_cursor:
            profile = await self.provider.get_profile(access_token=access_tok)
            baseline = str(profile.get("historyId") or "")
            if baseline:
                await self.comms_repo.update_history_cursor(account_id=acct.id, history_cursor=baseline)
            return {"status": "cursor_initialized", "history_cursor": baseline, "processed_replies": 0}

        try:
            hist = await self.provider.list_history(
                access_token=access_tok, start_history_id=acct.history_cursor
            )
        except GmailHistoryExpiredError:
            profile = await self.provider.get_profile(access_token=access_tok)
            new_cursor = str(profile.get("historyId") or "")
            if new_cursor:
                await self.comms_repo.update_history_cursor(account_id=acct.id, history_cursor=new_cursor)
            return {
                "status": "cursor_reset_after_expiry",
                "history_cursor": new_cursor,
                "processed_replies": 0,
            }

        processed_ids: List[str] = []
        seen_msg_ids: set[str] = set()
        for h_entry in hist.get("history") or []:
            for added in h_entry.get("messagesAdded") or []:
                m_meta = added.get("message") or {}
                mid = str(m_meta.get("id") or "")
                ptid = str(m_meta.get("threadId") or "")
                if not mid or mid in seen_msg_ids:
                    continue
                seen_msg_ids.add(mid)
                thread = (
                    await self.comms_repo.get_thread_by_provider_id(
                        user_id=acct.user_id, provider_thread_id=ptid
                    )
                    if ptid
                    else None
                )
                if thread is None:
                    continue
                full_msg = await self.provider.get_message(access_token=access_tok, message_id=mid)
                fields = self._extract_gmail_message_fields(full_msg)
                # Skip self-sent outbound messages
                if acct.account_email.lower() in fields["from"].lower():
                    continue
                inbound = await self.process_incoming_reply(
                    thread_id=thread.id,
                    sender_email=fields["from"] or "unknown@example.com",
                    subject=fields["subject"],
                    body_text=fields["body"],
                    provider_message_id=mid,
                    current_user=current_user,
                )
                processed_ids.append(inbound.id)

        next_cursor = str(hist.get("historyId") or acct.history_cursor)
        await self.comms_repo.update_history_cursor(account_id=acct.id, history_cursor=next_cursor)
        return {
            "status": "synced",
            "history_cursor": next_cursor,
            "processed_replies": len(processed_ids),
            "message_ids": processed_ids,
        }
