"""Unit and live PostgreSQL integration tests for TalentApplicationsRepository (Task 16B2)."""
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
    EventsRepository,
    NotificationRepository,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
    TalentApplicationRecord,
    TalentApplicationsRepository,
    TalentApplicationUpdate,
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


def _sample_app_row(
    app_id: str = "tapp-16b2-1",
    *,
    status: str = "submitted",
) -> dict[str, Any]:
    return {
        "id": app_id,
        "event_id": "evt_1",
        "performer_id": "usr_perf_1",
        "performer_name": "Aria Sen",
        "performer_handle": "@ariasen",
        "art_form": "Music",
        "sample_work_url": "https://example.test/sample",
        "statement": "Excited to perform",
        "technical_requirements": "2 mics",
        "status": status,
        "status_reason": None,
        "applied_at": datetime.now(timezone.utc),
        "updated_at": None,
        "withdrawn_at": None,
        "event_title": "Open Mic",
    }


def test_talent_applications_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_app_row()])
        repo = TalentApplicationsRepository(session)

        created = await repo.create_application(
            application_id="tapp-16b2-1",
            event_id="evt_1",
            performer_id="usr_perf_1",
            performer_name="Aria Sen",
            art_form="Music",
        )
        assert isinstance(created, TalentApplicationRecord)
        await repo.list_for_event(event_id="evt_1")
        await repo.transition_status(application_id="tapp-16b2-1", status="under_review")

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_talent_applications_repository_exception_translation_and_guards() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint uq_talent_apps_event_performer"),
        )
        dup_repo = TalentApplicationsRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_application(
                event_id="evt_1",
                performer_id="usr_perf_1",
                performer_name="Aria",
                art_form="Music",
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = TalentApplicationsRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_application(
                event_id="missing_event",
                performer_id="usr_perf_1",
                performer_name="Aria",
                art_form="Music",
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = TalentApplicationsRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("tapp-any")

        withdrawn_repo = TalentApplicationsRepository(
            _make_mock_session([_sample_app_row(status="withdrawn")])
        )
        with pytest.raises(ValueError, match="already been withdrawn"):
            await withdrawn_repo.transition_status(
                application_id="tapp-16b2-1",
                status="accepted",
            )

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _seed_user(session: AsyncSession, user_id: str, role: str) -> None:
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
            text("DELETE FROM notifications WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM performer_talent_applications WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM events WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM stage_venues WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.execute(
            text("DELETE FROM users WHERE id LIKE :prefix"),
            {"prefix": f"{prefix}%"},
        )
        await session.commit()


def test_live_crud_uniqueness_isolation_filters_and_transitions() -> None:
    url = _require_live_url()
    prefix = f"tapp_16b2_a_{uuid.uuid4().hex[:8]}_"
    prov_id = f"{prefix}prov"
    perf_a = f"{prefix}pa"
    perf_b = f"{prefix}pb"
    venue_id = f"{prefix}ven"
    event_id = f"{prefix}evt"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, prov_id, "provider")
                await _seed_user(session, perf_a, "performer")
                await _seed_user(session, perf_b, "performer")

                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=venue_id,
                    name=f"{prefix}Studio",
                    venue_type="Loft",
                    address="1 Main",
                    neighborhood="Central",
                    city="Bengaluru",
                    seated_capacity=50,
                    standing_capacity=80,
                    formatted_capacity="50/80",
                    suitable_categories=["Music"],
                    amenities=["PA"],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v.jpg",
                    provider_id=prov_id,
                )
                e_repo = EventsRepository(session)
                await e_repo.create_event(
                    event_id=event_id,
                    title=f"{prefix}Open Talent Night",
                    performer_name="STAGE",
                    performer_handle="@stage",
                    art_form="Music",
                    sub_genre="Acoustic",
                    date="2026-12-28",
                    time_str="19:00",
                    date_time_iso="2026-12-28T19:00:00+05:30",
                    venue_id=venue_id,
                    venue_name="Studio",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=50,
                    price_label="Free RSVP",
                    image_url="https://example.test/e.jpg",
                    description="Open talent showcase",
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                await session.commit()

            async with session_factory() as session:
                repo = TalentApplicationsRepository(session)
                a1 = await repo.create_application(
                    application_id=f"{prefix}a1",
                    event_id=event_id,
                    performer_id=perf_a,
                    performer_name="Performer A",
                    performer_handle="@perfa",
                    art_form="Music",
                    sample_work_url="https://example.test/a1",
                    statement="Original acoustic set",
                    technical_requirements="1 DI box",
                )
                assert a1.status == "submitted"
                await session.commit()

            async with session_factory() as session:
                repo = TalentApplicationsRepository(session)
                await asyncio.sleep(0.01)
                a2 = await repo.create_application(
                    application_id=f"{prefix}a2",
                    event_id=event_id,
                    performer_id=perf_b,
                    performer_name="Performer B",
                    art_form="Music",
                )
                assert a2.status == "submitted"
                await session.commit()

            async with session_factory() as session:
                repo = TalentApplicationsRepository(session)
                # Duplicate (event_id, performer_id) -> DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.create_application(
                        application_id=f"{prefix}a1_dup",
                        event_id=event_id,
                        performer_id=perf_a,
                        performer_name="Performer A",
                        art_form="Music",
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = TalentApplicationsRepository(session)
                by_key = await repo.get_by_event_and_performer(event_id=event_id, performer_id=perf_a)
                assert by_key is not None and by_key.id == f"{prefix}a1"

                # Isolation: perf_b cannot read/update/withdraw perf_a's application
                assert await repo.get_for_performer(application_id=f"{prefix}a1", performer_id=perf_b) is None
                assert await repo.update_application(
                    application_id=f"{prefix}a1",
                    updates=TalentApplicationUpdate(statement="Hijack"),
                    performer_id=perf_b,
                ) is None

                # Partial update + explicit None clearing
                updated = await repo.update_application(
                    application_id=f"{prefix}a1",
                    updates=TalentApplicationUpdate(
                        statement="Updated acoustic set",
                        sample_work_url=None,
                        technical_requirements=None,
                    ),
                    performer_id=perf_a,
                )
                assert updated is not None
                assert updated.statement == "Updated acoustic set"
                assert updated.sample_work_url is None
                assert updated.technical_requirements is None

                # Listing by event, performer, and provider (via Model 2 venue ownership)
                by_event = await repo.list_for_event(event_id=event_id, limit=10)
                assert [a.id for a in by_event] == [f"{prefix}a2", f"{prefix}a1"]

                by_perf = await repo.list_for_performer(performer_id=perf_a)
                assert len(by_perf) == 1 and by_perf[0].event_title == f"{prefix}Open Talent Night"

                by_prov = await repo.list_for_organiser_or_provider(user_id=prov_id)
                assert {a.id for a in by_prov} == {f"{prefix}a1", f"{prefix}a2"}

                # Status transitions & withdrawn immutability
                wd = await repo.transition_status(
                    application_id=f"{prefix}a2",
                    status="withdrawn",
                    status_reason="Conflict",
                    performer_id=perf_b,
                )
                assert wd is not None and wd.status == "withdrawn" and wd.withdrawn_at is not None

                with pytest.raises(ValueError, match="already been withdrawn"):
                    await repo.transition_status(
                        application_id=f"{prefix}a2",
                        status="accepted",
                    )

                # FK enforcement
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_application(
                        application_id=f"{prefix}badfk",
                        event_id=f"{prefix}missing_evt",
                        performer_id=perf_a,
                        performer_name="Performer A",
                        art_form="Music",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_duplicate_and_shared_outbox_notification_transaction() -> None:
    url = _require_live_url()
    prefix = f"tapp_16b2_b_{uuid.uuid4().hex[:8]}_"
    perf_id = f"{prefix}perf"
    event_id = f"{prefix}evt"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, perf_id, "performer")
                e_repo = EventsRepository(session)
                await e_repo.create_event(
                    event_id=event_id,
                    title=f"{prefix}Open Talent",
                    performer_name="STAGE",
                    performer_handle="@stage",
                    art_form="Music",
                    sub_genre="Indie",
                    date="2026-12-29",
                    time_str="20:00",
                    date_time_iso="2026-12-29T20:00:00+05:30",
                    venue_name="Loft",
                    neighborhood="Central",
                    city="Bengaluru",
                    total_seats=40,
                    price_label="Free RSVP",
                    image_url="https://example.test/e.jpg",
                    description="Open talent",
                    event_model="model_2_open_talent",
                    ticketing_type="free_rsvp",
                )
                await session.commit()

            # 1. Concurrent duplicate submissions -> 1 succeeds, 1 raises DuplicateEntityError
            barrier = asyncio.Event()

            async def _submit_worker(idx: int) -> str:
                async with session_factory() as session:
                    repo = TalentApplicationsRepository(session)
                    await barrier.wait()
                    try:
                        await repo.create_application(
                            application_id=f"{prefix}race_{idx}",
                            event_id=event_id,
                            performer_id=perf_id,
                            performer_name="Performer",
                            art_form="Music",
                        )
                        await session.commit()
                        return "created"
                    except DuplicateEntityError:
                        await session.rollback()
                        return "duplicate"

            t1 = asyncio.create_task(_submit_worker(1))
            t2 = asyncio.create_task(_submit_worker(2))
            await asyncio.sleep(0.02)
            barrier.set()
            assert sorted(await asyncio.gather(t1, t2)) == ["created", "duplicate"]

            # Fetch the winning application ID
            async with session_factory() as session:
                repo = TalentApplicationsRepository(session)
                app_rec = await repo.get_by_event_and_performer(event_id=event_id, performer_id=perf_id)
                assert app_rec is not None
                app_id = app_rec.id

            # 2. Shared transaction rollback (application + outbox + notification)
            async with session_factory() as session:
                t_repo = TalentApplicationsRepository(session)
                o_repo = OutboxRepository(session)
                n_repo = NotificationRepository(session)
                await t_repo.transition_status(application_id=app_id, status="accepted", status_reason="Selected")
                await o_repo.record_event(
                    event_id=f"{prefix}evt_rb",
                    event_type="talent_application.status_changed",
                    aggregate_type="talent_application",
                    aggregate_id=app_id,
                    payload={"status": "accepted"},
                )
                await n_repo.create_notification(
                    notification_id=f"{prefix}notif_rb",
                    role="performer",
                    title="Accepted",
                    message="You are selected",
                    notif_type="approval",
                    recipient_id=perf_id,
                )
                await session.rollback()

            async with session_factory() as session:
                t_repo = TalentApplicationsRepository(session)
                o_repo = OutboxRepository(session)
                n_repo = NotificationRepository(session)
                assert (await t_repo.get_by_id(app_id)).status == "submitted"  # type: ignore[union-attr]
                assert await o_repo.get_by_id(f"{prefix}evt_rb") is None
                assert await n_repo.get_by_id(f"{prefix}notif_rb") is None

            # 3. Shared transaction commit; verify event capacity/status remains unchanged
            async with session_factory() as writer_session:
                t_repo = TalentApplicationsRepository(writer_session)
                o_repo = OutboxRepository(writer_session)
                n_repo = NotificationRepository(writer_session)
                await t_repo.transition_status(application_id=app_id, status="accepted", status_reason="Selected")
                await o_repo.record_event(
                    event_id=f"{prefix}evt_ok",
                    event_type="talent_application.status_changed",
                    aggregate_type="talent_application",
                    aggregate_id=app_id,
                    payload={"status": "accepted"},
                )
                await n_repo.create_notification(
                    notification_id=f"{prefix}notif_ok",
                    role="performer",
                    title="Accepted",
                    message="You are selected",
                    notif_type="approval",
                    recipient_id=perf_id,
                )
                await writer_session.commit()

            async with session_factory() as reader_session:
                t_repo = TalentApplicationsRepository(reader_session)
                o_repo = OutboxRepository(reader_session)
                n_repo = NotificationRepository(reader_session)
                e_repo = EventsRepository(reader_session)
                assert (await t_repo.get_by_id(app_id)).status == "accepted"  # type: ignore[union-attr]
                assert await o_repo.get_by_id(f"{prefix}evt_ok") is not None
                assert await n_repo.get_by_id(f"{prefix}notif_ok") is not None
                ev = await e_repo.get_by_id(event_id)
                assert ev is not None and ev.available_seats == 40 and ev.status == "scheduled"
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
