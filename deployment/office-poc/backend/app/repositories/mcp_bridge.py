"""PostgreSQL repository for durable MCP bridge pairing challenges, device credentials, and verifiable consents."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base import BaseAsyncRepository


def hash_bridge_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_consent_digest(*, tool_name: str, action_scope: str, resource_id: Optional[str] = None, payload: Optional[Dict[str, Any]] = None) -> str:
    canonical = json.dumps(
        {
            "tool_name": tool_name,
            "action_scope": action_scope,
            "resource_id": resource_id or "",
            "payload": payload or {},
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class McpBridgeRepository(BaseAsyncRepository):
    """Durable PostgreSQL store for MCP bridge challenges, paired devices, and verifiable consents."""

    async def create_challenge(
        self,
        *,
        user_id: str,
        device_id: str,
        client_name: str,
        session_id: Optional[str] = None,
        ttl_seconds: int = 120,
    ) -> Dict[str, Any]:
        existing = await self._fetch_one_mapping(
            text("SELECT user_id FROM mcp_bridge_paired_devices WHERE device_id = :did LIMIT 1"),
            {"did": device_id},
            operation="mcp_bridge.check_device_owner",
        )
        if existing is not None and existing["user_id"] != user_id:
            raise HTTPException(
                status_code=409,
                detail="Conflict: device_id is already registered to another principal.",
            )
        cid = f"pch-{secrets.token_hex(8)}"
        secret = secrets.token_urlsafe(32)
        ttl = max(10, min(ttl_seconds, 600))
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)
        await self.session.execute(
            text(
                """
                INSERT INTO mcp_bridge_pairing_challenges (
                    challenge_id, challenge_hash, user_id, device_id,
                    client_name, session_id, confirmed_by_user, consumed, expires_at
                )
                VALUES (
                    :cid, :chash, :uid, :did, :cname, :sid, false, false, :exp
                )
                """
            ),
            {"cid": cid, "chash": hash_bridge_secret(secret), "uid": user_id, "did": device_id, "cname": client_name, "sid": session_id, "exp": expires_at},
        )
        return {
            "challenge_id": cid,
            "challenge_secret": secret,
            "device_id": device_id,
            "expires_at": expires_at.isoformat(),
        }

    async def confirm_challenge(self, *, challenge_id: str, user_id: str) -> Dict[str, Any]:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM mcp_bridge_pairing_challenges WHERE challenge_id = :cid LIMIT 1"),
            {"cid": challenge_id},
            operation="mcp_bridge.get_challenge",
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Pairing challenge not found.")
        if row["user_id"] != user_id:
            raise HTTPException(status_code=403, detail="Forbidden: Challenge belongs to a different user.")
        if row["consumed"]:
            raise HTTPException(status_code=409, detail="Pairing challenge already consumed.")
        if row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="Pairing challenge expired.")

        updated = await self._fetch_one_mapping(
            text(
                """
                UPDATE mcp_bridge_pairing_challenges
                SET confirmed_by_user = true
                WHERE challenge_id = :cid
                  AND user_id = :uid
                  AND consumed = false
                  AND expires_at > NOW()
                RETURNING challenge_id, device_id, confirmed_by_user, expires_at
                """
            ),
            {"cid": challenge_id, "uid": user_id},
            operation="mcp_bridge.confirm_challenge",
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Pairing challenge could not be confirmed.")
        return {
            "challenge_id": updated["challenge_id"],
            "device_id": updated["device_id"],
            "confirmed": True,
            "expires_at": updated["expires_at"].isoformat(),
        }

    async def consume_challenge_and_issue_device(
        self,
        *,
        challenge_id: str,
        challenge_secret: str,
        user_id: str,
        device_id: str,
    ) -> Dict[str, Any]:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM mcp_bridge_pairing_challenges WHERE challenge_id = :cid LIMIT 1"),
            {"cid": challenge_id},
            operation="mcp_bridge.lookup_challenge",
        )
        if row is None:
            raise HTTPException(status_code=401, detail="Unauthorized: invalid pairing challenge.")
        if row["consumed"]:
            raise HTTPException(status_code=409, detail="Pairing challenge already consumed.")
        if row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="Unauthorized: pairing challenge expired.")
        submitted_hash = hash_bridge_secret(challenge_secret)
        if not hmac.compare_digest(submitted_hash, row["challenge_hash"]):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid pairing challenge secret.")
        if row["user_id"] != user_id or row["device_id"] != device_id:
            raise HTTPException(status_code=403, detail="Forbidden: Challenge principal or device mismatch.")
        if not row["confirmed_by_user"]:
            raise HTTPException(status_code=403, detail="Forbidden: Pairing challenge has not been confirmed by user.")

        consumed_row = await self._fetch_one_mapping(
            text(
                """
                UPDATE mcp_bridge_pairing_challenges
                SET consumed = true
                WHERE challenge_id = :cid
                  AND consumed = false
                  AND confirmed_by_user = true
                  AND expires_at > NOW()
                RETURNING challenge_id
                """
            ),
            {"cid": challenge_id},
            operation="mcp_bridge.consume_challenge",
        )
        if consumed_row is None:
            raise HTTPException(status_code=409, detail="Pairing challenge already consumed.")

        raw_token = f"stg_dev_{secrets.token_urlsafe(32)}"
        token_hash = hash_bridge_secret(raw_token)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

        issued_row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO mcp_bridge_paired_devices (
                    device_id, user_id, token_hash, delegation_id, revoked, expires_at, revoked_at
                )
                VALUES (:did, :uid, :thash, NULL, false, :exp, NULL)
                ON CONFLICT (device_id) DO UPDATE SET
                    token_hash = EXCLUDED.token_hash,
                    delegation_id = NULL,
                    revoked = false,
                    expires_at = EXCLUDED.expires_at,
                    revoked_at = NULL
                WHERE mcp_bridge_paired_devices.user_id = EXCLUDED.user_id
                RETURNING device_id, user_id
                """
            ),
            {"did": device_id, "uid": user_id, "thash": token_hash, "exp": expires_at},
            operation="mcp_bridge.issue_device",
        )
        if issued_row is None:
            raise HTTPException(
                status_code=409,
                detail="Conflict: device_id is already registered to another principal.",
            )
        return {
            "status": "paired",
            "bridge_token": raw_token,
            "device_id": device_id,
            "user_id": user_id,
            "expires_at": expires_at.isoformat(),
        }

    async def verify_device_token(
        self,
        raw_token: str,
        *,
        expected_device_id: Optional[str] = None,
        expected_user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        candidate_hash = hash_bridge_secret(raw_token.strip())
        row = await self._fetch_one_mapping(
            text("SELECT * FROM mcp_bridge_paired_devices WHERE token_hash = :thash LIMIT 1"),
            {"thash": candidate_hash},
            operation="mcp_bridge.verify_device_token",
        )
        if row is None or row["revoked"] or row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=401,
                detail="Unauthorized: invalid, expired, or revoked device credential.",
            )
        if expected_device_id and row["device_id"] != expected_device_id:
            raise HTTPException(status_code=403, detail="Forbidden: Credential does not match device_id.")
        if expected_user_id and row["user_id"] != expected_user_id:
            raise HTTPException(status_code=403, detail="Forbidden: Device credential does not belong to user.")
        return {
            "device_id": row["device_id"],
            "user_id": row["user_id"],
            "delegation_id": row["delegation_id"],
        }

    async def revoke_device(self, *, device_id: str, actor_user_id: str) -> None:
        row = await self._fetch_one_mapping(
            text("SELECT device_id, user_id FROM mcp_bridge_paired_devices WHERE device_id = :did LIMIT 1"),
            {"did": device_id},
            operation="mcp_bridge.get_device_for_revoke",
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Paired device not found.")
        if row["user_id"] != actor_user_id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this paired device.")
        await self.session.execute(
            text(
                """
                UPDATE mcp_bridge_paired_devices
                SET revoked = true, revoked_at = NOW()
                WHERE device_id = :did AND user_id = :uid
                """
            ),
            {"did": device_id, "uid": actor_user_id},
        )

    async def create_consent(
        self,
        *,
        user_id: str,
        device_id: str,
        tool_name: str,
        action_scope: str,
        consent_digest: str,
        resource_id: Optional[str] = None,
        single_use: bool = True,
        ttl_seconds: int = 300,
    ) -> Dict[str, Any]:
        cid = f"cns-{uuid.uuid4().hex[:12]}"
        ttl = max(30, min(ttl_seconds, 86400))
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)
        await self.session.execute(
            text(
                """
                INSERT INTO mcp_bridge_consents (
                    id, user_id, device_id, tool_name, action_scope, resource_id,
                    consent_digest, single_use, consumed, revoked, expires_at
                )
                VALUES (
                    :id, :uid, :did, :tool, :scope, :rid, :digest, :su, false, false, :exp
                )
                """
            ),
            {
                "id": cid,
                "uid": user_id,
                "did": device_id,
                "tool": tool_name,
                "scope": action_scope,
                "rid": resource_id,
                "digest": consent_digest,
                "su": single_use,
                "exp": expires_at,
            },
        )
        return {
            "consent_id": cid,
            "user_id": user_id,
            "device_id": device_id,
            "tool_name": tool_name,
            "action_scope": action_scope,
            "resource_id": resource_id,
            "consent_digest": consent_digest,
            "single_use": single_use,
            "expires_at": expires_at.isoformat(),
        }

    async def verify_and_consume_consent(
        self,
        *,
        consent_id: str,
        user_id: str,
        device_id: str,
        tool_name: str,
        expected_digest: str,
        resource_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM mcp_bridge_consents WHERE id = :cid LIMIT 1"),
            {"cid": consent_id},
            operation="mcp_bridge.get_consent",
        )
        if row is None:
            raise HTTPException(status_code=403, detail="Forbidden: Consent record not found.")
        if row["user_id"] != user_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent belongs to a different user.")
        if row["device_id"] != device_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different device.")
        if row["tool_name"] != tool_name:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different tool.")
        if resource_id is not None and row["resource_id"] and row["resource_id"] != resource_id:
            raise HTTPException(status_code=403, detail="Forbidden: Consent is bound to a different resource.")
        if row["revoked"]:
            raise HTTPException(status_code=403, detail="Forbidden: Consent has been revoked.")
        if row["consumed"]:
            raise HTTPException(status_code=409, detail="Conflict: Consent has already been consumed.")
        if row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="Forbidden: Consent has expired.")
        if not hmac.compare_digest(row["consent_digest"], expected_digest):
            raise HTTPException(status_code=403, detail="Forbidden: Consent digest does not match action payload.")

        updated = await self._fetch_one_mapping(
            text(
                """
                UPDATE mcp_bridge_consents
                SET consumed = CASE WHEN single_use THEN true ELSE consumed END
                WHERE id = :cid
                  AND user_id = :uid
                  AND device_id = :did
                  AND tool_name = :tool
                  AND revoked = false
                  AND consumed = false
                  AND expires_at > NOW()
                RETURNING id, single_use, consumed
                """
            ),
            {"cid": consent_id, "uid": user_id, "did": device_id, "tool": tool_name},
            operation="mcp_bridge.consume_consent",
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Conflict: Consent already consumed or expired.")
        return {"consent_id": updated["id"], "single_use": updated["single_use"], "consumed": updated["consumed"]}

    async def revoke_consent(self, *, consent_id: str, actor_user_id: str) -> None:
        row = await self._fetch_one_mapping(
            text("SELECT id, user_id FROM mcp_bridge_consents WHERE id = :cid LIMIT 1"),
            {"cid": consent_id},
            operation="mcp_bridge.get_consent_for_revoke",
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Consent record not found.")
        if row["user_id"] != actor_user_id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this consent record.")
        await self.session.execute(
            text(
                """
                UPDATE mcp_bridge_consents
                SET revoked = true, revoked_at = NOW()
                WHERE id = :cid AND user_id = :uid
                """
            ),
            {"cid": consent_id, "uid": actor_user_id},
        )
