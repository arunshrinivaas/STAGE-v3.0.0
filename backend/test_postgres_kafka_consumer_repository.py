"""Unit and live PostgreSQL integration tests for KafkaConsumerRepository (Task 13C2)."""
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
    KafkaConsumerRepository,
    ProcessedEventRecord,
    RecordProcessedResult,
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


def _sample_processed_row(
    consumer_group: str = "stage-notifications",
    event_id: str = "evt_13c2_1",
) -> dict[str, Any]:
    return {
        "consumer_group": consumer_group,
        "event_id": event_id,
        "processed_at": datetime.now(timezone.utc),
    }


def test_kafka_consumer_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_processed_row()])
        repo = KafkaConsumerRepository(session)

        assert await repo.is_event_processed(
            consumer_group="stage-notifications",
            event_id="evt_13c2_1",
        ) is True

        res = await repo.record_event_processed(
            consumer_group="stage-notifications",
            event_id="evt_13c2_1",
        )
        assert isinstance(res, RecordProcessedResult)
        assert res.inserted is True
        assert isinstance(res.record, ProcessedEventRecord)

        await repo.get_processed_event(
            consumer_group="stage-notifications",
            event_id="evt_13c2_1",
        )
        await repo.list_processed_events(consumer_group="stage-notifications", limit=10)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_kafka_consumer_repository_exception_translation() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError("INSERT", {}, Exception("pk_processed_events"))
        dup_repo = KafkaConsumerRepository(dup_session)

        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.record_event_processed(
                consumer_group="stage-notifications",
                event_id="evt_dup",
                on_conflict_ignore=False,
            )
        assert dup_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("connection dropped")
        err_repo = KafkaConsumerRepository(err_session)

        with pytest.raises(RepositoryQueryError) as query_exc:
            await err_repo.is_event_processed(
                consumer_group="stage-notifications",
                event_id="evt_err",
            )
        assert query_exc.value.__cause__ is not None

        with pytest.raises(RepositoryQueryError):
            await err_repo.record_event_processed(
                consumer_group="stage-notifications",
                event_id="evt_err",
            )

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _cleanup_processed(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM processed_events WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_insert_duplicate_detection_and_uniqueness_enforcement() -> None:
    url = _require_live_url()
    prefix = f"evt_13c2_a_{uuid.uuid4().hex[:8]}_"
    event_id = f"{prefix}1"
    group = "stage-notifications"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                assert await repo.is_event_processed(consumer_group=group, event_id=event_id) is False

                first = await repo.record_event_processed(consumer_group=group, event_id=event_id)
                assert first.inserted is True
                assert first.record is not None
                assert first.record.consumer_group == group
                assert first.record.event_id == event_id
                await session.commit()

            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                assert await repo.is_event_processed(consumer_group=group, event_id=event_id) is True

                fetched = await repo.get_processed_event(consumer_group=group, event_id=event_id)
                assert fetched is not None
                assert fetched.event_id == event_id

                dup_ignored = await repo.record_event_processed(
                    consumer_group=group,
                    event_id=event_id,
                    on_conflict_ignore=True,
                )
                assert dup_ignored.inserted is False
                assert dup_ignored.record is None

                with pytest.raises(DuplicateEntityError):
                    await repo.record_event_processed(
                        consumer_group=group,
                        event_id=event_id,
                        on_conflict_ignore=False,
                    )
                await session.rollback()
        finally:
            await _cleanup_processed(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_independent_consumer_groups_for_same_event() -> None:
    url = _require_live_url()
    prefix = f"evt_13c2_b_{uuid.uuid4().hex[:8]}_"
    event_id = f"{prefix}shared"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                r1 = await repo.record_event_processed(
                    consumer_group="stage-notifications",
                    event_id=event_id,
                )
                r2 = await repo.record_event_processed(
                    consumer_group="stage-analytics",
                    event_id=event_id,
                )
                assert r1.inserted is True
                assert r2.inserted is True
                await session.commit()

            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                rows = await repo.list_processed_events(event_id=event_id, limit=10)
                groups = sorted(row.consumer_group for row in rows)
                assert groups == ["stage-analytics", "stage-notifications"]
        finally:
            await _cleanup_processed(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_duplicate_insertion_idempotency() -> None:
    url = _require_live_url()
    prefix = f"evt_13c2_c_{uuid.uuid4().hex[:8]}_"
    event_id = f"{prefix}race"
    group = "stage-analytics"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            barrier = asyncio.Event()

            async def _worker(delay: float) -> bool:
                async with session_factory() as session:
                    repo = KafkaConsumerRepository(session)
                    await barrier.wait()
                    if delay:
                        await asyncio.sleep(delay)
                    result = await repo.record_event_processed(
                        consumer_group=group,
                        event_id=event_id,
                        on_conflict_ignore=True,
                    )
                    await session.commit()
                    return result.inserted

            task1 = asyncio.create_task(_worker(0.0))
            task2 = asyncio.create_task(_worker(0.0))
            await asyncio.sleep(0.02)
            barrier.set()
            outcomes = await asyncio.gather(task1, task2)
            assert sorted(outcomes) == [False, True]

            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                rows = await repo.list_processed_events(consumer_group=group, event_id=event_id)
                assert len(rows) == 1
        finally:
            await _cleanup_processed(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_transaction_rollback_and_caller_commit_visibility() -> None:
    url = _require_live_url()
    prefix = f"evt_13c2_d_{uuid.uuid4().hex[:8]}_"
    rb_event = f"{prefix}rollback"
    commit_event = f"{prefix}commit"
    group = "stage-notifications"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # Failed transaction rolled back: must not record processed event.
            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                res = await repo.record_event_processed(consumer_group=group, event_id=rb_event)
                assert res.inserted is True
                await session.rollback()

            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                assert await repo.is_event_processed(consumer_group=group, event_id=rb_event) is False

            # Caller-controlled commit: invisible to other sessions until committed.
            async with session_factory() as writer_session:
                writer_repo = KafkaConsumerRepository(writer_session)
                await writer_repo.record_event_processed(consumer_group=group, event_id=commit_event)

                async with session_factory() as reader_session:
                    reader_repo = KafkaConsumerRepository(reader_session)
                    assert await reader_repo.is_event_processed(
                        consumer_group=group,
                        event_id=commit_event,
                    ) is False

                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = KafkaConsumerRepository(reader_session)
                assert await reader_repo.is_event_processed(
                    consumer_group=group,
                    event_id=commit_event,
                ) is True
                assert await reader_repo.count_processed_events(consumer_group=group) >= 1
        finally:
            await _cleanup_processed(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_consumer_idempotency_semantics_compatibility() -> None:
    """Mirror process_notification_event / process_analytics_event check-then-record flow."""
    url = _require_live_url()
    prefix = f"evt_13c2_e_{uuid.uuid4().hex[:8]}_"
    event_id = f"{prefix}flow"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        side_effects: list[str] = []

        async def _simulate_consume(consumer_group: str) -> str:
            async with session_factory() as session:
                repo = KafkaConsumerRepository(session)
                if await repo.is_event_processed(consumer_group=consumer_group, event_id=event_id):
                    return "skipped_duplicate"
                side_effects.append(f"{consumer_group}:{event_id}")
                recorded = await repo.record_event_processed(
                    consumer_group=consumer_group,
                    event_id=event_id,
                )
                assert recorded.inserted is True
                await session.commit()
                return "processed"

        try:
            assert await _simulate_consume("stage-notifications") == "processed"
            assert await _simulate_consume("stage-notifications") == "skipped_duplicate"
            assert await _simulate_consume("stage-analytics") == "processed"
            assert side_effects == [
                f"stage-notifications:{event_id}",
                f"stage-analytics:{event_id}",
            ]
        finally:
            await _cleanup_processed(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
