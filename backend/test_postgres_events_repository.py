"""Unit and live PostgreSQL integration tests for EventsRepository (Task 16B1)."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.repositories import (
    CausesRepository,
    DuplicateEntityError,
    EventRecord,
    EventsRepository,
    EventUpdate,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
)

LIVE_POSTGRES_TEST_URL = os.environ.get("LIVE_POSTGRES_TEST_URL")


def _make_mock_session(rows: list[dict[str, Any]] | None = None) -> AsyncMock:
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    mappings = MagicMock()
    row_list = rows or []
    mappings.first.return_value = row_list[0] if row_list else None
    mappings.all.return_value = row_list
    result.mappings.return_value = mappings
    session.execute.return_value = result
    return session


def _sample_event_row(event_id: str = "evt-16b1-1", organiser_id: str = "usr_org_1") -> dict[str, Any]:
    return {
        "id": event_id,
        "title": "Dusk Concert",
        "performer_id": "perf_1",
        "performer_name": "Aria Sen",
        "performer_handle": "@ariasen",
        "performer_avatar_url": None,
        "performer_bio": None,
        "art_form": "Music",
        "sub_genre": "Indie",
        "date": "2026-12-28",
        "time": "19:00",
        "date_time_iso": "2026-12-28T19:00:00+05:30",
        "venue_id": None,
        "venue_name": "Echo Loft",
        "neighborhood": "Indiranagar",
        "city": "Bengaluru",
        "is_indoor": True,
        "total_seats": 100,
        "available_seats": 100,
        "price_label": "₹500",
        "seat_status": "available",
        "image_url": "https://example.test/e.jpg",
        "description": "Live concert",
        "cause_id": None,
        "cause_name": None,
        "cause_percentage": Decimal("20.00"),
        "featured": False,
        "is_demonstration": True,
        "organiser_id": organiser_id,
        "status": "scheduled",
        "event_model": "model_1_commercial",
        "ticketing_type": "paid_pass",
        "created_at": datetime.now(timezone.utc),
    }


def test_events_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_event_row()])
        repo = EventsRepository(session)

        created = await repo.create_event(
            event_id="evt-16b1-1",
            title="Dusk Concert",
            performer_name="Aria Sen",
            performer_handle="@ariasen",
            art_form="Music",
            sub_genre="Indie",
            date="2026-12-28",
            time_str="19:00",
            date_time_iso="2026-12-28T19:00:00+05:30",
            venue_name="Echo Loft",
            neighborhood="Indiranagar",
            city="Bengaluru",
            total_seats=100,
            price_label="₹500",
            image_url="https://example.test/e.jpg",
            description="Live concert",
            event_model="model_1_commercial",
            ticketing_type="paid_pass",
            organiser_id="usr_org_1",
        )
        assert isinstance(created, EventRecord)
        await repo.list_events(city="Bengaluru")
        await repo.decrement_available_seats(event_id="evt-16b1-1", count=2)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_events_repository_exception_translation_and_guards() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = EventsRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_event(
                event_id="evt-dup",
                title="Dup",
                performer_name="A",
                performer_handle="@a",
                art_form="Music",
                sub_genre="Indie",
                date="2026-12-28",
                time_str="19:00",
                date_time_iso="2026-12-28T19:00:00+05:30",
                venue_name="Loft",
                neighborhood="Hood",
                city="City",
                total_seats=50,
                price_label="₹500",
                image_url="https://example.test/e.jpg",
                description="Desc",
                event_model="model_1_commercial",
                ticketing_type="paid_pass",
            )
        assert dup_exc.value.__cause__ is not None

        chk_session = AsyncMock(spec=AsyncSession)
        chk_orig = Exception("violates check constraint canonical_matrix")
        setattr(chk_orig, "sqlstate", "23514")
        chk_session.execute.side_effect = IntegrityError("INSERT", {}, chk_orig)
        chk_repo = EventsRepository(chk_session)
        with pytest.raises(RepositoryIntegrityError) as chk_exc:
            await chk_repo.create_event(
                title="Invalid Matrix",
                performer_name="A",
                performer_handle="@a",
                art_form="Music",
                sub_genre="Indie",
                date="2026-12-28",
                time_str="19:00",
                date_time_iso="2026-12-28T19:00:00+05:30",
                venue_name="Loft",
                neighborhood="Hood",
                city="City",
                total_seats=50,
                price_label="Free",
                image_url="https://example.test/e.jpg",
                description="Desc",
                event_model="model_1_commercial",
                ticketing_type="free_rsvp",
            )
        assert chk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = EventsRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("evt-any")

        with pytest.raises(ValueError, match="positive"):
            await err_repo.decrement_available_seats(event_id="evt-1", count=0)
        with pytest.raises(ValueError, match="positive"):
            await err_repo.restore_available_seats(event_id="evt-1", count=-1)

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _seed_user(session: AsyncSession, user_id: str, role: str = "organiser") -> None:
    await session.execute(
        text(
            """
            INSERT INTO users (id, name, email, role)
            VALUES (:id, :name, :email, :role)
            """
        ),
        {
            "id": user_id,
            "name": f"Test {user_id}",
            "email": f"{user_id}@example.test",
            "role": role,
        },
    )


async def _cleanup_prefix(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM event_outbox WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM events WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM causes WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM stage_venues WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_crud_canonical_matrix_filters_ownership_and_partial_updates() -> None:
    url = _require_live_url()
    prefix = f"evt_16b1_a_{uuid.uuid4().hex[:8]}_"
    org_a = f"{prefix}oa"
    org_b = f"{prefix}ob"
    venue_id = f"{prefix}ven"
    cause_id = f"{prefix}cause"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, org_a, role="organiser")
                await _seed_user(session, org_b, role="organiser")
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=venue_id,
                    name=f"{prefix}Loft",
                    venue_type="Loft",
                    address="1 Main",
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
                    provider_id=org_a,
                )
                c_repo = CausesRepository(session)
                await c_repo.create_cause(
                    cause_id=cause_id,
                    title=f"{prefix}Music Cause",
                    tagline="Support music",
                    description="Desc",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Org A",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_a,
                )
                await session.commit()

            embedded_desc = 'Great show.\n<!-- STAGE_EVENT_METADATA:{"event_model":"model_1_commercial"} -->'
            async with session_factory() as session:
                repo = EventsRepository(session)
                e1 = await repo.create_event(
                    event_id=f"{prefix}e1",
                    title=f"{prefix}Commercial Night",
                    performer_id=f"{prefix}perf1",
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
                    total_seats=100,
                    price_label="₹500",
                    image_url="https://example.test/e1.jpg",
                    description=embedded_desc,
                    cause_id=cause_id,
                    cause_name="Music Cause",
                    cause_percentage=Decimal("25.00"),
                    featured=True,
                    organiser_id=org_a,
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                )
                assert e1 is not None
                assert e1.description == embedded_desc
                assert e1.cause_percentage == Decimal("25.00")

                e2 = await repo.create_event(
                    event_id=f"{prefix}e2",
                    title=f"{prefix}Open Talent",
                    performer_name="STAGE",
                    performer_handle="@stage",
                    art_form="Theatre",
                    sub_genre="Improv",
                    date="2026-12-29",
                    time_str="20:00",
                    date_time_iso="2026-12-29T20:00:00+05:30",
                    venue_id=venue_id,
                    venue_name="Loft",
                    neighborhood="Central",
                    city="Mumbai",
                    total_seats=60,
                    price_label="Free RSVP",
                    image_url="https://example.test/e2.jpg",
                    description="Open stage",
                    organiser_id=org_b,
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                assert e2 is not None
                await session.commit()

            async with session_factory() as session:
                repo = EventsRepository(session)
                # PostgreSQL canonical_matrix rejects model_1_commercial + free_rsvp
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_event(
                        event_id=f"{prefix}bad_matrix",
                        title="Bad Matrix",
                        performer_name="A",
                        performer_handle="@a",
                        art_form="Music",
                        sub_genre="Indie",
                        date="2026-12-30",
                        time_str="19:00",
                        date_time_iso="2026-12-30T19:00:00+05:30",
                        venue_name="Loft",
                        neighborhood="Central",
                        city="Bengaluru",
                        total_seats=50,
                        price_label="Free",
                        image_url="https://example.test/b.jpg",
                        description="Bad",
                        event_model="model_1_commercial",
                        ticketing_type="free_rsvp",
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = EventsRepository(session)
                # Ownership isolation: org_b cannot edit org_a's event
                assert await repo.get_for_organiser(event_id=f"{prefix}e1", organiser_id=org_b) is None
                assert await repo.update_event(
                    event_id=f"{prefix}e1",
                    updates=EventUpdate(title="Hijack"),
                    organiser_id=org_b,
                ) is None

                # Partial update + explicit None clearing
                updated = await repo.update_event(
                    event_id=f"{prefix}e1",
                    updates=EventUpdate(
                        title=f"{prefix}Commercial Night Updated",
                        performer_bio=None,
                        cause_id=None,
                    ),
                    organiser_id=org_a,
                )
                assert updated is not None
                assert updated.title == f"{prefix}Commercial Night Updated"
                assert updated.performer_bio is None
                assert updated.cause_id is None
                assert updated.cause_percentage == Decimal("25.00")

                # Filters, search, pagination
                filtered = await repo.list_events(
                    venue_id=venue_id,
                    event_model="model_2_open_talent",
                    city="mumbai",
                    limit=10,
                )
                assert [e.id for e in filtered] == [f"{prefix}e2"]

                # Status transition to cancelled sets seat_status='cancelled', available_seats=0
                cancelled = await repo.transition_status(
                    event_id=f"{prefix}e2",
                    status="cancelled",
                    organiser_id=org_b,
                )
                assert cancelled is not None
                assert cancelled.status == "cancelled"
                assert cancelled.seat_status == "cancelled"
                assert cancelled.available_seats == 0
                await session.commit()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_capacity_decrements_and_outbox_atomicity() -> None:
    url = _require_live_url()
    prefix = f"evt_16b1_b_{uuid.uuid4().hex[:8]}_"
    event_id = f"{prefix}cap"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = EventsRepository(session)
                await repo.create_event(
                    event_id=event_id,
                    title=f"{prefix}Capacity Event",
                    performer_name="Aria",
                    performer_handle="@aria",
                    art_form="Music",
                    sub_genre="Indie",
                    date="2026-12-30",
                    time_str="19:00",
                    date_time_iso="2026-12-30T19:00:00+05:30",
                    venue_name="Loft",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=10,
                    available_seats=10,
                    price_label="₹500",
                    image_url="https://example.test/c.jpg",
                    description="Capacity test",
                    event_model="model_1_commercial",
                    ticketing_type="paid_pass",
                )
                await session.commit()

            # 8 concurrent workers each requesting 2 seats out of 10 -> 5 succeed, 3 return None
            barrier = asyncio.Event()

            async def _book_worker() -> bool:
                async with session_factory() as session:
                    repo = EventsRepository(session)
                    await barrier.wait()
                    res = await repo.decrement_available_seats(event_id=event_id, count=2)
                    await session.commit()
                    return res is not None

            tasks = [asyncio.create_task(_book_worker()) for _ in range(8)]
            await asyncio.sleep(0.02)
            barrier.set()
            results = await asyncio.gather(*tasks)
            assert results.count(True) == 5
            assert results.count(False) == 3

            async with session_factory() as session:
                repo = EventsRepository(session)
                sold_out = await repo.get_by_id(event_id)
                assert sold_out is not None
                assert sold_out.available_seats == 0
                assert sold_out.seat_status == "sold_out"

                # Insufficient capacity returns None
                assert await repo.decrement_available_seats(event_id=event_id, count=1) is None

                # Restore 6 seats -> available_seats=6, seat_status='available'
                restored = await repo.restore_available_seats(event_id=event_id, count=6)
                assert restored is not None
                assert restored.available_seats == 6
                assert restored.seat_status == "available"
                await session.commit()

            # Shared transaction with OutboxRepository (rollback + commit)
            async with session_factory() as session:
                e_repo = EventsRepository(session)
                o_repo = OutboxRepository(session)
                await e_repo.transition_status(event_id=event_id, status="rescheduled")
                await o_repo.record_event(
                    event_id=f"{prefix}evt_rb",
                    event_type="event.updated",
                    aggregate_type="event",
                    aggregate_id=event_id,
                    payload={"status": "rescheduled"},
                )
                await session.rollback()

            async with session_factory() as session:
                e_repo = EventsRepository(session)
                o_repo = OutboxRepository(session)
                ev = await e_repo.get_by_id(event_id)
                assert ev is not None and ev.status == "scheduled"
                assert await o_repo.get_by_id(f"{prefix}evt_rb") is None
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
