from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
import os
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.repositories import (
    BookingCreate,
    BookingsRepository,
    CausesRepository,
    ContributionCreate,
    ContributionsRepository,
    DuplicateEntityError,
    EventsRepository,
    FinancialSettlementCreate,
    FinancialSettlementsRepository,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    SettlementAllocationRecord,
    SettlementAllocationSummary,
    SettlementLedgerRecord,
    SettlementRecord,
    StageVenuesRepository,
)


def _create_postgres_engine(url: str):
    return create_async_engine(url, pool_pre_ping=True)


def _create_postgres_session_factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@asynccontextmanager
async def _session_scope(factory):
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _make_fake_session() -> AsyncMock:
    session = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------
# Unit tests (no live database required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_model_rules_and_no_commit_or_rollback() -> None:
    session = _make_fake_session()
    repo = FinancialSettlementsRepository(session)

    # Model 2 has no financial settlement
    with pytest.raises(ValueError, match="Model 2 Open Talent"):
        await repo.create_settlement(
            FinancialSettlementCreate(
                contribution_id="c-1",
                campaign_id="cause-1",
                event_id="evt-1",
                gross_amount=Decimal("100.00"),
                event_model="model_2_open_talent",
            )
        )

    # Model 3 rejects non-zero performer/venue/platform deductions
    with pytest.raises(ValueError, match="Model 3 voluntary donations"):
        await repo.create_settlement(
            FinancialSettlementCreate(
                contribution_id="c-1",
                campaign_id="cause-1",
                event_id="evt-1",
                gross_amount=Decimal("100.00"),
                event_model="model_3_cause_driven",
                performer_pct=Decimal("15.00"),
            )
        )

    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_exception_translation_and_rounding_precision() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)

    lock_res = MagicMock()
    existing_res = MagicMock()
    existing_res.mappings.return_value.first.return_value = None
    insert_res = MagicMock()
    insert_res.mappings.return_value.first.return_value = {
        "id": "stl-1",
        "contribution_id": "c-1",
        "campaign_id": "cause-1",
        "event_id": "evt-1",
        "gross_amount": Decimal("100.01"),
        "refunds_and_deductions": Decimal("0.00"),
        "net_distributable_amount": Decimal("100.01"),
        "performer_share": Decimal("15.00"),
        "venue_share": Decimal("15.00"),
        "cause_share": Decimal("70.01"),
        "platform_fee": Decimal("0.00"),
        "rounding_remainder": Decimal("0.01"),
        "cause_pct": Decimal("70.00"),
        "performer_pct": Decimal("15.00"),
        "venue_pct": Decimal("15.00"),
        "platform_pct": Decimal("0.00"),
        "currency": "₹",
        "calculation_version": "model_1_70_15_15_v1",
        "status": "pending",
        "settled_at": None,
        "reconciled": True,
        "is_simulated": True,
        "created_at": now,
    }
    alloc_res = MagicMock()
    alloc_res.mappings.return_value.first.return_value = {
        "settlement_id": "stl-1",
        "gross_amount": Decimal("100.01"),
        "refunds_and_deductions": Decimal("0.00"),
        "net_distributable_amount": Decimal("100.01"),
        "cause_share": Decimal("70.01"),
        "performer_share": Decimal("15.00"),
        "venue_share": Decimal("15.00"),
        "platform_fee": Decimal("0.00"),
        "cause_pct": Decimal("70.00"),
        "performer_pct": Decimal("15.00"),
        "venue_pct": Decimal("15.00"),
        "platform_pct": Decimal("0.00"),
        "calculation_version": "model_1_70_15_15_v1",
        "revenue_base": "net_distributable_revenue",
        "created_at": now,
    }
    ledger_res = MagicMock()
    ledger_res.mappings.return_value.first.return_value = {
        "id": 1,
        "settlement_id": "stl-1",
        "entry_type": "credit",
        "account": "escrow",
        "amount": Decimal("100.01"),
        "currency": "₹",
        "balance_after": Decimal("100.01"),
        "narrative": "Initial credit",
        "created_at": now,
    }
    session.execute = AsyncMock(
        side_effect=[lock_res, existing_res, insert_res, alloc_res, ledger_res]
    )

    repo = FinancialSettlementsRepository(session)
    rec = await repo.create_settlement(
        FinancialSettlementCreate(
            id="stl-1",
            contribution_id="c-1",
            campaign_id="cause-1",
            event_id="evt-1",
            gross_amount=Decimal("100.01"),
            event_model="model_1_commercial",
        )
    )
    assert isinstance(rec, SettlementRecord)
    assert rec.cause_share == Decimal("70.01")
    assert rec.performer_share == Decimal("15.00")
    assert rec.venue_share == Decimal("15.00")
    assert rec.rounding_remainder == Decimal("0.01")
    assert (
        rec.cause_share + rec.performer_share + rec.venue_share + rec.platform_fee
        == rec.net_distributable_amount
    )

    # OperationalError -> RepositoryQueryError
    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("db down"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id("stl-1")

    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


# ---------------------------------------------------------------------------
# Live PostgreSQL tests against stage_v3_mig_test
# ---------------------------------------------------------------------------


async def _seed_user(session: AsyncSession, user_id: str, role: str = "organiser") -> None:
    await session.execute(
        text(
            """
            INSERT INTO users (id, email, name, role, created_at)
            VALUES (:id, :email, :name, :role, NOW())
            """
        ),
        {
            "id": user_id,
            "email": f"{user_id}@example.test",
            "name": f"User {user_id}",
            "role": role,
        },
    )


async def _seed_venue(session: AsyncSession, venue_id: str, organiser_id: str) -> None:
    await StageVenuesRepository(session).create_venue(
        venue_id=venue_id,
        name=f"Venue {venue_id}",
        venue_type="Loft",
        address="100 Civic Plaza",
        neighborhood="Central",
        city="Bengaluru",
        seated_capacity=100,
        standing_capacity=150,
        formatted_capacity="100/150",
        suitable_categories=["Music"],
        amenities=["PA"],
        host_name="Host",
        host_role="Provider",
        host_policy="Standard",
        image_url="https://example.test/v.jpg",
        provider_id=organiser_id,
    )


async def _seed_cause(session: AsyncSession, cause_id: str, organiser_id: str) -> None:
    await CausesRepository(session).create_cause(
        cause_id=cause_id,
        title=f"Cause {cause_id}",
        tagline="Civic cause",
        description="Civic cause description",
        target_amount=Decimal("50000.00"),
        organizer_name="Organiser",
        organizer_type="NGO",
        focus_area="Music",
        image_url="https://example.test/c.jpg",
        organizer_id=organiser_id,
    )


async def _seed_event(
    session: AsyncSession,
    event_id: str,
    venue_id: str,
    organiser_id: str,
    cause_id: str,
) -> None:
    await EventsRepository(session).create_event(
        event_id=event_id,
        title=f"Event {event_id}",
        performer_id=f"perf-{event_id}",
        performer_name="Aria",
        performer_handle="@aria",
        performer_bio="Singer",
        art_form="Music",
        sub_genre="Indie",
        date="2026-12-28",
        time_str="19:00",
        date_time_iso="2026-12-28T19:00:00+05:30",
        venue_id=venue_id,
        venue_name="Loft",
        neighborhood="Central",
        city="Bengaluru",
        total_seats=50,
        price_label="₹500",
        image_url="https://example.test/e.jpg",
        description="Live test event",
        cause_id=cause_id,
        cause_name="Civic Cause",
        cause_percentage=Decimal("70.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


@pytest.mark.asyncio
async def test_live_model1_model3_rounding_ledger_transitions_and_fk() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    contrib_m1 = _unique_id("ledm1")
    contrib_m3 = _unique_id("volm3")
    stl_m1 = _unique_id("stlm1")
    stl_m3 = _unique_id("stlm3")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_cause(session, cause_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id, cause_id)
            await BookingsRepository(session).create_booking(
                BookingCreate(
                    id=book_id,
                    event_id=event_id,
                    event_title="Live Concert",
                    event_art_form="Music",
                    event_date="2026-12-28",
                    event_time="19:00",
                    venue_name="Loft",
                    city="Bengaluru",
                    ticket_count=1,
                    total_paid=Decimal("100.01"),
                    attendee_name="User",
                    attendee_email="u@example.test",
                    cause_contribution_amount=Decimal("70.01"),
                    user_id=user_id,
                )
            )
            await ContributionsRepository(session).create_contribution(
                ContributionCreate(
                    id=contrib_m1,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Live Concert",
                    performer_name="Aria",
                    venue_name="Loft",
                    booking_id=book_id,
                    tickets_sold=1,
                    gross_proceeds=Decimal("100.01"),
                    pledged_percentage=Decimal("70.00"),
                    impact_amount=Decimal("70.01"),
                )
            )
            await ContributionsRepository(session).create_contribution(
                ContributionCreate(
                    id=contrib_m3,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Direct Campaign",
                    performer_name="Donor",
                    venue_name="Direct Impact Endowment",
                    tickets_sold=0,
                    gross_proceeds=Decimal("250.00"),
                )
            )

        # FK enforcement on missing contribution_id
        async with _session_scope(factory) as session:
            repo = FinancialSettlementsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_settlement(
                    FinancialSettlementCreate(
                        contribution_id="missing-contrib",
                        campaign_id=cause_id,
                        event_id=event_id,
                        gross_amount=Decimal("100.00"),
                    )
                )

        # Model 1 (with 100.01 rounding remainder -> cause) & Model 3 (100% cause)
        async with _session_scope(factory) as session:
            repo = FinancialSettlementsRepository(session)
            s1 = await repo.create_settlement(
                FinancialSettlementCreate(
                    id=stl_m1,
                    contribution_id=contrib_m1,
                    campaign_id=cause_id,
                    event_id=event_id,
                    gross_amount=Decimal("100.01"),
                    event_model="model_1_commercial",
                )
            )
            assert s1.cause_share == Decimal("70.01")
            assert s1.performer_share == Decimal("15.00")
            assert s1.venue_share == Decimal("15.00")
            assert s1.platform_fee == Decimal("0.00")
            assert s1.rounding_remainder == Decimal("0.01")
            assert s1.net_distributable_amount == Decimal("100.01")

            alloc1 = await repo.get_allocation(stl_m1)
            assert isinstance(alloc1, SettlementAllocationRecord)
            assert (
                alloc1.cause_share
                + alloc1.performer_share
                + alloc1.venue_share
                + alloc1.platform_fee
                == alloc1.net_distributable_amount
            )

            # Model 3: 100% to cause, zero performer/venue deduction
            s3 = await repo.create_settlement(
                FinancialSettlementCreate(
                    id=stl_m3,
                    contribution_id=contrib_m3,
                    campaign_id=cause_id,
                    event_id=event_id,
                    gross_amount=Decimal("250.00"),
                    event_model="model_3_cause_driven",
                    status="settled",
                )
            )
            assert s3.cause_share == Decimal("250.00")
            assert s3.performer_share == Decimal("0.00")
            assert s3.venue_share == Decimal("0.00")
            assert s3.status == "settled" and s3.settled_at is not None

            # Idempotent duplicate creation returns existing row
            s1_dup = await repo.create_settlement(
                FinancialSettlementCreate(
                    contribution_id=contrib_m1,
                    campaign_id=cause_id,
                    event_id=event_id,
                    gross_amount=Decimal("100.01"),
                ),
                idempotent=True,
            )
            assert s1_dup.id == stl_m1

            # Non-idempotent duplicate raises DuplicateEntityError
            with pytest.raises(DuplicateEntityError):
                await repo.create_settlement(
                    FinancialSettlementCreate(
                        contribution_id=contrib_m1,
                        campaign_id=cause_id,
                        event_id=event_id,
                        gross_amount=Decimal("100.01"),
                    ),
                    idempotent=False,
                )

            # Append-only ledger & status transitions: pending -> approved -> settled
            await repo.transition_status(settlement_id=stl_m1, status="approved")
            await repo.append_ledger_entry(
                settlement_id=stl_m1,
                entry_type="debit",
                account="escrow",
                amount=Decimal("100.01"),
                balance_after=Decimal("0.00"),
                narrative="Escrow released",
            )
            await repo.append_ledger_entry(
                settlement_id=stl_m1,
                entry_type="allocation",
                account="cause_endowment",
                amount=Decimal("70.01"),
                balance_after=Decimal("70.01"),
                narrative="Cause share",
            )
            settled = await repo.transition_status(settlement_id=stl_m1, status="settled")
            assert settled is not None and settled.status == "settled"

            # Invalid transition: settled -> pending raises ValueError
            with pytest.raises(ValueError, match="Invalid settlement status transition"):
                await repo.transition_status(settlement_id=stl_m1, status="pending")

            ledger = await repo.list_ledger_entries(settlement_id=stl_m1)
            assert len(ledger) == 3
            assert all(isinstance(e, SettlementLedgerRecord) for e in ledger)
            assert [e.entry_type for e in ledger] == ["credit", "debit", "allocation"]

            # Listing & summary
            assert len(await repo.list_by_event(event_id=event_id)) == 2
            assert len(await repo.list_by_cause(cause_id=cause_id)) == 2
            assert len(await repo.list_by_organiser(organiser_id=org_id)) == 2

            summary = await repo.get_allocation_summary(cause_id=cause_id)
            assert isinstance(summary, SettlementAllocationSummary)
            assert summary.total_settlements == 2
            assert summary.total_gross_amount == Decimal("350.01")
            assert summary.total_cause_share == Decimal("320.01")
            assert summary.total_performer_share == Decimal("15.00")
            assert summary.total_venue_share == Decimal("15.00")
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text(
                    "DELETE FROM settlement_ledger WHERE settlement_id IN (:s1, :s3)"
                ),
                {"s1": stl_m1, "s3": stl_m3},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM financial_settlements WHERE id IN (:s1, :s3)"
                ),
                {"s1": stl_m1, "s3": stl_m3},
            )
            await cleanup.execute(
                text("DELETE FROM contributions WHERE id IN (:c1, :c3)"),
                {"c1": contrib_m1, "c3": contrib_m3},
            )
            await cleanup.execute(
                text("DELETE FROM bookings WHERE id = :id"),
                {"id": book_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :id"),
                {"id": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :id"),
                {"id": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id IN (:o, :u)"),
                {"o": org_id, "u": user_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_concurrent_settlement_creation_and_shared_rollback() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    contrib_id = _unique_id("vol")
    outbox_id = _unique_id("outbox")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_venue(session, venue_id, org_id)
            await _seed_cause(session, cause_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id, cause_id)
            await ContributionsRepository(session).create_contribution(
                ContributionCreate(
                    id=contrib_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Live Concert",
                    performer_name="Aria",
                    venue_name="Loft",
                    tickets_sold=1,
                    gross_proceeds=Decimal("500.00"),
                    pledged_percentage=Decimal("70.00"),
                    impact_amount=Decimal("350.00"),
                )
            )

        # Shared transaction rollback: settlement + allocation + ledger + outbox all rolled back
        async with factory() as raw_session:
            s = await FinancialSettlementsRepository(raw_session).create_settlement(
                FinancialSettlementCreate(
                    contribution_id=contrib_id,
                    campaign_id=cause_id,
                    event_id=event_id,
                    gross_amount=Decimal("500.00"),
                )
            )
            await OutboxRepository(raw_session).record_event(
                event_id=outbox_id,
                event_type="settlement.pending",
                aggregate_type="financial_settlement",
                aggregate_id=s.id,
                payload={"settlement_id": s.id},
            )
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            assert (
                await FinancialSettlementsRepository(session).get_by_contribution_id(
                    contrib_id
                )
                is None
            )

        # Concurrent idempotent settlement creation for same contribution_id -> single row
        async def _create_worker() -> SettlementRecord:
            async with _session_scope(factory) as session:
                return await FinancialSettlementsRepository(session).create_settlement(
                    FinancialSettlementCreate(
                        contribution_id=contrib_id,
                        campaign_id=cause_id,
                        event_id=event_id,
                        gross_amount=Decimal("500.00"),
                    ),
                    idempotent=True,
                )

        r1, r2, r3 = await asyncio.gather(
            _create_worker(), _create_worker(), _create_worker()
        )
        assert len({r1.id, r2.id, r3.id}) == 1
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text(
                    """
                    DELETE FROM settlement_ledger
                    WHERE settlement_id IN (
                        SELECT id FROM financial_settlements WHERE contribution_id = :cid
                    )
                    """
                ),
                {"cid": contrib_id},
            )
            await cleanup.execute(
                text("DELETE FROM financial_settlements WHERE contribution_id = :cid"),
                {"cid": contrib_id},
            )
            await cleanup.execute(
                text("DELETE FROM contributions WHERE id = :id"),
                {"id": contrib_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :id"),
                {"id": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :id"),
                {"id": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": org_id},
            )
        await engine.dispose()
