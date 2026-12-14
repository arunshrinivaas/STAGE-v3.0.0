"""PostgreSQL repository for ``financial_settlements``, ``settlement_allocations``, and ``settlement_ledger``."""
from __future__ import annotations

import secrets
import time
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)
from app.services.financial_settlement import (
    DEFAULT_MODEL_1_ALLOCATION,
    calculate_exact_allocation,
    quantize_currency,
)

SettlementStatus = Literal["pending", "approved", "settled", "failed", "reversed"]
LedgerEntryType = Literal["credit", "debit", "allocation", "payout", "reversal"]
LedgerAccount = Literal[
    "escrow",
    "performer_payout",
    "venue_payout",
    "cause_endowment",
    "platform_operations",
]
EventSettlementModel = Literal[
    "model_1_commercial",
    "model_2_open_talent",
    "model_3_cause_driven",
]

_VALID_STATUSES = {"pending", "approved", "settled", "failed", "reversed"}
_VALID_ENTRY_TYPES = {"credit", "debit", "allocation", "payout", "reversal"}
_VALID_ACCOUNTS = {
    "escrow",
    "performer_payout",
    "venue_payout",
    "cause_endowment",
    "platform_operations",
}
_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"pending", "approved", "settled", "failed", "reversed"},
    "approved": {"approved", "settled", "failed", "reversed"},
    "settled": {"settled", "reversed"},
    "failed": {"failed"},
    "reversed": {"reversed"},
}


class SettlementRecord(BaseModel):
    """Typed representation of a row in ``financial_settlements``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    contribution_id: str
    campaign_id: str
    event_id: str
    gross_amount: Decimal
    refunds_and_deductions: Decimal = Decimal("0.00")
    net_distributable_amount: Decimal | None = None
    performer_share: Decimal
    venue_share: Decimal = Decimal("0.00")
    cause_share: Decimal
    platform_fee: Decimal = Decimal("0.00")
    rounding_remainder: Decimal = Decimal("0.00")
    cause_pct: Decimal | None = None
    performer_pct: Decimal | None = None
    venue_pct: Decimal | None = None
    platform_pct: Decimal | None = Decimal("0.00")
    currency: str = "₹"
    calculation_version: str = "model_1_70_15_15_v1"
    status: SettlementStatus = "pending"
    settled_at: datetime | None = None
    reconciled: bool = True
    is_simulated: bool = True
    created_at: datetime


class SettlementAllocationRecord(BaseModel):
    """Typed representation of a row in ``settlement_allocations``."""

    model_config = ConfigDict(from_attributes=True)

    settlement_id: str
    gross_amount: Decimal
    refunds_and_deductions: Decimal = Decimal("0.00")
    net_distributable_amount: Decimal
    cause_share: Decimal
    performer_share: Decimal
    venue_share: Decimal = Decimal("0.00")
    platform_fee: Decimal = Decimal("0.00")
    cause_pct: Decimal
    performer_pct: Decimal
    venue_pct: Decimal
    platform_pct: Decimal = Decimal("0.00")
    calculation_version: str
    revenue_base: str = "net_distributable_revenue"
    created_at: datetime


class SettlementLedgerRecord(BaseModel):
    """Typed representation of an append-only row in ``settlement_ledger``."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    settlement_id: str
    entry_type: LedgerEntryType
    account: LedgerAccount
    amount: Decimal
    currency: str = "₹"
    balance_after: Decimal
    narrative: str
    created_at: datetime


class FinancialSettlementCreate(BaseModel):
    """Input payload for creating a settlement + allocation + initial ledger entry."""

    id: str | None = None
    contribution_id: str
    campaign_id: str
    event_id: str
    gross_amount: Decimal
    refunds_and_deductions: Decimal = Decimal("0.00")
    currency: str = "₹"
    event_model: EventSettlementModel = "model_1_commercial"
    cause_pct: Decimal | None = None
    performer_pct: Decimal | None = None
    venue_pct: Decimal | None = None
    platform_pct: Decimal = Decimal("0.00")
    calculation_version: str | None = None
    status: SettlementStatus = "pending"
    is_simulated: bool = True


class SettlementAllocationSummary(BaseModel):
    """Exact ``Decimal`` summary across settlements."""

    model_config = ConfigDict(from_attributes=True)

    total_settlements: int
    total_gross_amount: Decimal
    total_refunds_and_deductions: Decimal
    total_net_distributable_amount: Decimal
    total_cause_share: Decimal
    total_performer_share: Decimal
    total_venue_share: Decimal
    total_platform_fee: Decimal


_SETTLEMENT_COLUMNS = """
    id,
    contribution_id,
    campaign_id,
    event_id,
    gross_amount,
    refunds_and_deductions,
    net_distributable_amount,
    performer_share,
    venue_share,
    cause_share,
    platform_fee,
    rounding_remainder,
    cause_pct,
    performer_pct,
    venue_pct,
    platform_pct,
    currency,
    calculation_version,
    status,
    settled_at,
    reconciled,
    is_simulated,
    created_at
"""

_SETTLEMENT_COLUMNS_ALIASED = """
    fs.id,
    fs.contribution_id,
    fs.campaign_id,
    fs.event_id,
    fs.gross_amount,
    fs.refunds_and_deductions,
    fs.net_distributable_amount,
    fs.performer_share,
    fs.venue_share,
    fs.cause_share,
    fs.platform_fee,
    fs.rounding_remainder,
    fs.cause_pct,
    fs.performer_pct,
    fs.venue_pct,
    fs.platform_pct,
    fs.currency,
    fs.calculation_version,
    fs.status,
    fs.settled_at,
    fs.reconciled,
    fs.is_simulated,
    fs.created_at
"""

_ALLOCATION_COLUMNS = """
    settlement_id,
    gross_amount,
    refunds_and_deductions,
    net_distributable_amount,
    cause_share,
    performer_share,
    venue_share,
    platform_fee,
    cause_pct,
    performer_pct,
    venue_pct,
    platform_pct,
    calculation_version,
    revenue_base,
    created_at
"""

_LEDGER_COLUMNS = """
    id,
    settlement_id,
    entry_type,
    account,
    amount,
    currency,
    balance_after,
    narrative,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _validate_status(status: str) -> SettlementStatus:
    if status not in _VALID_STATUSES:
        raise ValueError(f"Invalid settlement status: {status!r}")
    return status  # type: ignore[return-value]


def _validate_transition(current: str, target: str) -> None:
    _validate_status(target)
    if target not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(
            f"Invalid settlement status transition: {current!r} -> {target!r}"
        )


def _resolve_split_rule(payload: FinancialSettlementCreate) -> dict[str, Any]:
    if payload.event_model == "model_2_open_talent":
        raise ValueError("Model 2 Open Talent events do not have financial settlements")

    if payload.event_model == "model_3_cause_driven":
        if (
            payload.performer_pct not in (None, Decimal("0.00"))
            or payload.venue_pct not in (None, Decimal("0.00"))
            or payload.platform_pct != Decimal("0.00")
        ):
            raise ValueError(
                "Model 3 voluntary donations must allocate 100% to the cause with zero performer/venue/platform deductions"
            )
        return {
            "version": payload.calculation_version or "v1.0_direct_donation",
            "cause_pct": Decimal("100.00"),
            "performer_pct": Decimal("0.00"),
            "venue_pct": Decimal("0.00"),
            "platform_pct": Decimal("0.00"),
        }

    if (
        payload.cause_pct is None
        and payload.performer_pct is None
        and payload.venue_pct is None
    ):
        return dict(DEFAULT_MODEL_1_ALLOCATION)

    if (
        payload.cause_pct is None
        or payload.performer_pct is None
        or payload.venue_pct is None
    ):
        raise ValueError(
            "Model 1 settlement requires cause_pct, performer_pct, and venue_pct when overriding defaults"
        )

    return {
        "version": payload.calculation_version or DEFAULT_MODEL_1_ALLOCATION["version"],
        "cause_pct": Decimal(str(payload.cause_pct)),
        "performer_pct": Decimal(str(payload.performer_pct)),
        "venue_pct": Decimal(str(payload.venue_pct)),
        "platform_pct": Decimal(str(payload.platform_pct)),
    }


class FinancialSettlementsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``financial_settlements``, ``settlement_allocations``, and ``settlement_ledger``."""

    async def create_settlement(
        self,
        payload: FinancialSettlementCreate,
        *,
        idempotent: bool = True,
    ) -> SettlementRecord:
        _validate_status(payload.status)
        split_rule = _resolve_split_rule(payload)
        alloc = calculate_exact_allocation(
            gross_amount=Decimal(str(payload.gross_amount)),
            split_rule=split_rule,
            refunds_and_deductions=Decimal(str(payload.refunds_and_deductions)),
        )

        sid = payload.id or f"stl-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
        gross = Decimal(alloc["gross_amount"])
        deductions = Decimal(alloc["refunds_and_deductions"])
        net_amt = Decimal(alloc["net_distributable_amount"])
        perf_share = Decimal(alloc["performer_share"])
        venue_share = Decimal(alloc["venue_share"])
        cause_share = Decimal(alloc["cause_share"])
        plat_fee = Decimal(alloc["platform_fee"])
        rem = Decimal(alloc["rounding_remainder"])
        c_pct = Decimal(alloc["cause_pct"])
        p_pct = Decimal(alloc["performer_pct"])
        v_pct = Decimal(alloc["venue_pct"])
        pl_pct = Decimal(alloc["platform_pct"])
        version = str(alloc["calculation_version"])

        try:
            # Lock parent contribution row so concurrent settlement creation for the same contribution_id serializes
            await self.session.execute(
                text("SELECT id FROM contributions WHERE id = :cid FOR UPDATE"),
                {"cid": payload.contribution_id},
            )

            existing = await self.get_by_contribution_id(payload.contribution_id)
            if existing is not None:
                if idempotent:
                    return existing
                raise DuplicateEntityError(
                    "FinancialSettlement",
                    f"contribution_id={payload.contribution_id}",
                )

            settled_at = (
                "NOW()"
                if payload.status == "settled"
                else "NULL"
            )
            insert_settlement = text(
                f"""
                INSERT INTO financial_settlements (
                    id,
                    contribution_id,
                    campaign_id,
                    event_id,
                    gross_amount,
                    refunds_and_deductions,
                    net_distributable_amount,
                    performer_share,
                    venue_share,
                    cause_share,
                    platform_fee,
                    rounding_remainder,
                    cause_pct,
                    performer_pct,
                    venue_pct,
                    platform_pct,
                    currency,
                    calculation_version,
                    status,
                    settled_at,
                    reconciled,
                    is_simulated
                )
                VALUES (
                    :id,
                    :contribution_id,
                    :campaign_id,
                    :event_id,
                    :gross_amount,
                    :refunds_and_deductions,
                    :net_distributable_amount,
                    :performer_share,
                    :venue_share,
                    :cause_share,
                    :platform_fee,
                    :rounding_remainder,
                    :cause_pct,
                    :performer_pct,
                    :venue_pct,
                    :platform_pct,
                    :currency,
                    :calculation_version,
                    :status,
                    {settled_at},
                    true,
                    :is_simulated
                )
                RETURNING {_SETTLEMENT_COLUMNS}
                """
            )
            res = await self.session.execute(
                insert_settlement,
                {
                    "id": sid,
                    "contribution_id": payload.contribution_id,
                    "campaign_id": payload.campaign_id,
                    "event_id": payload.event_id,
                    "gross_amount": gross,
                    "refunds_and_deductions": deductions,
                    "net_distributable_amount": net_amt,
                    "performer_share": perf_share,
                    "venue_share": venue_share,
                    "cause_share": cause_share,
                    "platform_fee": plat_fee,
                    "rounding_remainder": rem,
                    "cause_pct": c_pct,
                    "performer_pct": p_pct,
                    "venue_pct": v_pct,
                    "platform_pct": pl_pct,
                    "currency": payload.currency,
                    "calculation_version": version,
                    "status": payload.status,
                    "is_simulated": payload.is_simulated,
                },
            )
            settlement_rec = SettlementRecord.model_validate(
                dict(res.mappings().first())
            )

            # Insert 1:1 settlement_allocations snapshot
            await self.create_allocation(
                settlement_id=sid,
                gross_amount=gross,
                refunds_and_deductions=deductions,
                net_distributable_amount=net_amt,
                cause_share=cause_share,
                performer_share=perf_share,
                venue_share=venue_share,
                platform_fee=plat_fee,
                cause_pct=c_pct,
                performer_pct=p_pct,
                venue_pct=v_pct,
                platform_pct=pl_pct,
                calculation_version=version,
            )

            # Append initial ledger entry
            initial_account: LedgerAccount = (
                "cause_endowment"
                if payload.event_model == "model_3_cause_driven"
                else "escrow"
            )
            await self.append_ledger_entry(
                settlement_id=sid,
                entry_type="credit",
                account=initial_account,
                amount=net_amt,
                currency=payload.currency,
                balance_after=net_amt,
                narrative=(
                    f"Initial {payload.event_model} credit ({net_amt}) for contribution {payload.contribution_id}"
                ),
            )
            return settlement_rec
        except DuplicateEntityError:
            raise
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "FinancialSettlement", f"id={sid}"
                ) from exc
            raise RepositoryIntegrityError(
                "create_settlement", type(exc).__name__
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(
                "create_settlement", type(exc).__name__
            ) from exc

    async def create_allocation(
        self,
        *,
        settlement_id: str,
        gross_amount: Decimal,
        refunds_and_deductions: Decimal,
        net_distributable_amount: Decimal,
        cause_share: Decimal,
        performer_share: Decimal,
        venue_share: Decimal,
        platform_fee: Decimal,
        cause_pct: Decimal,
        performer_pct: Decimal,
        venue_pct: Decimal,
        platform_pct: Decimal,
        calculation_version: str,
        revenue_base: str = "net_distributable_revenue",
    ) -> SettlementAllocationRecord:
        stmt = text(
            f"""
            INSERT INTO settlement_allocations (
                settlement_id,
                gross_amount,
                refunds_and_deductions,
                net_distributable_amount,
                cause_share,
                performer_share,
                venue_share,
                platform_fee,
                cause_pct,
                performer_pct,
                venue_pct,
                platform_pct,
                calculation_version,
                revenue_base
            )
            VALUES (
                :settlement_id,
                :gross_amount,
                :refunds_and_deductions,
                :net_distributable_amount,
                :cause_share,
                :performer_share,
                :venue_share,
                :platform_fee,
                :cause_pct,
                :performer_pct,
                :venue_pct,
                :platform_pct,
                :calculation_version,
                :revenue_base
            )
            ON CONFLICT (settlement_id) DO NOTHING
            RETURNING {_ALLOCATION_COLUMNS}
            """
        )
        try:
            res = await self.session.execute(
                stmt,
                {
                    "settlement_id": settlement_id,
                    "gross_amount": quantize_currency(gross_amount),
                    "refunds_and_deductions": quantize_currency(refunds_and_deductions),
                    "net_distributable_amount": quantize_currency(net_distributable_amount),
                    "cause_share": quantize_currency(cause_share),
                    "performer_share": quantize_currency(performer_share),
                    "venue_share": quantize_currency(venue_share),
                    "platform_fee": quantize_currency(platform_fee),
                    "cause_pct": quantize_currency(cause_pct),
                    "performer_pct": quantize_currency(performer_pct),
                    "venue_pct": quantize_currency(venue_pct),
                    "platform_pct": quantize_currency(platform_pct),
                    "calculation_version": calculation_version,
                    "revenue_base": revenue_base,
                },
            )
            mapped = res.mappings().first()
            if mapped is not None:
                return SettlementAllocationRecord.model_validate(dict(mapped))
            existing = await self.get_allocation(settlement_id)
            if existing is None:
                raise RepositoryQueryError(
                    "create_allocation", "Allocation missing after conflict"
                )
            return existing
        except IntegrityError as exc:
            raise RepositoryIntegrityError("create_allocation", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_allocation", type(exc).__name__) from exc

    async def append_ledger_entry(
        self,
        *,
        settlement_id: str,
        entry_type: LedgerEntryType,
        account: LedgerAccount,
        amount: Decimal,
        currency: str = "₹",
        balance_after: Decimal,
        narrative: str,
    ) -> SettlementLedgerRecord:
        if entry_type not in _VALID_ENTRY_TYPES:
            raise ValueError(f"Invalid ledger entry_type: {entry_type!r}")
        if account not in _VALID_ACCOUNTS:
            raise ValueError(f"Invalid ledger account: {account!r}")

        stmt = text(
            f"""
            INSERT INTO settlement_ledger (
                settlement_id,
                entry_type,
                account,
                amount,
                currency,
                balance_after,
                narrative
            )
            VALUES (
                :settlement_id,
                :entry_type,
                :account,
                :amount,
                :currency,
                :balance_after,
                :narrative
            )
            RETURNING {_LEDGER_COLUMNS}
            """
        )
        try:
            res = await self.session.execute(
                stmt,
                {
                    "settlement_id": settlement_id,
                    "entry_type": entry_type,
                    "account": account,
                    "amount": quantize_currency(amount),
                    "currency": currency,
                    "balance_after": quantize_currency(balance_after),
                    "narrative": narrative,
                },
            )
            return SettlementLedgerRecord.model_validate(dict(res.mappings().first()))
        except IntegrityError as exc:
            raise RepositoryIntegrityError("append_ledger_entry", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("append_ledger_entry", type(exc).__name__) from exc

    async def get_by_id(self, settlement_id: str) -> SettlementRecord | None:
        if not settlement_id:
            return None
        stmt = text(
            f"""
            SELECT {_SETTLEMENT_COLUMNS}
            FROM financial_settlements
            WHERE id = :settlement_id
            LIMIT 1
            """
        )
        try:
            res = await self.session.execute(stmt, {"settlement_id": settlement_id})
            mapped = res.mappings().first()
            return SettlementRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_id", type(exc).__name__) from exc

    async def get_by_contribution_id(
        self, contribution_id: str
    ) -> SettlementRecord | None:
        if not contribution_id:
            return None
        stmt = text(
            f"""
            SELECT {_SETTLEMENT_COLUMNS}
            FROM financial_settlements
            WHERE contribution_id = :contribution_id
            LIMIT 1
            """
        )
        try:
            res = await self.session.execute(stmt, {"contribution_id": contribution_id})
            mapped = res.mappings().first()
            return SettlementRecord.model_validate(dict(mapped)) if mapped is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_by_contribution_id", type(exc).__name__) from exc

    async def get_allocation(
        self, settlement_id: str
    ) -> SettlementAllocationRecord | None:
        if not settlement_id:
            return None
        stmt = text(
            f"""
            SELECT {_ALLOCATION_COLUMNS}
            FROM settlement_allocations
            WHERE settlement_id = :settlement_id
            LIMIT 1
            """
        )
        try:
            res = await self.session.execute(stmt, {"settlement_id": settlement_id})
            mapped = res.mappings().first()
            return (
                SettlementAllocationRecord.model_validate(dict(mapped))
                if mapped is not None
                else None
            )
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_allocation", type(exc).__name__) from exc

    async def list_ledger_entries(
        self, *, settlement_id: str
    ) -> list[SettlementLedgerRecord]:
        stmt = text(
            f"""
            SELECT {_LEDGER_COLUMNS}
            FROM settlement_ledger
            WHERE settlement_id = :settlement_id
            ORDER BY id ASC
            """
        )
        try:
            res = await self.session.execute(stmt, {"settlement_id": settlement_id})
            return [
                SettlementLedgerRecord.model_validate(dict(r))
                for r in res.mappings().all()
            ]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_ledger_entries", type(exc).__name__) from exc

    async def list_by_event(
        self,
        *,
        event_id: str,
        status: SettlementStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SettlementRecord]:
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
            SELECT {_SETTLEMENT_COLUMNS}
            FROM financial_settlements
            WHERE {" AND ".join(conditions)}
            ORDER BY created_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            res = await self.session.execute(stmt, params)
            return [SettlementRecord.model_validate(dict(r)) for r in res.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_event", type(exc).__name__) from exc

    async def list_by_cause(
        self,
        *,
        cause_id: str,
        status: SettlementStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SettlementRecord]:
        if status is not None:
            _validate_status(status)
        conditions = ["campaign_id = :cause_id"]
        params: dict[str, Any] = {
            "cause_id": cause_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if status is not None:
            conditions.append("status = :status")
            params["status"] = status
        stmt = text(
            f"""
            SELECT {_SETTLEMENT_COLUMNS}
            FROM financial_settlements
            WHERE {" AND ".join(conditions)}
            ORDER BY created_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            res = await self.session.execute(stmt, params)
            return [SettlementRecord.model_validate(dict(r)) for r in res.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_cause", type(exc).__name__) from exc

    async def list_by_organiser(
        self,
        *,
        organiser_id: str,
        status: SettlementStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SettlementRecord]:
        if status is not None:
            _validate_status(status)
        conditions = ["(e.organiser_id = :organiser_id OR c.organizer_id = :organiser_id)"]
        params: dict[str, Any] = {
            "organiser_id": organiser_id,
            "limit": max(1, min(limit, 500)),
            "offset": max(0, offset),
        }
        if status is not None:
            conditions.append("fs.status = :status")
            params["status"] = status
        stmt = text(
            f"""
            SELECT {_SETTLEMENT_COLUMNS_ALIASED}
            FROM financial_settlements fs
            JOIN events e ON fs.event_id = e.id
            JOIN causes c ON fs.campaign_id = c.id
            WHERE {" AND ".join(conditions)}
            ORDER BY fs.created_at DESC, fs.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            res = await self.session.execute(stmt, params)
            return [SettlementRecord.model_validate(dict(r)) for r in res.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_by_organiser", type(exc).__name__) from exc

    async def transition_status(
        self,
        *,
        settlement_id: str,
        status: SettlementStatus,
    ) -> SettlementRecord | None:
        _validate_status(status)
        lock_stmt = text(
            f"""
            SELECT {_SETTLEMENT_COLUMNS}
            FROM financial_settlements
            WHERE id = :settlement_id
            FOR UPDATE
            """
        )
        try:
            locked = await self.session.execute(
                lock_stmt, {"settlement_id": settlement_id}
            )
            row = locked.mappings().first()
            if row is None:
                return None

            current = SettlementRecord.model_validate(dict(row))
            _validate_transition(current.status, status)
            if current.status == status:
                return current

            settled_expr = ", settled_at = NOW()" if status == "settled" else ""
            upd_stmt = text(
                f"""
                UPDATE financial_settlements
                SET status = :status{settled_expr}
                WHERE id = :settlement_id
                RETURNING {_SETTLEMENT_COLUMNS}
                """
            )
            res = await self.session.execute(
                upd_stmt, {"settlement_id": settlement_id, "status": status}
            )
            return SettlementRecord.model_validate(dict(res.mappings().first()))
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("transition_status", type(exc).__name__) from exc

    async def get_allocation_summary(
        self,
        *,
        event_id: str | None = None,
        cause_id: str | None = None,
        status: SettlementStatus | None = None,
    ) -> SettlementAllocationSummary:
        if status is not None:
            _validate_status(status)
        conditions: list[str] = ["1=1"]
        params: dict[str, Any] = {}
        if event_id is not None:
            conditions.append("event_id = :event_id")
            params["event_id"] = event_id
        if cause_id is not None:
            conditions.append("campaign_id = :cause_id")
            params["cause_id"] = cause_id
        if status is not None:
            conditions.append("status = :status")
            params["status"] = status

        stmt = text(
            f"""
            SELECT
                COUNT(*)::INT AS total_settlements,
                COALESCE(SUM(gross_amount), 0.00)::NUMERIC(14, 2) AS total_gross_amount,
                COALESCE(SUM(refunds_and_deductions), 0.00)::NUMERIC(14, 2) AS total_refunds_and_deductions,
                COALESCE(SUM(COALESCE(net_distributable_amount, gross_amount - refunds_and_deductions)), 0.00)::NUMERIC(14, 2) AS total_net_distributable_amount,
                COALESCE(SUM(cause_share), 0.00)::NUMERIC(14, 2) AS total_cause_share,
                COALESCE(SUM(performer_share), 0.00)::NUMERIC(14, 2) AS total_performer_share,
                COALESCE(SUM(venue_share), 0.00)::NUMERIC(14, 2) AS total_venue_share,
                COALESCE(SUM(platform_fee), 0.00)::NUMERIC(14, 2) AS total_platform_fee
            FROM financial_settlements
            WHERE {" AND ".join(conditions)}
            """
        )
        try:
            row = (await self.session.execute(stmt, params)).mappings().first()
            return SettlementAllocationSummary(
                total_settlements=int(row["total_settlements"]) if row else 0,
                total_gross_amount=quantize_currency(Decimal(str(row["total_gross_amount"] if row else "0.00"))),
                total_refunds_and_deductions=quantize_currency(Decimal(str(row["total_refunds_and_deductions"] if row else "0.00"))),
                total_net_distributable_amount=quantize_currency(Decimal(str(row["total_net_distributable_amount"] if row else "0.00"))),
                total_cause_share=quantize_currency(Decimal(str(row["total_cause_share"] if row else "0.00"))),
                total_performer_share=quantize_currency(Decimal(str(row["total_performer_share"] if row else "0.00"))),
                total_venue_share=quantize_currency(Decimal(str(row["total_venue_share"] if row else "0.00"))),
                total_platform_fee=quantize_currency(Decimal(str(row["total_platform_fee"] if row else "0.00"))),
            )
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("get_allocation_summary", type(exc).__name__) from exc
