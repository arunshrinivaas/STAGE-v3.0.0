"""PostgreSQL repository for ``contributions``."""
from __future__ import annotations

import secrets
import time
from datetime import datetime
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

ContributionStatus = Literal["recorded", "refunded"]
ContributionType = Literal["voluntary_donation", "ticket_pledge"]

_CENT = Decimal("0.01")
_PCT_ONE_HUNDRED = Decimal("100.00")


def _quantize_money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT)


def _quantize_pct(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT)


class ContributionRecord(BaseModel):
    """Typed representation of a row in ``contributions``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    cause_id: str
    cause_title: str
    event_id: str
    event_title: str
    performer_name: str
    venue_name: str
    booking_id: str | None = None
    date: str
    tickets_sold: int
    gross_proceeds: Decimal
    pledged_percentage: Decimal
    impact_amount: Decimal
    currency: str = "₹"
    is_simulated: bool = True
    created_at: datetime
    contribution_type: ContributionType = "ticket_pledge"
    status: ContributionStatus = "recorded"


class ContributionCreate(BaseModel):
    """Input payload for creating a row in ``contributions``."""

    id: str | None = None
    cause_id: str
    cause_title: str
    event_id: str
    event_title: str
    performer_name: str
    venue_name: str
    booking_id: str | None = None
    date: str | None = None
    tickets_sold: int = Field(0, ge=0)
    gross_proceeds: Decimal
    pledged_percentage: Decimal = _PCT_ONE_HUNDRED
    impact_amount: Decimal | None = None
    currency: str = "₹"
    is_simulated: bool = True


class ContributionUpdate(BaseModel):
    """Validated status transition payload for ``contributions``."""

    status: ContributionStatus


class ContributionWithPaymentMetadata(BaseModel):
    """Contribution paired with simulated payment/donation metadata from ``event_outbox``."""

    model_config = ConfigDict(from_attributes=True)

    contribution: ContributionRecord
    payment_metadata: dict[str, Any] | None = None


class CauseContributionSummary(BaseModel):
    """Exact ``Decimal`` summary of contributions for a cause."""

    model_config = ConfigDict(from_attributes=True)

    cause_id: str
    total_contributions: int
    total_gross_proceeds: Decimal
    total_impact_amount: Decimal
    voluntary_donation_count: int
    voluntary_donation_amount: Decimal
    ticket_pledge_count: int
    ticket_pledge_amount: Decimal


_CONTRIB_COLUMNS = """
    id,
    cause_id,
    cause_title,
    event_id,
    event_title,
    performer_name,
    venue_name,
    booking_id,
    date,
    tickets_sold,
    gross_proceeds,
    pledged_percentage,
    impact_amount,
    currency,
    is_simulated,
    created_at
"""

_CONTRIB_SELECT_DERIVED = """
    c.id,
    c.cause_id,
    c.cause_title,
    c.event_id,
    c.event_title,
    c.performer_name,
    c.venue_name,
    c.booking_id,
    c.date,
    c.tickets_sold,
    c.gross_proceeds,
    c.pledged_percentage,
    c.impact_amount,
    c.currency,
    c.is_simulated,
    c.created_at,
    CASE WHEN c.tickets_sold = 0 THEN 'voluntary_donation' ELSE 'ticket_pledge' END AS contribution_type,
    CASE
        WHEN b.status = 'cancelled' OR EXISTS (
            SELECT 1 FROM financial_settlements fs
            WHERE fs.contribution_id = c.id AND fs.status = 'reversed'
        )
        THEN 'refunded'
        ELSE 'recorded'
    END AS status
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _row_to_contribution(row: dict[str, Any]) -> ContributionRecord:
    data = dict(row)
    if "contribution_type" not in data:
        data["contribution_type"] = (
            "voluntary_donation" if int(data["tickets_sold"]) == 0 else "ticket_pledge"
        )
    if "status" not in data:
        data["status"] = "recorded"
    return ContributionRecord.model_validate(data)


class ContributionsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``contributions``.

    Transaction-neutral: never calls ``commit()`` or ``rollback()``, enforces exact
    ``Decimal`` arithmetic, preserves Model 3 100% cause allocation invariants, and
    never creates ``financial_settlements`` rows.
    """

    async def create_contribution(
        self,
        payload: ContributionCreate,
        *,
        idempotent: bool = True,
    ) -> ContributionRecord:
        gross = _quantize_money(payload.gross_proceeds)
        pledged_pct = _quantize_pct(payload.pledged_percentage)
        if gross <= Decimal("0.00"):
            raise ValueError("gross_proceeds must be greater than 0.00")
        if pledged_pct <= Decimal("0.00") or pledged_pct > _PCT_ONE_HUNDRED:
            raise ValueError("pledged_percentage must be between 0.01 and 100.00")

        impact = (
            _quantize_money(payload.impact_amount)
            if payload.impact_amount is not None
            else (gross if payload.tickets_sold == 0 else _quantize_money(gross * pledged_pct / _PCT_ONE_HUNDRED))
        )

        # Model 3 voluntary donation invariant: 100% to cause, zero performer/venue split
        if payload.tickets_sold == 0:
            if payload.booking_id is not None:
                raise ValueError(
                    "Model 3 voluntary donations (tickets_sold=0) must remain separate from bookings"
                )
            if pledged_pct != _PCT_ONE_HUNDRED or impact != gross:
                raise ValueError(
                    "Model 3 voluntary donations must allocate 100.00% (impact_amount == gross_proceeds) to the cause"
                )

        prefix = "vol" if payload.tickets_sold == 0 else "led"
        cid = payload.id or f"{prefix}-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
        date_str = payload.date or datetime.utcnow().strftime("%Y-%m-%d")
        conflict_clause = "ON CONFLICT (id) DO NOTHING" if idempotent else ""

        insert_stmt = text(
            f"""
            INSERT INTO contributions (
                id,
                cause_id,
                cause_title,
                event_id,
                event_title,
                performer_name,
                venue_name,
                booking_id,
                date,
                tickets_sold,
                gross_proceeds,
                pledged_percentage,
                impact_amount,
                currency,
                is_simulated
            )
            VALUES (
                :id,
                :cause_id,
                :cause_title,
                :event_id,
                :event_title,
                :performer_name,
                :venue_name,
                :booking_id,
                :date,
                :tickets_sold,
                :gross_proceeds,
                :pledged_percentage,
                :impact_amount,
                :currency,
                :is_simulated
            )
            {conflict_clause}
            RETURNING {_CONTRIB_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                insert_stmt,
                {
                    "id": cid,
                    "cause_id": payload.cause_id,
                    "cause_title": payload.cause_title,
                    "event_id": payload.event_id,
                    "event_title": payload.event_title,
                    "performer_name": payload.performer_name,
                    "venue_name": payload.venue_name,
                    "booking_id": payload.booking_id,
                    "date": date_str,
                    "tickets_sold": payload.tickets_sold,
                    "gross_proceeds": gross,
                    "pledged_percentage": pledged_pct,
                    "impact_amount": impact,
                    "currency": payload.currency,
                    "is_simulated": payload.is_simulated,
                },
            )
            mapped = result.mappings().first()
            if mapped is not None:
                return _row_to_contribution(dict(mapped))

            existing = await self.get_by_id(cid)
            if existing is None:
                raise RepositoryQueryError(
                    "create_contribution",
                    "Contribution missing after ON CONFLICT DO NOTHING",
                )
            return existing
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("Contribution", f"id={cid}") from exc
            raise RepositoryIntegrityError("create_contribution", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_contribution", type(exc).__name__) from exc

    async def get_by_id(self, contribution_id: str) -> ContributionRecord | None:
        if not contribution_id:
            return None
        stmt = text(
            f"""
            SELECT {_CONTRIB_SELECT_DERIVED}
            FROM contributions c
            LEFT JOIN bookings b ON c.booking_id = b.id
            WHERE c.id = :contribution_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(stmt, {"contribution_id": contribution_id})
            mapped = result.mappings().first()
            return _row_to_contribution(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_id", type(exc).__name__) from exc

    async def list_by_cause(
        self,
        *,
        cause_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ContributionRecord]:
        stmt = text(
            f"""
            SELECT {_CONTRIB_SELECT_DERIVED}
            FROM contributions c
            LEFT JOIN bookings b ON c.booking_id = b.id
            WHERE c.cause_id = :cause_id
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "cause_id": cause_id,
                    "limit": max(1, min(limit, 500)),
                    "offset": max(0, offset),
                },
            )
            return [_row_to_contribution(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_cause", type(exc).__name__) from exc

    async def list_by_event(
        self,
        *,
        event_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ContributionRecord]:
        stmt = text(
            f"""
            SELECT {_CONTRIB_SELECT_DERIVED}
            FROM contributions c
            LEFT JOIN bookings b ON c.booking_id = b.id
            WHERE c.event_id = :event_id
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "event_id": event_id,
                    "limit": max(1, min(limit, 500)),
                    "offset": max(0, offset),
                },
            )
            return [_row_to_contribution(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_event", type(exc).__name__) from exc

    async def list_by_user(
        self,
        *,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ContributionRecord]:
        """List ticket-pledge contributions linked to bookings owned by ``user_id``."""
        stmt = text(
            f"""
            SELECT {_CONTRIB_SELECT_DERIVED}
            FROM contributions c
            JOIN bookings b ON c.booking_id = b.id
            WHERE b.user_id = :user_id
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "user_id": user_id,
                    "limit": max(1, min(limit, 500)),
                    "offset": max(0, offset),
                },
            )
            return [_row_to_contribution(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_user", type(exc).__name__) from exc

    async def list_by_organiser(
        self,
        *,
        organiser_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ContributionRecord]:
        """List contributions for causes or events owned by ``organiser_id``."""
        stmt = text(
            f"""
            SELECT {_CONTRIB_SELECT_DERIVED}
            FROM contributions c
            LEFT JOIN bookings b ON c.booking_id = b.id
            JOIN causes ca ON c.cause_id = ca.id
            JOIN events e ON c.event_id = e.id
            WHERE ca.organizer_id = :organiser_id
               OR e.organiser_id = :organiser_id
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "organiser_id": organiser_id,
                    "limit": max(1, min(limit, 500)),
                    "offset": max(0, offset),
                },
            )
            return [_row_to_contribution(dict(r)) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_organiser", type(exc).__name__) from exc

    async def update_status(
        self,
        *,
        contribution_id: str,
        updates: ContributionUpdate,
    ) -> ContributionRecord | None:
        """Validate a contribution status transition against derived booking/settlement state."""
        current = await self.get_by_id(contribution_id)
        if current is None:
            return None
        if current.status == "refunded" and updates.status != "refunded":
            raise ValueError("Cannot transition a refunded contribution back to recorded")
        return current.model_copy(update={"status": updates.status})

    async def get_with_payment_metadata(
        self,
        *,
        contribution_id: str,
        idempotency_key: str | None = None,
    ) -> ContributionWithPaymentMetadata | None:
        contrib = await self.get_by_id(contribution_id)
        if contrib is None:
            return None

        try:
            if idempotency_key:
                stmt = text(
                    """
                    SELECT payload
                    FROM event_outbox
                    WHERE aggregate_type = 'donation_idempotency'
                      AND aggregate_id = :idempotency_key
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                )
                row = (
                    await self.session.execute(stmt, {"idempotency_key": idempotency_key})
                ).mappings().first()
            elif contrib.booking_id:
                stmt = text(
                    """
                    SELECT payload
                    FROM event_outbox
                    WHERE aggregate_type = 'payment_idempotency'
                      AND payload->>'booking_id' = :booking_id
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                )
                row = (
                    await self.session.execute(stmt, {"booking_id": contrib.booking_id})
                ).mappings().first()
            else:
                stmt = text(
                    """
                    SELECT payload
                    FROM event_outbox
                    WHERE aggregate_type = 'donation_idempotency'
                      AND payload->>'cause_id' = :cause_id
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                )
                row = (
                    await self.session.execute(stmt, {"cause_id": contrib.cause_id})
                ).mappings().first()

            meta = dict(row["payload"]) if row and row["payload"] is not None else None
            return ContributionWithPaymentMetadata(contribution=contrib, payment_metadata=meta)
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_with_payment_metadata", type(exc).__name__) from exc

    async def get_cause_summary(self, *, cause_id: str) -> CauseContributionSummary:
        stmt = text(
            """
            SELECT
                COUNT(*)::INT AS total_contributions,
                COALESCE(SUM(gross_proceeds), 0.00)::NUMERIC(14, 2) AS total_gross_proceeds,
                COALESCE(SUM(impact_amount), 0.00)::NUMERIC(14, 2) AS total_impact_amount,
                COUNT(*) FILTER (WHERE tickets_sold = 0)::INT AS voluntary_donation_count,
                COALESCE(SUM(impact_amount) FILTER (WHERE tickets_sold = 0), 0.00)::NUMERIC(14, 2) AS voluntary_donation_amount,
                COUNT(*) FILTER (WHERE tickets_sold > 0)::INT AS ticket_pledge_count,
                COALESCE(SUM(impact_amount) FILTER (WHERE tickets_sold > 0), 0.00)::NUMERIC(14, 2) AS ticket_pledge_amount
            FROM contributions
            WHERE cause_id = :cause_id
            """
        )
        try:
            row = (await self.session.execute(stmt, {"cause_id": cause_id})).mappings().first()
            return CauseContributionSummary(
                cause_id=cause_id,
                total_contributions=int(row["total_contributions"]) if row else 0,
                total_gross_proceeds=_quantize_money(row["total_gross_proceeds"] if row else "0.00"),
                total_impact_amount=_quantize_money(row["total_impact_amount"] if row else "0.00"),
                voluntary_donation_count=int(row["voluntary_donation_count"]) if row else 0,
                voluntary_donation_amount=_quantize_money(row["voluntary_donation_amount"] if row else "0.00"),
                ticket_pledge_count=int(row["ticket_pledge_count"]) if row else 0,
                ticket_pledge_amount=_quantize_money(row["ticket_pledge_amount"] if row else "0.00"),
            )
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_cause_summary", type(exc).__name__) from exc
