"""PostgreSQL + Gmail OAuth2 Autonomous Communications Engine (Task 21C)."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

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
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_scheduling_engine import clamp_to_working_hours, validate_timezone

logger = logging.getLogger("stage.comms")

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


def _get_fernet() -> Fernet:
    raw = os.getenv("STAGE_TOKEN_ENCRYPTION_KEY") or os.getenv("JWT_SECRET") or "stage-v3-dev-comms-key"
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")


class GmailHistoryExpiredError(Exception):
    """Raised when Gmail History API returns 404 for an expired startHistoryId."""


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
            "attachments": attachments or [],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_oauth_redirect_uri(redirect_uri: str) -> str:
    clean = (redirect_uri or "").strip()
    if not clean:
        raise HTTPException(status_code=400, detail="redirect_uri is required.")
    allowed_prefixes = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    extra = os.getenv("ALLOWED_OAUTH_REDIRECT_URIS", "")
    for item in extra.split(","):
        if item.strip():
            allowed_prefixes.append(item.strip().rstrip("/"))
    if not any(clean.startswith(prefix) for prefix in allowed_prefixes):
        raise HTTPException(
            status_code=400,
            detail=f"Untrusted OAuth redirect_uri '{clean}'. Must match an allowed callback origin.",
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
    ) -> Dict[str, Any]: ...
    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]: ...
    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]: ...
    async def revoke_token(self, *, token: str) -> None: ...


class GmailOAuthProvider:
    """Google OAuth2 + Gmail API v1 client using httpx."""

    AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    REVOKE_URL = "https://oauth2.googleapis.com/revoke"
    PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
    SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
    HISTORY_URL = "https://gmail.googleapis.com/gmail/v1/users/me/history"
    MESSAGE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

    def __init__(self, *, client_id: Optional[str] = None, client_secret: Optional[str] = None) -> None:
        self.client_id = client_id or os.getenv("GOOGLE_OAUTH_CLIENT_ID") or ""
        self.client_secret = client_secret or os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or ""

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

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
            raise RuntimeError("Gmail OAuth credentials are not configured.")
        async with httpx.AsyncClient(timeout=15.0) as client:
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
            resp.raise_for_status()
            return resp.json()

    async def refresh_access_token(self, *, refresh_token: str) -> Dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Gmail OAuth credentials are not configured.")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                self.TOKEN_URL,
                data={
                    "refresh_token": refresh_token,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "refresh_token",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def get_profile(self, *, access_token: str) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                self.PROFILE_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            return resp.json()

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
        msg = EmailMessage()
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body_text)
        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
        payload: Dict[str, Any] = {"raw": raw_b64}
        if thread_id:
            payload["threadId"] = thread_id

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                self.SEND_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()

    async def revoke_token(self, *, token: str) -> None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(self.REVOKE_URL, params={"token": token})

    async def list_history(self, *, access_token: str, start_history_id: str) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                self.HISTORY_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                params={"startHistoryId": start_history_id, "historyTypes": "messageAdded"},
            )
            if resp.status_code == 404:
                raise GmailHistoryExpiredError(
                    f"Gmail historyId '{start_history_id}' expired (HTTP 404)."
                )
            resp.raise_for_status()
            return resp.json()

    async def get_message(self, *, access_token: str, message_id: str) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{self.MESSAGE_URL}/{message_id}",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"format": "full"},
            )
            resp.raise_for_status()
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

        acct = await self.comms_repo.upsert_account(
            user_id=user_id,
            provider="gmail",
            account_email=email_addr,
            display_name=email_addr,
            scopes=GMAIL_SCOPES,
            encrypted_access_token=encrypt_secret(access_tok),
            encrypted_refresh_token=encrypt_secret(refresh_tok) if refresh_tok else None,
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
                logger.warning("Remote OAuth revoke failed (proceeding with local revoke): %s", exc)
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

    def validate_attachments(self, attachments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        validated: List[Dict[str, Any]] = []
        for att in attachments:
            ref = str(att.get("source_ref") or "").strip()
            if ".." in ref or ref.startswith("/etc") or ref.startswith("/System"):
                raise HTTPException(status_code=403, detail=f"Unsafe attachment path blocked: '{ref}'")
            size_b = int(att.get("size_bytes") or 0)
            if size_b > _MAX_ATTACHMENT_BYTES:
                raise HTTPException(status_code=400, detail="Attachment exceeds 10MB limit.")
            validated.append(
                {
                    "name": str(att.get("name") or "attachment.pdf"),
                    "mime_type": str(att.get("mime_type") or "application/pdf"),
                    "source_ref": ref,
                    "size_bytes": size_b,
                    "verified": True,
                }
            )
        return validated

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
        safe_attachments = self.validate_attachments(attachments or [])

        decision = await self.policy.evaluate_action(
            user_id=current_user.id,
            action_category=action_category,
        )
        if safe_attachments:
            att_dec = await self.policy.evaluate_action(
                user_id=current_user.id,
                action_category="external_attachment_send",
            )
            if not att_dec.allowed:
                decision = att_dec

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
        elif decision.requires_approval:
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
            attachments_json=safe_attachments,
            action_category=action_category,
            status=initial_status,  # type: ignore[arg-type]
            idempotency_key=idempotency_key,
        )

        if initial_status == "AWAITING_APPROVAL" and task_id and step_id:
            content_hash = compute_message_content_hash(
                recipient_email=recipient_email,
                subject=subject,
                body_text=body_text,
                attachments=safe_attachments,
            )
            appr = await self.agentic_repo.create_approval(
                task_id=task_id,
                step_id=step_id,
                user_id=current_user.id,
                action_category=action_category,
                specialist_agent="communications",
                title=f"Send {recipient_type} email: {subject[:60]}",
                reason=decision.reason,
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
                    "attachments": safe_attachments,
                    "content_hash": content_hash,
                },
            )
            updated = await self.comms_repo.update_message(message_id=msg.id, approval_id=appr.id)
            assert updated is not None
            msg = updated

        return msg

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

        # Idempotency: already sent with provider_message_id
        if msg.status == "SENT" and msg.provider_message_id:
            return msg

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

        if decision.requires_approval:
            if msg.approval_id:
                appr = await self.agentic_repo.get_approval(msg.approval_id)
                if appr is None or appr.status != "APPROVED":
                    await self.comms_repo.update_message(message_id=msg.id, status="AWAITING_APPROVAL")
                    raise HTTPException(status_code=409, detail="Message requires user approval before dispatch.")
                expected_hash = (appr.proposed_payload or {}).get("content_hash")
                if expected_hash:
                    actual_hash = compute_message_content_hash(
                        recipient_email=msg.recipient_email,
                        subject=msg.subject,
                        body_text=msg.body_text,
                        attachments=msg.attachments_json,
                    )
                    if actual_hash != expected_hash:
                        await self.comms_repo.update_message(
                            message_id=msg.id,
                            status="AWAITING_APPROVAL",
                            last_error="Message content modified after approval; re-approval required.",
                        )
                        raise HTTPException(
                            status_code=409,
                            detail="Message content modified after approval; new approval required.",
                        )
            elif msg.status != "APPROVED" and not auto_approved_by_step:
                await self.comms_repo.update_message(message_id=msg.id, status="AWAITING_APPROVAL")
                raise HTTPException(status_code=409, detail="Message requires user approval before dispatch.")

        if not msg.recipient_email or not _EMAIL_RE.match(msg.recipient_email.strip()):
            failed = await self.comms_repo.update_message(
                message_id=msg.id,
                status="FAILED",
                last_error="Missing or invalid verified recipient email address.",
            )
            assert failed is not None
            return failed

        acct = await self.comms_repo.get_active_account_for_user(msg.user_id)
        if acct is None or not acct.encrypted_access_token:
            failed = await self.comms_repo.update_message(
                message_id=msg.id,
                status="FAILED",
                last_error="No connected Gmail OAuth account found for user.",
            )
            assert failed is not None
            return failed

        access_tok = decrypt_secret(acct.encrypted_access_token)
        # Refresh expired token if needed
        if acct.token_expires_at and acct.token_expires_at <= datetime.now(timezone.utc):
            if not acct.encrypted_refresh_token:
                await self.comms_repo.update_account_tokens(
                    account_id=acct.id, status="EXPIRED", last_error="Missing refresh token."
                )
                failed = await self.comms_repo.update_message(
                    message_id=msg.id, status="FAILED", last_error="OAuth token expired and cannot refresh."
                )
                assert failed is not None
                return failed
            refreshed = await self.provider.refresh_access_token(
                refresh_token=decrypt_secret(acct.encrypted_refresh_token)
            )
            access_tok = refreshed["access_token"]
            exp_s = int(refreshed.get("expires_in", 3600))
            await self.comms_repo.update_account_tokens(
                account_id=acct.id,
                encrypted_access_token=encrypt_secret(access_tok),
                token_expires_at=datetime.now(timezone.utc) + timedelta(seconds=exp_s),
                status="CONNECTED",
            )

        await self.comms_repo.update_message(
            message_id=msg.id,
            status="SENDING",
            dispatch_attempts=msg.dispatch_attempts + 1,
            clear_error=True,
        )
        thread = await self.comms_repo.get_thread(msg.thread_id)
        try:
            res = await self.provider.send_email(
                access_token=access_tok,
                to_email=msg.recipient_email,
                subject=msg.subject,
                body_text=msg.body_text,
                thread_id=thread.provider_thread_id if thread else None,
                attachments=msg.attachments_json,
            )
            pmid = res.get("id")
            ptid = res.get("threadId")
            sent = await self.comms_repo.update_message(
                message_id=msg.id,
                status="SENT",
                account_id=acct.id,
                provider_message_id=pmid,
                provider_thread_id=ptid,
                mark_sent=True,
                clear_error=True,
            )
            await self.comms_repo.update_thread(
                thread_id=msg.thread_id, status="ACTIVE", provider_thread_id=ptid
            )

            # Schedule follow-up within business hours (09:00-18:00)
            tz = validate_timezone("Asia/Kolkata")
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
            )
            await self.outbox_repo.record_event(
                event_type="agentic_comms.message_sent",
                aggregate_type="communication_message",
                aggregate_id=msg.id,
                payload={"message_id": msg.id, "provider_message_id": pmid, "thread_id": msg.thread_id},
            )
            assert sent is not None
            return sent
        except Exception as exc:
            err_msg = str(exc)[:300]
            failed = await self.comms_repo.update_message(
                message_id=msg.id, status="FAILED", last_error=err_msg
            )
            await self.notifications_repo.create_notification(
                role="organiser",
                recipient_id=msg.user_id,
                title=f"Email Dispatch Failed: {msg.subject[:50]}",
                message=err_msg,
                notif_type="alert",
                source_entity_id=msg.id,
                source_entity_type="communication_message",
                dedup_key=f"agentic_comms.failed:{msg.id}:{msg.dispatch_attempts + 1}",
                on_conflict_ignore=True,
            )
            assert failed is not None
            return failed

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

        access_tok = decrypt_secret(acct.encrypted_access_token)
        if acct.token_expires_at and acct.token_expires_at <= datetime.now(timezone.utc):
            if not acct.encrypted_refresh_token:
                raise HTTPException(status_code=401, detail="OAuth token expired and no refresh token is stored.")
            refreshed = await self.provider.refresh_access_token(
                refresh_token=decrypt_secret(acct.encrypted_refresh_token)
            )
            access_tok = refreshed["access_token"]
            exp_s = int(refreshed.get("expires_in", 3600))
            await self.comms_repo.update_account_tokens(
                account_id=acct.id,
                encrypted_access_token=encrypt_secret(access_tok),
                token_expires_at=datetime.now(timezone.utc) + timedelta(seconds=exp_s),
                status="CONNECTED",
            )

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
