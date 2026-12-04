"""PostgreSQL repository for ``bookings``."""
from __future__ import annotations

import secrets
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

BookingStatus = Literal["confirmed", "cancelled"]
RefundStatus = Literal["none", "not_applicable", "pending", "completed", "failed"]

_VALID_BOOKING_STATUSES = {"confirmed", "cancelled"}
_VALID_REFUND_STATUSES = {"none", "not_applicable", "pending", "completed", "failed"}
_CENT = Decimal("0.01")


def _quantize_money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT)


class BookingRecord(BaseModel):
    """Typed representation of a row in ``bookings``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    booking_code: str
    event_id: str
    event_title: str
    event_art_form: str
    event_date: str
    event_time: str
    venue_name: str
    city: str
    ticket_count: int
    total_paid: Decimal
    currency: str = "₹"
    attendee_name: str
    attendee_email: str
    linked_cause_name: str | None = None
    cause_contribution_amount: Decimal = Decimal("0.00")
    booked_at: str
    qr_code_placeholder: str
    status: BookingStatus = "confirmed"
    is_simulated: bool = True
    user_id: str | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    refund_status: RefundStatus = "none"
    refund_amount: Decimal = Decimal("0.00")


class BookingCreate(BaseModel):
    """Input payload for creating a row in ``bookings``."""

    id: str | None = None
    booking_code: str | None = None
    event_id: str
    event_title: str
    event_art_form: str
    event_date: str
    event_time: str
    venue_name: str
    city: str
    ticket_count: int = Field(..., ge=1)
    total_paid: Decimal = Decimal("0.00")
    currency: str = "₹"
    attendee_name: str
    attendee_email: str
    linked_cause_name: str | None = None
    cause_contribution_amount: Decimal = Decimal("0.00")
    booked_at: str | None = None
    qr_code_placeholder: str | None = None
    status: BookingStatus = "confirmed"
    is_simulated: bool = True
    user_id: str | None = None
    refund_status: RefundStatus = "none"
    refund_amount: Decimal = Decimal("0.00")


class BookingUpdate(BaseModel):
    """Partial update payload for ``bookings``."""

    status: BookingStatus | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    refund_status: RefundStatus | None = None
    refund_amount: Decimal | None = None


class BookingWithPaymentMetadata(BaseModel):
    """Booking paired with simulated payment metadata from ``event_outbox`` when present."""

    model_config = ConfigDict(from_attributes=True)

    booking: BookingRecord
    payment_metadata: dict[str, Any] | None = None


_BOOKING_COLUMNS = """
    id,
    booking_code,
    event_id,
    event_title,
    event_art_form,
    event_date,
    event_time,
    venue_name,
    city,
    ticket_count,
    total_paid,
    currency,
    attendee_name,
    attendee_email,
    linked_cause_name,
    cause_contribution_amount,
    booked_at,
    qr_code_placeholder,
    status,
    is_simulated,
    user_id,
    cancelled_at,
    cancellation_reason,
    refund_status,
    refund_amount
"""

_BOOKING_COLUMNS_ALIASED = """
    b.id,
    b.booking_code,
    b.event_id,
    b.event_title,
    b.event_art_form,
    b.event_date,
    b.event_time,
    b.venue_name,
    b.city,
    b.ticket_count,
    b.total_paid,
    b.currency,
    b.attendee_name,
    b.attendee_email,
    b.linked_cause_name,
    b.cause_contribution_amount,
    b.booked_at,
    b.qr_code_placeholder,
    b.status,
    b.is_simulated,
    b.user_id,
    b.cancelled_at,
    b.cancellation_reason,
    b.refund_status,
    b.refund_amount
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _validate_status(status: str) -> BookingStatus:
    if status not in _VALID_BOOKING_STATUSES:
        raise ValueError(f"Invalid booking status: {status!r}")
    return status  # type: ignore[return-value]


def _validate_refund_status(refund_status: str) -> RefundStatus:
    if refund_status not in _VALID_REFUND_STATUSES:
        raise ValueError(f"Invalid refund status: {refund_status!r}")
    return refund_status  # type: ignore[return-value]


def _validate_transition(current: str, target: str) -> None:
    _validate_status(target)
    if current == "cancelled" and target != "cancelled":
        raise ValueError("Cannot transition a cancelled booking back to confirmed")


class BookingsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``bookings``.

    Transaction-neutral: never calls ``commit()`` or ``rollback()``, never issues
    digital passes, never mutates event capacity, and never invents payment columns.
    """

    async def create_booking(self, payload: BookingCreate) -> BookingRecord:
        _validate_status(payload.status)
        _validate_refund_status(payload.refund_status)
        if payload.ticket_count < 1:
            raise ValueError("ticket_count must be >= 1")

        total_paid = _quantize_money(payload.total_paid)
        cause_contrib = _quantize_money(payload.cause_contribution_amount)
        refund_amount = _quantize_money(payload.refund_amount)
        if total_paid < Decimal("0.00") or cause_contrib < Decimal("0.00") or refund_amount < Decimal("0.00"):
            raise ValueError("Monetary amounts cannot be negative")

        bid = payload.id or f"book-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
        city_prefix = (payload.city[:3] if payload.city else "STG").upper()
        bcode = payload.booking_code or f"STG-{uuid.uuid4().hex[:6].upper()}-{city_prefix}"
        booked_at = payload.booked_at or datetime.now(timezone.utc).isoformat()
        qr_code = payload.qr_code_placeholder or f"STG-PASS-{int(time.time())}-{secrets.token_hex(4)}"

        stmt = text(
            f"""
            INSERT INTO bookings (
                id,
                booking_code,
                event_id,
                event_title,
                event_art_form,
                event_date,
                event_time,
                venue_name,
                city,
                ticket_count,
                total_paid,
                currency,
                attendee_name,
                attendee_email,
                linked_cause_name,
                cause_contribution_amount,
                booked_at,
                qr_code_placeholder,
                status,
                is_simulated,
                user_id,
                refund_status,
                refund_amount
            )
            VALUES (
                :id,
                :booking_code,
                :event_id,
                :event_title,
                :event_art_form,
                :event_date,
                :event_time,
                :venue_name,
                :city,
                :ticket_count,
                :total_paid,
                :currency,
                :attendee_name,
                :attendee_email,
                :linked_cause_name,
                :cause_contribution_amount,
                :booked_at,
                :qr_code_placeholder,
                :status,
                :is_simulated,
                :user_id,
                :refund_status,
                :refund_amount
            )
            RETURNING {_BOOKING_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": bid,
                    "booking_code": bcode,
                    "event_id": payload.event_id,
                    "event_title": payload.event_title,
                    "event_art_form": payload.event_art_form,
                    "event_date": payload.event_date,
                    "event_time": payload.event_time,
                    "venue_name": payload.venue_name,
                    "city": payload.city,
                    "ticket_count": payload.ticket_count,
                    "total_paid": total_paid,
                    "currency": payload.currency,
                    "attendee_name": payload.attendee_name,
                    "attendee_email": payload.attendee_email,
                    "linked_cause_name": payload.linked_cause_name,
                    "cause_contribution_amount": cause_contrib,
                    "booked_at": booked_at,
                    "qr_code_placeholder": qr_code,
                    "status": payload.status,
                    "is_simulated": payload.is_simulated,
                    "user_id": payload.user_id,
                    "refund_status": payload.refund_status,
                    "refund_amount": refund_amount,
                },
            )
            row = dict(result.mappings().first())
            return BookingRecord.model_validate(row)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "Booking", f"id={bid} or booking_code={bcode}"
                ) from exc
            raise RepositoryIntegrityError("create_booking", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_booking", type(exc).__name__) from exc

    async def get_by_id(self, booking_id: str) -> BookingRecord | None:
        if not booking_id:
            return None
        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE id = :booking_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"booking_id": booking_id})
            mapped = result.mappings().first()
            return BookingRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_id", type(exc).__name__) from exc

    async def get_by_code(self, booking_code: str) -> BookingRecord | None:
        if not booking_code:
            return None
        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE booking_code = :booking_code
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"booking_code": booking_code})
            mapped = result.mappings().first()
            return BookingRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_code", type(exc).__name__) from exc

    async def get_for_user(
        self,
        *,
        booking_id: str,
        user_id: str | None = None,
        attendee_email: str | None = None,
    ) -> BookingRecord | None:
        if not booking_id:
            return None
        if not user_id and not attendee_email:
            raise ValueError("Either user_id or attendee_email must be provided")

        ownership_clauses: list[str] = []
        params: dict[str, Any] = {"booking_id": booking_id}
        if user_id:
            ownership_clauses.append("user_id = :user_id")
            params["user_id"] = user_id
        if attendee_email:
            ownership_clauses.append("LOWER(TRIM(attendee_email)) = LOWER(TRIM(:attendee_email))")
            params["attendee_email"] = attendee_email

        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE id = :booking_id
              AND ({" OR ".join(ownership_clauses)})
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            return BookingRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_for_user", type(exc).__name__) from exc

    async def has_active_rsvp_for_email(
        self,
        *,
        event_id: str,
        attendee_email: str,
    ) -> BookingRecord | None:
        """Check Model 2 duplicate active RSVP protection by event and normalized email."""
        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE event_id = :event_id
              AND LOWER(TRIM(attendee_email)) = LOWER(TRIM(:attendee_email))
              AND status != 'cancelled'
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"event_id": event_id, "attendee_email": attendee_email},
            )
            mapped = result.mappings().first()
            return BookingRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("has_active_rsvp_for_email", type(exc).__name__) from exc

    async def get_by_idempotency_key(self, *, idempotency_key: str) -> dict[str, Any] | None:
        """Check whether a payment idempotency key was already recorded in ``event_outbox``."""
        if not idempotency_key:
            return None
        stmt = text(
            """
            SELECT event_id, payload
            FROM event_outbox
            WHERE aggregate_type = 'payment_idempotency'
              AND aggregate_id = :idempotency_key
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"idempotency_key": idempotency_key})
            mapped = result.mappings().first()
            return dict(mapped) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_idempotency_key", type(exc).__name__) from exc

    async def list_by_user(
        self,
        *,
        user_id: str | None = None,
        attendee_email: str | None = None,
        event_id: str | None = None,
        status: BookingStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[BookingRecord]:
        if not user_id and not attendee_email:
            raise ValueError("Either user_id or attendee_email must be provided")
        if status is not None:
            _validate_status(status)

        ownership_clauses: list[str] = []
        params: dict[str, Any] = {
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if user_id:
            ownership_clauses.append("user_id = :user_id")
            params["user_id"] = user_id
        if attendee_email:
            ownership_clauses.append("LOWER(TRIM(attendee_email)) = LOWER(TRIM(:attendee_email))")
            params["attendee_email"] = attendee_email

        conditions = [f"({' OR '.join(ownership_clauses)})"]
        if event_id is not None:
            conditions.append("event_id = :event_id")
            params["event_id"] = event_id
        if status is not None:
            conditions.append("status = :status")
            params["status"] = status

        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE {" AND ".join(conditions)}
            ORDER BY booked_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [BookingRecord.model_validate(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_user", type(exc).__name__) from exc

    async def list_by_event(
        self,
        *,
        event_id: str,
        status: BookingStatus | None = None,
        attendee_email: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[BookingRecord]:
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
        if attendee_email is not None:
            conditions.append("LOWER(TRIM(attendee_email)) = LOWER(TRIM(:attendee_email))")
            params["attendee_email"] = attendee_email

        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE {" AND ".join(conditions)}
            ORDER BY booked_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [BookingRecord.model_validate(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_event", type(exc).__name__) from exc

    async def list_by_organiser(
        self,
        *,
        organiser_id: str,
        event_id: str | None = None,
        status: BookingStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[BookingRecord]:
        if status is not None:
            _validate_status(status)

        conditions = ["e.organiser_id = :organiser_id"]
        params: dict[str, Any] = {
            "organiser_id": organiser_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if event_id is not None:
            conditions.append("b.event_id = :event_id")
            params["event_id"] = event_id
        if status is not None:
            conditions.append("b.status = :status")
            params["status"] = status

        stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS_ALIASED}
            FROM bookings b
            JOIN events e ON b.event_id = e.id
            WHERE {" AND ".join(conditions)}
            ORDER BY b.booked_at DESC, b.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            return [BookingRecord.model_validate(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_organiser", type(exc).__name__) from exc

    async def update_status(
        self,
        *,
        booking_id: str,
        status: BookingStatus,
        cancellation_reason: str | None = None,
        refund_status: RefundStatus | None = None,
        refund_amount: Decimal | None = None,
        cancelled_at: datetime | None = None,
    ) -> BookingRecord | None:
        _validate_status(status)
        if refund_status is not None:
            _validate_refund_status(refund_status)
        if refund_amount is not None and _quantize_money(refund_amount) < Decimal("0.00"):
            raise ValueError("refund_amount cannot be negative")

        lock_stmt = text(
            f"""
            SELECT {_BOOKING_COLUMNS}
            FROM bookings
            WHERE id = :booking_id
            FOR UPDATE
            """
        )
        try:
            locked = await self.session.execute(lock_stmt, {"booking_id": booking_id})
            current_row = locked.mappings().first()
            if current_row is None:
                return None

            current = BookingRecord.model_validate(dict(current_row))
            _validate_transition(current.status, status)

            if current.status == "cancelled" and status == "cancelled":
                return current

            set_clauses = ["status = :status"]
            params: dict[str, Any] = {"booking_id": booking_id, "status": status}
            if status == "cancelled":
                set_clauses.append("cancelled_at = COALESCE(:cancelled_at, NOW())")
                params["cancelled_at"] = cancelled_at
            if cancellation_reason is not None:
                set_clauses.append("cancellation_reason = :cancellation_reason")
                params["cancellation_reason"] = cancellation_reason
            if refund_status is not None:
                set_clauses.append("refund_status = :refund_status")
                params["refund_status"] = refund_status
            if refund_amount is not None:
                set_clauses.append("refund_amount = :refund_amount")
                params["refund_amount"] = _quantize_money(refund_amount)

            update_stmt = text(
                f"""
                UPDATE bookings
                SET {", ".join(set_clauses)}
                WHERE id = :booking_id
                RETURNING {_BOOKING_COLUMNS}
                """
            )
            result = await self.session.execute(update_stmt, params)
            updated = result.mappings().first()
            return BookingRecord.model_validate(dict(updated)) if updated is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_status", type(exc).__name__) from exc

    async def cancel_booking(
        self,
        *,
        booking_id: str,
        reason: str = "Cancelled by attendee",
        refund_status: RefundStatus = "not_applicable",
        refund_amount: Decimal = Decimal("0.00"),
        cancelled_at: datetime | None = None,
        user_id: str | None = None,
        attendee_email: str | None = None,
    ) -> BookingRecord | None:
        _validate_refund_status(refund_status)
        q_refund = _quantize_money(refund_amount)
        if q_refund < Decimal("0.00"):
            raise ValueError("refund_amount cannot be negative")

        if user_id is not None or attendee_email is not None:
            owned = await self.get_for_user(
                booking_id=booking_id,
                user_id=user_id,
                attendee_email=attendee_email,
            )
            if owned is None:
                return None

        return await self.update_status(
            booking_id=booking_id,
            status="cancelled",
            cancellation_reason=reason,
            refund_status=refund_status,
            refund_amount=q_refund,
            cancelled_at=cancelled_at,
        )

    async def get_with_payment_metadata(
        self,
        *,
        booking_id: str,
        user_id: str | None = None,
        attendee_email: str | None = None,
    ) -> BookingWithPaymentMetadata | None:
        if user_id is not None or attendee_email is not None:
            booking = await self.get_for_user(
                booking_id=booking_id,
                user_id=user_id,
                attendee_email=attendee_email,
            )
        else:
            booking = await self.get_by_id(booking_id)

        if booking is None:
            return None

        meta_stmt = text(
            """
            SELECT payload
            FROM event_outbox
            WHERE aggregate_type = 'payment_idempotency'
              AND payload->>'booking_id' = :booking_id
            ORDER BY created_at DESC
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(meta_stmt, {"booking_id": booking_id})
            row = result.mappings().first()
            payment_meta = dict(row["payload"]) if row and row["payload"] is not None else None
            return BookingWithPaymentMetadata(booking=booking, payment_metadata=payment_meta)
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_with_payment_metadata", type(exc).__name__) from exc
