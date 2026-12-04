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
    CheckinAdmissionResult,
    DigitalPassCreate,
    DigitalPassesRepository,
    DuplicateEntityError,
    EventAttendanceSummary,
    EventsRepository,
    PassCheckinCreate,
    PassCheckinRecord,
    PassCheckinsRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
)
from app.services.pass_service import generate_verification_token, sign_token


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
async def test_unit_record_checkin_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)

    dup_result = MagicMock()
    dup_result.scalar_one_or_none.return_value = None

    insert_result = MagicMock()
    insert_result.mappings.return_value.first.return_value = {
        "id": 1,
        "pass_id": "pass-1",
        "scanner_user_id": "scanner-1",
        "scanner_role": "provider",
        "scanned_at": now,
        "action": "admitted",
        "device_info": "gate-a",
        "notes": "Admitted",
    }
    session.execute = AsyncMock(side_effect=[dup_result, insert_result])

    repo = PassCheckinsRepository(session)
    record = await repo.record_checkin(
        PassCheckinCreate(
            pass_id="pass-1",
            scanner_user_id="scanner-1",
            scanner_role="provider",
            action="admitted",
            device_info="gate-a",
            notes="Admitted",
        )
    )

    assert isinstance(record, PassCheckinRecord)
    assert record.id == 1
    assert record.action == "admitted"
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_exception_translation_and_guards() -> None:
    session = _make_fake_session()
    repo = PassCheckinsRepository(session)

    with pytest.raises(ValueError, match="pass_id must be non-empty"):
        await repo.record_checkin(PassCheckinCreate(pass_id=" ", action="admitted"))

    with pytest.raises(ValueError, match="At least one of venue_id, provider_id, or organiser_id"):
        await repo.list_by_venue_or_provider()

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_fk))
    with pytest.raises(RepositoryIntegrityError):
        await repo.record_checkin(
            PassCheckinCreate(pass_id="missing-pass", action="tampered_rejected")
        )

    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id(1)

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


async def _seed_venue(session: AsyncSession, venue_id: str, provider_id: str) -> None:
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
        provider_id=provider_id,
    )


async def _seed_event(
    session: AsyncSession, event_id: str, venue_id: str, organiser_id: str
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
        cause_percentage=Decimal("0.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


async def _seed_booking_and_passes(
    session: AsyncSession,
    *,
    booking_id: str,
    booking_code: str,
    event_id: str,
    user_id: str,
    count: int,
) -> list[str]:
    await BookingsRepository(session).create_booking(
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
            ticket_count=count,
            total_paid=Decimal("500.00") * count,
            attendee_name="Aarav Mehta",
            attendee_email="aarav@example.test",
            user_id=user_id,
        )
    )
    items: list[DigitalPassCreate] = []
    for idx in range(1, count + 1):
        tok = generate_verification_token()
        sig = sign_token(tok, booking_code, event_id)
        items.append(
            DigitalPassCreate(
                booking_id=booking_id,
                event_id=event_id,
                user_id=user_id,
                booking_code=booking_code,
                pass_index=idx,
                attendee_name=f"Guest {idx}",
                attendee_email="aarav@example.test",
                verification_token=tok,
                token_signature=sig,
            )
        )
    passes = await DigitalPassesRepository(session).issue_passes_for_booking(
        booking_id=booking_id, items=items
    )
    return [p.verification_token for p in passes]


@pytest.mark.asyncio
async def test_live_checkin_validation_rejections_filtering_and_summary() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    provider_id = _unique_id("prov")
    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, provider_id, "provider")
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, provider_id)
            await _seed_event(session, event_id, venue_id, org_id)
            tokens = await _seed_booking_and_passes(
                session,
                booking_id=book_id,
                booking_code=bcode,
                event_id=event_id,
                user_id=user_id,
                count=3,
            )
            # Revoke pass 2, cancel pass 3
            p_repo = DigitalPassesRepository(session)
            p2 = await p_repo.get_by_verification_token(tokens[1])
            p3 = await p_repo.get_by_verification_token(tokens[2])
            assert p2 is not None and p3 is not None
            await p_repo.revoke_pass(pass_id=p2.id, status="revoked")
            await p_repo.revoke_pass(pass_id=p3.id, status="cancelled")

        async with _session_scope(factory) as session:
            c_repo = PassCheckinsRepository(session)

            # 404 on unknown token
            not_found = await c_repo.admit_pass(verification_token="stg_tok_missing")
            assert not_found.admitted is False and not_found.http_status == 404

            # 400 tampered_rejected
            tampered = await c_repo.admit_pass(
                verification_token=tokens[0],
                scanner_user_id=provider_id,
                scanner_role="provider",
                signature_valid=False,
            )
            assert tampered.admitted is False and tampered.http_status == 400
            assert tampered.checkin is not None and tampered.checkin.action == "tampered_rejected"

            # 200 admitted on valid pass 1
            admitted = await c_repo.admit_pass(
                verification_token=tokens[0],
                scanner_user_id=provider_id,
                scanner_role="provider",
                device_info="gate-north",
            )
            assert admitted.admitted is True and admitted.http_status == 200
            assert admitted.pass_record is not None and admitted.pass_record.status == "used"
            assert admitted.checkin is not None and admitted.checkin.action == "admitted"
            assert admitted.checkin.scanner_user_id == provider_id

            # 409 duplicate_rejected on already-used pass 1
            dup = await c_repo.admit_pass(
                verification_token=tokens[0],
                scanner_user_id=provider_id,
                scanner_role="provider",
            )
            assert dup.admitted is False and dup.http_status == 409
            assert dup.checkin is not None and dup.checkin.action == "duplicate_rejected"

            # Direct record_checkin with action='admitted' raises DuplicateEntityError
            with pytest.raises(DuplicateEntityError):
                await c_repo.record_checkin(
                    PassCheckinCreate(pass_id=admitted.pass_record.id, action="admitted")
                )

            # 400 revoked_rejected & cancelled_rejected
            rev = await c_repo.admit_pass(verification_token=tokens[1])
            assert rev.admitted is False and rev.http_status == 400
            assert rev.checkin is not None and rev.checkin.action == "revoked_rejected"

            can = await c_repo.admit_pass(verification_token=tokens[2])
            assert can.admitted is False and can.http_status == 400
            assert can.checkin is not None and can.checkin.action == "cancelled_rejected"

            # Retrieval & filtering
            assert await c_repo.get_by_id(admitted.checkin.id) is not None
            admitted_row = await c_repo.get_admitted_by_pass_id(admitted.pass_record.id)
            assert admitted_row is not None and admitted_row.id == admitted.checkin.id

            assert len(await c_repo.list_by_event(event_id=event_id)) == 5
            assert len(await c_repo.list_by_booking(booking_id=book_id)) == 5
            assert len(await c_repo.list_by_venue_or_provider(provider_id=provider_id)) == 5
            assert len(await c_repo.list_by_venue_or_provider(organiser_id=org_id, action="admitted")) == 1

            summary = await c_repo.get_event_attendance_summary(event_id=event_id)
            assert isinstance(summary, EventAttendanceSummary)
            assert summary.total_passes == 3
            assert summary.admitted_count == 1
            assert summary.valid_count == 0
            assert summary.cancelled_or_revoked_count == 2
            assert summary.duplicate_rejected_count == 1
            assert summary.tampered_rejected_count == 1
            assert summary.revoked_or_cancelled_rejected_count == 2
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text(
                    """
                    DELETE FROM pass_checkins
                    WHERE pass_id IN (SELECT id FROM digital_passes WHERE booking_id = :id)
                    """
                ),
                {"id": book_id},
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
                text("DELETE FROM users WHERE id IN (:p, :o, :u)"),
                {"p": provider_id, "o": org_id, "u": user_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_concurrent_checkin_and_rollback() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id)
            tokens = await _seed_booking_and_passes(
                session,
                booking_id=book_id,
                booking_code=bcode,
                event_id=event_id,
                user_id=user_id,
                count=1,
            )

        token = tokens[0]

        # Rollback verification: rolled-back admit_pass leaves pass valid & 0 checkins
        async with factory() as raw_session:
            res = await PassCheckinsRepository(raw_session).admit_pass(
                verification_token=token, scanner_user_id=org_id
            )
            assert res.admitted is True
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            p = await DigitalPassesRepository(session).get_by_verification_token(token)
            assert p is not None and p.status == "valid"
            assert await PassCheckinsRepository(session).list_by_pass_id(p.id) == []

        # Concurrent check-in attempts: exactly 1 admitted, 4 duplicate_rejected
        async def _scan(idx: int) -> CheckinAdmissionResult:
            async with _session_scope(factory) as session:
                return await PassCheckinsRepository(session).admit_pass(
                    verification_token=token,
                    scanner_user_id=f"scanner-{idx}",
                    scanner_role="provider",
                )

        results = await asyncio.gather(*[_scan(i) for i in range(5)])
        admitted = [r for r in results if r.admitted]
        rejected = [r for r in results if not r.admitted]
        assert len(admitted) == 1
        assert len(rejected) == 4
        assert all(r.http_status == 409 for r in rejected)

        async with _session_scope(factory) as session:
            summary = await PassCheckinsRepository(session).get_event_attendance_summary(
                event_id=event_id
            )
            assert summary.admitted_count == 1
            assert summary.duplicate_rejected_count == 4
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text(
                    """
                    DELETE FROM pass_checkins
                    WHERE pass_id IN (SELECT id FROM digital_passes WHERE booking_id = :id)
                    """
                ),
                {"id": book_id},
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
