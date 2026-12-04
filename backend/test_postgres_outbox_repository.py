"""Unit and live PostgreSQL integration tests for OutboxRepository (Task 13C1)."""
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
    EntityNotFoundError,
    OutboxEventRecord,
    OutboxMetricsRecord,
    OutboxRedriveRecord,
    OutboxRepository,
    RepositoryQueryError,
)

LIVE_POSTGRES_TEST_URL = os.environ.get("LIVE_POSTGRES_TEST_URL")


def _make_mock_session_with_rows(rows: list[dict[str, Any]] | None = None) -> AsyncMock:
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    mappings = MagicMock()
    row_list = rows or []
    mappings.first.return_value = row_list[0] if row_list else None
    mappings.all.return_value = row_list
    result.mappings.return_value = mappings
    session.execute.return_value = result
    return session


def _sample_event_row(
    event_id: str = "evt_test_1",
    *,
    status: str = "pending",
    attempts: int = 0,
    published_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "event_id": event_id,
        "event_type": "order.created",
        "aggregate_type": "order",
        "aggregate_id": "ord_123",
        "payload": {"order_id": "ord_123", "amount_cents": 2500},
        "created_at": now,
        "published_at": published_at,
        "attempts": attempts,
        "last_error": None,
        "status": status,
        "claimed_by": None,
        "claimed_at": None,
        "claim_expires_at": None,
        "first_failed_at": None,
        "last_failed_at": None,
        "dead_lettered_at": None,
    }


def test_outbox_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session_with_rows([_sample_event_row()])
        repo = OutboxRepository(session)

        record = await repo.record_event(
            event_type="order.created",
            aggregate_type="order",
            aggregate_id="ord_123",
            payload={"order_id": "ord_123"},
            event_id="evt_test_1",
        )
        assert isinstance(record, OutboxEventRecord)

        await repo.claim_pending_batch(publisher_id="pub_1", limit=10)
        await repo.mark_published(event_id="evt_test_1", publisher_id="pub_1")
        await repo.record_failure(event_id="evt_test_1", error_message="boom")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_outbox_repository_propagates_integrity_error_as_duplicate() -> None:
    async def _run() -> None:
        session = AsyncMock(spec=AsyncSession)
        session.execute.side_effect = IntegrityError("INSERT", {}, Exception("duplicate key"))
        repo = OutboxRepository(session)

        with pytest.raises(DuplicateEntityError) as exc_info:
            await repo.record_event(
                event_type="order.created",
                aggregate_type="order",
                aggregate_id="ord_123",
                payload={"ok": True},
                event_id="evt_dup",
            )
        assert exc_info.value.__cause__ is not None

    asyncio.run(_run())


def test_outbox_repository_propagates_sqlalchemy_error_as_query_error() -> None:
    async def _run() -> None:
        session = AsyncMock(spec=AsyncSession)
        session.execute.side_effect = SQLAlchemyError("db connection lost")
        repo = OutboxRepository(session)

        with pytest.raises(RepositoryQueryError):
            await repo.get_by_id("evt_any")

    asyncio.run(_run())


def test_redrive_event_missing_and_already_published_guards() -> None:
    async def _run() -> None:
        missing_session = _make_mock_session_with_rows([])
        missing_repo = OutboxRepository(missing_session)
        with pytest.raises(EntityNotFoundError):
            await missing_repo.redrive_event(event_id="evt_missing", redriven_by="admin_1")

        published_session = _make_mock_session_with_rows(
            [_sample_event_row("evt_pub", status="published", published_at=datetime.now(timezone.utc))]
        )
        published_repo = OutboxRepository(published_session)
        with pytest.raises(ValueError, match="already published"):
            await published_repo.redrive_event(event_id="evt_pub", redriven_by="admin_1")

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _cleanup_events(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM event_outbox WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_record_event_get_by_id_list_events_and_duplicate() -> None:
    url = _require_live_url()
    prefix = f"evt_13c1_a_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = OutboxRepository(session)
                created = await repo.record_event(
                    event_id=f"{prefix}1",
                    event_type="ticket.purchased",
                    aggregate_type="ticket_order",
                    aggregate_id=f"agg_{prefix}1",
                    payload={"quantity": 2, "currency": "INR"},
                )
                await session.commit()

            assert created.event_id == f"{prefix}1"
            assert created.status == "pending"
            assert created.attempts == 0
            assert created.payload == {"quantity": 2, "currency": "INR"}

            async with session_factory() as session:
                repo = OutboxRepository(session)
                fetched = await repo.get_by_id(f"{prefix}1")
                assert fetched is not None
                assert fetched.event_id == f"{prefix}1"
                assert fetched.payload["quantity"] == 2

                listed = await repo.list_events(
                    aggregate_type="ticket_order",
                    aggregate_id=f"agg_{prefix}1",
                    status="pending",
                )
                assert [item.event_id for item in listed] == [f"{prefix}1"]

                with pytest.raises(DuplicateEntityError):
                    await repo.record_event(
                        event_id=f"{prefix}1",
                        event_type="ticket.purchased",
                        aggregate_type="ticket_order",
                        aggregate_id=f"agg_{prefix}1",
                        payload={"quantity": 2},
                    )
                await session.rollback()
        finally:
            await _cleanup_events(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_pending_and_claim_batch_lifecycle() -> None:
    url = _require_live_url()
    prefix = f"evt_13c1_b_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = OutboxRepository(session)
                for idx in range(3):
                    await repo.record_event(
                        event_id=f"{prefix}{idx}",
                        event_type="settlement.queued",
                        aggregate_type="settlement",
                        aggregate_id=f"set_{prefix}{idx}",
                        payload={"seq": idx},
                    )
                await session.commit()

            async with session_factory() as session:
                repo = OutboxRepository(session)
                pending = await repo.get_pending_events(limit=50)
                our_pending = [e for e in pending if e.event_id.startswith(prefix)]
                assert len(our_pending) == 3

                claimed = await repo.claim_pending_batch(
                    publisher_id="pub-worker-1",
                    limit=50,
                    claim_timeout_seconds=60,
                )
                our_claimed = [e for e in claimed if e.event_id.startswith(prefix)]
                assert len(our_claimed) == 3
                assert all(e.status == "claimed" and e.claimed_by == "pub-worker-1" for e in our_claimed)
                await session.commit()

            async with session_factory() as session:
                repo = OutboxRepository(session)
                second_claim = await repo.claim_pending_batch(
                    publisher_id="pub-worker-2",
                    limit=50,
                    claim_timeout_seconds=60,
                )
                assert [e for e in second_claim if e.event_id.startswith(prefix)] == []
        finally:
            await _cleanup_events(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_claim_skip_locked_two_workers() -> None:
    url = _require_live_url()
    prefix = f"evt_13c1_c_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = OutboxRepository(session)
                for idx in range(4):
                    await repo.record_event(
                        event_id=f"{prefix}{idx}",
                        event_type="concurrent.test",
                        aggregate_type="concurrent",
                        aggregate_id=f"agg_{prefix}{idx}",
                        payload={"idx": idx},
                    )
                await session.commit()

            async def _worker(worker_id: str) -> list[str]:
                async with session_factory() as session:
                    repo = OutboxRepository(session)
                    claimed = await repo.claim_pending_batch(
                        publisher_id=worker_id,
                        limit=2,
                        claim_timeout_seconds=60,
                    )
                    # Hold the row locks briefly so the second worker hits SKIP LOCKED.
                    await asyncio.sleep(0.1)
                    await session.commit()
                    return [item.event_id for item in claimed if item.event_id.startswith(prefix)]

            claimed_a, claimed_b = await asyncio.gather(_worker("worker-a"), _worker("worker-b"))
            set_a, set_b = set(claimed_a), set(claimed_b)
            assert set_a.isdisjoint(set_b)
            assert len(set_a) == 2
            assert len(set_b) == 2
            assert set_a | set_b == {f"{prefix}{i}" for i in range(4)}
        finally:
            await _cleanup_events(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_mark_published_failure_dead_letter_redrive_and_metrics() -> None:
    url = _require_live_url()
    prefix = f"evt_13c1_d_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            pub_id = f"{prefix}pub"
            dlq_id = f"{prefix}dlq"

            async with session_factory() as session:
                repo = OutboxRepository(session)
                await repo.record_event(
                    event_id=pub_id,
                    event_type="cause.backed",
                    aggregate_type="cause",
                    aggregate_id="cause_1",
                    payload={"pledge": 100},
                )
                await repo.record_event(
                    event_id=dlq_id,
                    event_type="cause.backed",
                    aggregate_type="cause",
                    aggregate_id="cause_2",
                    payload={"pledge": 200},
                )
                await session.commit()

            # Publish first event
            async with session_factory() as session:
                repo = OutboxRepository(session)
                await repo.claim_pending_batch(publisher_id="pub-1", limit=10)
                ok = await repo.mark_published(event_id=pub_id, publisher_id="pub-1")
                assert ok is True
                ok_again = await repo.mark_published(event_id=pub_id, publisher_id="pub-1")
                assert ok_again is False
                await session.commit()

            # Fail second event twice with max_attempts=2 -> dead_letter
            long_err = "E" * 600
            async with session_factory() as session:
                repo = OutboxRepository(session)
                failed_1 = await repo.record_failure(
                    event_id=dlq_id,
                    error_message=long_err,
                    max_attempts=2,
                    publisher_id="pub-1",
                )
                assert failed_1 is True
                after_first = await repo.get_by_id(dlq_id)
                assert after_first is not None
                assert after_first.status == "pending"
                assert after_first.attempts == 1
                assert after_first.last_error is not None
                assert len(after_first.last_error) == 500
                await session.commit()

            async with session_factory() as session:
                repo = OutboxRepository(session)
                await repo.claim_pending_batch(publisher_id="pub-2", limit=10)
                failed_2 = await repo.record_failure(
                    event_id=dlq_id,
                    error_message="broker timeout",
                    max_attempts=2,
                    publisher_id="pub-2",
                )
                assert failed_2 is True
                dlq_list = await repo.get_dead_letter_events(limit=50)
                assert any(item.event_id == dlq_id for item in dlq_list)
                metrics = await repo.get_metrics()
                assert isinstance(metrics, OutboxMetricsRecord)
                assert metrics.published_count >= 1
                assert metrics.dead_letter_count >= 1
                assert metrics.total_count >= 2
                await session.commit()

            # Redrive dead-letter event and verify audit history
            async with session_factory() as session:
                repo = OutboxRepository(session)
                redriven = await repo.redrive_event(
                    event_id=dlq_id,
                    redriven_by="ops_admin",
                    reason="Kafka broker recovered",
                )
                assert redriven.status == "pending"
                assert redriven.attempts == 0
                assert redriven.last_error is None
                assert redriven.dead_lettered_at is None

                history = await repo.get_redrive_history(event_id=dlq_id)
                assert len(history) == 1
                assert isinstance(history[0], OutboxRedriveRecord)
                assert history[0].redriven_by == "ops_admin"
                assert history[0].previous_attempts == 2
                assert history[0].previous_last_error == "broker timeout"
                assert history[0].reason == "Kafka broker recovered"
                await session.commit()
        finally:
            await _cleanup_events(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_transaction_rollback_leaves_no_row() -> None:
    url = _require_live_url()
    prefix = f"evt_13c1_e_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = OutboxRepository(session)
                await repo.record_event(
                    event_id=f"{prefix}rolled_back",
                    event_type="rollback.test",
                    aggregate_type="rollback",
                    aggregate_id="rb_1",
                    payload={"rolled_back": True},
                )
                await session.rollback()

            async with session_factory() as session:
                repo = OutboxRepository(session)
                assert await repo.get_by_id(f"{prefix}rolled_back") is None
        finally:
            await _cleanup_events(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
