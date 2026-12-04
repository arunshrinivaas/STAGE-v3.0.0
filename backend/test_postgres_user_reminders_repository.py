"""Unit and live PostgreSQL integration tests for UserRemindersRepository (Task 15C2)."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.repositories import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
    UserReminderRecord,
    UserRemindersRepository,
    UserReminderUpdate,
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


def _sample_reminder_row(reminder_id: str = "rem-15c2-1", user_id: str = "usr_1") -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": reminder_id,
        "user_id": user_id,
        "title": "Soundcheck",
        "category": "custom",
        "target_date": "2026-12-20",
        "target_time": "19:00",
        "target_timestamp": "2026-12-20T19:00+05:30",
        "venue": "Blue Frog",
        "status": "pending",
        "advance_hours": 24,
        "dedup_key": None,
        "metadata_json": {"stage": "main"},
        "created_at": now,
        "updated_at": now,
    }


def test_user_reminders_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_reminder_row()])
        repo = UserRemindersRepository(session)

        created = await repo.create_reminder(
            user_id="usr_1",
            title="Soundcheck",
            target_date="2026-12-20",
            reminder_id="rem-15c2-1",
        )
        assert isinstance(created, UserReminderRecord)
        await repo.list_for_user(user_id="usr_1")
        await repo.mark_completed(reminder_id="rem-15c2-1", user_id="usr_1")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_user_reminders_repository_exception_translation() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = UserRemindersRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_reminder(
                user_id="usr_1",
                title="Dup",
                target_date="2026-12-20",
                dedup_key="dk_1",
                on_conflict_ignore=False,
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = UserRemindersRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_reminder(
                user_id="missing_user",
                title="Bad FK",
                target_date="2026-12-20",
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("connection lost")
        err_repo = UserRemindersRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("rem-any")

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _seed_user(session: AsyncSession, user_id: str, role: str = "performer") -> None:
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
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_crud_filtering_partial_updates_null_clear_and_isolation() -> None:
    url = _require_live_url()
    prefix = f"usr_15c2_a_{uuid.uuid4().hex[:8]}_"
    user_a = f"{prefix}a"
    user_b = f"{prefix}b"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_a)
                await _seed_user(session, user_b)
                await session.commit()

            async with session_factory() as session:
                repo = UserRemindersRepository(session)
                r1 = await repo.create_reminder(
                    reminder_id=f"{prefix}r1",
                    user_id=user_a,
                    title="Rehearsal",
                    category="schedule",
                    target_date="2026-12-22",
                    target_time="18:00",
                    venue="Studio X",
                    dedup_key=f"{prefix}dk1",
                    metadata_json={"room": "A"},
                )
                assert r1 is not None
                assert r1.status == "pending"
                assert r1.advance_hours == 24
                assert r1.metadata_json == {"room": "A"}

                # Dedup suppression
                r1_dup = await repo.create_reminder(
                    reminder_id=f"{prefix}r1_dup",
                    user_id=user_a,
                    title="Rehearsal",
                    category="schedule",
                    target_date="2026-12-22",
                    dedup_key=f"{prefix}dk1",
                    on_conflict_ignore=True,
                )
                assert r1_dup is None

                r2 = await repo.create_reminder(
                    reminder_id=f"{prefix}r2",
                    user_id=user_a,
                    title="Earlier Booking",
                    category="booking",
                    target_date="2026-12-20",
                    target_time="10:00",
                    venue="Hall 1",
                )
                assert r2 is not None

                r_b = await repo.create_reminder(
                    reminder_id=f"{prefix}rb",
                    user_id=user_b,
                    title="User B Reminder",
                    category="custom",
                    target_date="2026-12-21",
                )
                assert r_b is not None
                await session.commit()

            async with session_factory() as session:
                repo = UserRemindersRepository(session)
                # Ordering & user isolation
                list_a = await repo.list_for_user(user_id=user_a)
                assert [r.id for r in list_a] == [f"{prefix}r2", f"{prefix}r1"]
                assert await repo.get_for_user(reminder_id=f"{prefix}rb", user_id=user_a) is None
                assert await repo.mark_completed(reminder_id=f"{prefix}rb", user_id=user_a) is None

                # Partial update + explicit None clearing on nullable fields
                updated = await repo.update_reminder(
                    reminder_id=f"{prefix}r1",
                    user_id=user_a,
                    updates=UserReminderUpdate(
                        title="Rehearsal Updated",
                        venue=None,
                        metadata_json=None,
                    ),
                )
                assert updated is not None
                assert updated.title == "Rehearsal Updated"
                assert updated.venue is None
                assert updated.metadata_json is None
                # Omitted fields preserved
                assert updated.target_date == "2026-12-22"
                assert updated.target_time == "18:00"

                # Status transitions & reschedule
                completed = await repo.mark_completed(reminder_id=f"{prefix}r2", user_id=user_a)
                assert completed is not None and completed.status == "completed"

                rescheduled = await repo.reschedule_reminder(
                    reminder_id=f"{prefix}r2",
                    user_id=user_a,
                    new_date="2026-12-25",
                    new_time="20:30",
                )
                assert rescheduled is not None
                assert rescheduled.status == "pending"
                assert rescheduled.target_date == "2026-12-25"
                assert rescheduled.target_time == "20:30"

                cancelled = await repo.update_status(
                    reminder_id=f"{prefix}r1",
                    user_id=user_a,
                    status="cancelled",
                )
                assert cancelled is not None and cancelled.status == "cancelled"

                active_only = await repo.list_for_user(
                    user_id=user_a,
                    include_cancelled=False,
                    target_date_from="2026-12-24",
                )
                assert [r.id for r in active_only] == [f"{prefix}r2"]
                await session.commit()

            async with session_factory() as session:
                repo = UserRemindersRepository(session)
                # FK enforcement
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_reminder(
                        user_id=f"{prefix}ghost",
                        title="FK Fail",
                        target_date="2026-12-20",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_dedup_rollback_and_commit_visibility() -> None:
    url = _require_live_url()
    prefix = f"usr_15c2_b_{uuid.uuid4().hex[:8]}_"
    user_id = f"{prefix}u"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_id)
                await session.commit()

            # 1. Concurrent create with same dedup_key
            barrier = asyncio.Event()
            shared_dk = f"{prefix}shared_dk"

            async def _worker(idx: int) -> bool:
                async with session_factory() as session:
                    repo = UserRemindersRepository(session)
                    await barrier.wait()
                    rec = await repo.create_reminder(
                        reminder_id=f"{prefix}conc_{idx}",
                        user_id=user_id,
                        title="Concurrent Reminder",
                        target_date="2026-12-28",
                        dedup_key=shared_dk,
                        on_conflict_ignore=True,
                    )
                    await session.commit()
                    return rec is not None

            t1 = asyncio.create_task(_worker(1))
            t2 = asyncio.create_task(_worker(2))
            await asyncio.sleep(0.02)
            barrier.set()
            outcomes = await asyncio.gather(t1, t2)
            assert sorted(outcomes) == [False, True]

            # 2. Rollback reverts reminder creation
            async with session_factory() as session:
                repo = UserRemindersRepository(session)
                await repo.create_reminder(
                    reminder_id=f"{prefix}rb",
                    user_id=user_id,
                    title="Rolled Back",
                    target_date="2026-12-29",
                )
                await session.rollback()

            async with session_factory() as session:
                repo = UserRemindersRepository(session)
                assert await repo.get_by_id(f"{prefix}rb") is None

            # 3. Caller-controlled commit visibility
            async with session_factory() as writer_session:
                writer_repo = UserRemindersRepository(writer_session)
                await writer_repo.create_reminder(
                    reminder_id=f"{prefix}vis",
                    user_id=user_id,
                    title="Visible After Commit",
                    target_date="2026-12-30",
                )
                async with session_factory() as reader_session:
                    reader_repo = UserRemindersRepository(reader_session)
                    assert await reader_repo.get_by_id(f"{prefix}vis") is None
                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = UserRemindersRepository(reader_session)
                assert await reader_repo.get_by_id(f"{prefix}vis") is not None
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
