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
    BookingRecord,
    BookingsRepository,
    BookingWithPaymentMetadata,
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


def _sample_booking_create(
    *,
    event_id: str,
    user_id: str | None = None,
    booking_id: str | None = None,
    booking_code: str | None = None,
    ticket_count: int = 3,
    total_paid: Decimal = Decimal("1500.00"),
    attendee_email: str = "patron@example.test",
) -> BookingCreate:
    return BookingCreate(
        id=booking_id,
        booking_code=booking_code,
        event_id=event_id,
        event_title="Evening Jazz",
        event_art_form="Music",
        event_date="2026-12-28",
        event_time="19:00",
        venue_name="Loft",
        city="Bengaluru",
        ticket_count=ticket_count,
        total_paid=total_paid,
        attendee_name="Aarav Mehta",
        attendee_email=attendee_email,
        linked_cause_name="Civic Music Fund",
        cause_contribution_amount=Decimal("1050.00"),
        user_id=user_id,
    )


# ---------------------------------------------------------------------------
# Unit tests (no live database required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_create_booking_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    fake_row = {
        "id": "book-1",
        "booking_code": "STG-1001-BEN",
        "event_id": "evt-1",
        "event_title": "Evening Jazz",
        "event_art_form": "Music",
        "event_date": "2026-12-28",
        "event_time": "19:00",
        "venue_name": "Loft",
        "city": "Bengaluru",
        "ticket_count": 3,
        "total_paid": Decimal("1500.00"),
        "currency": "₹",
        "attendee_name": "Aarav Mehta",
        "attendee_email": "patron@example.test",
        "linked_cause_name": "Civic Music Fund",
        "cause_contribution_amount": Decimal("1050.00"),
        "booked_at": "2026-12-03T19:00:00+00:00",
        "qr_code_placeholder": "STG-PASS-1",
        "status": "confirmed",
        "is_simulated": True,
        "user_id": "u-1",
        "cancelled_at": None,
        "cancellation_reason": None,
        "refund_status": "none",
        "refund_amount": Decimal("0.00"),
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = fake_row
    session.execute = AsyncMock(return_value=mock_result)

    repo = BookingsRepository(session)
    record = await repo.create_booking(
        _sample_booking_create(event_id="evt-1", user_id="u-1", booking_id="book-1")
    )

    assert isinstance(record, BookingRecord)
    assert record.id == "book-1"
    assert record.ticket_count == 3
    assert record.total_paid == Decimal("1500.00")
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_exception_translation_and_guards() -> None:
    session = _make_fake_session()
    repo = BookingsRepository(session)

    with pytest.raises(ValueError):
        BookingCreate(
            event_id="evt-1",
            event_title="Bad",
            event_art_form="Music",
            event_date="2026-12-28",
            event_time="19:00",
            venue_name="Loft",
            city="Bengaluru",
            ticket_count=0,
            attendee_name="A",
            attendee_email="a@example.test",
        )

    with pytest.raises(ValueError, match="Either user_id or attendee_email"):
        await repo.get_for_user(booking_id="book-1")

    orig_unique = Exception("unique violation")
    orig_unique.pgcode = "23505"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_unique))
    with pytest.raises(DuplicateEntityError):
        await repo.create_booking(_sample_booking_create(event_id="evt-1"))

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_fk))
    with pytest.raises(RepositoryIntegrityError):
        await repo.create_booking(_sample_booking_create(event_id="missing-evt"))

    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id("book-1")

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
    v_repo = StageVenuesRepository(session)
    await v_repo.create_venue(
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


async def _seed_event(
    session: AsyncSession,
    event_id: str,
    venue_id: str,
    organiser_id: str,
    title: str = "Booking Test Event",
    total_seats: int = 50,
) -> None:
    events_repo = EventsRepository(session)
    await events_repo.create_event(
        event_id=event_id,
        title=title,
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
        total_seats=total_seats,
        price_label="₹500",
        image_url="https://example.test/e.jpg",
        description="Live test event",
        cause_percentage=Decimal("0.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


@pytest.mark.asyncio
async def test_live_crud_fk_isolation_listing_and_quantity_preservation() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_a = _unique_id("orga")
    org_b = _unique_id("orgb")
    user_a = _unique_id("ua")
    user_b = _unique_id("ub")
    venue_id = _unique_id("venue")
    event_a = _unique_id("evta")
    event_b = _unique_id("evtb")
    book_1 = _unique_id("book1")
    book_2 = _unique_id("book2")
    code_1 = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_a, "organiser")
            await _seed_user(session, org_b, "organiser")
            await _seed_user(session, user_a, "audience")
            await _seed_user(session, user_b, "audience")
            await _seed_venue(session, venue_id, org_a)
            await _seed_event(session, event_a, venue_id, org_a, "Event A")
            await _seed_event(session, event_b, venue_id, org_b, "Event B")

        # FK enforcement: missing event_id or user_id
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_booking(
                    _sample_booking_create(event_id="missing-event", user_id=user_a)
                )

        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_booking(
                    _sample_booking_create(event_id=event_a, user_id="missing-user")
                )

        # Create bookings with exact Decimal & quantity preservation
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            b1 = await repo.create_booking(
                _sample_booking_create(
                    booking_id=book_1,
                    booking_code=code_1,
                    event_id=event_a,
                    user_id=user_a,
                    ticket_count=4,
                    total_paid=Decimal("2000.50"),
                    attendee_email="usera@example.test",
                )
            )
            b2 = await repo.create_booking(
                _sample_booking_create(
                    booking_id=book_2,
                    event_id=event_b,
                    user_id=user_b,
                    ticket_count=2,
                    total_paid=Decimal("0.00"),
                    attendee_email="userb@example.test",
                )
            )
            assert b1.ticket_count == 4
            assert b1.total_paid == Decimal("2000.50")
            assert b2.ticket_count == 2
            assert b2.total_paid == Decimal("0.00")

        # Duplicate booking_code raises DuplicateEntityError
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            with pytest.raises(DuplicateEntityError):
                await repo.create_booking(
                    _sample_booking_create(
                        booking_id=_unique_id("dup"),
                        booking_code=code_1,
                        event_id=event_a,
                        user_id=user_a,
                    )
                )

        # Retrieval, user isolation, event filtering, and organiser scoping
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            by_code = await repo.get_by_code(code_1)
            assert by_code is not None and by_code.id == book_1

            assert await repo.get_for_user(booking_id=book_1, user_id=user_a) is not None
            assert (
                await repo.get_for_user(
                    booking_id=book_1, attendee_email="  USERA@example.test "
                )
                is not None
            )
            assert await repo.get_for_user(booking_id=book_1, user_id=user_b) is None

            assert [b.id for b in await repo.list_by_user(user_id=user_a)] == [book_1]
            assert [b.id for b in await repo.list_by_event(event_id=event_a)] == [book_1]
            assert [b.id for b in await repo.list_by_organiser(organiser_id=org_a)] == [book_1]
            assert [b.id for b in await repo.list_by_organiser(organiser_id=org_b)] == [book_2]

            # Model 2 active RSVP email check
            active_rsvp = await repo.has_active_rsvp_for_email(
                event_id=event_a, attendee_email="USERA@example.test"
            )
            assert active_rsvp is not None and active_rsvp.id == book_1
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM bookings WHERE id IN (:b1, :b2)"),
                {"b1": book_1, "b2": book_2},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id IN (:ea, :eb)"),
                {"ea": event_a, "eb": event_b},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id IN (:oa, :ob, :ua, :ub)"),
                {"oa": org_a, "ob": org_b, "ua": user_a, "ub": user_b},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_status_transitions_cancellation_payment_metadata_and_rollback() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    idem_key = _unique_id("idem")
    outbox_id = _unique_id("outbox")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id, total_seats=10)

        # Shared transaction: decrement event seats + create booking + payment_idempotency outbox
        async with _session_scope(factory) as session:
            events_repo = EventsRepository(session)
            bookings_repo = BookingsRepository(session)
            outbox_repo = OutboxRepository(session)

            ev = await events_repo.decrement_available_seats(event_id=event_id, count=3)
            assert ev is not None and ev.available_seats == 7

            created = await bookings_repo.create_booking(
                _sample_booking_create(
                    booking_id=book_id,
                    event_id=event_id,
                    user_id=user_id,
                    ticket_count=3,
                    total_paid=Decimal("1500.00"),
                )
            )
            assert created.ticket_count == 3

            await outbox_repo.record_event(
                event_id=outbox_id,
                event_type="payment.simulated_transaction",
                aggregate_type="payment_idempotency",
                aggregate_id=idem_key,
                payload={
                    "booking_id": book_id,
                    "event_id": event_id,
                    "payment_status": "successful",
                    "payment_method": "upi",
                    "transaction_ref": "SIM-TXN-123",
                    "amount": "1500.00",
                    "is_simulated": True,
                },
            )

        # Verify payment metadata & idempotency key lookup
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            idem_hit = await repo.get_by_idempotency_key(idempotency_key=idem_key)
            assert idem_hit is not None
            assert idem_hit["event_id"] == outbox_id

            with_meta = await repo.get_with_payment_metadata(
                booking_id=book_id, user_id=user_id
            )
            assert isinstance(with_meta, BookingWithPaymentMetadata)
            assert with_meta.payment_metadata is not None
            assert with_meta.payment_metadata["transaction_ref"] == "SIM-TXN-123"

        # Rollback verification on a cancellation attempt
        async with factory() as raw_session:
            repo = BookingsRepository(raw_session)
            await repo.cancel_booking(
                booking_id=book_id,
                reason="Rolled back cancel",
                refund_status="completed",
                refund_amount=Decimal("1500.00"),
            )
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            still_confirmed = await repo.get_by_id(book_id)
            assert still_confirmed is not None
            assert still_confirmed.status == "confirmed"

        # Concurrent cancellations on same booking both resolve idempotently
        async def _cancel_worker() -> BookingRecord | None:
            async with _session_scope(factory) as session:
                repo = BookingsRepository(session)
                return await repo.cancel_booking(
                    booking_id=book_id,
                    reason="User requested",
                    refund_status="completed",
                    refund_amount=Decimal("1500.00"),
                    user_id=user_id,
                )

        c1, c2 = await asyncio.gather(_cancel_worker(), _cancel_worker())
        assert c1 is not None and c2 is not None
        assert c1.status == "cancelled" and c2.status == "cancelled"
        assert c1.refund_status == "completed"
        assert c1.refund_amount == Decimal("1500.00")
        assert c1.cancelled_at == c2.cancelled_at

        # Invalid transition: cancelled -> confirmed raises ValueError
        async with _session_scope(factory) as session:
            repo = BookingsRepository(session)
            with pytest.raises(ValueError, match="Cannot transition a cancelled booking"):
                await repo.update_status(booking_id=book_id, status="confirmed")
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM event_outbox WHERE event_id = :id"),
                {"id": outbox_id},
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
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id IN (:o, :u)"),
                {"o": org_id, "u": user_id},
            )
        await engine.dispose()
