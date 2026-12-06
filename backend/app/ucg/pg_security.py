"""PostgreSQL-backed UCG device pairing, token authentication, and permission helpers."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ucg.security import (
    PAIRING_EXPIRY_SECONDS,
    generate_device_token,
    generate_pairing_code,
    hash_device_token,
)


async def pg_create_pairing_code_for_user(
    session: AsyncSession,
    *,
    user_id: str,
    device_name: str,
    platform: str = "darwin",
) -> Tuple[str, str, int]:
    pairing_code = generate_pairing_code()
    now_utc = datetime.now(timezone.utc)
    expires_at = now_utc + timedelta(seconds=PAIRING_EXPIRY_SECONDS)
    device_id = f"dev-{secrets.token_hex(6)}"
    placeholder_hash = f"pending_pair_{secrets.token_hex(16)}"

    await session.execute(
        text(
            """
            INSERT INTO user_devices (
                id, user_id, device_name, platform, device_token_hash,
                pairing_code, pairing_expires_at, is_active
            )
            VALUES (:id, :uid, :dname, :plat, :thash, :pcode, :pexp, false)
            """
        ),
        {
            "id": device_id,
            "uid": user_id,
            "dname": device_name,
            "plat": platform,
            "thash": placeholder_hash,
            "pcode": pairing_code,
            "pexp": expires_at,
        },
    )
    await session.commit()
    return pairing_code, expires_at.isoformat(), PAIRING_EXPIRY_SECONDS


async def pg_confirm_pairing_code(
    session: AsyncSession,
    *,
    pairing_code: str,
    device_name: str,
    platform: str = "darwin",
    os_version: Optional[str] = None,
    architecture: Optional[str] = None,
    daemon_version: Optional[str] = None,
    capabilities: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str, str]]:
    clean_code = (pairing_code or "").strip()
    if not clean_code:
        return None

    row = (
        await session.execute(
            text(
                """
                SELECT id, user_id
                FROM user_devices
                WHERE pairing_code = :pcode AND pairing_expires_at > NOW()
                LIMIT 1
                """
            ),
            {"pcode": clean_code},
        )
    ).mappings().first()
    if not row:
        return None

    device_id = row["id"]
    user_id = row["user_id"]
    raw_token = generate_device_token()
    token_hash = hash_device_token(raw_token)

    await session.execute(
        text(
            """
            UPDATE user_devices
            SET device_name = :dname,
                platform = :plat,
                os_version = :osv,
                architecture = :arch,
                daemon_version = :dver,
                capabilities_json = CAST(:caps AS jsonb),
                device_token_hash = :thash,
                pairing_code = NULL,
                pairing_expires_at = NULL,
                is_active = true,
                last_connected_at = NOW()
            WHERE id = :did
            """
        ),
        {
            "dname": device_name,
            "plat": platform,
            "osv": os_version,
            "arch": architecture,
            "dver": daemon_version,
            "caps": json.dumps(capabilities or {}),
            "thash": token_hash,
            "did": device_id,
        },
    )

    for adapter_name, allow_read, allow_mutate in [
        ("filesystem", True, False),
        ("calendar", True, True),
        ("reminders", True, True),
        ("notes", True, True),
        ("maps", True, True),
    ]:
        await session.execute(
            text(
                """
                INSERT INTO device_adapter_permissions (
                    device_id, adapter_name, allow_read, allow_mutate
                )
                VALUES (:did, :adapter, :ar, :am)
                ON CONFLICT (device_id, adapter_name) DO NOTHING
                """
            ),
            {
                "did": device_id,
                "adapter": adapter_name,
                "ar": allow_read,
                "am": allow_mutate,
            },
        )

    await session.commit()
    return device_id, user_id, raw_token


async def pg_authenticate_device_token(
    session: AsyncSession,
    raw_token: str,
) -> Optional[Dict[str, Any]]:
    if not raw_token:
        return None
    token_hash = hash_device_token(raw_token)
    row = (
        await session.execute(
            text(
                """
                SELECT d.id AS device_id, d.user_id, d.device_name, d.platform, d.is_active
                FROM user_devices d
                JOIN users u ON d.user_id = u.id
                WHERE d.device_token_hash = :thash AND d.is_active = true
                LIMIT 1
                """
            ),
            {"thash": token_hash},
        )
    ).mappings().first()
    if not row:
        return None

    await session.execute(
        text("UPDATE user_devices SET last_connected_at = NOW() WHERE id = :did"),
        {"did": row["device_id"]},
    )
    await session.commit()
    return dict(row)


async def pg_list_user_devices(session: AsyncSession, user_id: str) -> List[Dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                """
                SELECT id, user_id, device_name, platform, is_active, last_connected_at,
                       created_at, os_version, architecture, daemon_version, capabilities_json
                FROM user_devices
                WHERE user_id = :uid
                ORDER BY created_at DESC
                """
            ),
            {"uid": user_id},
        )
    ).mappings().all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        perms_rows = (
            await session.execute(
                text(
                    """
                    SELECT adapter_name, allow_read, allow_mutate, scoped_root_path
                    FROM device_adapter_permissions
                    WHERE device_id = :did
                    """
                ),
                {"did": r["id"]},
            )
        ).mappings().all()
        perms = {p["adapter_name"]: dict(p) for p in perms_rows}
        d = dict(r)
        d["permissions"] = perms
        out.append(d)
    return out


async def pg_revoke_device(session: AsyncSession, *, device_id: str, user_id: str) -> bool:
    res = await session.execute(
        text("UPDATE user_devices SET is_active = false WHERE id = :did AND user_id = :uid RETURNING id"),
        {"did": device_id, "uid": user_id},
    )
    await session.commit()
    return res.first() is not None
