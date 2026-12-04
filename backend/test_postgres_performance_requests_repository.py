"""Unit and live PostgreSQL integration tests for PerformanceRequestsRepository (Task 15C5)."""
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
    DuplicateEntityError,
    OutboxRepository,
    PerformanceRequestRecord,
    PerformanceRequestsRepository,
    PerformanceRequestUpdate,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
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


def _sample_request_row(request_id: str = "req-15c5-1", performer_id: str = "perf_1") -> dict[str, Any]:
    return {
        "id": request_id,
        "performer_id": performer_id,
        "performer_name": "Aria Sen",
        "performer_handle": "@ariasen",
        "title": "Dusk Acoustic Set",
        "art_form": "Music",
        "preferred_location": "Bengaluru",
        "venue_id": None,
        "venue_name": None,
        "date": "2026-12-28",
        "time": "19:30",
        "expected_audience_size": 120,
        "budget": Decimal("25000.00"),
        "currency": "₹",
        "description": "Live acoustic performance.",
        "status": "pending",
        "review_note": None,
        "created_at": "2026-12-03T12:00:00Z",
        "technical_rider": "2 mics",
        "duration_minutes": 60,
        "notes": None,
        "updated_at": None,
        "status_history": [],
        "withdrawn_at": None,
        "withdrawal_reason": None,
    }


def test_performance_requests_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_request_row()])
        repo = PerformanceRequestsRepository(session)

        created = await repo.create_request(
            request_id="req-15c5-1",
            performer_id="perf_1",
            performer_name="Aria Sen",
            performer_handle="@ariasen",
            title="Dusk Acoustic Set",
            art_form="Music",
            preferred_location="Bengaluru",
            date="2026-12-28",
            expected_audience_size=120,
            budget=Decimal("25000.00"),
            description="Live acoustic performance.",
        )
        assert isinstance(created, PerformanceRequestRecord)
        await repo.list_requests(performer_id="perf_1")
        await repo.transition_status(
            request_id="req-15c5-1",
            status="approved",
            review_note="Approved",
        )

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_performance_requests_repository_exception_translation_and_guards() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = PerformanceRequestsRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_request(
                request_id="req-dup",
                performer_id="perf_1",
                performer_name="Aria",
                performer_handle="@aria",
                title="Set",
                art_form="Music",
                preferred_location="City",
                date="2026-12-28",
                expected_audience_size=50,
                budget=1000,
                description="Desc",
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = PerformanceRequestsRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_request(
                performer_id="perf_1",
                performer_name="Aria",
                performer_handle="@aria",
                title="Set",
                art_form="Music",
                preferred_location="City",
                date="2026-12-28",
                expected_audience_size=50,
                budget=1000,
                description="Desc",
                venue_id="missing_venue",
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = PerformanceRequestsRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("req-any")

        with pytest.raises(ValueError, match="Invalid performance request status"):
            await err_repo.transition_status(
                request_id="req-any",
                status="invalid_status",  # type: ignore[arg-type]
            )

    asyncio.run(_run())


def _require_live_url() -> str:
    if not LIVE_POSTGRES_TEST_URL:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")
    return LIVE_POSTGRES_TEST_URL


async def _seed_user(session: AsyncSession, user_id: str, role: str = "provider") -> None:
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
            text("DELETE FROM performance_requests WHERE id LIKE :prefix"),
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


def test_live_crud_ownership_provider_listing_transitions_and_constraints() -> None:
    url = _require_live_url()
    prefix = f"req_15c5_a_{uuid.uuid4().hex[:8]}_"
    prov_id = f"{prefix}prov"
    venue_id = f"{prefix}ven"
    perf_a = f"{prefix}pa"
    perf_b = f"{prefix}pb"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, prov_id, role="provider")
                v_repo = StageVenuesRepository(session)
                await v_repo.create_venue(
                    venue_id=venue_id,
                    name=f"{prefix}Hall",
                    venue_type="Auditorium",
                    address="1 Main St",
                    neighborhood="Central",
                    city="Bengaluru",
                    seated_capacity=200,
                    standing_capacity=300,
                    formatted_capacity="200/300",
                    suitable_categories=["Music"],
                    amenities=["PA"],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/h.jpg",
                    provider_id=prov_id,
                )
                await session.commit()

            async with session_factory() as session:
                repo = PerformanceRequestsRepository(session)
                r1 = await repo.create_request(
                    request_id=f"{prefix}r1",
                    performer_id=perf_a,
                    performer_name="Performer A",
                    performer_handle="@perfa",
                    title="Pitch 1",
                    art_form="Music",
                    preferred_location="Bengaluru",
                    venue_id=venue_id,
                    venue_name="Hall",
                    date="2026-12-28",
                    time_str="19:00",
                    expected_audience_size=150,
                    budget=Decimal("12500.50"),
                    description="Acoustic set",
                    notes="Initial note",
                    created_at="2026-12-03T10:00:00Z",
                )
                assert r1 is not None
                assert r1.budget == Decimal("12500.50")
                assert r1.status == "pending"

                r2 = await repo.create_request(
                    request_id=f"{prefix}r2",
                    performer_id=perf_b,
                    performer_name="Performer B",
                    performer_handle="@perfb",
                    title="Pitch 2",
                    art_form="Dance",
                    preferred_location="Mumbai",
                    date="2026-12-29",
                    expected_audience_size=80,
                    budget=Decimal("8000.00"),
                    description="Contemporary dance",
                    created_at="2026-12-03T11:00:00Z",
                )
                assert r2 is not None
                await session.commit()

            async with session_factory() as session:
                repo = PerformanceRequestsRepository(session)
                # Ownership isolation: perf_b cannot access/update perf_a's request
                assert await repo.get_for_performer(request_id=f"{prefix}r1", performer_id=perf_b) is None
                assert await repo.update_request(
                    request_id=f"{prefix}r1",
                    updates=PerformanceRequestUpdate(title="Hijack"),
                    performer_id=perf_b,
                ) is None

                # Partial update + explicit None clearing
                updated = await repo.update_request(
                    request_id=f"{prefix}r1",
                    updates=PerformanceRequestUpdate(
                        title="Pitch 1 Edited",
                        notes=None,
                    ),
                    performer_id=perf_a,
                )
                assert updated is not None
                assert updated.title == "Pitch 1 Edited"
                assert updated.notes is None
                assert updated.budget == Decimal("12500.50")

                # Provider-scoped listing
                prov_reqs = await repo.list_for_venue_provider(provider_id=prov_id)
                assert [r.id for r in prov_reqs] == [f"{prefix}r1"]

                # Status transitions: pending -> returned -> pending -> withdrawn
                ret = await repo.transition_status(
                    request_id=f"{prefix}r1",
                    status="returned",
                    review_note="Need rider details",
                    status_history_entry={"action": "returned", "toStatus": "returned"},
                )
                assert ret is not None and ret.status == "returned"
                assert len(ret.status_history) == 1

                wd = await repo.transition_status(
                    request_id=f"{prefix}r1",
                    status="withdrawn",
                    review_note="Schedule conflict",
                    status_history_entry={"action": "withdrawn", "toStatus": "withdrawn"},
                    performer_id=perf_a,
                    withdrawal_reason="Artist unavailable",
                )
                assert wd is not None
                assert wd.status == "withdrawn"
                assert wd.withdrawn_at is not None
                assert wd.withdrawal_reason == "Artist unavailable"
                assert len(wd.status_history) == 2
                await session.commit()

            async with session_factory() as session:
                repo = PerformanceRequestsRepository(session)
                # Duplicate PK -> DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.create_request(
                        request_id=f"{prefix}r1",
                        performer_id=perf_a,
                        performer_name="A",
                        performer_handle="@a",
                        title="Dup",
                        art_form="Music",
                        preferred_location="City",
                        date="2026-12-28",
                        expected_audience_size=10,
                        budget=100,
                        description="Dup",
                    )
                await session.rollback()

                # FK violation on missing venue_id -> RepositoryIntegrityError
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_request(
                        request_id=f"{prefix}badfk",
                        performer_id=perf_a,
                        performer_name="A",
                        performer_handle="@a",
                        title="Bad FK",
                        art_form="Music",
                        preferred_location="City",
                        venue_id=f"{prefix}missing_venue",
                        date="2026-12-28",
                        expected_audience_size=10,
                        budget=100,
                        description="Bad FK",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_shared_outbox_transaction_and_rollback_and_commit_visibility() -> None:
    url = _require_live_url()
    prefix = f"req_15c5_b_{uuid.uuid4().hex[:8]}_"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                req_repo = PerformanceRequestsRepository(session)
                await req_repo.create_request(
                    request_id=f"{prefix}r1",
                    performer_id=f"{prefix}perf",
                    performer_name="Performer",
                    performer_handle="@perf",
                    title="Outbox Coupling Test",
                    art_form="Theatre",
                    preferred_location="Delhi",
                    date="2026-12-30",
                    expected_audience_size=100,
                    budget=Decimal("15000.00"),
                    description="Play",
                )
                await session.commit()

            # 1. Rollback reverts both transition and outbox event
            async with session_factory() as session:
                req_repo = PerformanceRequestsRepository(session)
                outbox_repo = OutboxRepository(session)
                await req_repo.transition_status(
                    request_id=f"{prefix}r1",
                    status="approved",
                    review_note="Approved",
                )
                await outbox_repo.record_event(
                    event_id=f"{prefix}evt_rb",
                    event_type="request.status_changed",
                    aggregate_type="request",
                    aggregate_id=f"{prefix}r1",
                    payload={"status": "approved"},
                )
                await session.rollback()

            async with session_factory() as session:
                req_repo = PerformanceRequestsRepository(session)
                outbox_repo = OutboxRepository(session)
                req = await req_repo.get_by_id(f"{prefix}r1")
                assert req is not None and req.status == "pending"
                assert await outbox_repo.get_by_id(f"{prefix}evt_rb") is None

            # 2. Commit persists both atomically
            async with session_factory() as writer_session:
                req_repo = PerformanceRequestsRepository(writer_session)
                outbox_repo = OutboxRepository(writer_session)
                await req_repo.transition_status(
                    request_id=f"{prefix}r1",
                    status="approved",
                    review_note="Approved",
                    status_history_entry={"action": "approved", "toStatus": "approved"},
                )
                await outbox_repo.record_event(
                    event_id=f"{prefix}evt_ok",
                    event_type="request.status_changed",
                    aggregate_type="request",
                    aggregate_id=f"{prefix}r1",
                    payload={"status": "approved"},
                )
                async with session_factory() as reader_session:
                    r_req = PerformanceRequestsRepository(reader_session)
                    snap = await r_req.get_by_id(f"{prefix}r1")
                    assert snap is not None and snap.status == "pending"
                await writer_session.commit()

            async with session_factory() as reader_session:
                r_req = PerformanceRequestsRepository(reader_session)
                r_outbox = OutboxRepository(reader_session)
                final_req = await r_req.get_by_id(f"{prefix}r1")
                assert final_req is not None and final_req.status == "approved"
                assert await r_outbox.get_by_id(f"{prefix}evt_ok") is not None
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
