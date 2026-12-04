"""Unit and live PostgreSQL integration tests for PerformerProfilesRepository (Task 15C3)."""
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
    PerformerProfileRecord,
    PerformerProfilesRepository,
    PerformerProfileUpdate,
    RepositoryIntegrityError,
    RepositoryQueryError,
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


def _sample_profile_row(profile_id: str = "perf-15c3-1", user_id: str = "usr_1") -> dict[str, Any]:
    return {
        "id": profile_id,
        "user_id": user_id,
        "name": "Aria Sen",
        "handle": "@ariasen",
        "avatar_url": "https://example.test/a.png",
        "bio": "Indie vocalist",
        "art_form": "Music",
        "sub_genre": "Contemporary Fusion",
        "verified": True,
        "created_at": datetime.now(timezone.utc),
    }


def test_performer_profiles_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_profile_row()])
        repo = PerformerProfilesRepository(session)

        created = await repo.create_profile(
            name="Aria Sen",
            handle="@ariasen",
            art_form="Music",
            user_id="usr_1",
            profile_id="perf-15c3-1",
        )
        assert isinstance(created, PerformerProfileRecord)
        await repo.get_by_user_id("usr_1")
        await repo.list_profiles(art_form="Music", limit=10)
        await repo.update_profile(
            profile_id="perf-15c3-1",
            user_id="usr_1",
            updates=PerformerProfileUpdate(bio="Updated bio"),
        )

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_performer_profiles_repository_exception_translation() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = PerformerProfilesRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_profile(
                name="Aria",
                handle="@dup",
                art_form="Music",
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = PerformerProfilesRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_profile(
                name="Aria",
                handle="@fk",
                art_form="Music",
                user_id="missing_user",
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = PerformerProfilesRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("perf-any")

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
            text("DELETE FROM performer_profiles WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_crud_uniqueness_isolation_filters_and_partial_updates() -> None:
    url = _require_live_url()
    prefix = f"perf_15c3_a_{uuid.uuid4().hex[:8]}_"
    user_a = f"{prefix}ua"
    user_b = f"{prefix}ub"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_a)
                await _seed_user(session, user_b)
                await session.commit()

            async with session_factory() as session:
                repo = PerformerProfilesRepository(session)
                p1 = await repo.create_profile(
                    profile_id=f"{prefix}1",
                    user_id=user_a,
                    name="Kabir Rao",
                    handle=f"@{prefix}kabir",
                    art_form="Music",
                    sub_genre="Classical",
                    bio="Sitarist",
                    avatar_url="https://example.test/k.png",
                )
                assert p1 is not None
                assert p1.verified is True

                await asyncio.sleep(0.01)
                p2 = await repo.create_profile(
                    profile_id=f"{prefix}2",
                    user_id=user_b,
                    name="Meera Nair",
                    handle=f"@{prefix}meera",
                    art_form="Dance",
                    verified=False,
                )
                assert p2 is not None
                assert p2.verified is False
                await session.commit()

            async with session_factory() as session:
                repo = PerformerProfilesRepository(session)
                assert (await repo.get_by_id(f"{prefix}1")) is not None
                assert (await repo.get_by_user_id(user_a)).id == f"{prefix}1"  # type: ignore[union-attr]
                assert (await repo.get_by_handle(f"@{prefix}meera")).id == f"{prefix}2"  # type: ignore[union-attr]

                # Duplicate handle raises DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.create_profile(
                        profile_id=f"{prefix}dup",
                        user_id=user_b,
                        name="Clone",
                        handle=f"@{prefix}kabir",
                        art_form="Music",
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = PerformerProfilesRepository(session)
                # User isolation: user_b cannot update user_a's profile
                assert await repo.update_profile(
                    profile_id=f"{prefix}1",
                    user_id=user_b,
                    updates=PerformerProfileUpdate(bio="Hijack"),
                ) is None

                # Partial update + explicit None clearing
                updated = await repo.update_profile(
                    profile_id=f"{prefix}1",
                    user_id=user_a,
                    updates=PerformerProfileUpdate(
                        bio="Updated bio",
                        sub_genre=None,
                        avatar_url=None,
                    ),
                )
                assert updated is not None
                assert updated.bio == "Updated bio"
                assert updated.sub_genre is None
                assert updated.avatar_url is None
                assert updated.name == "Kabir Rao"

                # Listing, filtering, search, pagination
                dance_only = await repo.list_profiles(art_form="Dance", verified=False, limit=50)
                assert any(p.id == f"{prefix}2" for p in dance_only)
                assert all(p.art_form == "Dance" and p.verified is False for p in dance_only)

                searched = await repo.list_profiles(search=f"{prefix}kabir", limit=10)
                assert [p.id for p in searched] == [f"{prefix}1"]

                # FK enforcement
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_profile(
                        profile_id=f"{prefix}badfk",
                        user_id=f"{prefix}ghost",
                        name="Ghost",
                        handle=f"@{prefix}ghost",
                        art_form="Theatre",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_handle_creation_rollback_and_commit_visibility() -> None:
    url = _require_live_url()
    prefix = f"perf_15c3_b_{uuid.uuid4().hex[:8]}_"
    user_id = f"{prefix}u"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_id)
                await session.commit()

            # 1. Concurrent creation with same handle (on_conflict_ignore=True)
            barrier = asyncio.Event()
            shared_handle = f"@{prefix}race"

            async def _worker(idx: int) -> bool:
                async with session_factory() as session:
                    repo = PerformerProfilesRepository(session)
                    await barrier.wait()
                    rec = await repo.create_profile(
                        profile_id=f"{prefix}conc_{idx}",
                        user_id=user_id,
                        name=f"Artist {idx}",
                        handle=shared_handle,
                        art_form="Music",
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

            # 2. Rollback reverts profile creation
            async with session_factory() as session:
                repo = PerformerProfilesRepository(session)
                await repo.create_profile(
                    profile_id=f"{prefix}rb",
                    user_id=user_id,
                    name="Rolled Back",
                    handle=f"@{prefix}rb",
                    art_form="Theatre",
                )
                await session.rollback()

            async with session_factory() as session:
                repo = PerformerProfilesRepository(session)
                assert await repo.get_by_id(f"{prefix}rb") is None

            # 3. Caller-controlled commit visibility
            async with session_factory() as writer_session:
                writer_repo = PerformerProfilesRepository(writer_session)
                await writer_repo.create_profile(
                    profile_id=f"{prefix}vis",
                    user_id=user_id,
                    name="Visible",
                    handle=f"@{prefix}vis",
                    art_form="Spoken Word",
                )
                async with session_factory() as reader_session:
                    reader_repo = PerformerProfilesRepository(reader_session)
                    assert await reader_repo.get_by_id(f"{prefix}vis") is None
                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = PerformerProfilesRepository(reader_session)
                assert await reader_repo.get_by_id(f"{prefix}vis") is not None
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
