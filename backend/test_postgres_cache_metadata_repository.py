"""Unit and live PostgreSQL integration tests for CacheMetadataRepository (Task 13C4)."""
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
    CacheMetadataRecord,
    CacheMetadataRepository,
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


def _sample_cache_row(namespace: str = "venues", generation: int = 1) -> dict[str, Any]:
    return {
        "namespace": namespace,
        "generation": generation,
        "updated_at": datetime.now(timezone.utc),
    }


def test_cache_metadata_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_cache_row(generation=2)])
        repo = CacheMetadataRepository(session)

        rec = await repo.get_metadata(namespace="venues")
        assert isinstance(rec, CacheMetadataRecord)
        assert rec.generation == 2

        init_rec = await repo.ensure_initialized(namespace="venues")
        assert init_rec.generation == 2

        inc_rec = await repo.increment_generation(namespace="venues")
        assert inc_rec.generation == 2

        await repo.list_metadata(limit=10)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_cache_metadata_repository_exception_translation() -> None:
    async def _run() -> None:
        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("connection error")
        err_repo = CacheMetadataRepository(err_session)

        with pytest.raises(RepositoryQueryError) as query_exc:
            await err_repo.get_metadata(namespace="venues")
        assert query_exc.value.__cause__ is not None

        with pytest.raises(RepositoryQueryError):
            await err_repo.increment_generation(namespace="venues")

        fk_session = AsyncMock(spec=AsyncSession)
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, Exception("constraint"))
        fk_repo = CacheMetadataRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as int_exc:
            await fk_repo.ensure_initialized(namespace="venues")
        assert int_exc.value.__cause__ is not None

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _cleanup_namespaces(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM platform_cache_metadata WHERE namespace LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_retrieval_initialization_and_venue_semantics_compatibility() -> None:
    url = _require_live_url()
    prefix = f"ns_13c4_a_{uuid.uuid4().hex[:8]}_"
    ns = f"{prefix}venues"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                assert await repo.get_metadata(namespace=ns) is None

                # Matches venue_cache.get_durable_generation: initializes to 1
                gen1 = await repo.get_generation(namespace=ns)
                assert gen1 == 1
                await session.commit()

            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                # ensure_initialized is idempotent and does not reset generation
                inc1 = await repo.increment_generation(namespace=ns)
                assert inc1.generation == 2
                kept = await repo.ensure_initialized(namespace=ns, initial_generation=1)
                assert kept.generation == 2

                inc2 = await repo.increment_generation(namespace=ns)
                assert inc2.generation == 3
                await session.commit()

            # Direct increment on a fresh namespace starts at 2 (matching _do_increment_generation)
            fresh_ns = f"{prefix}fresh"
            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                fresh_inc = await repo.increment_generation(namespace=fresh_ns)
                assert fresh_inc.generation == 2
                await session.commit()
        finally:
            await _cleanup_namespaces(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_initialization_and_increments_no_lost_updates() -> None:
    url = _require_live_url()
    prefix = f"ns_13c4_b_{uuid.uuid4().hex[:8]}_"
    init_ns = f"{prefix}init"
    inc_ns = f"{prefix}inc"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 1. Concurrent initialization of same absent namespace
            barrier_init = asyncio.Event()

            async def _init_worker() -> int:
                async with session_factory() as session:
                    repo = CacheMetadataRepository(session)
                    await barrier_init.wait()
                    rec = await repo.ensure_initialized(namespace=init_ns, initial_generation=1)
                    await session.commit()
                    return rec.generation

            init_tasks = [asyncio.create_task(_init_worker()) for _ in range(6)]
            await asyncio.sleep(0.02)
            barrier_init.set()
            init_results = await asyncio.gather(*init_tasks)
            assert init_results == [1] * 6

            # 2. Concurrent increments without lost updates
            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                await repo.ensure_initialized(namespace=inc_ns, initial_generation=1)
                await session.commit()

            barrier_inc = asyncio.Event()

            async def _inc_worker() -> int:
                async with session_factory() as session:
                    repo = CacheMetadataRepository(session)
                    await barrier_inc.wait()
                    rec = await repo.increment_generation(namespace=inc_ns)
                    await session.commit()
                    return rec.generation

            workers = 10
            inc_tasks = [asyncio.create_task(_inc_worker()) for _ in range(workers)]
            await asyncio.sleep(0.02)
            barrier_inc.set()
            gens = await asyncio.gather(*inc_tasks)

            assert sorted(gens) == list(range(2, 2 + workers))

            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                final_gen = await repo.get_generation(namespace=inc_ns)
                assert final_gen == 1 + workers
        finally:
            await _cleanup_namespaces(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_rollback_caller_commit_visibility_and_namespace_isolation() -> None:
    url = _require_live_url()
    prefix = f"ns_13c4_c_{uuid.uuid4().hex[:8]}_"
    ns_a = f"{prefix}a"
    ns_b = f"{prefix}b"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                await repo.ensure_initialized(namespace=ns_a, initial_generation=1)
                await repo.ensure_initialized(namespace=ns_b, initial_generation=1)
                await session.commit()

            # Rollback reverts generation increment
            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                bumped = await repo.increment_generation(namespace=ns_a)
                assert bumped.generation == 2
                await session.rollback()

            async with session_factory() as session:
                repo = CacheMetadataRepository(session)
                assert await repo.get_generation(namespace=ns_a) == 1

            # Caller commit visibility & namespace isolation
            async with session_factory() as writer_session:
                writer_repo = CacheMetadataRepository(writer_session)
                updated = await writer_repo.increment_generation(namespace=ns_a)
                assert updated.generation == 2

                async with session_factory() as reader_session:
                    reader_repo = CacheMetadataRepository(reader_session)
                    assert await reader_repo.get_generation(namespace=ns_a) == 1

                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = CacheMetadataRepository(reader_session)
                assert await reader_repo.get_generation(namespace=ns_a) == 2
                assert await reader_repo.get_generation(namespace=ns_b) == 1
                listed = await reader_repo.list_metadata(limit=100)
                our_ns = [r.namespace for r in listed if r.namespace.startswith(prefix)]
                assert our_ns == [ns_a, ns_b]
        finally:
            await _cleanup_namespaces(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
