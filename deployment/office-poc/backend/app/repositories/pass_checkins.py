"""PostgreSQL repository for ``pass_checkins``."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.digital_passes import DigitalPassRecord
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

PassCheckinAction = Literal[
    "admitted",
    "duplicate_rejected",
    "tampered_rejected",
    "revoked_rejected",
    "cancelled_rejected",
]

_VALID_ACTIONS = {
    "admitted",
    "duplicate_rejected",
    "tampered_rejected",
    "revoked_rejected",
    "cancelled_rejected",
}


class PassCheckinRecord(BaseModel):
    """Typed representation of a row in ``pass_checkins``."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    pass_id: str
    scanner_user_id: str | None = None
    scanner_role: str | None = None
    scanned_at: datetime
    action: PassCheckinAction
    device_info: str | None = None
    notes: str | None = None


class PassCheckinCreate(BaseModel):
    """Input payload for appending an audit row in ``pass_checkins``."""

    pass_id: str
    action: PassCheckinAction
    scanner_user_id: str | None = None
    scanner_role: str | None = None
    device_info: str | None = None
    notes: str | None = None


class CheckinAdmissionResult(BaseModel):
    """Result of an atomic check-in validation & admission attempt."""

    model_config = ConfigDict(from_attributes=True)

    admitted: bool
    http_status: int
    message: str
    pass_record: DigitalPassRecord | None = None
    checkin: PassCheckinRecord | None = None


class EventAttendanceSummary(BaseModel):
    """Attendance and check-in audit summary for an event."""

    model_config = ConfigDict(from_attributes=True)

    event_id: str
    total_passes: int
    admitted_count: int
    valid_count: int
    cancelled_or_revoked_count: int
    duplicate_rejected_count: int
    tampered_rejected_count: int
    revoked_or_cancelled_rejected_count: int


_CHECKIN_COLUMNS = """
    id,
    pass_id,
    scanner_user_id,
    scanner_role,
    scanned_at,
    action,
    device_info,
    notes
"""

_CHECKIN_COLUMNS_ALIASED = """
    c.id,
    c.pass_id,
    c.scanner_user_id,
    c.scanner_role,
    c.scanned_at,
    c.action,
    c.device_info,
    c.notes
"""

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


def _validate_action(action: str) -> PassCheckinAction:
    if action not in _VALID_ACTIONS:
        raise ValueError(f"Invalid pass check-in action: {action!r}")
    return action  # type: ignore[return-value]


class PassCheckinsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``pass_checkins``.

    Transaction-neutral: never calls ``commit()`` or ``rollback()``, and executes
    atomic compare-and-swap pass admission paired with append-only check-in audit logs.
    """

    async def record_checkin(self, payload: PassCheckinCreate) -> PassCheckinRecord:
        _validate_action(payload.action)
        if not payload.pass_id or not payload.pass_id.strip():
            raise ValueError("pass_id must be non-empty")

        try:
            if payload.action == "admitted":
                dup_stmt = text(
                    """
                    SELECT 1
                    FROM pass_checkins
                    WHERE pass_id = :pass_id AND action = 'admitted'
                    LIMIT 1
                    """
                )
                dup = await self.session.execute(dup_stmt, {"pass_id": payload.pass_id})
                if dup.scalar_one_or_none() is not None:
                    raise DuplicateEntityError(
                        "PassCheckin", f"pass_id={payload.pass_id} already admitted"
                    )

            stmt = text(
                f"""
                INSERT INTO pass_checkins (
                    pass_id,
                    scanner_user_id,
                    scanner_role,
                    action,
                    device_info,
                    notes
                )
                VALUES (
                    :pass_id,
                    :scanner_user_id,
                    :scanner_role,
                    :action,
                    :device_info,
                    :notes
                )
                RETURNING {_CHECKIN_COLUMNS}
                """
            )
            result = await self.session.execute(
                stmt,
                {
                    "pass_id": payload.pass_id,
                    "scanner_user_id": payload.scanner_user_id,
                    "scanner_role": payload.scanner_role,
                    "action": payload.action,
                    "device_info": payload.device_info,
                    "notes": payload.notes,
                },
            )
            row = dict(result.mappings().first())
            return PassCheckinRecord.model_validate(row)
        except DuplicateEntityError:
            raise
        except IntegrityError as exc:
            raise RepositoryIntegrityError("record_checkin", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("record_checkin", type(exc).__name__) from exc

    async def admit_pass(
        self,
        *,
        verification_token: str,
        scanner_user_id: str | None = None,
        scanner_role: str | None = None,
        device_info: str | None = None,
        signature_valid: bool = True,
    ) -> CheckinAdmissionResult:
        """Atomically validate and admit a pass by verification token inside the caller's tx."""
        if not verification_token or not verification_token.strip():
            raise ValueError("verification_token must be non-empty")

        lookup_stmt = text(
            f"""
            SELECT {_PASS_COLUMNS}
            FROM digital_passes
            WHERE verification_token = :verification_token
            LIMIT 1
            """
        )
        try:
            lookup_res = await self.session.execute(
                lookup_stmt, {"verification_token": verification_token}
            )
            pass_row = lookup_res.mappings().first()
            if pass_row is None:
                return CheckinAdmissionResult(
                    admitted=False,
                    http_status=404,
                    message="Pass not found",
                )

            pass_rec = DigitalPassRecord.model_validate(dict(pass_row))

            if not signature_valid:
                checkin = await self.record_checkin(
                    PassCheckinCreate(
                        pass_id=pass_rec.id,
                        scanner_user_id=scanner_user_id,
                        scanner_role=scanner_role,
                        action="tampered_rejected",
                        device_info=device_info,
                        notes="Cryptographic HMAC mismatch",
                    )
                )
                return CheckinAdmissionResult(
                    admitted=False,
                    http_status=400,
                    message="Cryptographic token verification failed: pass appears tampered",
                    pass_record=pass_rec,
                    checkin=checkin,
                )

            # Atomic CAS transition: valid -> used
            cas_stmt = text(
                f"""
                UPDATE digital_passes
                SET status = 'used',
                    used_at = NOW(),
                    used_by_scanner = :scanner_user_id,
                    checkin_device_id = :device_info
                WHERE id = :pass_id
                  AND status = 'valid'
                RETURNING {_PASS_COLUMNS}
                """
            )
            cas_res = await self.session.execute(
                cas_stmt,
                {
                    "pass_id": pass_rec.id,
                    "scanner_user_id": scanner_user_id or "scanner-desk",
                    "device_info": device_info or "web-scanner",
                },
            )
            admitted_row = cas_res.mappings().first()
            if admitted_row is not None:
                admitted_pass = DigitalPassRecord.model_validate(dict(admitted_row))
                checkin = await self.record_checkin(
                    PassCheckinCreate(
                        pass_id=admitted_pass.id,
                        scanner_user_id=scanner_user_id,
                        scanner_role=scanner_role,
                        action="admitted",
                        device_info=device_info,
                        notes="Guest successfully admitted to venue",
                    )
                )
                return CheckinAdmissionResult(
                    admitted=True,
                    http_status=200,
                    message="Guest successfully admitted",
                    pass_record=admitted_pass,
                    checkin=checkin,
                )

            # CAS returned None: re-read current status to classify rejection
            fresh_res = await self.session.execute(
                text(f"SELECT {_PASS_COLUMNS} FROM digital_passes WHERE id = :pass_id LIMIT 1"),
                {"pass_id": pass_rec.id},
            )
            fresh_row = fresh_res.mappings().first()
            fresh_pass = (
                DigitalPassRecord.model_validate(dict(fresh_row))
                if fresh_row is not None
                else pass_rec
            )

            if fresh_pass.status == "used":
                checkin = await self.record_checkin(
                    PassCheckinCreate(
                        pass_id=fresh_pass.id,
                        scanner_user_id=scanner_user_id,
                        scanner_role=scanner_role,
                        action="duplicate_rejected",
                        device_info=device_info,
                        notes=f"Already used at {fresh_pass.used_at}",
                    )
                )
                return CheckinAdmissionResult(
                    admitted=False,
                    http_status=409,
                    message=f"Pass already used for entry at {fresh_pass.used_at}",
                    pass_record=fresh_pass,
                    checkin=checkin,
                )

            rej_action: PassCheckinAction = (
                "cancelled_rejected"
                if fresh_pass.status == "cancelled"
                else "revoked_rejected"
            )
            checkin = await self.record_checkin(
                PassCheckinCreate(
                    pass_id=fresh_pass.id,
                    scanner_user_id=scanner_user_id,
                    scanner_role=scanner_role,
                    action=rej_action,
                    device_info=device_info,
                    notes=f"Status is {fresh_pass.status}",
                )
            )
            return CheckinAdmissionResult(
                admitted=False,
                http_status=400,
                message=f"Cannot check in: Pass is {fresh_pass.status}",
                pass_record=fresh_pass,
                checkin=checkin,
            )
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("admit_pass", type(exc).__name__) from exc

    async def get_by_id(self, checkin_id: int) -> PassCheckinRecord | None:
        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS}
            FROM pass_checkins
            WHERE id = :checkin_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"checkin_id": checkin_id})
            mapped = result.mappings().first()
            return PassCheckinRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_id", type(exc).__name__) from exc

    async def get_admitted_by_pass_id(self, pass_id: str) -> PassCheckinRecord | None:
        if not pass_id:
            return None
        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS}
            FROM pass_checkins
            WHERE pass_id = :pass_id AND action = 'admitted'
            ORDER BY id ASC
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"pass_id": pass_id})
            mapped = result.mappings().first()
            return PassCheckinRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_admitted_by_pass_id", type(exc).__name__) from exc

    async def list_by_pass_id(self, pass_id: str) -> list[PassCheckinRecord]:
        if not pass_id:
            return []
        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS}
            FROM pass_checkins
            WHERE pass_id = :pass_id
            ORDER BY scanned_at DESC, id DESC
            """
        )
        try:
            result = await self.session.execute(stmt, {"pass_id": pass_id})
            return [
                PassCheckinRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_pass_id", type(exc).__name__) from exc

    async def list_by_event(
        self,
        *,
        event_id: str,
        action: PassCheckinAction | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PassCheckinRecord]:
        if action is not None:
            _validate_action(action)
        conditions = ["p.event_id = :event_id"]
        params: dict[str, Any] = {
            "event_id": event_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if action is not None:
            conditions.append("c.action = :action")
            params["action"] = action

        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS_ALIASED}
            FROM pass_checkins c
            JOIN digital_passes p ON c.pass_id = p.id
            WHERE {" AND ".join(conditions)}
            ORDER BY c.scanned_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                PassCheckinRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_event", type(exc).__name__) from exc

    async def list_by_booking(
        self,
        *,
        booking_id: str,
        action: PassCheckinAction | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PassCheckinRecord]:
        if action is not None:
            _validate_action(action)
        conditions = ["p.booking_id = :booking_id"]
        params: dict[str, Any] = {
            "booking_id": booking_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if action is not None:
            conditions.append("c.action = :action")
            params["action"] = action

        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS_ALIASED}
            FROM pass_checkins c
            JOIN digital_passes p ON c.pass_id = p.id
            WHERE {" AND ".join(conditions)}
            ORDER BY c.scanned_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                PassCheckinRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_booking", type(exc).__name__) from exc

    async def list_by_venue_or_provider(
        self,
        *,
        venue_id: str | None = None,
        provider_id: str | None = None,
        organiser_id: str | None = None,
        action: PassCheckinAction | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PassCheckinRecord]:
        if not any([venue_id, provider_id, organiser_id]):
            raise ValueError(
                "At least one of venue_id, provider_id, or organiser_id must be provided"
            )
        if action is not None:
            _validate_action(action)

        conditions: list[str] = []
        params: dict[str, Any] = {
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if venue_id is not None:
            conditions.append("e.venue_id = :venue_id")
            params["venue_id"] = venue_id
        if provider_id is not None:
            conditions.append("v.provider_id = :provider_id")
            params["provider_id"] = provider_id
        if organiser_id is not None:
            conditions.append("e.organiser_id = :organiser_id")
            params["organiser_id"] = organiser_id
        if action is not None:
            conditions.append("c.action = :action")
            params["action"] = action

        stmt = text(
            f"""
            SELECT {_CHECKIN_COLUMNS_ALIASED}
            FROM pass_checkins c
            JOIN digital_passes p ON c.pass_id = p.id
            JOIN events e ON p.event_id = e.id
            LEFT JOIN stage_venues v ON e.venue_id = v.id
            WHERE {" AND ".join(conditions)}
            ORDER BY c.scanned_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [
                PassCheckinRecord.model_validate(dict(r))
                for r in result.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_venue_or_provider", type(exc).__name__) from exc

    async def get_event_attendance_summary(
        self, *, event_id: str
    ) -> EventAttendanceSummary:
        passes_stmt = text(
            """
            SELECT
                COUNT(*)::INT AS total_passes,
                COUNT(*) FILTER (WHERE status = 'used')::INT AS admitted_count,
                COUNT(*) FILTER (WHERE status = 'valid')::INT AS valid_count,
                COUNT(*) FILTER (WHERE status IN ('cancelled', 'revoked'))::INT AS cancelled_or_revoked_count
            FROM digital_passes
            WHERE event_id = :event_id
            """
        )
        checkins_stmt = text(
            """
            SELECT
                COUNT(*) FILTER (WHERE c.action = 'duplicate_rejected')::INT AS duplicate_rejected_count,
                COUNT(*) FILTER (WHERE c.action = 'tampered_rejected')::INT AS tampered_rejected_count,
                COUNT(*) FILTER (WHERE c.action IN ('revoked_rejected', 'cancelled_rejected'))::INT AS revoked_or_cancelled_rejected_count
            FROM pass_checkins c
            JOIN digital_passes p ON c.pass_id = p.id
            WHERE p.event_id = :event_id
            """
        )
        try:
            p_res = (await self.session.execute(passes_stmt, {"event_id": event_id})).mappings().first()
            c_res = (await self.session.execute(checkins_stmt, {"event_id": event_id})).mappings().first()
            return EventAttendanceSummary(
                event_id=event_id,
                total_passes=int(p_res["total_passes"]) if p_res else 0,
                admitted_count=int(p_res["admitted_count"]) if p_res else 0,
                valid_count=int(p_res["valid_count"]) if p_res else 0,
                cancelled_or_revoked_count=int(p_res["cancelled_or_revoked_count"]) if p_res else 0,
                duplicate_rejected_count=int(c_res["duplicate_rejected_count"]) if c_res else 0,
                tampered_rejected_count=int(c_res["tampered_rejected_count"]) if c_res else 0,
                revoked_or_cancelled_rejected_count=int(c_res["revoked_or_cancelled_rejected_count"]) if c_res else 0,
            )
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_event_attendance_summary", type(exc).__name__) from exc
