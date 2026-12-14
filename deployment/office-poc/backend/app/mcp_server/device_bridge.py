"""Local Device MCP Companion Bridge (Hardened — Task 27.12.2).

Security Invariants:
1. Restricted strictly to loopback interface (127.0.0.1:8765).
2. Durable PostgreSQL-backed (with isolated in-memory test fallback when PG is uninitialized)
   challenge-based user-confirmed pairing:
   - Never discloses a reusable static token on any endpoint.
   - Pairing challenges are cryptographically random, SHA-256 hashed at rest, short-lived,
     single-use, and bound to (user_id, device_id).
3. Per-device, revocable, expiring device credentials (`X-STAGE-Bridge-Token`), compared in
   constant time (`hmac.compare_digest`).
4. Server-verifiable consent (`consent_id`) bound to (user_id, device_id, tool_name, action_scope,
   resource_id, consent_digest, expiry, revocation, single_use consumption). Client boolean
   `user_consent_granted` is NEVER accepted as proof of consent.
5. Cross-principal execution requires a valid ACTIVE `PrincipalDelegationRepository` record.
6. Strict HTTPS/domain allowlist & CRLF/length validation on `share_pass` and `open_maps_navigation`.
7. Absolute ban on arbitrary shell execution and path traversal.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import urllib.parse
import uuid
from typing import Any, Dict, Optional

from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.postgres import get_session_factory, init_postgres_engine, is_postgres_configured
from app.repositories.delegations import PrincipalDelegationRepository
from app.repositories.mcp_bridge import McpBridgeRepository, compute_consent_digest, hash_bridge_secret


def _get_bridge_session_factory():
    """Return the active PostgreSQL session factory if initialized."""
    return get_session_factory()


companion_app = FastAPI(
    title="STAGE Local Device MCP Companion Bridge",
    description="Secure loopback bridge for user-authorized local device integration",
    version="1.2.0",
)

companion_app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "X-STAGE-Bridge-Token",
        "X-STAGE-Device-Id",
        "X-STAGE-User-Id",
        "X-STAGE-Consent-Id",
    ],
)

_DEFAULT_ALLOWED_SHARE_HOSTS = {"localhost", "127.0.0.1", "stage.app", "www.stage.app"}


def _get_allowed_share_hosts() -> set[str]:
    env_hosts = os.getenv("STAGE_ALLOWED_SHARE_HOSTS", "").strip()
    if not env_hosts:
        return set(_DEFAULT_ALLOWED_SHARE_HOSTS)
    return {h.strip().lower() for h in env_hosts.split(",") if h.strip()} | _DEFAULT_ALLOWED_SHARE_HOSTS


def _strip_crlf(value: str) -> str:
    return (
        (value or "")
        .replace("\x00", "")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\u2028", " ")
        .replace("\u2029", " ")
        .strip()
    )


_PROHIBITED_CONTROL_CHARS = ("\x00", "\r", "\n", "\u2028", "\u2029")


def _reject_control_chars(field_name: str, value: Optional[str]) -> str:
    text_val = value or ""
    if any(ch in text_val for ch in _PROHIBITED_CONTROL_CHARS):
        raise HTTPException(
            status_code=422,
            detail=f"Invalid field '{field_name}': prohibited control characters are not allowed.",
        )
    return text_val


def _validate_share_pass_url(url: str) -> str:
    raw = _strip_crlf(url)
    if not raw or len(raw) > 512:
        raise HTTPException(status_code=400, detail="verification_url is missing or exceeds maximum length.")
    parsed = urllib.parse.urlparse(raw)
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="verification_url must not contain URL userinfo.")
    host = (parsed.hostname or "").lower()
    if not host or parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail="verification_url must be a valid http(s) URL.")
    is_loopback = host in ("localhost", "127.0.0.1")
    if parsed.scheme == "http" and not is_loopback:
        raise HTTPException(status_code=400, detail="verification_url must use https for non-loopback hosts.")
    if host not in _get_allowed_share_hosts():
        raise HTTPException(status_code=400, detail="verification_url host is not in the allowed share domains.")
    return raw


@dataclass
class PairingChallengeRecord:
    challenge_id: str
    challenge_hash: str
    user_id: str
    device_id: str
    client_name: str
    expires_at: datetime
    confirmed_by_user: bool = False
    consumed: bool = False


@dataclass
class PairedDeviceRecord:
    device_id: str
    user_id: str
    token_hash: str
    expires_at: datetime
    revoked: bool = False
    delegation_id: Optional[str] = None


@dataclass
class ConsentRecord:
    consent_id: str
    user_id: str
    device_id: str
    tool_name: str
    action_scope: str
    resource_id: Optional[str]
    consent_digest: str
    expires_at: datetime
    single_use: bool = True
    consumed: bool = False
    revoked: bool = False


@dataclass(frozen=True)
class PairedDeviceContext:
    device_id: str
    user_id: str
    delegation_id: Optional[str] = None


_BRIDGE_LOCK = threading.Lock()
_PAIRING_CHALLENGES: Dict[str, PairingChallengeRecord] = {}
_PAIRED_DEVICES: Dict[str, PairedDeviceRecord] = {}
_CONSENT_RECORDS: Dict[str, ConsentRecord] = {}


def reset_bridge_state_for_tests() -> None:
    """Clear in-memory pairing challenges, paired devices, and consents (test helper)."""
    with _BRIDGE_LOCK:
        _PAIRING_CHALLENGES.clear()
        _PAIRED_DEVICES.clear()
        _CONSENT_RECORDS.clear()


def issue_pairing_challenge(
    *,
    user_id: str,
    device_id: str,
    client_name: str,
    ttl_seconds: int = 120,
    confirmed_by_user: bool = False,
) -> Dict[str, Any]:
    """Create a short-lived, single-use pairing challenge in-memory (for non-PG unit tests)."""
    cid = f"pch-{secrets.token_hex(8)}"
    secret = secrets.token_urlsafe(32)
    rec = PairingChallengeRecord(
        challenge_id=cid,
        challenge_hash=hash_bridge_secret(secret),
        user_id=user_id,
        device_id=device_id,
        client_name=client_name,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=max(10, min(ttl_seconds, 600))),
        confirmed_by_user=confirmed_by_user,
        consumed=False,
    )
    with _BRIDGE_LOCK:
        _PAIRING_CHALLENGES[cid] = rec
    return {
        "challenge_id": cid,
        "challenge_secret": secret,
        "expires_at": rec.expires_at.isoformat(),
    }


def confirm_pairing_challenge(*, challenge_id: str, user_id: str) -> None:
    """Explicit user confirmation of a pending pairing challenge (in-memory helper)."""
    with _BRIDGE_LOCK:
        rec = _PAIRING_CHALLENGES.get(challenge_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Pairing challenge not found.")
        if rec.user_id != user_id:
            raise HTTPException(status_code=403, detail="Forbidden: Challenge belongs to a different user.")
        if rec.consumed:
            raise HTTPException(status_code=409, detail="Pairing challenge already consumed.")
        if rec.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="Pairing challenge expired.")
        rec.confirmed_by_user = True


def revoke_device_credential(*, device_id: str, actor_user_id: str) -> None:
    """Immediately revoke a paired device's credential (in-memory helper)."""
    with _BRIDGE_LOCK:
        dev = _PAIRED_DEVICES.get(device_id)
        if dev is None:
            raise HTTPException(status_code=404, detail="Paired device not found.")
        if dev.user_id != actor_user_id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this paired device.")
        dev.revoked = True


def issue_device_consent(
    *,
    user_id: str,
    device_id: str,
    tool_name: str,
    action_scope: str = "execute",
    resource_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    single_use: bool = True,
    ttl_seconds: int = 300,
) -> Dict[str, Any]:
    """Create a verifiable consent record in-memory (for non-PG unit tests)."""
    cid = f"cns-{uuid.uuid4().hex[:12]}"
    digest = compute_consent_digest(
        tool_name=tool_name,
        action_scope=action_scope,
        resource_id=resource_id,
        payload=payload,
    )
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(30, min(ttl_seconds, 86400)))
    rec = ConsentRecord(
        consent_id=cid,
        user_id=user_id,
        device_id=device_id,
        tool_name=tool_name,
        action_scope=action_scope,
        resource_id=resource_id,
        consent_digest=digest,
        expires_at=expires_at,
        single_use=single_use,
    )
    with _BRIDGE_LOCK:
        _CONSENT_RECORDS[cid] = rec
    return {
        "consent_id": cid,
        "consent_digest": digest,
        "expires_at": expires_at.isoformat(),
    }


def revoke_device_consent(*, consent_id: str, actor_user_id: str) -> None:
    """Revoke an in-memory consent record."""
    with _BRIDGE_LOCK:
        rec = _CONSENT_RECORDS.get(consent_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Consent record not found.")
        if rec.user_id != actor_user_id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this consent record.")
        rec.revoked = True


def _verify_token_string_in_memory(
    raw_token: Optional[str],
    *,
    expected_device_id: Optional[str] = None,
    expected_user_id: Optional[str] = None,
) -> PairedDeviceContext:
    if not raw_token or not raw_token.strip():
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: missing X-STAGE-Bridge-Token pairing credential.",
        )
    candidate_hash = hash_bridge_secret(raw_token.strip())
    now = datetime.now(timezone.utc)
    matched: Optional[PairedDeviceRecord] = None
    with _BRIDGE_LOCK:
        for dev in _PAIRED_DEVICES.values():
            if hmac.compare_digest(candidate_hash, dev.token_hash):
                matched = dev
                break
    if matched is None or matched.revoked or matched.expires_at <= now:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: invalid, expired, or revoked device credential.",
        )
    if expected_device_id and matched.device_id != expected_device_id:
        raise HTTPException(status_code=403, detail="Forbidden: Credential does not match device_id.")
    if expected_user_id and matched.user_id != expected_user_id:
        raise HTTPException(status_code=403, detail="Forbidden: Device credential does not belong to user.")
    return PairedDeviceContext(
        device_id=matched.device_id,
        user_id=matched.user_id,
        delegation_id=matched.delegation_id,
    )


async def _verify_token_string_async(
    raw_token: Optional[str],
    *,
    expected_device_id: Optional[str] = None,
    expected_user_id: Optional[str] = None,
) -> PairedDeviceContext:
    if not raw_token or not raw_token.strip():
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: missing X-STAGE-Bridge-Token pairing credential.",
        )
    factory = _get_bridge_session_factory()
    if factory is not None:
        async with factory() as session:
            info = await McpBridgeRepository(session).verify_device_token(
                raw_token,
                expected_device_id=expected_device_id,
                expected_user_id=expected_user_id,
            )
            return PairedDeviceContext(
                device_id=info["device_id"],
                user_id=info["user_id"],
                delegation_id=info.get("delegation_id"),
            )
    return _verify_token_string_in_memory(
        raw_token,
        expected_device_id=expected_device_id,
        expected_user_id=expected_user_id,
    )


async def verify_bridge_token(
    x_stage_bridge_token: Optional[str] = Header(None, alias="X-STAGE-Bridge-Token"),
    x_stage_device_id: Optional[str] = Header(None, alias="X-STAGE-Device-Id"),
    x_stage_user_id: Optional[str] = Header(None, alias="X-STAGE-User-Id"),
) -> PairedDeviceContext:
    """Validate that the incoming request presents an active, non-revoked per-device credential."""
    return await _verify_token_string_async(
        x_stage_bridge_token,
        expected_device_id=x_stage_device_id,
        expected_user_id=x_stage_user_id,
    )


# Schemas
class PairingRequest(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=120)
    session_id: str = Field(..., min_length=1, max_length=120)
    challenge_id: Optional[str] = Field(default=None, max_length=80)
    challenge_secret: Optional[str] = Field(default=None, max_length=200)
    user_id: Optional[str] = Field(default=None, max_length=80)
    device_id: Optional[str] = Field(default=None, max_length=80)


class CalendarEventRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    start_iso: str = Field(..., min_length=1, max_length=64)
    end_iso: Optional[str] = Field(default=None, max_length=64)
    location: str = Field(..., min_length=1, max_length=300)
    description: str = Field(default="", max_length=2000)
    consent_id: Optional[str] = Field(default=None, max_length=80)
    user_consent_granted: bool = False
    target_user_id: Optional[str] = Field(default=None, max_length=80)
    delegation_id: Optional[str] = Field(default=None, max_length=80)


class LocalReminderRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    target_datetime_iso: str = Field(..., min_length=1, max_length=64)
    note: str = Field(default="", max_length=1000)
    consent_id: Optional[str] = Field(default=None, max_length=80)
    user_consent_granted: bool = False
    target_user_id: Optional[str] = Field(default=None, max_length=80)
    delegation_id: Optional[str] = Field(default=None, max_length=80)


class MapsNavRequest(BaseModel):
    venue_name: str = Field(..., min_length=1, max_length=200)
    address: str = Field(..., min_length=1, max_length=300)
    city: str = Field(..., min_length=1, max_length=100)
    consent_id: Optional[str] = Field(default=None, max_length=80)
    user_consent_granted: bool = False
    target_user_id: Optional[str] = Field(default=None, max_length=80)
    delegation_id: Optional[str] = Field(default=None, max_length=80)


class SharePassRequest(BaseModel):
    booking_code: str = Field(..., min_length=1, max_length=64)
    verification_url: str = Field(..., min_length=1, max_length=512)
    event_title: str = Field(..., min_length=1, max_length=200)
    consent_id: Optional[str] = Field(default=None, max_length=80)
    user_consent_granted: bool = False
    target_user_id: Optional[str] = Field(default=None, max_length=80)
    delegation_id: Optional[str] = Field(default=None, max_length=80)


def _verify_in_memory_consent(
    *,
    consent_id: str,
    user_id: str,
    device_id: str,
    tool_name: str,
    expected_digest: str,
    resource_id: Optional[str] = None,
) -> None:
    now = datetime.now(timezone.utc)
    with _BRIDGE_LOCK:
        rec = _CONSENT_RECORDS.get(consent_id)
        if rec is None:
            raise HTTPException(status_code=403, detail="Forbidden: Consent record not found.")
        if rec.user_id != user_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent belongs to a different user.")
        if rec.device_id != device_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different device.")
        if rec.tool_name != tool_name:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different tool.")
        if resource_id is not None and rec.resource_id and rec.resource_id != resource_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different resource.")
        if rec.revoked:
            raise HTTPException(status_code=403, detail="Forbidden: Consent has been revoked.")
        if rec.consumed:
            raise HTTPException(status_code=409, detail="Conflict: Consent has already been consumed.")
        if rec.expires_at <= now:
            raise HTTPException(status_code=403, detail="Forbidden: Consent has expired.")
        if not hmac.compare_digest(rec.consent_digest, expected_digest):
            raise HTTPException(status_code=403, detail="Forbidden: Consent digest does not match action payload.")
        if rec.single_use:
            rec.consumed = True


async def _enforce_tool_consent_and_principal(
    *,
    device_ctx: Optional[PairedDeviceContext],
    consent_id: Optional[str],
    tool_name: str,
    action_payload: Dict[str, Any],
    action_scope: str = "execute",
    resource_id: Optional[str] = None,
    target_user_id: Optional[str] = None,
    delegation_id: Optional[str] = None,
) -> str:
    """Enforce device auth, cross-principal delegation, and server-verifiable consent."""
    if device_ctx is None:
        raise HTTPException(status_code=401, detail="Unauthorized: Authenticated device context is required.")

    effective_user_id = device_ctx.user_id
    if target_user_id and target_user_id != device_ctx.user_id:
        if not delegation_id:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Device cannot act for another user without an active delegation.",
            )
        factory = _get_bridge_session_factory()
        if factory is None:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Cross-principal device delegation requires active PostgreSQL delegation verification.",
            )
        async with factory() as session:
            dlg = await PrincipalDelegationRepository(session).get_delegation(delegation_id)
            if (
                dlg is None
                or dlg.status != "ACTIVE"
                or dlg.expires_at <= datetime.now(timezone.utc)
                or dlg.target_user_id != target_user_id
                or dlg.receiving_user_id != device_ctx.user_id
                or tool_name not in set(dlg.permitted_actions_json)
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Forbidden: Delegation is missing, expired, revoked, or out of scope.",
                )
            if dlg.resource_id and str(dlg.resource_id) != str(resource_id or ""):
                raise HTTPException(
                    status_code=403,
                    detail="Forbidden: Delegation resource_id does not match target resource.",
                )
        effective_user_id = target_user_id

    if not consent_id or not consent_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Explicit server-verified consent_id is required; client boolean is not accepted.",
        )

    expected_digest = compute_consent_digest(
        tool_name=tool_name,
        action_scope=action_scope,
        resource_id=resource_id,
        payload=action_payload,
    )

    factory = _get_bridge_session_factory()
    if factory is not None:
        async with factory() as session:
            await McpBridgeRepository(session).verify_and_consume_consent(
                consent_id=consent_id.strip(),
                user_id=effective_user_id,
                device_id=device_ctx.device_id,
                tool_name=tool_name,
                expected_digest=expected_digest,
                resource_id=resource_id,
            )
            await session.commit()
    else:
        _verify_in_memory_consent(
            consent_id=consent_id.strip(),
            user_id=effective_user_id,
            device_id=device_ctx.device_id,
            tool_name=tool_name,
            expected_digest=expected_digest,
            resource_id=resource_id,
        )

    return effective_user_id


# Endpoints
@companion_app.get("/health")
def bridge_health():
    """Public health probe confirming bridge is active on loopback."""
    return {
        "status": "healthy",
        "service": "STAGE Local Device MCP Bridge",
        "version": "1.2.0",
        "loopback_only": True,
        "supported_capabilities": [
            "calendar_event_creation",
            "local_reminder_dispatch",
            "calendar_app_deeplink",
            "maps_navigation_deeplink",
            "pass_share_payload",
        ],
    }


@companion_app.post("/pair")
async def pair_device(payload: PairingRequest):
    """Complete user-confirmed, single-use challenge-based device pairing."""
    if (
        not payload.challenge_id
        or not payload.challenge_secret
        or not payload.user_id
        or not payload.device_id
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Explicit user-confirmed pairing challenge is required.",
        )

    factory = _get_bridge_session_factory()
    if factory is not None:
        async with factory() as session:
            result = await McpBridgeRepository(session).consume_challenge_and_issue_device(
                challenge_id=payload.challenge_id,
                challenge_secret=payload.challenge_secret,
                user_id=payload.user_id,
                device_id=payload.device_id,
            )
            await session.commit()
            return result

    now = datetime.now(timezone.utc)
    submitted_hash = hash_bridge_secret(payload.challenge_secret)
    with _BRIDGE_LOCK:
        rec = _PAIRING_CHALLENGES.get(payload.challenge_id)
        if rec is None:
            raise HTTPException(status_code=401, detail="Unauthorized: invalid pairing challenge.")
        if rec.consumed:
            raise HTTPException(status_code=409, detail="Pairing challenge already consumed.")
        if rec.expires_at <= now:
            raise HTTPException(status_code=401, detail="Unauthorized: pairing challenge expired.")
        if not hmac.compare_digest(submitted_hash, rec.challenge_hash):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid pairing challenge secret.")
        if rec.user_id != payload.user_id or rec.device_id != payload.device_id:
            raise HTTPException(status_code=403, detail="Forbidden: Challenge principal or device mismatch.")
        if not rec.confirmed_by_user:
            raise HTTPException(status_code=403, detail="Forbidden: Pairing challenge has not been confirmed by user.")

        existing_dev = _PAIRED_DEVICES.get(rec.device_id)
        if existing_dev is not None and existing_dev.user_id != rec.user_id:
            raise HTTPException(
                status_code=409,
                detail="Conflict: device_id is already registered to another principal.",
            )
        rec.consumed = True
        raw_token = f"stg_dev_{secrets.token_urlsafe(32)}"
        expires_at = now + timedelta(hours=24)
        _PAIRED_DEVICES[rec.device_id] = PairedDeviceRecord(
            device_id=rec.device_id,
            user_id=rec.user_id,
            token_hash=hash_bridge_secret(raw_token),
            expires_at=expires_at,
            revoked=False,
        )

    return {
        "status": "paired",
        "bridge_token": raw_token,
        "device_id": rec.device_id,
        "user_id": rec.user_id,
        "expires_at": expires_at.isoformat(),
    }


@companion_app.post("/pair/revoke")
async def revoke_pairing(device_ctx: PairedDeviceContext = Depends(verify_bridge_token)):
    """Revoke the currently authenticated device's bridge credential."""
    factory = _get_bridge_session_factory()
    if factory is not None:
        async with factory() as session:
            await McpBridgeRepository(session).revoke_device(
                device_id=device_ctx.device_id,
                actor_user_id=device_ctx.user_id,
            )
            await session.commit()
    else:
        revoke_device_credential(device_id=device_ctx.device_id, actor_user_id=device_ctx.user_id)
    return {"status": "revoked", "device_id": device_ctx.device_id}


@companion_app.post("/tools/device_create_calendar_event")
async def create_calendar_event(
    payload: CalendarEventRequest,
    device_ctx: PairedDeviceContext = Depends(verify_bridge_token),
    x_stage_consent_id: Optional[str] = Header(None, alias="X-STAGE-Consent-Id"),
):
    """Prepare a native calendar event payload (.ics + deep links) with verifiable user consent."""
    for field_name, field_val in (
        ("start_iso", payload.start_iso),
        ("end_iso", payload.end_iso),
    ):
        if field_val and any(ch in field_val for ch in ("\r", "\n", "\x00", "\u2028", "\u2029")):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid calendar field '{field_name}': control characters are not allowed.",
            )
    try:
        start_dt = datetime.fromisoformat(payload.start_iso.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(payload.end_iso.replace("Z", "+00:00")) if payload.end_iso else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ISO-8601 datetime: {exc}") from exc

    start_utc = start_dt.astimezone(timezone.utc) if start_dt.tzinfo else start_dt.replace(tzinfo=timezone.utc)
    if end_dt is not None:
        end_utc = end_dt.astimezone(timezone.utc) if end_dt.tzinfo else end_dt.replace(tzinfo=timezone.utc)
        if end_utc <= start_utc:
            raise HTTPException(
                status_code=422,
                detail="Invalid calendar range: end_iso must be strictly later than start_iso.",
            )
    else:
        end_utc = start_utc

    clean_title = _reject_control_chars("title", payload.title)
    clean_location = _reject_control_chars("location", payload.location)
    clean_desc = _reject_control_chars("description", payload.description)

    effective_consent_id = payload.consent_id or (
        x_stage_consent_id if isinstance(x_stage_consent_id, str) else None
    )
    action_payload = {
        "title": clean_title,
        "start_iso": payload.start_iso,
        "end_iso": payload.end_iso,
        "location": clean_location,
        "description": clean_desc,
    }
    await _enforce_tool_consent_and_principal(
        device_ctx=device_ctx,
        consent_id=effective_consent_id,
        tool_name="device_create_calendar_event",
        action_payload=action_payload,
        target_user_id=payload.target_user_id,
        delegation_id=payload.delegation_id,
    )

    clean_start = start_utc.strftime("%Y%m%dT%H%M%SZ")
    clean_end = end_utc.strftime("%Y%m%dT%H%M%SZ")

    ics_content = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//STAGE Cultural Platform//Local Device Bridge//EN",
            "BEGIN:VEVENT",
            f"SUMMARY:{clean_title}",
            f"DTSTART:{clean_start}",
            f"DTEND:{clean_end}",
            f"LOCATION:{clean_location}",
            f"DESCRIPTION:{clean_desc}",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )

    encoded_title = urllib.parse.quote(clean_title)
    encoded_loc = urllib.parse.quote(clean_location)
    encoded_desc = urllib.parse.quote(clean_desc)

    google_url = (
        f"https://calendar.google.com/calendar/render?action=TEMPLATE"
        f"&text={encoded_title}&location={encoded_loc}&details={encoded_desc}&dates={clean_start}/{clean_end}"
    )
    outlook_url = (
        f"https://outlook.live.com/calendar/0/deeplink/compose?subject={encoded_title}"
        f"&location={encoded_loc}&body={encoded_desc}&startdt={urllib.parse.quote(start_utc.isoformat())}"
    )

    return {
        "status": "success",
        "action": "calendar_event_prepared",
        "user_consent_verified": True,
        "consent_id": effective_consent_id,
        "device_id": device_ctx.device_id,
        "ics_payload": ics_content,
        "deep_links": {
            "google_calendar": google_url,
            "outlook_web": outlook_url,
            "apple_ical_download": True,
        },
    }


@companion_app.post("/tools/device_create_local_reminder")
async def create_local_reminder(
    payload: LocalReminderRequest,
    device_ctx: PairedDeviceContext = Depends(verify_bridge_token),
    x_stage_consent_id: Optional[str] = Header(None, alias="X-STAGE-Consent-Id"),
):
    """Register a local device reminder payload with verifiable user consent."""
    if any(ch in payload.target_datetime_iso for ch in ("\r", "\n", "\x00", "\u2028", "\u2029")):
        raise HTTPException(
            status_code=422,
            detail="Invalid reminder field 'target_datetime_iso': control characters are not allowed.",
        )
    try:
        target_dt = datetime.fromisoformat(payload.target_datetime_iso.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ISO-8601 reminder datetime: {exc}") from exc
    target_utc = target_dt.astimezone(timezone.utc) if target_dt.tzinfo else target_dt.replace(tzinfo=timezone.utc)

    clean_title = _reject_control_chars("title", payload.title)
    clean_note = _reject_control_chars("note", payload.note)

    effective_consent_id = payload.consent_id or (
        x_stage_consent_id if isinstance(x_stage_consent_id, str) else None
    )
    action_payload = {
        "title": clean_title,
        "target_datetime_iso": payload.target_datetime_iso,
        "note": clean_note,
    }
    await _enforce_tool_consent_and_principal(
        device_ctx=device_ctx,
        consent_id=effective_consent_id,
        tool_name="device_create_local_reminder",
        action_payload=action_payload,
        target_user_id=payload.target_user_id,
        delegation_id=payload.delegation_id,
    )
    return {
        "status": "success",
        "action": "local_reminder_registered",
        "user_consent_verified": True,
        "consent_id": effective_consent_id,
        "device_id": device_ctx.device_id,
        "reminder": {
            "title": clean_title,
            "target_datetime_iso": target_utc.isoformat(),
            "note": clean_note,
            "platform_support": "native_notification_api",
        },
    }


@companion_app.post("/tools/device_open_maps_navigation")
async def open_maps_navigation(
    payload: MapsNavRequest,
    device_ctx: PairedDeviceContext = Depends(verify_bridge_token),
    x_stage_consent_id: Optional[str] = Header(None, alias="X-STAGE-Consent-Id"),
):
    """Construct safe deep-link URLs for native maps navigation with verifiable user consent."""
    clean_venue = _reject_control_chars("venue_name", payload.venue_name)
    clean_addr = _reject_control_chars("address", payload.address)
    clean_city = _reject_control_chars("city", payload.city)

    effective_consent_id = payload.consent_id or (
        x_stage_consent_id if isinstance(x_stage_consent_id, str) else None
    )
    action_payload = {
        "venue_name": clean_venue,
        "address": clean_addr,
        "city": clean_city,
    }
    await _enforce_tool_consent_and_principal(
        device_ctx=device_ctx,
        consent_id=effective_consent_id,
        tool_name="device_open_maps_navigation",
        action_payload=action_payload,
        target_user_id=payload.target_user_id,
        delegation_id=payload.delegation_id,
    )
    query = f"{clean_venue}, {clean_addr}, {clean_city}"
    sanitized_q = urllib.parse.quote(query, safe="")

    return {
        "status": "success",
        "action": "maps_navigation_prepared",
        "user_consent_verified": True,
        "consent_id": effective_consent_id,
        "device_id": device_ctx.device_id,
        "apple_maps_url": f"https://maps.apple.com/?q={sanitized_q}",
        "google_maps_url": f"https://www.google.com/maps/search/?api=1&query={sanitized_q}",
        "query": query,
    }


@companion_app.post("/tools/device_share_pass")
async def share_pass(
    payload: SharePassRequest,
    device_ctx: PairedDeviceContext = Depends(verify_bridge_token),
    x_stage_consent_id: Optional[str] = Header(None, alias="X-STAGE-Consent-Id"),
):
    """Build a sanitized Web Share API / pass sharing payload with verifiable user consent."""
    clean_code = _reject_control_chars("booking_code", payload.booking_code)
    clean_title = _reject_control_chars("event_title", payload.event_title)
    _reject_control_chars("verification_url", payload.verification_url)
    safe_url = _validate_share_pass_url(payload.verification_url)

    effective_consent_id = payload.consent_id or (
        x_stage_consent_id if isinstance(x_stage_consent_id, str) else None
    )

    action_payload = {
        "booking_code": clean_code,
        "verification_url": safe_url,
        "event_title": clean_title,
    }
    await _enforce_tool_consent_and_principal(
        device_ctx=device_ctx,
        consent_id=effective_consent_id,
        tool_name="device_share_pass",
        action_payload=action_payload,
        resource_id=clean_code,
        target_user_id=payload.target_user_id,
        delegation_id=payload.delegation_id,
    )

    return {
        "status": "success",
        "action": "pass_share_payload_ready",
        "user_consent_verified": True,
        "consent_id": effective_consent_id,
        "device_id": device_ctx.device_id,
        "share_data": {
            "title": f"STAGE Pass: {clean_title}",
            "text": f"Here is my STAGE event pass ({clean_code}) for {clean_title}.",
            "url": safe_url,
        },
    }


# Stdio MCP-compatible framing
DEVICE_MCP_TOOLS = [
    {
        "name": "device_create_calendar_event",
        "description": "Create a native calendar event payload with authenticated device token and verifiable consent_id",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bridge_token": {"type": "string"},
                "consent_id": {"type": "string"},
                "title": {"type": "string"},
                "start_iso": {"type": "string"},
                "location": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["bridge_token", "consent_id", "title", "start_iso", "location"],
        },
    },
    {
        "name": "device_create_local_reminder",
        "description": "Register a local scheduled reminder with authenticated device token and verifiable consent_id",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bridge_token": {"type": "string"},
                "consent_id": {"type": "string"},
                "title": {"type": "string"},
                "target_datetime_iso": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["bridge_token", "consent_id", "title", "target_datetime_iso"],
        },
    },
]


async def handle_stdio_jsonrpc_request_async(req: Dict[str, Any]) -> Dict[str, Any]:
    """Process a single JSON-RPC 2.0 request for the stdio MCP bridge."""
    req_id = req.get("id")
    method = req.get("method")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "stage-device-bridge", "version": "1.2.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": DEVICE_MCP_TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        tool_name = params.get("name")
        args = dict(params.get("arguments") or {})
        raw_token = args.pop("bridge_token", None)
        try:
            device_ctx = await _verify_token_string_async(raw_token)
            if tool_name == "device_create_calendar_event":
                res = await create_calendar_event(CalendarEventRequest(**args), device_ctx=device_ctx)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(res)}]},
                }
            if tool_name == "device_create_local_reminder":
                res = await create_local_reminder(LocalReminderRequest(**args), device_ctx=device_ctx)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(res)}]},
                }
            if tool_name == "device_open_maps_navigation":
                res = await open_maps_navigation(MapsNavRequest(**args), device_ctx=device_ctx)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(res)}]},
                }
            if tool_name == "device_share_pass":
                res = await share_pass(SharePassRequest(**args), device_ctx=device_ctx)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(res)}]},
                }
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"}}
        except HTTPException as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": str(exc.detail)}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def handle_stdio_jsonrpc_request(req: Dict[str, Any]) -> Dict[str, Any]:
    """Synchronous wrapper for stdio JSON-RPC dispatch (used by stdio loop and unit tests)."""
    return asyncio.run(handle_stdio_jsonrpc_request_async(req))


def run_stdio_mcp_bridge():
    """Minimal JSON-RPC 2.0 stdio loop for MCP tool compatibility."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_stdio_jsonrpc_request(req)
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        except Exception as e:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": str(e)}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    if get_session_factory() is None and is_postgres_configured():
        init_postgres_engine()
    if get_session_factory() is None and (
        is_postgres_configured() or os.environ.get("STAGE_ALLOW_IN_MEMORY_BRIDGE") != "1"
    ):
        raise SystemExit(
            "FATAL: PostgreSQL bridge authorization store is required for standalone device_bridge."
        )
    if "--stdio" in sys.argv:
        run_stdio_mcp_bridge()
    else:
        import uvicorn
        uvicorn.run(companion_app, host="127.0.0.1", port=8765)
