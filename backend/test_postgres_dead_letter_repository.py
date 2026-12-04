"""Unit and live PostgreSQL integration tests for DeadLetterRepository (Task 14B2)."""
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
    ConsumerDeadLetterRecord,
    DeadLetterRepository,
    DuplicateEntityError,
    EntityNotFoundError,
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


def _sample_dlq_row(failure_id: str = "cdl-test-1") -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": failure_id,
        "consumer_group": "stage-notifications",
        "event_id": "evt_dlq_1",
        "event_type": "booking.created",
        "aggregate_type": "booking",
        "aggregate_id": "bk_1",
        "failure_category": "missing_entity",
        "error_message": "Booking bk_1 not found",
        "payload": {"booking_id": "bk_1"},
        "attempts": 1,
        "first_seen_at": now,
        "last_seen_at": now,
        "status": "unresolved",
        "resolved_by": None,
        "resolved_at": None,
        "resolution_note": None,
    }


def test_dead_letter_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_dlq_row()])
        repo = DeadLetterRepository(session)

        rec = await repo.record_failure(
            consumer_group="stage-notifications",
            event_id="evt_dlq_1",
            failure_category="missing_entity",
            error_message="Booking bk_1 not found",
            payload={"booking_id": "bk_1"},
            failure_id="cdl-test-1",
        )
        assert isinstance(rec, ConsumerDeadLetterRecord)
        await repo.get_by_id("cdl-test-1")
        await repo.list_failures(consumer_group="stage-notifications")
        await repo.resolve_failure(failure_id="cdl-test-1", resolved_by="admin_1", action="resolved")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_dead_letter_repository_exception_translation_and_guards() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError("INSERT", {}, Exception("idx_consumer_dlq_event"))
        dup_repo = DeadLetterRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.record_failure(
                consumer_group="stage-notifications",
                event_id="evt_dup",
                failure_category="invalid_payload",
                error_message="bad json",
                upsert_on_conflict=False,
            )
        assert dup_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = DeadLetterRepository(err_session)
        with pytest.raises(RepositoryQueryError) as query_exc:
            await err_repo.get_by_id("cdl-any")
        assert query_exc.value.__cause__ is not None

        empty_repo = DeadLetterRepository(_make_mock_session([]))
        with pytest.raises(ValueError, match="Invalid resolution action"):
            await empty_repo.resolve_failure(
                failure_id="cdl-1",
                resolved_by="admin",
                action="invalid",  # type: ignore[arg-type]
            )
        with pytest.raises(EntityNotFoundError):
            await empty_repo.resolve_failure(
                failure_id="cdl-missing",
                resolved_by="admin",
                action="resolved",
            )

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _cleanup_prefix(session_factory: async_sessionmaker[AsyncSession], prefix: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM consumer_dead_letter_events WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_insert_upsert_isolation_listing_counts_and_resolution() -> None:
    url = _require_live_url()
    prefix = f"evt_14b2_a_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                # 1. Insert with JSONB payload
                rec1 = await repo.record_failure(
                    consumer_group="stage-notifications",
                    event_id=f"{prefix}1",
                    failure_category="missing_entity",
                    error_message="Venue not found",
                    event_type="venue.updated",
                    aggregate_type="venue",
                    aggregate_id="ven_1",
                    payload={"venue_id": "ven_1", "nested": {"ok": False}},
                )
                assert rec1.attempts == 1
                assert rec1.status == "unresolved"
                assert rec1.payload == {"venue_id": "ven_1", "nested": {"ok": False}}

                # 2. Upsert increments attempts, updates error_message, preserves payload when None
                rec1_up = await repo.record_failure(
                    consumer_group="stage-notifications",
                    event_id=f"{prefix}1",
                    failure_category="missing_entity",
                    error_message="Venue still not found",
                    payload=None,
                    upsert_on_conflict=True,
                )
                assert rec1_up.id == rec1.id
                assert rec1_up.attempts == 2
                assert rec1_up.error_message == "Venue still not found"
                assert rec1_up.payload == {"venue_id": "ven_1", "nested": {"ok": False}}

                # 3. Consumer group isolation (same event_id + category, different group)
                rec_other_group = await repo.record_failure(
                    consumer_group="stage-analytics",
                    event_id=f"{prefix}1",
                    failure_category="missing_entity",
                    error_message="Analytics error",
                )
                assert rec_other_group.id != rec1.id

                # 4. Failure category isolation (same group + event_id, different category)
                rec_other_cat = await repo.record_failure(
                    consumer_group="stage-notifications",
                    event_id=f"{prefix}1",
                    failure_category="invalid_payload",
                    error_message="Bad payload",
                )
                assert rec_other_cat.id != rec1.id
                await session.commit()

            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                # Strict insert violates unique key (consumer_group, event_id, failure_category)
                with pytest.raises(DuplicateEntityError):
                    await repo.record_failure(
                        consumer_group="stage-notifications",
                        event_id=f"{prefix}1",
                        failure_category="missing_entity",
                        error_message="Duplicate strict",
                        upsert_on_conflict=False,
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                by_id = await repo.get_by_id(rec1.id)
                by_key = await repo.get_by_key(
                    consumer_group="stage-notifications",
                    event_id=f"{prefix}1",
                    failure_category="missing_entity",
                )
                assert by_id is not None and by_key is not None
                assert by_id.id == by_key.id

                unresolved_before = await repo.count_failures(
                    consumer_group="stage-notifications",
                    status="unresolved",
                )
                assert unresolved_before >= 2

                listed = await repo.list_failures(
                    event_id=f"{prefix}1",
                    status="unresolved",
                    limit=20,
                )
                assert len(listed) == 3

                resolved = await repo.resolve_failure(
                    failure_id=rec1.id,
                    resolved_by="admin_ops",
                    action="resolved",
                    note="Venue backfilled",
                )
                assert resolved.status == "resolved"
                assert resolved.resolved_by == "admin_ops"
                assert resolved.resolved_at is not None
                assert resolved.resolution_note == "Venue backfilled"

                ignored = await repo.resolve_failure(
                    failure_id=rec_other_cat.id,
                    resolved_by="admin_ops",
                    action="ignored",
                    note="Obsolete test event",
                )
                assert ignored.status == "ignored"
                await session.commit()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_upsert_and_transaction_rollback_and_commit() -> None:
    url = _require_live_url()
    prefix = f"evt_14b2_b_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 1. Concurrent upsert safety (6 writers -> 1 row, attempts == 6)
            barrier = asyncio.Event()
            race_event = f"{prefix}race"

            async def _worker(idx: int) -> str:
                async with session_factory() as session:
                    repo = DeadLetterRepository(session)
                    await barrier.wait()
                    rec = await repo.record_failure(
                        consumer_group="stage-notifications",
                        event_id=race_event,
                        failure_category="recipient_resolution_failure",
                        error_message=f"err-{idx}",
                        payload={"worker": idx},
                    )
                    await session.commit()
                    return rec.id

            tasks = [asyncio.create_task(_worker(i)) for i in range(6)]
            await asyncio.sleep(0.02)
            barrier.set()
            ids = await asyncio.gather(*tasks)
            assert len(set(ids)) == 1

            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                final_rec = await repo.get_by_key(
                    consumer_group="stage-notifications",
                    event_id=race_event,
                    failure_category="recipient_resolution_failure",
                )
                assert final_rec is not None
                assert final_rec.attempts == 6

            # 2. Rollback drops DLQ write
            rb_event = f"{prefix}rb"
            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                await repo.record_failure(
                    consumer_group="stage-notifications",
                    event_id=rb_event,
                    failure_category="processing_exception",
                    error_message="boom",
                )
                await session.rollback()

            async with session_factory() as session:
                repo = DeadLetterRepository(session)
                assert await repo.get_by_key(
                    consumer_group="stage-notifications",
                    event_id=rb_event,
                    failure_category="processing_exception",
                ) is None

            # 3. Caller-controlled commit visibility
            vis_event = f"{prefix}vis"
            async with session_factory() as writer_session:
                writer_repo = DeadLetterRepository(writer_session)
                await writer_repo.record_failure(
                    consumer_group="stage-analytics",
                    event_id=vis_event,
                    failure_category="invalid_payload",
                    error_message="missing field",
                )
                async with session_factory() as reader_session:
                    reader_repo = DeadLetterRepository(reader_session)
                    assert await reader_repo.get_by_key(
                        consumer_group="stage-analytics",
                        event_id=vis_event,
                        failure_category="invalid_payload",
                    ) is None
                await writer_session.commit()

            async with session_factory() as reader_session:
                reader_repo = DeadLetterRepository(reader_session)
                assert await reader_repo.get_by_key(
                    consumer_group="stage-analytics",
                    event_id=vis_event,
                    failure_category="invalid_payload",
                ) is not None
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
