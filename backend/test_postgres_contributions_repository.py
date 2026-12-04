from __future__ import annotations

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
    CauseContributionSummary,
    CausesRepository,
    ContributionCreate,
    ContributionRecord,
    ContributionsRepository,
    ContributionUpdate,
    ContributionWithPaymentMetadata,
    DuplicateEntityError,
    EventsRepository,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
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
async def test_unit_create_contribution_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)
    fake_row = {
        "id": "vol-1",
        "cause_id": "cause-1",
        "cause_title": "Civic Music Fund",
        "event_id": "evt-1",
        "event_title": "Direct Community Campaign Support",
        "performer_name": "Aarav Mehta",
        "venue_name": "Direct Impact Endowment",
        "booking_id": None,
        "date": "2026-12-03",
        "tickets_sold": 0,
        "gross_proceeds": Decimal("500.00"),
        "pledged_percentage": Decimal("100.00"),
        "impact_amount": Decimal("500.00"),
        "currency": "₹",
        "is_simulated": True,
        "created_at": now,
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = fake_row
    session.execute = AsyncMock(return_value=mock_result)

    repo = ContributionsRepository(session)
    record = await repo.create_contribution(
        ContributionCreate(
            id="vol-1",
            cause_id="cause-1",
            cause_title="Civic Music Fund",
            event_id="evt-1",
            event_title="Direct Community Campaign Support",
            performer_name="Aarav Mehta",
            venue_name="Direct Impact Endowment",
            tickets_sold=0,
            gross_proceeds=Decimal("500.00"),
        )
    )

    assert isinstance(record, ContributionRecord)
    assert record.contribution_type == "voluntary_donation"
    assert record.impact_amount == Decimal("500.00")
    assert record.pledged_percentage == Decimal("100.00")
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_model3_invariants_and_exception_translation() -> None:
    session = _make_fake_session()
    repo = ContributionsRepository(session)

    # Model 3 voluntary donation must not be attached to a booking
    with pytest.raises(ValueError, match="must remain separate from bookings"):
        await repo.create_contribution(
            ContributionCreate(
                cause_id="cause-1",
                cause_title="C",
                event_id="evt-1",
                event_title="E",
                performer_name="Donor",
                venue_name="Direct",
                booking_id="book-1",
                tickets_sold=0,
                gross_proceeds=Decimal("100.00"),
            )
        )

    # Model 3 voluntary donation must allocate 100.00% to cause
    with pytest.raises(ValueError, match="100.00%"):
        await repo.create_contribution(
            ContributionCreate(
                cause_id="cause-1",
                cause_title="C",
                event_id="evt-1",
                event_title="E",
                performer_name="Donor",
                venue_name="Direct",
                tickets_sold=0,
                gross_proceeds=Decimal("100.00"),
                pledged_percentage=Decimal("70.00"),
                impact_amount=Decimal("70.00"),
            )
        )

    orig_unique = Exception("unique violation")
    orig_unique.pgcode = "23505"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_unique))
    with pytest.raises(DuplicateEntityError):
        await repo.create_contribution(
            ContributionCreate(
                id="vol-dup",
                cause_id="cause-1",
                cause_title="C",
                event_id="evt-1",
                event_title="E",
                performer_name="Donor",
                venue_name="Direct",
                tickets_sold=0,
                gross_proceeds=Decimal("100.00"),
            ),
            idempotent=False,
        )

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_fk))
    with pytest.raises(RepositoryIntegrityError):
        await repo.create_contribution(
            ContributionCreate(
                cause_id="missing-cause",
                cause_title="C",
                event_id="evt-1",
                event_title="E",
                performer_name="Donor",
                venue_name="Direct",
                tickets_sold=0,
                gross_proceeds=Decimal("100.00"),
            )
        )

    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id("vol-1")

    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


# ---------------------------------------------------------------------------
# Live PostgreSQL tests against stage_v3_mig_test
# ---------------------------------------------------------------------------


async def _seed_user(session: AsyncSession, user_id: str, role: str = "audience") -> None:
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
async def test_live_voluntary_and_pledge_contributions_filtering_and_summary() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_a = _unique_id("ua")
    user_b = _unique_id("ub")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    vol_id = _unique_id("vol")
    pledge_id = _unique_id("led")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_a, "audience")
            await _seed_user(session, user_b, "audience")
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
                    ticket_count=2,
                    total_paid=Decimal("1000.00"),
                    attendee_name="User A",
                    attendee_email="ua@example.test",
                    cause_contribution_amount=Decimal("700.00"),
                    user_id=user_a,
                )
            )

        # FK violation on missing cause_id
        async with _session_scope(factory) as session:
            repo = ContributionsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_contribution(
                    ContributionCreate(
                        cause_id="missing-cause",
                        cause_title="Missing",
                        event_id=event_id,
                        event_title="Event",
                        performer_name="Donor",
                        venue_name="Direct",
                        tickets_sold=0,
                        gross_proceeds=Decimal("250.00"),
                    )
                )

        # Create 100% Model 3 voluntary donation + Model 1 ticket pledge
        async with _session_scope(factory) as session:
            repo = ContributionsRepository(session)
            vol = await repo.create_contribution(
                ContributionCreate(
                    id=vol_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Direct Community Campaign Support",
                    performer_name="Donor One",
                    venue_name="Direct Impact Endowment",
                    tickets_sold=0,
                    gross_proceeds=Decimal("250.75"),
                )
            )
            assert vol.contribution_type == "voluntary_donation"
            assert vol.pledged_percentage == Decimal("100.00")
            assert vol.impact_amount == Decimal("250.75")

            # Idempotent duplicate create returns existing row
            vol_dup = await repo.create_contribution(
                ContributionCreate(
                    id=vol_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Direct Community Campaign Support",
                    performer_name="Donor One",
                    venue_name="Direct Impact Endowment",
                    tickets_sold=0,
                    gross_proceeds=Decimal("250.75"),
                ),
                idempotent=True,
            )
            assert vol_dup.id == vol.id

            pledge = await repo.create_contribution(
                ContributionCreate(
                    id=pledge_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Live Concert",
                    performer_name="Aria",
                    venue_name="Loft",
                    booking_id=book_id,
                    tickets_sold=2,
                    gross_proceeds=Decimal("1000.00"),
                    pledged_percentage=Decimal("70.00"),
                    impact_amount=Decimal("700.00"),
                )
            )
            assert pledge.contribution_type == "ticket_pledge"
            assert pledge.impact_amount == Decimal("700.00")

        # Non-idempotent duplicate raises DuplicateEntityError
        async with _session_scope(factory) as session:
            repo = ContributionsRepository(session)
            with pytest.raises(DuplicateEntityError):
                await repo.create_contribution(
                    ContributionCreate(
                        id=vol_id,
                        cause_id=cause_id,
                        cause_title="Civic Cause",
                        event_id=event_id,
                        event_title="Direct",
                        performer_name="Donor One",
                        venue_name="Direct",
                        tickets_sold=0,
                        gross_proceeds=Decimal("250.75"),
                    ),
                    idempotent=False,
                )

        # Filtering, user isolation, and exact Decimal summary
        async with _session_scope(factory) as session:
            repo = ContributionsRepository(session)
            assert len(await repo.list_by_cause(cause_id=cause_id)) == 2
            assert len(await repo.list_by_event(event_id=event_id)) == 2
            assert len(await repo.list_by_organiser(organiser_id=org_id)) == 2

            # User isolation: user_a sees only their booking-linked pledge; user_b sees none
            ua_list = await repo.list_by_user(user_id=user_a)
            assert [c.id for c in ua_list] == [pledge_id]
            assert await repo.list_by_user(user_id=user_b) == []

            summary = await repo.get_cause_summary(cause_id=cause_id)
            assert isinstance(summary, CauseContributionSummary)
            assert summary.total_contributions == 2
            assert summary.total_gross_proceeds == Decimal("1250.75")
            assert summary.total_impact_amount == Decimal("950.75")
            assert summary.voluntary_donation_count == 1
            assert summary.voluntary_donation_amount == Decimal("250.75")
            assert summary.ticket_pledge_count == 1
            assert summary.ticket_pledge_amount == Decimal("700.00")
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM contributions WHERE id IN (:v, :p)"),
                {"v": vol_id, "p": pledge_id},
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
                text("DELETE FROM users WHERE id IN (:o, :ua, :ub)"),
                {"o": org_id, "ua": user_a, "ub": user_b},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_refund_status_outbox_metadata_and_rollback() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    contrib_id = _unique_id("led")
    vol_id = _unique_id("vol")
    idem_key = _unique_id("donidem")
    outbox_id = _unique_id("outbox")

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
                    total_paid=Decimal("500.00"),
                    attendee_name="User",
                    attendee_email="u@example.test",
                    user_id=user_id,
                )
            )

        # Rollback leaves no contribution or outbox row
        async with factory() as raw_session:
            await ContributionsRepository(raw_session).create_contribution(
                ContributionCreate(
                    id=vol_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Direct",
                    performer_name="Donor",
                    venue_name="Direct",
                    tickets_sold=0,
                    gross_proceeds=Decimal("300.00"),
                )
            )
            await OutboxRepository(raw_session).record_event(
                event_id=outbox_id,
                event_type="donation.simulated_transaction",
                aggregate_type="donation_idempotency",
                aggregate_id=idem_key,
                payload={"cause_id": cause_id, "amount": "300.00"},
            )
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            assert await ContributionsRepository(session).get_by_id(vol_id) is None

        # Shared commit with OutboxRepository + booking cancellation derived refund status
        async with _session_scope(factory) as session:
            await ContributionsRepository(session).create_contribution(
                ContributionCreate(
                    id=vol_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Direct",
                    performer_name="Donor",
                    venue_name="Direct",
                    tickets_sold=0,
                    gross_proceeds=Decimal("300.00"),
                )
            )
            await OutboxRepository(session).record_event(
                event_id=outbox_id,
                event_type="donation.simulated_transaction",
                aggregate_type="donation_idempotency",
                aggregate_id=idem_key,
                payload={
                    "cause_id": cause_id,
                    "amount": "300.00",
                    "transaction_ref": "SIM-DON-999",
                },
            )
            await ContributionsRepository(session).create_contribution(
                ContributionCreate(
                    id=contrib_id,
                    cause_id=cause_id,
                    cause_title="Civic Cause",
                    event_id=event_id,
                    event_title="Live Concert",
                    performer_name="Aria",
                    venue_name="Loft",
                    booking_id=book_id,
                    tickets_sold=1,
                    gross_proceeds=Decimal("500.00"),
                    pledged_percentage=Decimal("70.00"),
                    impact_amount=Decimal("350.00"),
                )
            )

        async with _session_scope(factory) as session:
            c_repo = ContributionsRepository(session)
            with_meta = await c_repo.get_with_payment_metadata(
                contribution_id=vol_id, idempotency_key=idem_key
            )
            assert isinstance(with_meta, ContributionWithPaymentMetadata)
            assert with_meta.payment_metadata is not None
            assert with_meta.payment_metadata["transaction_ref"] == "SIM-DON-999"

            # Cancel linked booking -> contribution derived status becomes 'refunded'
            await BookingsRepository(session).cancel_booking(
                booking_id=book_id,
                refund_status="completed",
                refund_amount=Decimal("500.00"),
            )
            refunded = await c_repo.get_by_id(contrib_id)
            assert refunded is not None and refunded.status == "refunded"

            with pytest.raises(ValueError, match="Cannot transition a refunded contribution"):
                await c_repo.update_status(
                    contribution_id=contrib_id,
                    updates=ContributionUpdate(status="recorded"),
                )
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM event_outbox WHERE event_id = :id"),
                {"id": outbox_id},
            )
            await cleanup.execute(
                text("DELETE FROM contributions WHERE id IN (:v, :c)"),
                {"v": vol_id, "c": contrib_id},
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
