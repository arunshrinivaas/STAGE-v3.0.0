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
    DigitalPassCreate,
    DigitalPassesRepository,
    DigitalPassRecord,
    DuplicateEntityError,
    EventsRepository,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
)
from app.services.pass_service import (
    generate_verification_token,
    sign_token,
    verify_token_signature,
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


def _make_pass_create(
    *,
    booking_id: str,
    event_id: str,
    user_id: str | None,
    booking_code: str,
    pass_index: int = 1,
    attendee_name: str = "Aarav Mehta",
    attendee_email: str = "aarav@example.test",
    attendee_age: int | None = 28,
    pass_id: str | None = None,
    token: str | None = None,
) -> DigitalPassCreate:
    tok = token or generate_verification_token()
    sig = sign_token(tok, booking_code, event_id)
    return DigitalPassCreate(
        id=pass_id,
        booking_id=booking_id,
        event_id=event_id,
        user_id=user_id,
        booking_code=booking_code,
        pass_index=pass_index,
        attendee_name=attendee_name,
        attendee_email=attendee_email,
        attendee_age=attendee_age,
        verification_token=tok,
        token_signature=sig,
    )


# ---------------------------------------------------------------------------
# Unit tests (no live database required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_create_pass_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)
    tok = generate_verification_token()
    sig = sign_token(tok, "STG-1001-BLR", "evt-1")
    fake_row = {
        "id": "pass-1",
        "booking_id": "book-1",
        "event_id": "evt-1",
        "user_id": "u-1",
        "booking_code": "STG-1001-BLR",
        "pass_index": 1,
        "attendee_name": "Aarav Mehta",
        "attendee_email": "aarav@example.test",
        "attendee_age": 28,
        "verification_token": tok,
        "token_signature": sig,
        "status": "valid",
        "issued_at": now,
        "used_at": None,
        "used_by_scanner": None,
        "checkin_device_id": None,
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = fake_row
    session.execute = AsyncMock(return_value=mock_result)

    repo = DigitalPassesRepository(session)
    record = await repo.create_pass(
        _make_pass_create(
            booking_id="book-1",
            event_id="evt-1",
            user_id="u-1",
            booking_code="STG-1001-BLR",
            pass_id="pass-1",
            token=tok,
        )
    )

    assert isinstance(record, DigitalPassRecord)
    assert record.id == "pass-1"
    assert verify_token_signature(
        record.verification_token, record.booking_code, record.event_id, record.token_signature
    )
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_exception_translation_and_guards() -> None:
    session = _make_fake_session()
    repo = DigitalPassesRepository(session)

    with pytest.raises(ValueError, match="contiguous 1..2"):
        await repo.issue_passes_for_booking(
            booking_id="book-1",
            items=[
                _make_pass_create(
                    booking_id="book-1",
                    event_id="evt-1",
                    user_id="u-1",
                    booking_code="STG-1",
                    pass_index=1,
                ),
                _make_pass_create(
                    booking_id="book-1",
                    event_id="evt-1",
                    user_id="u-1",
                    booking_code="STG-1",
                    pass_index=3,
                ),
            ],
        )

    orig_unique = Exception("unique violation")
    orig_unique.pgcode = "23505"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_unique))
    with pytest.raises(DuplicateEntityError):
        await repo.create_pass(
            _make_pass_create(
                booking_id="book-1",
                event_id="evt-1",
                user_id="u-1",
                booking_code="STG-1",
            ),
            idempotent=False,
        )

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_fk))
    with pytest.raises(RepositoryIntegrityError):
        await repo.create_pass(
            _make_pass_create(
                booking_id="missing-book",
                event_id="evt-1",
                user_id="u-1",
                booking_code="STG-1",
            )
        )

    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id("pass-1")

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
) -> None:
    events_repo = EventsRepository(session)
    await events_repo.create_event(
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
        cause_percentage=Decimal("0.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


async def _seed_booking(
    session: AsyncSession,
    *,
    booking_id: str,
    booking_code: str,
    event_id: str,
    user_id: str,
    ticket_count: int = 3,
) -> None:
    b_repo = BookingsRepository(session)
    await b_repo.create_booking(
        BookingCreate(
            id=booking_id,
            booking_code=booking_code,
            event_id=event_id,
            event_title="Live Concert",
            event_art_form="Music",
            event_date="2026-12-28",
            event_time="19:00",
            venue_name="Loft",
            city="Bengaluru",
            ticket_count=ticket_count,
            total_paid=Decimal("1500.00"),
            attendee_name="Aarav Mehta",
            attendee_email="aarav@example.test",
            user_id=user_id,
        )
    )


@pytest.mark.asyncio
async def test_live_multi_pass_issuance_crypto_isolation_and_fk() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_a = _unique_id("ua")
    user_b = _unique_id("ub")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_a, "audience")
            await _seed_user(session, user_b, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id)
            await _seed_booking(
                session,
                booking_id=book_id,
                booking_code=bcode,
                event_id=event_id,
                user_id=user_a,
                ticket_count=3,
            )

        # FK enforcement on missing booking_id
        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_pass(
                    _make_pass_create(
                        booking_id="missing-booking",
                        event_id=event_id,
                        user_id=user_a,
                        booking_code=bcode,
                    )
                )

        # Issue 3 individual passes for ticket_count=3
        items = [
            _make_pass_create(
                booking_id=book_id,
                event_id=event_id,
                user_id=user_a,
                booking_code=bcode,
                pass_index=1,
                attendee_name="Aarav Mehta",
                attendee_age=28,
            ),
            _make_pass_create(
                booking_id=book_id,
                event_id=event_id,
                user_id=user_a,
                booking_code=bcode,
                pass_index=2,
                attendee_name="Diya Rao",
                attendee_age=26,
            ),
            _make_pass_create(
                booking_id=book_id,
                event_id=event_id,
                user_id=user_a,
                booking_code=bcode,
                pass_index=3,
                attendee_name="Kabir Sen",
                attendee_age=31,
            ),
        ]

        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            issued = await repo.issue_passes_for_booking(
                booking_id=book_id, items=items
            )
            assert [p.pass_index for p in issued] == [1, 2, 3]
            assert [p.attendee_name for p in issued] == [
                "Aarav Mehta",
                "Diya Rao",
                "Kabir Sen",
            ]
            for p in issued:
                assert verify_token_signature(
                    p.verification_token, p.booking_code, p.event_id, p.token_signature
                )

            # Idempotent re-issuance returns existing passes without duplicates
            reissued = await repo.issue_passes_for_booking(
                booking_id=book_id, items=items, idempotent=True
            )
            assert [p.id for p in reissued] == [p.id for p in issued]

        # Non-idempotent duplicate raises DuplicateEntityError
        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            with pytest.raises(DuplicateEntityError):
                await repo.create_pass(items[0], idempotent=False)

        # Retrieval & user isolation checks
        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            p2 = await repo.get_by_booking_and_index(booking_id=book_id, pass_index=2)
            assert p2 is not None and p2.attendee_name == "Diya Rao"

            by_tok = await repo.get_by_verification_token(p2.verification_token)
            assert by_tok is not None and by_tok.id == p2.id

            assert await repo.get_for_user(pass_id=p2.id, user_id=user_a) is not None
            assert await repo.get_for_user(pass_id=p2.id, user_id=user_b) is None
            assert len(await repo.list_by_booking(booking_id=book_id, user_id=user_a)) == 3
            assert await repo.list_by_booking(booking_id=book_id, user_id=user_b) == []
            assert len(await repo.list_by_user(user_id=user_a)) == 3
            assert len(await repo.list_by_event(event_id=event_id)) == 3
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM digital_passes WHERE booking_id = :id"),
                {"id": book_id},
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
                text("DELETE FROM users WHERE id IN (:o, :ua, :ub)"),
                {"o": org_id, "ua": user_a, "ub": user_b},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_concurrent_issuance_checkin_revocation_and_shared_tx() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"
    outbox_id = _unique_id("outbox")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id)

        # Shared transaction rollback: booking + pass + outbox all rolled back
        async with factory() as raw_session:
            b_repo = BookingsRepository(raw_session)
            p_repo = DigitalPassesRepository(raw_session)
            await b_repo.create_booking(
                BookingCreate(
                    id=book_id,
                    booking_code=bcode,
                    event_id=event_id,
                    event_title="Rollback Event",
                    event_art_form="Music",
                    event_date="2026-12-28",
                    event_time="19:00",
                    venue_name="Loft",
                    city="Bengaluru",
                    ticket_count=1,
                    total_paid=Decimal("500.00"),
                    attendee_name="Aarav",
                    attendee_email="a@example.test",
                    user_id=user_id,
                )
            )
            await p_repo.create_pass(
                _make_pass_create(
                    booking_id=book_id,
                    event_id=event_id,
                    user_id=user_id,
                    booking_code=bcode,
                    pass_index=1,
                )
            )
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            assert await BookingsRepository(session).get_by_id(book_id) is None
            assert await DigitalPassesRepository(session).list_by_booking(booking_id=book_id) == []

        # Shared transaction commit: seat decrement + booking + 2 passes + outbox
        pass1_create = _make_pass_create(
            booking_id=book_id,
            event_id=event_id,
            user_id=user_id,
            booking_code=bcode,
            pass_index=1,
        )
        pass2_create = _make_pass_create(
            booking_id=book_id,
            event_id=event_id,
            user_id=user_id,
            booking_code=bcode,
            pass_index=2,
        )
        async with _session_scope(factory) as session:
            await EventsRepository(session).decrement_available_seats(
                event_id=event_id, count=2
            )
            await _seed_booking(
                session,
                booking_id=book_id,
                booking_code=bcode,
                event_id=event_id,
                user_id=user_id,
                ticket_count=2,
            )
            await DigitalPassesRepository(session).issue_passes_for_booking(
                booking_id=book_id, items=[pass1_create, pass2_create]
            )
            await OutboxRepository(session).record_event(
                event_id=outbox_id,
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id=book_id,
                payload={"booking_id": book_id, "ticket_count": 2},
            )

        # Concurrent idempotent pass issuance for index 1 resolves to same pass
        async def _concurrent_issue() -> DigitalPassRecord:
            async with _session_scope(factory) as session:
                repo = DigitalPassesRepository(session)
                return await repo.create_pass(
                    _make_pass_create(
                        booking_id=book_id,
                        event_id=event_id,
                        user_id=user_id,
                        booking_code=bcode,
                        pass_index=1,
                    ),
                    idempotent=True,
                )

        r1, r2 = await asyncio.gather(_concurrent_issue(), _concurrent_issue())
        assert r1.id == r2.id

        # Concurrent CAS check-in admission for pass 1: exactly one succeeds
        async def _concurrent_admit() -> DigitalPassRecord | None:
            async with _session_scope(factory) as session:
                return await DigitalPassesRepository(session).admit_by_token(
                    verification_token=pass1_create.verification_token,
                    used_by_scanner="gate-1",
                )

        a1, a2 = await asyncio.gather(_concurrent_admit(), _concurrent_admit())
        admitted = [x for x in (a1, a2) if x is not None]
        assert len(admitted) == 1
        assert admitted[0].status == "used"

        # Invalid transition: used -> valid raises ValueError
        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            with pytest.raises(ValueError, match="Invalid digital pass status transition"):
                await repo.update_status(pass_id=admitted[0].id, status="valid")

        # revoke_by_booking cancels remaining valid pass 2 while preserving used pass 1
        async with _session_scope(factory) as session:
            repo = DigitalPassesRepository(session)
            revoked = await repo.revoke_by_booking(
                booking_id=book_id, status="cancelled"
            )
            assert len(revoked) == 1
            assert revoked[0].pass_index == 2
            assert revoked[0].status == "cancelled"
            p1_after = await repo.get_by_booking_and_index(
                booking_id=book_id, pass_index=1
            )
            assert p1_after is not None and p1_after.status == "used"
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM event_outbox WHERE event_id = :id"),
                {"id": outbox_id},
            )
            await cleanup.execute(
                text("DELETE FROM digital_passes WHERE booking_id = :id"),
                {"id": book_id},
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
