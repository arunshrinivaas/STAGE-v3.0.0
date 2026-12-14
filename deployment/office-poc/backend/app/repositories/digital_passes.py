"""PostgreSQL repository for ``digital_passes``."""
from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

DigitalPassStatus = Literal["valid", "used", "cancelled", "revoked"]

_VALID_PASS_STATUSES = {"valid", "used", "cancelled", "revoked"}
_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "valid": {"valid", "used", "cancelled", "revoked"},
    "used": {"used"},
    "cancelled": {"cancelled"},
    "revoked": {"revoked"},
}


class DigitalPassRecord(BaseModel):
    """Typed representation of a row in ``digital_passes``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    booking_id: str
    event_id: str
    user_id: str | None = None
    booking_code: str
    pass_index: int
    attendee_name: str | None = None
    attendee_email: str | None = None
    attendee_age: int | None = None
    verification_token: str
    token_signature: str
    status: DigitalPassStatus = "valid"
    issued_at: datetime
    used_at: datetime | None = None
    used_by_scanner: str | None = None
    checkin_device_id: str | None = None


class DigitalPassCreate(BaseModel):
    """Input payload for creating a row in ``digital_passes``."""

    id: str | None = None
    booking_id: str
    event_id: str
    user_id: str | None = None
    booking_code: str
    pass_index: int = Field(1, ge=1)
    attendee_name: str | None = None
    attendee_email: str | None = None
    attendee_age: int | None = None
    verification_token: str
    token_signature: str
    status: DigitalPassStatus = "valid"


class DigitalPassUpdate(BaseModel):
    """Partial update payload for ``digital_passes``."""

    attendee_name: str | None = None
    attendee_email: str | None = None
    attendee_age: int | None = None
    status: DigitalPassStatus | None = None
    used_at: datetime | None = None
    used_by_scanner: str | None = None
    checkin_device_id: str | None = None


_PASS_COLUMNS = """
    id,
    booking_id,
    event_id,
    user_id,
    booking_code,
    pass_index,
    attendee_name,
    attendee_email,
    attendee_age,
    verification_token,
    token_signature,
    status,
    issued_at,
    used_at,
    used_by_scanner,
    checkin_device_id
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _validate_status(status: str) -> DigitalPassStatus:
    if status not in _VALID_PASS_STATUSES:
        raise ValueError(f"Invalid digital pass status: {status!r}")
    return status  # type: ignore[return-value]


def _validate_transition(current: str, target: str) -> None:
    _validate_status(target)
    allowed = _ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValueError(
            f"Invalid digital pass status transition: {current!r} -> {target!r}"
        )


class DigitalPassesRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``digital_passes``.

    Transaction-neutral: never calls ``commit()`` or ``rollback()``, never stores
    plaintext signing secrets, and preserves ``(booking_id, pass_index)`` uniqueness.
    """

    async def create_pass(
        self,
        payload: DigitalPassCreate,
        *,
        idempotent: bool = True,
    ) -> DigitalPassRecord:
        _validate_status(payload.status)
        if payload.pass_index < 1:
            raise ValueError("pass_index must be >= 1")
        if not payload.verification_token or not payload.verification_token.strip():
            raise ValueError("verification_token must be non-empty")
        if not payload.token_signature or not payload.token_signature.strip():
            raise ValueError("token_signature must be non-empty")

        pid = payload.id or f"pass-{secrets.token_hex(8)}"
        conflict_clause = (
            "ON CONFLICT (booking_id, pass_index) DO NOTHING" if idempotent else ""
        )

        insert_stmt = text(
            f"""
            INSERT INTO digital_passes (
                id,
                booking_id,
                event_id,
                user_id,
                booking_code,
                pass_index,
                attendee_name,
                attendee_email,
                attendee_age,
                verification_token,
                token_signature,
                status
            )
            VALUES (
                :id,
                :booking_id,
                :event_id,
                :user_id,
                :booking_code,
                :pass_index,
                :attendee_name,
                :attendee_email,
                :attendee_age,
                :verification_token,
                :token_signature,
                :status
            )
            {conflict_clause}
            RETURNING {_PASS_COLUMNS}
            """
        )
        select_stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE booking_id = :booking_id AND pass_index = :pass_index
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                insert_stmt,
                {
                    "id": pid,
                    "booking_id": payload.booking_id,
                    "event_id": payload.event_id,
                    "user_id": payload.user_id,
                    "booking_code": payload.booking_code,
                    "pass_index": payload.pass_index,
                    "attendee_name": payload.attendee_name,
                    "attendee_email": payload.attendee_email,
                    "attendee_age": payload.attendee_age,
                    "verification_token": payload.verification_token,
                    "token_signature": payload.token_signature,
                    "status": payload.status,
                },
            )
            mapped = result.mappings().first()
            if mapped is not None:
                return DigitalPassRecord.model_validate(dict(mapped))

            existing = await self.session.execute(
                select_stmt,
                {"booking_id": payload.booking_id, "pass_index": payload.pass_index},
            )
            existing_row = existing.mappings().first()
            if existing_row is None:
                raise RepositoryQueryError(
                    "create_pass",
                    "Digital pass missing after ON CONFLICT DO NOTHING",
                )
            return DigitalPassRecord.model_validate(dict(existing_row))
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "DigitalPass",
                    f"booking_id={payload.booking_id}, pass_index={payload.pass_index}",
                ) from exc
            raise RepositoryIntegrityError("create_pass", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_pass", type(exc).__name__) from exc

    async def issue_passes_for_booking(
        self,
        *,
        booking_id: str,
        items: Sequence[DigitalPassCreate],
        idempotent: bool = True,
    ) -> list[DigitalPassRecord]:
        """Issue N passes for a booking, validating contiguous 1..N pass indices."""
        if not items:
            raise ValueError("items must contain at least one DigitalPassCreate")

        indices = [item.pass_index for item in items]
        if sorted(indices) != list(range(1, len(items) + 1)):
            raise ValueError(
                f"pass_index values must form contiguous 1..{len(items)}, got {indices}"
            )
        for item in items:
            if item.booking_id != booking_id:
                raise ValueError(
                    f"Item booking_id {item.booking_id!r} does not match {booking_id!r}"
                )

        issued: list[DigitalPassRecord] = []
        for item in sorted(items, key=lambda x: x.pass_index):
            issued.append(await self.create_pass(item, idempotent=idempotent))
        return issued

    async def get_by_id(self, pass_id: str) -> DigitalPassRecord | None:
        if not pass_id:
            return None
        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE id = :pass_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"pass_id": pass_id})
            mapped = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_id", type(exc).__name__) from exc

    async def get_by_verification_token(
        self, verification_token: str
    ) -> DigitalPassRecord | None:
        if not verification_token:
            return None
        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE verification_token = :verification_token
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                stmt, {"verification_token": verification_token}
            )
            mapped = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_verification_token", type(exc).__name__) from exc

    async def get_for_user(
        self, *, pass_id: str, user_id: str
    ) -> DigitalPassRecord | None:
        if not pass_id or not user_id:
            return None
        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE id = :pass_id AND user_id = :user_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                stmt, {"pass_id": pass_id, "user_id": user_id}
            )
            mapped = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_for_user", type(exc).__name__) from exc

    async def get_by_booking_and_index(
        self, *, booking_id: str, pass_index: int
    ) -> DigitalPassRecord | None:
        if not booking_id or pass_index < 1:
            return None
        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE booking_id = :booking_id AND pass_index = :pass_index
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                stmt, {"booking_id": booking_id, "pass_index": pass_index}
            )
            mapped = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_booking_and_index", type(exc).__name__) from exc

    async def list_by_booking(
        self,
        *,
        booking_id: str,
        user_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DigitalPassRecord]:
        conditions = ["booking_id = :booking_id"]
        params: dict[str, Any] = {
            "booking_id": booking_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if user_id is not None:
            conditions.append("user_id = :user_id")
            params["user_id"] = user_id

        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE {" AND ".join(conditions)}
            ORDER BY pass_index ASC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                DigitalPassRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_booking", type(exc).__name__) from exc

    async def list_by_user(
        self,
        *,
        user_id: str,
        event_id: str | None = None,
        status: DigitalPassStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DigitalPassRecord]:
        if status is not None:
            _validate_status(status)
        conditions = ["user_id = :user_id"]
        params: dict[str, Any] = {
            "user_id": user_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if event_id is not None:
            conditions.append("event_id = :event_id")
            params["event_id"] = event_id
        if status is not None:
            conditions.append("status = :status")
            params["status"] = status

        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE {" AND ".join(conditions)}
            ORDER BY issued_at DESC, pass_index ASC, id ASC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                DigitalPassRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_user", type(exc).__name__) from exc

    async def list_by_event(
        self,
        *,
        event_id: str,
        status: DigitalPassStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DigitalPassRecord]:
        if status is not None:
            _validate_status(status)
        conditions = ["event_id = :event_id"]
        params: dict[str, Any] = {
            "event_id": event_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if status is not None:
            conditions.append("status = :status")
            params["status"] = status

        stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE {" AND ".join(conditions)}
            ORDER BY issued_at DESC, pass_index ASC, id ASC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                DigitalPassRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_event", type(exc).__name__) from exc

    async def update_status(
        self,
        *,
        pass_id: str,
        status: DigitalPassStatus,
        used_by_scanner: str | None = None,
        checkin_device_id: str | None = None,
        used_at: datetime | None = None,
    ) -> DigitalPassRecord | None:
        _validate_status(status)
        lock_stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE id = :pass_id
            FOR UPDATE
            """
        )
        try:
            locked = await self.session.execute(lock_stmt, {"pass_id": pass_id})
            current_row = locked.mappings().first()
            if current_row is None:
                return None

            current = DigitalPassRecord.model_validate(dict(current_row))
            _validate_transition(current.status, status)
            if current.status == status:
                return current

            set_clauses = ["status = :status"]
            params: dict[str, Any] = {"pass_id": pass_id, "status": status}
            if status == "used":
                set_clauses.append("used_at = COALESCE(:used_at, NOW())")
                params["used_at"] = used_at
                if used_by_scanner is not None:
                    set_clauses.append("used_by_scanner = :used_by_scanner")
                    params["used_by_scanner"] = used_by_scanner
                if checkin_device_id is not None:
                    set_clauses.append("checkin_device_id = :checkin_device_id")
                    params["checkin_device_id"] = checkin_device_id

            update_stmt = text(
                f"""
                UPDATE digital_passes
                SET {", ".join(set_clauses)}
                WHERE id = :pass_id
                RETURNING {_PASS_COLUMNS}
                """
            )
            result = await self.session.execute(update_stmt, params)
            updated = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(updated)) if updated is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_status", type(exc).__name__) from exc

    async def admit_by_token(
        self,
        *,
        verification_token: str,
        used_by_scanner: str | None = None,
        checkin_device_id: str | None = None,
    ) -> DigitalPassRecord | None:
        """Atomic CAS admission: transitions ``valid`` -> ``used`` for a verification token."""
        stmt = text(
            f"""
            UPDATE digital_passes
            SET status = 'used',
                used_at = NOW(),
                used_by_scanner = :used_by_scanner,
                checkin_device_id = :checkin_device_id
            WHERE verification_token = :verification_token
              AND status = 'valid'
            RETURNING {_PASS_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "verification_token": verification_token,
                    "used_by_scanner": used_by_scanner or "scanner-desk",
                    "checkin_device_id": checkin_device_id or "web-scanner",
                },
            )
            mapped = result.mappings().first()
            return DigitalPassRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("admit_by_token", type(exc).__name__) from exc

    async def revoke_by_booking(
        self,
        *,
        booking_id: str,
        status: Literal["cancelled", "revoked"] = "cancelled",
    ) -> list[DigitalPassRecord]:
        """Cancel or revoke all non-used passes belonging to a booking."""
        if status not in ("cancelled", "revoked"):
            raise ValueError(f"Invalid revocation status: {status!r}")
        stmt = text(
            f"""
            UPDATE digital_passes
            SET status = :status
            WHERE booking_id = :booking_id
              AND status != 'used'
            RETURNING {_PASS_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt, {"booking_id": booking_id, "status": status}
            )
            return [
                DigitalPassRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("revoke_by_booking", type(exc).__name__) from exc

    async def revoke_pass(
        self,
        *,
        pass_id: str,
        status: Literal["cancelled", "revoked"] = "revoked",
        user_id: str | None = None,
    ) -> DigitalPassRecord | None:
        if status not in ("cancelled", "revoked"):
            raise ValueError(f"Invalid revocation status: {status!r}")
        if user_id is not None:
            owned = await self.get_for_user(pass_id=pass_id, user_id=user_id)
            if owned is None:
                return None
        return await self.update_status(pass_id=pass_id, status=status)
