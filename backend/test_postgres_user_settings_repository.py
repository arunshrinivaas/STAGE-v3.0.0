"""Unit and live PostgreSQL integration tests for UserSettingsRepository (Task 15C1)."""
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
    DEFAULT_RECOMMENDATION_CATEGORIES,
    RepositoryIntegrityError,
    RepositoryQueryError,
    UserSettingsRecord,
    UserSettingsRepository,
    UserSettingsUpdate,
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


def _sample_settings_row(user_id: str = "usr_15c1_1") -> dict[str, Any]:
    return {
        "user_id": user_id,
        "theme": "system",
        "layout_density": "comfortable",
        "email_notifications": True,
        "booking_confirmations": True,
        "request_status_updates": True,
        "cause_updates": True,
        "ai_recommendations": True,
        "proactive_ai_assistance": True,
        "ai_notification_preferences": "all",
        "preferred_recommendation_categories": list(DEFAULT_RECOMMENDATION_CATEGORIES),
        "calendar_sync_enabled": False,
        "calendar_provider": "download_ics",
        "reminder_advance_hours": 24,
        "updated_at": datetime.now(timezone.utc),
    }


def test_user_settings_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_settings_row()])
        repo = UserSettingsRepository(session)

        rec = await repo.get_or_create_defaults("usr_15c1_1")
        assert isinstance(rec, UserSettingsRecord)
        updated = await repo.update_settings("usr_15c1_1", UserSettingsUpdate(theme="dark"))
        assert isinstance(updated, UserSettingsRecord)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_user_settings_repository_exception_translation() -> None:
    async def _run() -> None:
        fk_session = _make_mock_session([])
        # First SELECT returns None, then INSERT raises IntegrityError (FK violation)
        select_result = MagicMock()
        select_mappings = MagicMock()
        select_mappings.first.return_value = None
        select_result.mappings.return_value = select_mappings
        fk_session.execute.side_effect = [
            select_result,
            IntegrityError("INSERT", {}, Exception("fk_user_settings_user_id")),
        ]
        fk_repo = UserSettingsRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.get_or_create_defaults("missing_user")
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("connection lost")
        err_repo = UserSettingsRepository(err_session)
        with pytest.raises(RepositoryQueryError) as query_exc:
            await err_repo.get_by_user_id("usr_any")
        assert query_exc.value.__cause__ is not None

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _seed_user(session: AsyncSession, user_id: str, role: str = "audience") -> None:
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


def test_live_retrieval_defaults_partial_updates_isolation_and_fk() -> None:
    url = _require_live_url()
    prefix = f"usr_15c1_a_{uuid.uuid4().hex[:8]}_"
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

            # 1. Retrieval & defaults
            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                assert await repo.get_by_user_id(user_a) is None

                defaults_a = await repo.get_or_create_defaults(user_a)
                assert defaults_a.theme == "system"
                assert defaults_a.layout_density == "comfortable"
                assert defaults_a.email_notifications is True
                assert defaults_a.calendar_sync_enabled is False
                assert defaults_a.calendar_provider == "download_ics"
                assert defaults_a.reminder_advance_hours == 24
                assert defaults_a.preferred_recommendation_categories == DEFAULT_RECOMMENDATION_CATEGORIES

                await repo.get_or_create_defaults(user_b)
                await session.commit()

            # 2. Partial updates preserve unspecified fields & isolate users
            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                u1 = await repo.update_settings(
                    user_a,
                    UserSettingsUpdate(theme="dark", calendar_sync_enabled=True),
                )
                assert u1.theme == "dark"
                assert u1.calendar_sync_enabled is True
                assert u1.layout_density == "comfortable"
                assert u1.preferred_recommendation_categories == DEFAULT_RECOMMENDATION_CATEGORIES

                u2 = await repo.update_settings(
                    user_a,
                    UserSettingsUpdate(
                        preferred_recommendation_categories=["Music", "Jazz"],
                        reminder_advance_hours=48,
                    ),
                )
                assert u2.theme == "dark"
                assert u2.calendar_sync_enabled is True
                assert u2.preferred_recommendation_categories == ["Music", "Jazz"]
                assert u2.reminder_advance_hours == 48
                await session.commit()

            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                b_rec = await repo.get_by_user_id(user_b)
                assert b_rec is not None
                assert b_rec.theme == "system"
                assert b_rec.calendar_sync_enabled is False

                # FK enforcement for non-existent user
                with pytest.raises(RepositoryIntegrityError):
                    await repo.get_or_create_defaults(f"{prefix}missing")
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_init_concurrent_partial_updates_rollback_and_commit() -> None:
    url = _require_live_url()
    prefix = f"usr_15c1_b_{uuid.uuid4().hex[:8]}_"
    user_id = f"{prefix}u"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_id)
                await session.commit()

            # 1. Concurrent initialization
            barrier_init = asyncio.Event()

            async def _init_worker() -> str:
                async with session_factory() as session:
                    repo = UserSettingsRepository(session)
                    await barrier_init.wait()
                    rec = await repo.get_or_create_defaults(user_id)
                    await session.commit()
                    return rec.theme

            init_tasks = [asyncio.create_task(_init_worker()) for _ in range(6)]
            await asyncio.sleep(0.02)
            barrier_init.set()
            assert await asyncio.gather(*init_tasks) == ["system"] * 6

            # 2. Concurrent partial updates on disjoint fields preserve both changes
            barrier_upd = asyncio.Event()

            async def _upd_worker(updates: UserSettingsUpdate) -> None:
                async with session_factory() as session:
                    repo = UserSettingsRepository(session)
                    await barrier_upd.wait()
                    await repo.update_settings(user_id, updates)
                    await session.commit()

            t1 = asyncio.create_task(_upd_worker(UserSettingsUpdate(theme="light")))
            t2 = asyncio.create_task(_upd_worker(UserSettingsUpdate(email_notifications=False)))
            await asyncio.sleep(0.02)
            barrier_upd.set()
            await asyncio.gather(t1, t2)

            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                after_concurrent = await repo.get_by_user_id(user_id)
                assert after_concurrent is not None
                assert after_concurrent.theme == "light"
                assert after_concurrent.email_notifications is False

            # 3. Rollback reverses settings update
            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                rb = await repo.update_settings(user_id, UserSettingsUpdate(theme="midnight"))
                assert rb.theme == "midnight"
                await session.rollback()

            async with session_factory() as session:
                repo = UserSettingsRepository(session)
                persisted = await repo.get_by_user_id(user_id)
                assert persisted is not None
                assert persisted.theme == "light"

            # 4. Caller-controlled commit visibility
            async with session_factory() as writer_session:
                writer_repo = UserSettingsRepository(writer_session)
                await writer_repo.update_settings(user_id, UserSettingsUpdate(layout_density="compact"))

                async with session_factory() as reader_session:
                    reader_repo = UserSettingsRepository(reader_session)
                    snap = await reader_repo.get_by_user_id(user_id)
                    assert snap is not None
                    assert snap.layout_density == "comfortable"

                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = UserSettingsRepository(reader_session)
                final = await reader_repo.get_by_user_id(user_id)
                assert final is not None
                assert final.layout_density == "compact"
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
