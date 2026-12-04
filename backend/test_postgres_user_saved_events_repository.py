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
    DuplicateEntityError,
    EventRecord,
    EventsRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    SavedEventWithDetails,
    StageVenuesRepository,
    UserSavedEventRecord,
    UserSavedEventsRepository,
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
async def test_unit_save_event_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)
    fake_row = {
        "id": "save-1",
        "user_id": "user-1",
        "event_id": "evt-1",
        "created_at": now,
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = fake_row
    session.execute = AsyncMock(return_value=mock_result)

    repo = UserSavedEventsRepository(session)
    record = await repo.save_event(user_id="user-1", event_id="evt-1", save_id="save-1")

    assert isinstance(record, UserSavedEventRecord)
    assert record.id == "save-1"
    assert record.user_id == "user-1"
    assert record.event_id == "evt-1"
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_exception_translation_and_guards() -> None:
    session = _make_fake_session()
    repo = UserSavedEventsRepository(session)

    with pytest.raises(ValueError, match="user_id must be a non-empty string"):
        await repo.save_event(user_id="  ", event_id="evt-1")

    with pytest.raises(ValueError, match="event_id must be a non-empty string"):
        await repo.is_saved(user_id="user-1", event_id="")

    orig_unique = Exception("unique pk violation")
    orig_unique.pgcode = "23505"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_unique))
    with pytest.raises(DuplicateEntityError):
        await repo.save_event(user_id="user-1", event_id="evt-1", save_id="dup-pk")

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(side_effect=IntegrityError("INSERT", {}, orig_fk))
    with pytest.raises(RepositoryIntegrityError):
        await repo.save_event(user_id="user-1", event_id="missing-evt")

    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    with pytest.raises(RepositoryQueryError):
        await repo.list_saved_events(user_id="user-1")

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
    title: str = "Saved Test Event",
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
        total_seats=100,
        price_label="₹500",
        image_url="https://example.test/e.jpg",
        description="Live test event",
        cause_percentage=Decimal("0.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


@pytest.mark.asyncio
async def test_live_save_idempotency_unsave_user_isolation_and_fk() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_a = _unique_id("ua")
    user_b = _unique_id("ub")
    venue_id = _unique_id("venue")
    event_1 = _unique_id("evt1")
    event_2 = _unique_id("evt2")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_a, "audience")
            await _seed_user(session, user_b, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_1, venue_id, org_id, "First Event")
            await _seed_event(session, event_2, venue_id, org_id, "Second Event")

        # FK enforcement on missing user_id or event_id
        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.save_event(user_id="nonexistent-user", event_id=event_1)

        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.save_event(user_id=user_a, event_id="nonexistent-event")

        # Save + repeated idempotent save
        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            first = await repo.save_event(user_id=user_a, event_id=event_1)
            second = await repo.save_event(user_id=user_a, event_id=event_1)
            assert first.id == second.id
            assert first.user_id == user_a
            assert first.event_id == event_1
            assert await repo.is_saved(user_id=user_a, event_id=event_1) is True
            assert await repo.is_saved(user_id=user_b, event_id=event_1) is False

        # User B saves event_2; verify user isolation
        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            await repo.save_event(user_id=user_b, event_id=event_2)
            assert await repo.list_saved_event_ids(user_id=user_a) == [event_1]
            assert await repo.list_saved_event_ids(user_id=user_b) == [event_2]

        # Unsave user_a's event_1 + repeated unsave is idempotent
        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            assert await repo.unsave_event(user_id=user_b, event_id=event_1) is False
            assert await repo.unsave_event(user_id=user_a, event_id=event_1) is True
            assert await repo.unsave_event(user_id=user_a, event_id=event_1) is False
            assert await repo.is_saved(user_id=user_a, event_id=event_1) is False
            # User B's save remains untouched
            assert await repo.is_saved(user_id=user_b, event_id=event_2) is True
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM user_saved_events WHERE user_id IN (:ua, :ub)"),
                {"ua": user_a, "ub": user_b},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id IN (:e1, :e2)"),
                {"e1": event_1, "e2": event_2},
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
async def test_live_listing_ordering_pagination_and_cascade_delete() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    e1 = _unique_id("e1")
    e2 = _unique_id("e2")
    e3 = _unique_id("e3")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, e1, venue_id, org_id, "Event One")
            await _seed_event(session, e2, venue_id, org_id, "Event Two")
            await _seed_event(session, e3, venue_id, org_id, "Event Three")

        # Separate transactions so created_at (NOW()) strictly increases: e1 < e2 < e3
        for eid in (e1, e2, e3):
            async with _session_scope(factory) as session:
                repo = UserSavedEventsRepository(session)
                await repo.save_event(user_id=user_id, event_id=eid)

        # Listing with associated EventRecord, deterministic DESC ordering & pagination
        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            all_saved = await repo.list_saved_events(user_id=user_id, limit=10, offset=0)
            assert [item.event_id for item in all_saved] == [e3, e2, e1]
            assert all(isinstance(item, SavedEventWithDetails) for item in all_saved)
            assert all(isinstance(item.event, EventRecord) for item in all_saved)
            assert all_saved[0].event.title == "Event Three"

            page_2 = await repo.list_saved_events(user_id=user_id, limit=1, offset=1)
            assert len(page_2) == 1
            assert page_2[0].event_id == e2

        # Event deletion cascades to user_saved_events (ON DELETE CASCADE)
        async with _session_scope(factory) as session:
            await session.execute(
                text("DELETE FROM events WHERE id = :id"),
                {"id": e2},
            )

        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            assert await repo.is_saved(user_id=user_id, event_id=e2) is False
            remaining = await repo.list_saved_event_ids(user_id=user_id)
            assert remaining == [e3, e1]
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM user_saved_events WHERE user_id = :u"),
                {"u": user_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id IN (:e1, :e2, :e3)"),
                {"e1": e1, "e2": e2, "e3": e3},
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
async def test_live_concurrent_duplicate_saves_and_rollback() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "organiser")
            await _seed_user(session, user_id, "audience")
            await _seed_venue(session, venue_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id, "Concurrent Event")

        # Rollback leaves no saved row
        async with factory() as raw_session:
            repo = UserSavedEventsRepository(raw_session)
            await repo.save_event(user_id=user_id, event_id=event_id)
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            repo = UserSavedEventsRepository(session)
            assert await repo.is_saved(user_id=user_id, event_id=event_id) is False

        # Concurrent duplicate saves all resolve to the same single row
        async def _save_worker() -> UserSavedEventRecord:
            async with _session_scope(factory) as session:
                repo = UserSavedEventsRepository(session)
                return await repo.save_event(user_id=user_id, event_id=event_id)

        results = await asyncio.gather(*[_save_worker() for _ in range(5)])
        assert len({r.id for r in results}) == 1

        async with _session_scope(factory) as session:
            count = (
                await session.execute(
                    text(
                        """
                        SELECT COUNT(*)
                        FROM user_saved_events
                        WHERE user_id = :u AND event_id = :e
                        """
                    ),
                    {"u": user_id, "e": event_id},
                )
            ).scalar_one()
            assert count == 1
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM user_saved_events WHERE user_id = :u"),
                {"u": user_id},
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
