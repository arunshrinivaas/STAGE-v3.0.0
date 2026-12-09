"""Centralized IANA Timezone & DST Conversion Service (Task 26.4).

Policies:
- All persisted scheduling instants are stored as timezone-aware UTC (`+00:00`).
- Existing users without an explicit preference default to `Asia/Kolkata`.
- DST transitions:
  - Nonexistent local times (spring-forward gap): rejected by default (`dst_policy='reject'`)
    or deterministically snapped to the first valid post-gap instant (`dst_policy='earliest'|'latest'`).
  - Ambiguous local times (fall-back overlap): rejected by default (`dst_policy='reject'`)
    or deterministically resolved (`'earliest'` -> `fold=0`, `'latest'` -> `fold=1`).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_TIMEZONE = "Asia/Kolkata"
DSTResolutionPolicy = Literal["reject", "earliest", "latest"]

_AVAILABLE_TZ = available_timezones()


def validate_iana_timezone(tz_name: Optional[str]) -> ZoneInfo:
    """Validate an IANA timezone identifier strictly via `zoneinfo`."""
    if not isinstance(tz_name, str) or not tz_name.strip():
        raise HTTPException(status_code=400, detail="Timezone identifier cannot be empty.")
    cleaned = tz_name.strip()
    if cleaned not in _AVAILABLE_TZ:
        raise HTTPException(status_code=400, detail=f"Invalid or unsupported IANA timezone: '{cleaned}'")
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid or unsupported IANA timezone: '{cleaned}'") from exc


def normalize_iana_timezone(
    tz_name: Optional[str],
    *,
    default: str = DEFAULT_TIMEZONE,
) -> str:
    """Return canonical IANA timezone string or `default` when `tz_name` is None."""
    if tz_name is None:
        return default
    return validate_iana_timezone(tz_name).key


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC without reinterpreting offset-aware instants."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_nonexistent_local_time(naive_local: datetime, tz: ZoneInfo) -> bool:
    """Return True if `naive_local` falls inside a DST spring-forward gap in `tz`."""
    if naive_local.tzinfo is not None:
        naive_local = naive_local.replace(tzinfo=None)
    dt0 = naive_local.replace(tzinfo=tz, fold=0)
    rt0 = dt0.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
    return rt0 != naive_local


def is_ambiguous_local_time(naive_local: datetime, tz: ZoneInfo) -> bool:
    """Return True if `naive_local` occurs twice during a DST fall-back overlap in `tz`."""
    if naive_local.tzinfo is not None:
        naive_local = naive_local.replace(tzinfo=None)
    if is_nonexistent_local_time(naive_local, tz):
        return False
    dt0 = naive_local.replace(tzinfo=tz, fold=0)
    dt1 = naive_local.replace(tzinfo=tz, fold=1)
    return dt0.astimezone(timezone.utc) != dt1.astimezone(timezone.utc)


def local_to_utc(
    naive_local: datetime,
    tz_name: str,
    *,
    dst_policy: DSTResolutionPolicy = "reject",
) -> datetime:
    """Convert a local wall-clock datetime in `tz_name` to UTC with deterministic DST handling."""
    tz = validate_iana_timezone(tz_name)
    if naive_local.tzinfo is not None:
        return naive_local.astimezone(timezone.utc)

    if is_nonexistent_local_time(naive_local, tz):
        if dst_policy == "reject":
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Local time '{naive_local.strftime('%Y-%m-%d %H:%M')}' does not exist in "
                    f"timezone '{tz.key}' due to a daylight-saving spring-forward transition."
                ),
            )
        # Advance minute-by-minute to the first valid post-transition instant (deterministic)
        probe = naive_local
        for _ in range(180):
            probe = probe + timedelta(minutes=1)
            if not is_nonexistent_local_time(probe, tz):
                return probe.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
        return naive_local.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)

    if is_ambiguous_local_time(naive_local, tz):
        if dst_policy == "reject":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Local time '{naive_local.strftime('%Y-%m-%d %H:%M')}' is ambiguous in "
                    f"timezone '{tz.key}' due to a daylight-saving fall-back transition."
                ),
            )
        fold = 0 if dst_policy == "earliest" else 1
        return naive_local.replace(tzinfo=tz, fold=fold).astimezone(timezone.utc)

    return naive_local.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)


def utc_to_local(utc_dt: datetime, tz_name: str) -> datetime:
    """Convert a UTC instant into the user's IANA timezone."""
    tz = validate_iana_timezone(tz_name)
    return ensure_utc(utc_dt).astimezone(tz)


def parse_local_date_time_to_utc(
    date_str: str,
    time_str: Optional[str],
    tz_name: str,
    *,
    dst_policy: DSTResolutionPolicy = "reject",
) -> datetime:
    """Parse `YYYY-MM-DD` and `HH:MM` (or `HH:MM:SS`) in `tz_name` and return UTC datetime."""
    clean_d = (date_str or "").strip()
    clean_t = (time_str or "19:00").strip()
    if len(clean_t) == 5:
        fmt = "%Y-%m-%d %H:%M"
    elif len(clean_t) == 8:
        fmt = "%Y-%m-%d %H:%M:%S"
    else:
        fmt = "%Y-%m-%d %H:%M"
    try:
        naive = datetime.strptime(f"{clean_d} {clean_t}", fmt)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid date or time format; expected YYYY-MM-DD and HH:MM.") from exc
    return local_to_utc(naive, tz_name, dst_policy=dst_policy)


async def get_user_timezone(session: AsyncSession, user_id: str) -> str:
    """Fetch the user's configured IANA timezone, defaulting to `Asia/Kolkata`."""
    from app.repositories.user_settings import UserSettingsRepository

    rec = await UserSettingsRepository(session).get_by_user_id(user_id)
    if rec is None or not rec.timezone:
        return DEFAULT_TIMEZONE
    return normalize_iana_timezone(rec.timezone, default=DEFAULT_TIMEZONE)
