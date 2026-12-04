"""Unit and live PostgreSQL integration tests for CausesRepository (Task 15C6)."""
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
    CauseChangeHistoryRecord,
    CauseRecord,
    CausesRepository,
    CauseUpdate,
    DuplicateEntityError,
    OutboxRepository,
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


def _sample_cause_row(cause_id: str = "cause-15c6-1", organizer_id: str = "usr_org_1") -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": cause_id,
        "title": "Youth Arts Access",
        "tagline": "Community arts for all",
        "description": "Funding local performances.",
        "target_amount": Decimal("100000.00"),
        "current_amount": Decimal("0.00"),
        "currency": "₹",
        "linked_performances_count": 0,
        "organizer_name": "Arts Trust",
        "organizer_type": "NGO",
        "organizer_verified": True,
        "focus_area": "Arts Education",
        "image_url": "https://example.test/c.jpg",
        "is_demonstration": True,
        "organizer_id": organizer_id,
        "status": "active",
        "updated_at": None,
        "paused_at": None,
        "withdrawn_at": None,
        "status_reason": None,
        "created_at": now,
    }


def test_causes_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_cause_row()])
        repo = CausesRepository(session)

        created = await repo.create_cause(
            cause_id="cause-15c6-1",
            title="Youth Arts Access",
            tagline="Community arts for all",
            description="Funding local performances.",
            target_amount=Decimal("100000.00"),
            organizer_name="Arts Trust",
            organizer_type="NGO",
            focus_area="Arts Education",
            image_url="https://example.test/c.jpg",
            organizer_id="usr_org_1",
        )
        assert isinstance(created, CauseRecord)
        await repo.list_causes(status="active")
        await repo.transition_status(cause_id="cause-15c6-1", status="paused", organizer_id="usr_org_1")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_causes_repository_exception_translation_and_guards() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = CausesRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_cause(
                title="Dup Cause",
                tagline="Tag",
                description="Desc",
                target_amount=1000,
                organizer_name="Org",
                organizer_type="NGO",
                focus_area="Music",
                image_url="https://example.test/c.jpg",
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = CausesRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.record_change_history(
                cause_id="missing_cause",
                actor_id="usr_1",
                actor_role="organiser",
                change_type="details_update",
                changed_fields=["title"],
                previous_values={"title": "A"},
                new_values={"title": "B"},
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = CausesRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("cause-any")

        with pytest.raises(ValueError, match="Invalid cause status"):
            await err_repo.transition_status(cause_id="cause-1", status="bad")  # type: ignore[arg-type]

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
            text("DELETE FROM causes WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_crud_filters_isolation_updates_and_constraints() -> None:
    url = _require_live_url()
    prefix = f"cause_15c6_a_{uuid.uuid4().hex[:8]}_"
    org_a = f"{prefix}oa"
    org_b = f"{prefix}ob"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, org_a)
                await _seed_user(session, org_b)
                await session.commit()

            async with session_factory() as session:
                repo = CausesRepository(session)
                c1 = await repo.create_cause(
                    cause_id=f"{prefix}1",
                    title=f"{prefix}Rural Music Fund",
                    tagline="Instruments for schools",
                    description="Providing instruments.",
                    target_amount=Decimal("50000.00"),
                    organizer_name="Music Trust",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c1.jpg",
                    organizer_id=org_a,
                )
                assert c1 is not None
                assert c1.status == "active"
                assert c1.current_amount == Decimal("0.00")
                assert c1.organizer_verified is True

                await asyncio.sleep(0.01)
                c2 = await repo.create_cause(
                    cause_id=f"{prefix}2",
                    title=f"{prefix}Theatre Access",
                    tagline="Stage access",
                    description="Opening community theatres.",
                    target_amount=Decimal("75000.00"),
                    organizer_name="Theatre Guild",
                    organizer_type="Collective",
                    organizer_verified=False,
                    focus_area="Theatre",
                    image_url="https://example.test/c2.jpg",
                    organizer_id=org_b,
                )
                assert c2 is not None
                assert c2.organizer_verified is False
                await session.commit()

            async with session_factory() as session:
                repo = CausesRepository(session)
                assert (await repo.get_by_title_ci(f"{prefix}rural music fund")).id == f"{prefix}1"  # type: ignore[union-attr]

                # Unique title -> DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.create_cause(
                        cause_id=f"{prefix}dup",
                        title=f"{prefix}Rural Music Fund",
                        tagline="Dup",
                        description="Dup",
                        target_amount=1000,
                        organizer_name="Org",
                        organizer_type="NGO",
                        focus_area="Music",
                        image_url="https://example.test/x.jpg",
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = CausesRepository(session)
                # Ownership isolation: org_b cannot mutate org_a's cause
                assert await repo.update_cause(
                    cause_id=f"{prefix}1",
                    updates=CauseUpdate(tagline="Hijack"),
                    organizer_id=org_b,
                ) is None

                # Partial update + explicit None clearing
                paused = await repo.transition_status(
                    cause_id=f"{prefix}1",
                    status="paused",
                    status_reason="Auditing",
                    organizer_id=org_a,
                )
                assert paused is not None
                assert paused.status == "paused"
                assert paused.paused_at is not None
                assert paused.status_reason == "Auditing"

                patched = await repo.update_cause(
                    cause_id=f"{prefix}1",
                    updates=CauseUpdate(
                        tagline="Instruments for rural schools",
                        status_reason=None,
                    ),
                    organizer_id=org_a,
                )
                assert patched is not None
                assert patched.tagline == "Instruments for rural schools"
                assert patched.status_reason is None

                # Filters, search, pagination
                theatre_unverified = await repo.list_causes(
                    focus_area="Theatre",
                    organizer_verified=False,
                    search=prefix,
                    limit=10,
                )
                assert [c.id for c in theatre_unverified] == [f"{prefix}2"]

                # FK enforcement
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_cause(
                        cause_id=f"{prefix}badfk",
                        title=f"{prefix}Ghost",
                        tagline="Tag",
                        description="Desc",
                        target_amount=1000,
                        organizer_name="Org",
                        organizer_type="NGO",
                        focus_area="Music",
                        image_url="https://example.test/x.jpg",
                        organizer_id=f"{prefix}ghost",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_atomic_history_outbox_rollback_and_concurrent_increments() -> None:
    url = _require_live_url()
    prefix = f"cause_15c6_b_{uuid.uuid4().hex[:8]}_"
    org_id = f"{prefix}org"
    cause_id = f"{prefix}c1"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, org_id)
                repo = CausesRepository(session)
                await repo.create_cause(
                    cause_id=cause_id,
                    title=f"{prefix}Atomic Cause",
                    tagline="Tag",
                    description="Desc",
                    target_amount=Decimal("20000.00"),
                    organizer_name="Org",
                    organizer_type="NGO",
                    focus_area="Music",
                    image_url="https://example.test/c.jpg",
                    organizer_id=org_id,
                )
                await session.commit()

            # 1. Rollback reverts cause update + history + outbox atomically
            async with session_factory() as session:
                c_repo = CausesRepository(session)
                o_repo = OutboxRepository(session)
                await c_repo.transition_status(
                    cause_id=cause_id,
                    status="withdrawn",
                    status_reason="Cancelled",
                    organizer_id=org_id,
                )
                await c_repo.record_change_history(
                    change_id=f"{prefix}chg_rb",
                    cause_id=cause_id,
                    actor_id=org_id,
                    actor_name="Org User",
                    actor_role="organiser",
                    change_type="status_change",
                    changed_fields=["status"],
                    previous_values={"status": "active"},
                    new_values={"status": "withdrawn"},
                    reason="Cancelled",
                )
                await o_repo.record_event(
                    event_id=f"{prefix}evt_rb",
                    event_type="cause.withdrawn",
                    aggregate_type="cause",
                    aggregate_id=cause_id,
                    payload={"status": "withdrawn"},
                )
                await session.rollback()

            async with session_factory() as session:
                c_repo = CausesRepository(session)
                o_repo = OutboxRepository(session)
                c_after_rb = await c_repo.get_by_id(cause_id)
                assert c_after_rb is not None and c_after_rb.status == "active"
                assert await c_repo.get_change_history(cause_id=cause_id) == []
                assert await o_repo.get_by_id(f"{prefix}evt_rb") is None

            # 2. Commit persists cause update + history + outbox atomically
            async with session_factory() as writer_session:
                c_repo = CausesRepository(writer_session)
                o_repo = OutboxRepository(writer_session)
                await c_repo.transition_status(
                    cause_id=cause_id,
                    status="completed",
                    status_reason="Goal reached",
                    organizer_id=org_id,
                )
                hist = await c_repo.record_change_history(
                    change_id=f"{prefix}chg_ok",
                    cause_id=cause_id,
                    actor_id=org_id,
                    actor_name="Org User",
                    actor_role="organiser",
                    change_type="status_change",
                    changed_fields=["status"],
                    previous_values={"status": "active"},
                    new_values={"status": "completed"},
                    reason="Goal reached",
                    notification_refs=["notif-1", "notif-2"],
                )
                assert isinstance(hist, CauseChangeHistoryRecord)
                await o_repo.record_event(
                    event_id=f"{prefix}evt_ok",
                    event_type="cause.completed",
                    aggregate_type="cause",
                    aggregate_id=cause_id,
                    payload={"status": "completed"},
                )
                await writer_session.commit()

            async with session_factory() as reader_session:
                c_repo = CausesRepository(reader_session)
                o_repo = OutboxRepository(reader_session)
                final_c = await c_repo.get_by_id(cause_id)
                assert final_c is not None and final_c.status == "completed"
                history_rows = await c_repo.get_change_history(cause_id=cause_id)
                assert len(history_rows) == 1
                assert history_rows[0].notification_refs == ["notif-1", "notif-2"]
                assert await o_repo.get_by_id(f"{prefix}evt_ok") is not None

            # 3. Concurrent current_amount increments without lost updates
            barrier = asyncio.Event()

            async def _contrib_worker() -> None:
                async with session_factory() as session:
                    repo = CausesRepository(session)
                    await barrier.wait()
                    await repo.increment_current_amount(cause_id=cause_id, amount=Decimal("125.50"))
                    await session.commit()

            tasks = [asyncio.create_task(_contrib_worker()) for _ in range(4)]
            await asyncio.sleep(0.02)
            barrier.set()
            await asyncio.gather(*tasks)

            async with session_factory() as session:
                repo = CausesRepository(session)
                c_final = await repo.get_by_id(cause_id)
                assert c_final is not None
                assert c_final.current_amount == Decimal("502.00")
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
