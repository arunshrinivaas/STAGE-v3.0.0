"""Unit and live PostgreSQL integration tests for NotificationRepository (Task 13C3)."""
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
    NotificationRecord,
    NotificationRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    UserNotificationReadRecord,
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


def _sample_notif_row(
    notif_id: str = "notif_test_1",
    *,
    recipient_id: str | None = "usr_1",
    role: str = "audience",
    read: bool = False,
) -> dict[str, Any]:
    return {
        "id": notif_id,
        "role": role,
        "title": "Booking confirmed",
        "message": "Your pass is ready.",
        "timestamp": "Just now",
        "read": read,
        "type": "booking",
        "recipient_id": recipient_id,
        "source_entity_id": "bk_1",
        "source_entity_type": "booking",
        "dedup_key": None,
        "created_at": datetime.now(timezone.utc),
    }


def test_notification_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_notif_row()])
        repo = NotificationRepository(session)

        created = await repo.create_notification(
            role="audience",
            title="Booking confirmed",
            message="Your pass is ready.",
            notif_type="booking",
            recipient_id="usr_1",
            notification_id="notif_test_1",
        )
        assert isinstance(created, NotificationRecord)
        await repo.list_for_user(user_id="usr_1", user_role="audience")
        await repo.mark_as_read(notification_id="notif_test_1", user_id="usr_1", user_role="audience")
        await repo.mark_all_as_read(user_id="usr_1", user_role="audience")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_notification_repository_exception_translation() -> None:
    async def _run() -> None:
        # Unique violation -> DuplicateEntityError
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = NotificationRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_notification(
                role="audience",
                title="Dup",
                message="Dup",
                notif_type="system",
                notification_id="notif_dup",
                on_conflict_ignore=False,
            )
        assert dup_exc.value.__cause__ is not None

        # Foreign-key violation -> RepositoryIntegrityError
        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = NotificationRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_notification(
                role="audience",
                title="FK",
                message="FK",
                notif_type="system",
                recipient_id="missing_user",
            )
        assert fk_exc.value.__cause__ is not None

        # Generic SQLAlchemyError -> RepositoryQueryError
        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = NotificationRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("notif_any")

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
            text("DELETE FROM processed_events WHERE event_id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM notifications WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_create_retrieve_fk_and_dedup() -> None:
    url = _require_live_url()
    prefix = f"t13c3_a_{uuid.uuid4().hex[:8]}_"
    user_id = f"{prefix}usr"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_id, role="audience")
                await session.commit()

            async with session_factory() as session:
                repo = NotificationRepository(session)
                created = await repo.create_notification(
                    notification_id=f"{prefix}n1",
                    role="audience",
                    title="Welcome",
                    message="Hello STAGE",
                    notif_type="welcome",
                    recipient_id=user_id,
                    dedup_key=f"{prefix}dedup_1",
                )
                assert created is not None
                assert created.id == f"{prefix}n1"
                assert created.read is False

                # Dedup key suppresses duplicate silently when on_conflict_ignore=True
                suppressed = await repo.create_notification(
                    notification_id=f"{prefix}n1_dup",
                    role="audience",
                    title="Welcome",
                    message="Hello STAGE",
                    notif_type="welcome",
                    recipient_id=user_id,
                    dedup_key=f"{prefix}dedup_1",
                    on_conflict_ignore=True,
                )
                assert suppressed is None
                await session.commit()

            async with session_factory() as session:
                repo = NotificationRepository(session)
                fetched = await repo.get_by_id(f"{prefix}n1")
                assert fetched is not None
                assert fetched.recipient_id == user_id

                # FK violation for non-existent recipient_id
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_notification(
                        notification_id=f"{prefix}bad_fk",
                        role="audience",
                        title="Bad FK",
                        message="Should fail",
                        notif_type="system",
                        recipient_id=f"{prefix}ghost_user",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_listing_pagination_unread_counts_and_recipient_isolation() -> None:
    url = _require_live_url()
    prefix = f"t13c3_b_{uuid.uuid4().hex[:8]}_"
    user_a = f"{prefix}usr_a"
    user_b = f"{prefix}usr_b"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_a, role="performer")
                await _seed_user(session, user_b, role="performer")
                await session.commit()

            async with session_factory() as session:
                repo = NotificationRepository(session)
                # 2 direct notifications for user_a, 1 direct for user_b, 1 role broadcast for performer
                await repo.create_notification(
                    notification_id=f"{prefix}a1",
                    role="performer",
                    title="A1",
                    message="Msg A1",
                    notif_type="booking",
                    recipient_id=user_a,
                )
                await asyncio.sleep(0.01)
                await repo.create_notification(
                    notification_id=f"{prefix}a2",
                    role="performer",
                    title="A2",
                    message="Msg A2",
                    notif_type="payout",
                    recipient_id=user_a,
                )
                await asyncio.sleep(0.01)
                await repo.create_notification(
                    notification_id=f"{prefix}b1",
                    role="performer",
                    title="B1",
                    message="Msg B1",
                    notif_type="booking",
                    recipient_id=user_b,
                )
                await asyncio.sleep(0.01)
                await repo.create_notification(
                    notification_id=f"{prefix}bc1",
                    role="performer",
                    title="Broadcast",
                    message="Performer update",
                    notif_type="announcement",
                    recipient_id=None,
                )
                await session.commit()

            async with session_factory() as session:
                repo = NotificationRepository(session)

                # Isolation: user_a never sees user_b's direct notification
                all_a = await repo.list_for_user(user_id=user_a, user_role="performer", limit=50)
                ids_a = [n.id for n in all_a if n.id.startswith(prefix)]
                assert ids_a == [f"{prefix}bc1", f"{prefix}a2", f"{prefix}a1"]
                assert await repo.get_for_user(
                    notification_id=f"{prefix}b1",
                    user_id=user_a,
                    user_role="performer",
                ) is None

                # Pagination
                page_1 = await repo.list_for_user(
                    user_id=user_a,
                    user_role="performer",
                    limit=2,
                    offset=0,
                )
                page_2 = await repo.list_for_user(
                    user_id=user_a,
                    user_role="performer",
                    limit=2,
                    offset=2,
                )
                assert len(page_1) == 2
                assert page_1[0].id == f"{prefix}bc1"
                assert any(n.id == f"{prefix}a1" for n in page_2)

                # Cross-user mark_as_read rejected
                assert await repo.mark_as_read(
                    notification_id=f"{prefix}b1",
                    user_id=user_a,
                    user_role="performer",
                ) is False

                # Single mark_as_read on broadcast only marks it for user_a, not user_b
                unread_a_before = await repo.count_unread_for_user(user_id=user_a, user_role="performer")
                unread_b_before = await repo.count_unread_for_user(user_id=user_b, user_role="performer")
                assert unread_a_before >= 3
                assert unread_b_before >= 2

                assert await repo.mark_as_read(
                    notification_id=f"{prefix}bc1",
                    user_id=user_a,
                    user_role="performer",
                ) is True
                receipt = await repo.get_read_receipt(user_id=user_a, notification_id=f"{prefix}bc1")
                assert isinstance(receipt, UserNotificationReadRecord)
                assert await repo.get_read_receipt(user_id=user_b, notification_id=f"{prefix}bc1") is None

                unread_a_after = await repo.count_unread_for_user(user_id=user_a, user_role="performer")
                unread_b_after = await repo.count_unread_for_user(user_id=user_b, user_role="performer")
                assert unread_a_after == unread_a_before - 1
                assert unread_b_after == unread_b_before

                # Unread-only filtering excludes bc1 for user_a
                unread_only_a = await repo.list_for_user(
                    user_id=user_a,
                    user_role="performer",
                    unread_only=True,
                    limit=50,
                )
                unread_ids_a = [n.id for n in unread_only_a if n.id.startswith(prefix)]
                assert unread_ids_a == [f"{prefix}a2", f"{prefix}a1"]

                # Bulk mark_all_as_read for user_a does not touch user_b's direct notification
                marked_count = await repo.mark_all_as_read(user_id=user_a, user_role="performer")
                assert marked_count >= 2
                await session.commit()

            async with session_factory() as session:
                repo = NotificationRepository(session)
                b1_for_b = await repo.get_for_user(
                    notification_id=f"{prefix}b1",
                    user_id=user_b,
                    user_role="performer",
                )
                assert b1_for_b is not None
                assert b1_for_b.read is False
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_kafka_transaction_atomicity_and_rollback() -> None:
    """Verify NotificationRepository + KafkaConsumerRepository share one caller transaction."""
    url = _require_live_url()
    prefix = f"t13c3_c_{uuid.uuid4().hex[:8]}_"
    user_id = f"{prefix}usr"
    group = "stage-notifications"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, user_id, role="organiser")
                await session.commit()

            # 1. Rollback case: neither notification nor processed_events is persisted
            async with session_factory() as session:
                notif_repo = NotificationRepository(session)
                consumer_repo = KafkaConsumerRepository(session)
                await notif_repo.create_notification(
                    notification_id=f"{prefix}rb_notif",
                    role="organiser",
                    title="Rolled back",
                    message="Should not persist",
                    notif_type="booking",
                    recipient_id=user_id,
                )
                await consumer_repo.record_event_processed(
                    consumer_group=group,
                    event_id=f"{prefix}rb_evt",
                )
                await session.rollback()

            async with session_factory() as session:
                notif_repo = NotificationRepository(session)
                consumer_repo = KafkaConsumerRepository(session)
                assert await notif_repo.get_by_id(f"{prefix}rb_notif") is None
                assert await consumer_repo.is_event_processed(
                    consumer_group=group,
                    event_id=f"{prefix}rb_evt",
                ) is False

            # 2. Commit case: notification + processed_events commit together atomically
            async with session_factory() as session:
                notif_repo = NotificationRepository(session)
                consumer_repo = KafkaConsumerRepository(session)
                created = await notif_repo.create_notification(
                    notification_id=f"{prefix}ok_notif",
                    role="organiser",
                    title="Committed",
                    message="Booking received",
                    notif_type="booking",
                    recipient_id=user_id,
                    dedup_key=f"{prefix}ok_evt",
                )
                assert created is not None
                recorded = await consumer_repo.record_event_processed(
                    consumer_group=group,
                    event_id=f"{prefix}ok_evt",
                )
                assert recorded.inserted is True
                await session.commit()

            async with session_factory() as session:
                notif_repo = NotificationRepository(session)
                consumer_repo = KafkaConsumerRepository(session)
                assert await notif_repo.get_by_id(f"{prefix}ok_notif") is not None
                assert await consumer_repo.is_event_processed(
                    consumer_group=group,
                    event_id=f"{prefix}ok_evt",
                ) is True
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
