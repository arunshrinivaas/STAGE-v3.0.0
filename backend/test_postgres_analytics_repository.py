"""Unit and live PostgreSQL integration tests for AnalyticsRepository (Task 14B1)."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.repositories import (
    AnalyticsRepository,
    AnalyticsSummaryRecord,
    DuplicateEntityError,
    EventAnalyticsRecord,
    KafkaConsumerRepository,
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


def _sample_analytics_row(event_id: str = "evt_14b1_1") -> dict[str, Any]:
    return {
        "id": 1,
        "event_id": event_id,
        "event_type": "booking.created",
        "aggregate_type": "booking",
        "aggregate_id": "bk_1",
        "payload": {"amount": 1500, "tags": ["vip", "early"]},
        "recorded_at": datetime.now(timezone.utc),
    }


def test_analytics_repository_does_not_commit_or_rollback_and_is_append_only() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_analytics_row()])
        repo = AnalyticsRepository(session)

        assert not hasattr(repo, "delete_event")
        assert not hasattr(repo, "update_event")

        rec = await repo.record_event(
            event_id="evt_14b1_1",
            event_type="booking.created",
            aggregate_type="booking",
            aggregate_id="bk_1",
            payload={"amount": 1500},
        )
        assert isinstance(rec, EventAnalyticsRecord)
        await repo.get_by_event_id("evt_14b1_1")
        await repo.list_events(event_type="booking.created", limit=10)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_analytics_repository_exception_translation() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError("INSERT", {}, Exception("idx_event_analytics_event_id"))
        dup_repo = AnalyticsRepository(dup_session)

        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.record_event(
                event_id="evt_dup",
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id="bk_1",
                payload={"ok": True},
                on_conflict_ignore=False,
            )
        assert dup_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("connection lost")
        err_repo = AnalyticsRepository(err_session)

        with pytest.raises(RepositoryQueryError) as query_exc:
            await err_repo.get_by_event_id("evt_any")
        assert query_exc.value.__cause__ is not None

        with pytest.raises(RepositoryQueryError):
            await err_repo.record_event(
                event_id="evt_any",
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id="bk_1",
                payload={},
            )

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _cleanup_prefix(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM processed_events WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM event_analytics WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_insert_jsonb_duplicate_filtering_and_summary() -> None:
    url = _require_live_url()
    prefix = f"evt_14b1_a_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        start_ts = datetime.now(timezone.utc) - timedelta(seconds=2)
        try:
            async with session_factory() as session:
                repo = AnalyticsRepository(session)
                r1 = await repo.record_event(
                    event_id=f"{prefix}1",
                    event_type=f"{prefix}booking.created",
                    aggregate_type="booking",
                    aggregate_id=f"{prefix}agg_1",
                    payload={"tickets": 2, "meta": {"tier": "gold"}, "flags": [1, 2]},
                )
                assert r1 is not None
                assert r1.payload == {"tickets": 2, "meta": {"tier": "gold"}, "flags": [1, 2]}

                # Duplicate event_id suppressed cleanly when on_conflict_ignore=True
                dup = await repo.record_event(
                    event_id=f"{prefix}1",
                    event_type=f"{prefix}booking.created",
                    aggregate_type="booking",
                    aggregate_id=f"{prefix}agg_1",
                    payload={"tickets": 999},
                    on_conflict_ignore=True,
                )
                assert dup is None

                await asyncio.sleep(0.01)
                await repo.record_event(
                    event_id=f"{prefix}2",
                    event_type=f"{prefix}cause.backed",
                    aggregate_type="cause",
                    aggregate_id=f"{prefix}agg_2",
                    payload={"pledge": 500},
                )
                await session.commit()

            async with session_factory() as session:
                repo = AnalyticsRepository(session)
                # Original payload preserved (append-only)
                fetched = await repo.get_by_event_id(f"{prefix}1")
                assert fetched is not None
                assert fetched.payload["tickets"] == 2

                # Duplicate with on_conflict_ignore=False raises DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.record_event(
                        event_id=f"{prefix}1",
                        event_type=f"{prefix}booking.created",
                        aggregate_type="booking",
                        aggregate_id=f"{prefix}agg_1",
                        payload={"tickets": 3},
                        on_conflict_ignore=False,
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = AnalyticsRepository(session)
                listed = await repo.list_events(
                    recorded_after=start_ts,
                    limit=50,
                )
                ours = [e for e in listed if e.event_id.startswith(prefix)]
                assert [e.event_id for e in ours] == [f"{prefix}2", f"{prefix}1"]

                filtered = await repo.list_events(
                    event_type=f"{prefix}booking.created",
                    aggregate_type="booking",
                    aggregate_id=f"{prefix}agg_1",
                    limit=10,
                )
                assert [e.event_id for e in filtered] == [f"{prefix}1"]

                summary = await repo.get_summary(event_type=f"{prefix}booking.created")
                assert isinstance(summary, AnalyticsSummaryRecord)
                assert summary.total_events == 1
                assert summary.unique_aggregates == 1
                assert summary.events_by_type == {f"{prefix}booking.created": 1}
                assert summary.events_by_aggregate_type == {"booking": 1}
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_transaction_atomicity_with_kafka_consumer_repository() -> None:
    url = _require_live_url()
    prefix = f"evt_14b1_b_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 1. Rollback reverses both event_analytics and processed_events
            async with session_factory() as session:
                analytics_repo = AnalyticsRepository(session)
                consumer_repo = KafkaConsumerRepository(session)

                await analytics_repo.record_event(
                    event_id=f"{prefix}rb",
                    event_type="venue.created",
                    aggregate_type="venue",
                    aggregate_id="ven_1",
                    payload={"city": "Bengaluru"},
                )
                await consumer_repo.record_event_processed(
                    consumer_group="stage-analytics",
                    event_id=f"{prefix}rb",
                )
                await session.rollback()

            async with session_factory() as session:
                analytics_repo = AnalyticsRepository(session)
                consumer_repo = KafkaConsumerRepository(session)
                assert await analytics_repo.get_by_event_id(f"{prefix}rb") is None
                assert await consumer_repo.is_event_processed(
                    consumer_group="stage-analytics",
                    event_id=f"{prefix}rb",
                ) is False

            # 2. Commit persists both; uncommitted row invisible until caller commits
            async with session_factory() as writer_session:
                analytics_repo = AnalyticsRepository(writer_session)
                consumer_repo = KafkaConsumerRepository(writer_session)

                inserted = await analytics_repo.record_event(
                    event_id=f"{prefix}ok",
                    event_type="venue.created",
                    aggregate_type="venue",
                    aggregate_id="ven_2",
                    payload={"city": "Mumbai"},
                )
                assert inserted is not None
                processed = await consumer_repo.record_event_processed(
                    consumer_group="stage-analytics",
                    event_id=f"{prefix}ok",
                )
                assert processed.inserted is True

                async with session_factory() as reader_session:
                    r_analytics = AnalyticsRepository(reader_session)
                    assert await r_analytics.get_by_event_id(f"{prefix}ok") is None

                await writer_session.commit()

            async with session_factory() as reader_session:
                r_analytics = AnalyticsRepository(reader_session)
                r_consumer = KafkaConsumerRepository(reader_session)
                assert await r_analytics.get_by_event_id(f"{prefix}ok") is not None
                assert await r_consumer.is_event_processed(
                    consumer_group="stage-analytics",
                    event_id=f"{prefix}ok",
                ) is True
                # Independent consumer group still unprocessed
                assert await r_consumer.is_event_processed(
                    consumer_group="stage-notifications",
                    event_id=f"{prefix}ok",
                ) is False
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
