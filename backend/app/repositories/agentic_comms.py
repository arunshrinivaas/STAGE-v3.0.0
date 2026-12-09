"""PostgreSQL repository for STAGE Autonomous Communications & Correspondence Engine (Task 21C)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import DuplicateEntityError, RepositoryIntegrityError

AccountStatus = Literal["CONNECTED", "REVOKED", "ERROR", "EXPIRED"]
ContactType = Literal["performer", "venue_provider", "organiser", "civic_authority", "cause_partner"]
VerificationStatus = Literal["VERIFIED", "UNVERIFIED", "MISSING_CONTACT"]
MessageStatus = Literal[
    "DRAFTED",
    "AWAITING_APPROVAL",
    "APPROVED",
    "SENDING",
    "SENT",
    "REPLY_RECEIVED",
    "FAILED",
    "UNKNOWN_OUTCOME",
    "REJECTED",
    "CANCELLED",
]
FollowupStatus = Literal["SCHEDULED", "SENT", "CANCELLED", "ESCALATED", "FAILED"]


def _coerce_json_dict(v: Any) -> dict[str, Any]:
    if v is None:
        return {}
    if isinstance(v, str):
        return json.loads(v) if v.strip() else {}
    return v if isinstance(v, dict) else {}


def _coerce_json_list(v: Any) -> list[Any]:
    if v is None:
        return []
    if isinstance(v, str):
        parsed = json.loads(v) if v.strip() else []
        return parsed if isinstance(parsed, list) else []
    return v if isinstance(v, list) else []


class CommunicationAccountPublicRecord(BaseModel):
    """Public representation of a connected email account (never exposes tokens)."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    provider: str
    account_email: str
    display_name: str | None = None
    scopes_json: list[str] = Field(default_factory=list)
    token_expires_at: datetime | None = None
    status: AccountStatus = "CONNECTED"
    verified_at: datetime | None = None
    history_cursor: str | None = None
    last_history_sync_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("scopes_json", mode="before")
    @classmethod
    def _v_scopes(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_json_list(v)]


class CommunicationAccountInternalRecord(CommunicationAccountPublicRecord):
    """Internal server-only account record including encrypted token ciphertext."""
    encrypted_access_token: str | None = None
    encrypted_refresh_token: str | None = None


class CommunicationContactRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    contact_type: ContactType
    entity_id: str | None = None
    name: str
    email: str | None = None
    channel: str = "email"
    source: str
    verification_status: VerificationStatus = "UNVERIFIED"
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class CommunicationThreadRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    account_id: str | None = None
    task_id: str | None = None
    event_id: str | None = None
    provider_thread_id: str | None = None
    subject: str
    recipient_type: str
    status: str = "ACTIVE"
    last_message_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class CommunicationMessageRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    thread_id: str
    user_id: str
    account_id: str | None = None
    task_id: str | None = None
    step_id: str | None = None
    direction: Literal["OUTBOUND", "INBOUND"] = "OUTBOUND"
    recipient_email: str | None = None
    recipient_name: str | None = None
    recipient_type: str
    subject: str
    body_text: str
    attachments_json: list[dict[str, Any]] = Field(default_factory=list)
    action_category: str = "external_email_send"
    status: MessageStatus = "DRAFTED"
    approval_id: str | None = None
    idempotency_key: str | None = None
    rfc_message_id: str | None = None
    dispatch_attempt_id: str | None = None
    provider_message_id: str | None = None
    provider_thread_id: str | None = None
    dispatch_attempts: int = 0
    last_error: str | None = None
    classification: str | None = None
    extracted_metadata: dict[str, Any] = Field(default_factory=dict)
    response_summary: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("attachments_json", mode="before")
    @classmethod
    def _v_att(cls, v: Any) -> list[dict[str, Any]]:
        return [x for x in _coerce_json_list(v) if isinstance(x, dict)]

    @field_validator("extracted_metadata", mode="before")
    @classmethod
    def _v_ext(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class CommunicationAttachmentRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    message_id: str
    user_id: str
    filename: str
    detected_mime_type: str
    size_bytes: int
    sha256_digest: str
    content_bytes: bytes = Field(exclude=True)
    created_at: datetime


class CommunicationFollowupRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    thread_id: str
    message_id: str
    user_id: str
    schedule_item_id: str | None = None
    due_at: datetime
    attempt_count: int = 0
    max_followups: int = 2
    min_interval_hours: int = 48
    business_hours_only: bool = True
    timezone: str = "Asia/Kolkata"
    status: FollowupStatus = "SCHEDULED"
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


_ACCT_PUBLIC_COLS = """
    id, user_id, provider, account_email, display_name, scopes_json,
    token_expires_at, status, verified_at, history_cursor, last_history_sync_at,
    last_error, created_at, updated_at
"""
_ACCT_INTERNAL_COLS = f"{_ACCT_PUBLIC_COLS}, encrypted_access_token, encrypted_refresh_token"
_CONTACT_COLS = """
    id, user_id, contact_type, entity_id, name, email, channel,
    source, verification_status, metadata_json, created_at
"""
_THREAD_COLS = """
    id, user_id, account_id, task_id, event_id, provider_thread_id,
    subject, recipient_type, status, last_message_at, created_at, updated_at
"""
_MSG_COLS = """
    id, thread_id, user_id, account_id, task_id, step_id, direction,
    recipient_email, recipient_name, recipient_type, subject, body_text,
    attachments_json, action_category, status, approval_id, idempotency_key,
    rfc_message_id, dispatch_attempt_id,
    provider_message_id, provider_thread_id, dispatch_attempts, last_error,
    classification, extracted_metadata, response_summary, sent_at, created_at, updated_at
"""
_FOLLOWUP_COLS = """
    id, thread_id, message_id, user_id, schedule_item_id, due_at,
    attempt_count, max_followups, min_interval_hours, business_hours_only,
    timezone, status, last_error, created_at, updated_at
"""


class AgenticCommsRepository(BaseAsyncRepository):
    """PostgreSQL repository for OAuth communication accounts, contacts, threads, messages, and follow-ups."""

    # --- Accounts ---
    async def upsert_account(
        self,
        *,
        user_id: str,
        provider: str,
        account_email: str,
        display_name: str | None,
        scopes: list[str],
        encrypted_access_token: str | None,
        encrypted_refresh_token: str | None,
        token_expires_at: datetime | None,
    ) -> CommunicationAccountPublicRecord:
        aid = f"cacc-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO communication_accounts (
                    id, user_id, provider, account_email, display_name, scopes_json,
                    encrypted_access_token, encrypted_refresh_token, token_expires_at,
                    status, verified_at, last_error
                )
                VALUES (
                    :id, :user_id, :provider, :email, :display_name, CAST(:scopes AS jsonb),
                    :enc_acc, :enc_ref, :exp, 'CONNECTED', NOW(), NULL
                )
                ON CONFLICT (user_id, provider, LOWER(account_email)) WHERE status != 'REVOKED'
                DO UPDATE SET
                    display_name = COALESCE(EXCLUDED.display_name, communication_accounts.display_name),
                    scopes_json = EXCLUDED.scopes_json,
                    encrypted_access_token = EXCLUDED.encrypted_access_token,
                    encrypted_refresh_token = COALESCE(
                        EXCLUDED.encrypted_refresh_token,
                        communication_accounts.encrypted_refresh_token
                    ),
                    token_expires_at = EXCLUDED.token_expires_at,
                    status = 'CONNECTED',
                    verified_at = NOW(),
                    last_error = NULL,
                    updated_at = NOW()
                RETURNING {_ACCT_PUBLIC_COLS}
                """
            ),
            {
                "id": aid,
                "user_id": user_id,
                "provider": provider,
                "email": account_email,
                "display_name": display_name,
                "scopes": json.dumps(scopes),
                "enc_acc": encrypted_access_token,
                "enc_ref": encrypted_refresh_token,
                "exp": token_expires_at,
            },
            operation="agentic_comms.upsert_account",
        )
        return CommunicationAccountPublicRecord.model_validate(row)

    async def list_accounts_for_user(self, user_id: str) -> list[CommunicationAccountPublicRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"SELECT {_ACCT_PUBLIC_COLS} FROM communication_accounts "
                "WHERE user_id = :uid ORDER BY created_at DESC"
            ),
            {"uid": user_id},
            operation="agentic_comms.list_accounts_for_user",
        )
        return [CommunicationAccountPublicRecord.model_validate(r) for r in rows]

    async def get_account_internal(self, account_id: str) -> CommunicationAccountInternalRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_ACCT_INTERNAL_COLS} FROM communication_accounts WHERE id = :aid LIMIT 1"),
            {"aid": account_id},
            operation="agentic_comms.get_account_internal",
        )
        return CommunicationAccountInternalRecord.model_validate(row) if row is not None else None

    async def get_active_account_for_user(self, user_id: str) -> CommunicationAccountInternalRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_ACCT_INTERNAL_COLS} FROM communication_accounts "
                "WHERE user_id = :uid AND status = 'CONNECTED' ORDER BY updated_at DESC LIMIT 1"
            ),
            {"uid": user_id},
            operation="agentic_comms.get_active_account_for_user",
        )
        return CommunicationAccountInternalRecord.model_validate(row) if row is not None else None

    async def update_account_tokens(
        self,
        *,
        account_id: str,
        encrypted_access_token: str | None = None,
        encrypted_refresh_token: str | None = None,
        token_expires_at: datetime | None = None,
        status: AccountStatus | None = None,
        last_error: str | None = None,
    ) -> CommunicationAccountPublicRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_accounts
                SET encrypted_access_token = COALESCE(CAST(:enc_acc AS text), encrypted_access_token),
                    encrypted_refresh_token = COALESCE(CAST(:enc_ref AS text), encrypted_refresh_token),
                    token_expires_at = COALESCE(CAST(:exp AS timestamptz), token_expires_at),
                    status = COALESCE(CAST(:status AS text), status),
                    last_error = COALESCE(CAST(:err AS text), last_error),
                    updated_at = NOW()
                WHERE id = :aid
                RETURNING {_ACCT_PUBLIC_COLS}
                """
            ),
            {
                "aid": account_id,
                "enc_acc": encrypted_access_token,
                "enc_ref": encrypted_refresh_token,
                "exp": token_expires_at,
                "status": status,
                "err": last_error,
            },
            operation="agentic_comms.update_account_tokens",
        )
        return CommunicationAccountPublicRecord.model_validate(row) if row is not None else None

    async def update_history_cursor(
        self, *, account_id: str, history_cursor: str
    ) -> CommunicationAccountPublicRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_accounts
                SET history_cursor = :cursor,
                    last_history_sync_at = NOW(),
                    updated_at = NOW()
                WHERE id = :aid
                RETURNING {_ACCT_PUBLIC_COLS}
                """
            ),
            {"aid": account_id, "cursor": history_cursor},
            operation="agentic_comms.update_history_cursor",
        )
        return CommunicationAccountPublicRecord.model_validate(row) if row is not None else None

    async def create_oauth_state(
        self,
        *,
        state: str,
        user_id: str,
        provider: str,
        redirect_uri: str,
        ttl_seconds: int = 600,
    ) -> None:
        await self.session.execute(
            text(
                """
                INSERT INTO communication_oauth_states (
                    state, user_id, provider, redirect_uri, expires_at
                )
                VALUES (
                    :state, :uid, :provider, :redirect_uri,
                    NOW() + make_interval(secs => :ttl)
                )
                """
            ),
            {
                "state": state,
                "uid": user_id,
                "provider": provider,
                "redirect_uri": redirect_uri,
                "ttl": max(60, int(ttl_seconds)),
            },
        )

    async def consume_oauth_state(
        self,
        *,
        state: str,
        user_id: str,
        provider: str = "gmail",
    ) -> str | None:
        """Atomically consume a single-use CSRF state token bound to user_id."""
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE communication_oauth_states
                SET consumed_at = NOW()
                WHERE state = :state
                  AND user_id = :uid
                  AND provider = :provider
                  AND consumed_at IS NULL
                  AND expires_at > NOW()
                RETURNING redirect_uri
                """
            ),
            {"state": state, "uid": user_id, "provider": provider},
            operation="agentic_comms.consume_oauth_state",
        )
        return str(row["redirect_uri"]) if row is not None else None

    async def revoke_account(self, *, account_id: str, user_id: str) -> CommunicationAccountPublicRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_accounts
                SET status = 'REVOKED',
                    encrypted_access_token = NULL,
                    encrypted_refresh_token = NULL,
                    updated_at = NOW()
                WHERE id = :aid AND user_id = :uid
                RETURNING {_ACCT_PUBLIC_COLS}
                """
            ),
            {"aid": account_id, "uid": user_id},
            operation="agentic_comms.revoke_account",
        )
        return CommunicationAccountPublicRecord.model_validate(row) if row is not None else None

    # --- Contacts ---
    async def create_contact(
        self,
        *,
        user_id: str,
        contact_type: ContactType,
        name: str,
        email: str | None,
        source: str,
        verification_status: VerificationStatus,
        entity_id: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> CommunicationContactRecord:
        cid = f"ccon-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO communication_contacts (
                    id, user_id, contact_type, entity_id, name, email,
                    source, verification_status, metadata_json
                )
                VALUES (
                    :id, :uid, :ctype, :eid, :name, :email,
                    :source, :vstatus, CAST(:meta AS jsonb)
                )
                RETURNING {_CONTACT_COLS}
                """
            ),
            {
                "id": cid,
                "uid": user_id,
                "ctype": contact_type,
                "eid": entity_id,
                "name": name,
                "email": email,
                "source": source,
                "vstatus": verification_status,
                "meta": json.dumps(metadata_json or {}, default=str),
            },
            operation="agentic_comms.create_contact",
        )
        return CommunicationContactRecord.model_validate(row)

    async def list_contacts_for_user(self, user_id: str) -> list[CommunicationContactRecord]:
        rows = await self._fetch_all_mappings(
            text(f"SELECT {_CONTACT_COLS} FROM communication_contacts WHERE user_id = :uid ORDER BY created_at DESC"),
            {"uid": user_id},
            operation="agentic_comms.list_contacts_for_user",
        )
        return [CommunicationContactRecord.model_validate(r) for r in rows]

    # --- Threads & Messages ---
    async def create_thread(
        self,
        *,
        user_id: str,
        subject: str,
        recipient_type: str,
        account_id: str | None = None,
        task_id: str | None = None,
        event_id: str | None = None,
        provider_thread_id: str | None = None,
    ) -> CommunicationThreadRecord:
        tid = f"cthr-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO communication_threads (
                    id, user_id, account_id, task_id, event_id,
                    provider_thread_id, subject, recipient_type, status
                )
                VALUES (
                    :id, :uid, :aid, :task_id, :event_id,
                    :ptid, :subject, :rtype, 'ACTIVE'
                )
                RETURNING {_THREAD_COLS}
                """
            ),
            {
                "id": tid,
                "uid": user_id,
                "aid": account_id,
                "task_id": task_id,
                "event_id": event_id,
                "ptid": provider_thread_id,
                "subject": subject,
                "rtype": recipient_type,
            },
            operation="agentic_comms.create_thread",
        )
        return CommunicationThreadRecord.model_validate(row)

    async def get_thread(self, thread_id: str) -> CommunicationThreadRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_THREAD_COLS} FROM communication_threads WHERE id = :tid LIMIT 1"),
            {"tid": thread_id},
            operation="agentic_comms.get_thread",
        )
        return CommunicationThreadRecord.model_validate(row) if row is not None else None

    async def get_thread_by_provider_id(
        self, *, user_id: str, provider_thread_id: str
    ) -> CommunicationThreadRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_THREAD_COLS} FROM communication_threads "
                "WHERE user_id = :uid AND provider_thread_id = :ptid LIMIT 1"
            ),
            {"uid": user_id, "ptid": provider_thread_id},
            operation="agentic_comms.get_thread_by_provider_id",
        )
        return CommunicationThreadRecord.model_validate(row) if row is not None else None

    async def update_thread(
        self,
        *,
        thread_id: str,
        status: str | None = None,
        provider_thread_id: str | None = None,
    ) -> CommunicationThreadRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_threads
                SET status = COALESCE(CAST(:status AS text), status),
                    provider_thread_id = COALESCE(CAST(:ptid AS text), provider_thread_id),
                    last_message_at = NOW(),
                    updated_at = NOW()
                WHERE id = :tid
                RETURNING {_THREAD_COLS}
                """
            ),
            {"tid": thread_id, "status": status, "ptid": provider_thread_id},
            operation="agentic_comms.update_thread",
        )
        return CommunicationThreadRecord.model_validate(row) if row is not None else None

    async def get_message_by_idempotency(
        self, *, user_id: str, idempotency_key: str
    ) -> CommunicationMessageRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_MSG_COLS} FROM communication_messages "
                "WHERE user_id = :uid AND idempotency_key = :idem LIMIT 1"
            ),
            {"uid": user_id, "idem": idempotency_key},
            operation="agentic_comms.get_message_by_idempotency",
        )
        return CommunicationMessageRecord.model_validate(row) if row is not None else None

    async def create_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        recipient_type: str,
        subject: str,
        body_text: str,
        direction: Literal["OUTBOUND", "INBOUND"] = "OUTBOUND",
        recipient_email: str | None = None,
        recipient_name: str | None = None,
        account_id: str | None = None,
        task_id: str | None = None,
        step_id: str | None = None,
        attachments_json: list[dict[str, Any]] | None = None,
        action_category: str = "external_email_send",
        status: MessageStatus = "DRAFTED",
        approval_id: str | None = None,
        idempotency_key: str | None = None,
        classification: str | None = None,
        extracted_metadata: dict[str, Any] | None = None,
        response_summary: str | None = None,
    ) -> CommunicationMessageRecord:
        if idempotency_key:
            existing = await self.get_message_by_idempotency(
                user_id=user_id, idempotency_key=idempotency_key
            )
            if existing is not None:
                return existing

        mid = f"cmsg-{uuid.uuid4().hex[:12]}"
        rfc_mid = f"<stage-{mid}@stage.local>" if direction == "OUTBOUND" else None
        try:
            row = await self._fetch_one_mapping(
                text(
                    f"""
                    INSERT INTO communication_messages (
                        id, thread_id, user_id, account_id, task_id, step_id, direction,
                        recipient_email, recipient_name, recipient_type, subject, body_text,
                        attachments_json, action_category, status, approval_id, idempotency_key,
                        rfc_message_id, classification, extracted_metadata, response_summary
                    )
                    VALUES (
                        :id, :tid, :uid, :aid, :task_id, :step_id, :dir,
                        :remail, :rname, :rtype, :subject, :body,
                        CAST(:att AS jsonb), :cat, :status, :appr_id, :idem,
                        :rfc_mid, :cls, CAST(:ext AS jsonb), :rsum
                    )
                    RETURNING {_MSG_COLS}
                    """
                ),
                {
                    "id": mid,
                    "tid": thread_id,
                    "uid": user_id,
                    "aid": account_id,
                    "task_id": task_id,
                    "step_id": step_id,
                    "dir": direction,
                    "remail": recipient_email,
                    "rname": recipient_name,
                    "rtype": recipient_type,
                    "subject": subject,
                    "body": body_text,
                    "att": json.dumps(attachments_json or [], default=str),
                    "cat": action_category,
                    "status": status,
                    "appr_id": approval_id,
                    "idem": idempotency_key,
                    "rfc_mid": rfc_mid,
                    "cls": classification,
                    "ext": json.dumps(extracted_metadata or {}, default=str),
                    "rsum": response_summary,
                },
                operation="agentic_comms.create_message",
            )
            return CommunicationMessageRecord.model_validate(row)
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique" in err or "duplicate" in err:
                raise DuplicateEntityError("CommunicationMessage", f"idempotency_key={idempotency_key}") from exc
            raise RepositoryIntegrityError("agentic_comms.create_message", type(exc).__name__) from exc

    async def get_message(self, message_id: str) -> CommunicationMessageRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_MSG_COLS} FROM communication_messages WHERE id = :mid LIMIT 1"),
            {"mid": message_id},
            operation="agentic_comms.get_message",
        )
        return CommunicationMessageRecord.model_validate(row) if row is not None else None

    async def list_messages_for_user(
        self,
        *,
        user_id: str,
        status: MessageStatus | None = None,
        task_id: str | None = None,
        limit: int = 100,
    ) -> list[CommunicationMessageRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_MSG_COLS}
                FROM communication_messages
                WHERE user_id = :uid
                  AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
                  AND (CAST(:task_id AS text) IS NULL OR task_id = CAST(:task_id AS text))
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"uid": user_id, "status": status, "task_id": task_id, "limit": limit},
            operation="agentic_comms.list_messages_for_user",
        )
        return [CommunicationMessageRecord.model_validate(r) for r in rows]

    # --- Owner-Isolated Attachments (Task 26.3) ---
    async def create_attachment(
        self,
        *,
        attachment_id: str,
        message_id: str,
        user_id: str,
        filename: str,
        detected_mime_type: str,
        size_bytes: int,
        sha256_digest: str,
        content_bytes: bytes,
    ) -> CommunicationAttachmentRecord:
        stmt = text(
            """
            INSERT INTO communication_attachments (
                id, message_id, user_id, filename, detected_mime_type,
                size_bytes, sha256_digest, content_bytes
            )
            VALUES (
                :id, :mid, :uid, :fn, :mime, :sz, :sha, :bytes
            )
            RETURNING id, message_id, user_id, filename, detected_mime_type,
                      size_bytes, sha256_digest, content_bytes, created_at
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "id": attachment_id,
                "mid": message_id,
                "uid": user_id,
                "fn": filename,
                "mime": detected_mime_type,
                "sz": size_bytes,
                "sha": sha256_digest,
                "bytes": content_bytes,
            },
            operation="agentic_comms.create_attachment",
        )
        assert row is not None
        return CommunicationAttachmentRecord.model_validate(row)

    async def list_attachments_for_message(
        self,
        *,
        message_id: str,
        user_id: str,
    ) -> list[CommunicationAttachmentRecord]:
        rows = await self._fetch_all_mappings(
            text(
                """
                SELECT id, message_id, user_id, filename, detected_mime_type,
                       size_bytes, sha256_digest, content_bytes, created_at
                FROM communication_attachments
                WHERE message_id = :mid AND user_id = :uid
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"mid": message_id, "uid": user_id},
            operation="agentic_comms.list_attachments_for_message",
        )
        return [CommunicationAttachmentRecord.model_validate(r) for r in rows]

    async def get_attachment_for_user(
        self,
        *,
        attachment_id: str,
        message_id: str,
        user_id: str,
    ) -> CommunicationAttachmentRecord | None:
        row = await self._fetch_one_mapping(
            text(
                """
                SELECT id, message_id, user_id, filename, detected_mime_type,
                       size_bytes, sha256_digest, content_bytes, created_at
                FROM communication_attachments
                WHERE id = :aid AND message_id = :mid AND user_id = :uid
                LIMIT 1
                """
            ),
            {"aid": attachment_id, "mid": message_id, "uid": user_id},
            operation="agentic_comms.get_attachment_for_user",
        )
        return CommunicationAttachmentRecord.model_validate(row) if row is not None else None

    async def delete_attachment_for_user(
        self,
        *,
        attachment_id: str,
        message_id: str,
        user_id: str,
    ) -> bool:
        row = await self._fetch_one_mapping(
            text(
                """
                DELETE FROM communication_attachments
                WHERE id = :aid AND message_id = :mid AND user_id = :uid
                RETURNING id
                """
            ),
            {"aid": attachment_id, "mid": message_id, "uid": user_id},
            operation="agentic_comms.delete_attachment_for_user",
        )
        return row is not None

    async def acquire_sending_lock(
        self,
        *,
        message_id: str,
        user_id: str,
        attempt_id: str,
        rfc_message_id: str,
    ) -> CommunicationMessageRecord | None:
        """Atomically transition an eligible message into SENDING with a durable attempt ID.

        Returns None if the message is already SENDING, SENT, UNKNOWN_OUTCOME, or otherwise ineligible.
        """
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_messages
                SET status = 'SENDING',
                    dispatch_attempts = dispatch_attempts + 1,
                    dispatch_attempt_id = :attempt_id,
                    rfc_message_id = COALESCE(rfc_message_id, :rfc_mid),
                    last_error = NULL,
                    updated_at = NOW()
                WHERE id = :mid
                  AND user_id = :uid
                  AND status IN ('APPROVED', 'AWAITING_APPROVAL', 'FAILED')
                  AND provider_message_id IS NULL
                RETURNING {_MSG_COLS}
                """
            ),
            {
                "mid": message_id,
                "uid": user_id,
                "attempt_id": attempt_id,
                "rfc_mid": rfc_message_id,
            },
            operation="agentic_comms.acquire_sending_lock",
        )
        return CommunicationMessageRecord.model_validate(row) if row is not None else None

    async def update_message(
        self,
        *,
        message_id: str,
        status: MessageStatus | None = None,
        approval_id: str | None = None,
        account_id: str | None = None,
        provider_message_id: str | None = None,
        provider_thread_id: str | None = None,
        dispatch_attempts: int | None = None,
        last_error: str | None = None,
        attachments_json: list[dict[str, Any]] | None = None,
        clear_error: bool = False,
        mark_sent: bool = False,
    ) -> CommunicationMessageRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_messages
                SET status = COALESCE(CAST(:status AS text), status),
                    approval_id = COALESCE(CAST(:appr_id AS text), approval_id),
                    account_id = COALESCE(CAST(:aid AS text), account_id),
                    provider_message_id = COALESCE(CAST(:pmid AS text), provider_message_id),
                    provider_thread_id = COALESCE(CAST(:ptid AS text), provider_thread_id),
                    dispatch_attempts = COALESCE(CAST(:attempts AS integer), dispatch_attempts),
                    attachments_json = COALESCE(CAST(:att AS jsonb), attachments_json),
                    last_error = CASE WHEN :clear_error THEN NULL ELSE COALESCE(CAST(:err AS text), last_error) END,
                    sent_at = CASE WHEN :mark_sent THEN COALESCE(sent_at, NOW()) ELSE sent_at END,
                    updated_at = NOW()
                WHERE id = :mid
                RETURNING {_MSG_COLS}
                """
            ),
            {
                "mid": message_id,
                "status": status,
                "appr_id": approval_id,
                "aid": account_id,
                "pmid": provider_message_id,
                "ptid": provider_thread_id,
                "attempts": dispatch_attempts,
                "att": json.dumps(attachments_json, default=str) if attachments_json is not None else None,
                "err": last_error,
                "clear_error": clear_error,
                "mark_sent": mark_sent,
            },
            operation="agentic_comms.update_message",
        )
        return CommunicationMessageRecord.model_validate(row) if row is not None else None

    # --- Follow-ups ---
    async def create_followup(
        self,
        *,
        thread_id: str,
        message_id: str,
        user_id: str,
        due_at: datetime,
        schedule_item_id: str | None = None,
        max_followups: int = 2,
        min_interval_hours: int = 48,
        business_hours_only: bool = True,
        timezone_name: str = "Asia/Kolkata",
    ) -> CommunicationFollowupRecord:
        fid = f"cfup-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO communication_followups (
                    id, thread_id, message_id, user_id, schedule_item_id, due_at,
                    max_followups, min_interval_hours, business_hours_only, timezone, status
                )
                VALUES (
                    :id, :tid, :mid, :uid, :siid, :due_at,
                    :max_f, :min_h, :bh, :tz, 'SCHEDULED'
                )
                RETURNING {_FOLLOWUP_COLS}
                """
            ),
            {
                "id": fid,
                "tid": thread_id,
                "mid": message_id,
                "uid": user_id,
                "siid": schedule_item_id,
                "due_at": due_at,
                "max_f": max_followups,
                "min_h": min_interval_hours,
                "bh": business_hours_only,
                "tz": timezone_name,
            },
            operation="agentic_comms.create_followup",
        )
        return CommunicationFollowupRecord.model_validate(row)

    async def list_followups_for_user(self, user_id: str) -> list[CommunicationFollowupRecord]:
        rows = await self._fetch_all_mappings(
            text(f"SELECT {_FOLLOWUP_COLS} FROM communication_followups WHERE user_id = :uid ORDER BY due_at ASC"),
            {"uid": user_id},
            operation="agentic_comms.list_followups_for_user",
        )
        return [CommunicationFollowupRecord.model_validate(r) for r in rows]

    async def cancel_followups_for_thread(self, *, thread_id: str, user_id: str) -> int:
        rows = await self._fetch_all_mappings(
            text(
                """
                UPDATE communication_followups
                SET status = 'CANCELLED', updated_at = NOW()
                WHERE thread_id = :tid AND user_id = :uid AND status = 'SCHEDULED'
                RETURNING id
                """
            ),
            {"tid": thread_id, "uid": user_id},
            operation="agentic_comms.cancel_followups_for_thread",
        )
        return len(rows)

    async def update_followup(
        self,
        *,
        followup_id: str,
        status: FollowupStatus | None = None,
        attempt_count: int | None = None,
        due_at: datetime | None = None,
        last_error: str | None = None,
    ) -> CommunicationFollowupRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE communication_followups
                SET status = COALESCE(CAST(:status AS text), status),
                    attempt_count = COALESCE(CAST(:attempts AS integer), attempt_count),
                    due_at = COALESCE(CAST(:due_at AS timestamptz), due_at),
                    last_error = COALESCE(CAST(:err AS text), last_error),
                    updated_at = NOW()
                WHERE id = :fid
                RETURNING {_FOLLOWUP_COLS}
                """
            ),
            {
                "fid": followup_id,
                "status": status,
                "attempts": attempt_count,
                "due_at": due_at,
                "err": last_error,
            },
            operation="agentic_comms.update_followup",
        )
        return CommunicationFollowupRecord.model_validate(row) if row is not None else None
