"""Unit and live PostgreSQL integration tests for StageVenuesRepository (Task 15C4)."""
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
    CacheMetadataRepository,
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenueRecord,
    StageVenuesRepository,
    StageVenueUpdate,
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


def _sample_venue_row(venue_id: str = "venue-15c4-1", provider_id: str | None = "usr_prov_1") -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": venue_id,
        "name": "Echo Loft",
        "venue_type": "Acoustic Loft",
        "address": "12 MG Road",
        "neighborhood": "Indiranagar",
        "city": "Bengaluru",
        "seated_capacity": 80,
        "standing_capacity": 140,
        "formatted_capacity": "80 seated / 140 standing",
        "suitable_categories": ["Music", "Spoken Word"],
        "amenities": ["PA System", "Stage Lighting"],
        "availability_notice": "Open for Weekend slots",
        "availability_status": "open_slots",
        "host_name": "Rhea Kapoor",
        "host_role": "Venue Host",
        "host_policy": "No curfew before 11 PM",
        "image_url": "https://example.test/loft.jpg",
        "is_demonstration": True,
        "provider_id": provider_id,
        "is_published": True,
        "status": "published",
        "status_reason": None,
        "status_history": [],
        "updated_at": None,
        "created_at": now,
    }


def test_stage_venues_repository_does_not_commit_or_rollback() -> None:
    async def _run() -> None:
        session = _make_mock_session([_sample_venue_row()])
        repo = StageVenuesRepository(session)

        created = await repo.create_venue(
            venue_id="venue-15c4-1",
            name="Echo Loft",
            venue_type="Acoustic Loft",
            address="12 MG Road",
            neighborhood="Indiranagar",
            city="Bengaluru",
            seated_capacity=80,
            standing_capacity=140,
            formatted_capacity="80 seated / 140 standing",
            suitable_categories=["Music", "Spoken Word"],
            amenities=["PA System", "Stage Lighting"],
            host_name="Rhea Kapoor",
            host_role="Venue Host",
            host_policy="No curfew before 11 PM",
            image_url="https://example.test/loft.jpg",
            provider_id="usr_prov_1",
        )
        assert isinstance(created, StageVenueRecord)
        await repo.list_venues(city="Bengaluru", limit=10)
        await repo.update_availability(
            venue_id="venue-15c4-1",
            availability_status="limited_slots",
            provider_id="usr_prov_1",
        )

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    asyncio.run(_run())


def test_stage_venues_repository_exception_translation() -> None:
    async def _run() -> None:
        dup_session = AsyncMock(spec=AsyncSession)
        dup_session.execute.side_effect = IntegrityError(
            "INSERT",
            {},
            Exception("duplicate key value violates unique constraint"),
        )
        dup_repo = StageVenuesRepository(dup_session)
        with pytest.raises(DuplicateEntityError) as dup_exc:
            await dup_repo.create_venue(
                venue_id="venue-dup",
                name="Echo Loft",
                venue_type="Loft",
                address="Addr",
                neighborhood="Hood",
                city="City",
                seated_capacity=10,
                standing_capacity=20,
                formatted_capacity="10/20",
                suitable_categories=["Music"],
                amenities=[],
                host_name="Host",
                host_role="Host",
                host_policy="Policy",
                image_url="https://example.test/v.jpg",
            )
        assert dup_exc.value.__cause__ is not None

        fk_session = AsyncMock(spec=AsyncSession)
        fk_orig = Exception("violates foreign key constraint")
        setattr(fk_orig, "sqlstate", "23503")
        fk_session.execute.side_effect = IntegrityError("INSERT", {}, fk_orig)
        fk_repo = StageVenuesRepository(fk_session)
        with pytest.raises(RepositoryIntegrityError) as fk_exc:
            await fk_repo.create_venue(
                venue_id="venue-fk",
                name="Echo Loft",
                venue_type="Loft",
                address="Addr",
                neighborhood="Hood",
                city="City",
                seated_capacity=10,
                standing_capacity=20,
                formatted_capacity="10/20",
                suitable_categories=["Music"],
                amenities=[],
                host_name="Host",
                host_role="Host",
                host_policy="Policy",
                image_url="https://example.test/v.jpg",
                provider_id="missing_user",
            )
        assert fk_exc.value.__cause__ is not None

        err_session = AsyncMock(spec=AsyncSession)
        err_session.execute.side_effect = SQLAlchemyError("db error")
        err_repo = StageVenuesRepository(err_session)
        with pytest.raises(RepositoryQueryError):
            await err_repo.get_by_id("venue-any")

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
            text("DELETE FROM platform_cache_metadata WHERE namespace LIKE :prefix"),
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


def test_live_crud_filters_jsonb_partial_update_and_isolation() -> None:
    url = _require_live_url()
    prefix = f"ven_15c4_a_{uuid.uuid4().hex[:8]}_"
    prov_a = f"{prefix}pa"
    prov_b = f"{prefix}pb"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, prov_a)
                await _seed_user(session, prov_b)
                await session.commit()

            async with session_factory() as session:
                repo = StageVenuesRepository(session)
                v1 = await repo.create_venue(
                    venue_id=f"{prefix}1",
                    name=f"{prefix}Courtyard",
                    venue_type="Garden Courtyard",
                    address="10 Church St",
                    neighborhood="CBD",
                    city="Bengaluru",
                    seated_capacity=60,
                    standing_capacity=120,
                    formatted_capacity="60 seated / 120 standing",
                    suitable_categories=["Music", "Theatre"],
                    amenities=["Acoustic Shell", "Green Room"],
                    host_name="Host A",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/v1.jpg",
                    provider_id=prov_a,
                )
                assert v1 is not None
                assert v1.status == "published"
                assert v1.is_published is True
                assert v1.suitable_categories == ["Music", "Theatre"]
                assert v1.amenities == ["Acoustic Shell", "Green Room"]
                assert v1.status_history == []

                await asyncio.sleep(0.01)
                v2 = await repo.create_venue(
                    venue_id=f"{prefix}2",
                    name=f"{prefix}Warehouse",
                    venue_type="Industrial Loft",
                    address="44 Bandra West",
                    neighborhood="Bandra",
                    city="Mumbai",
                    seated_capacity=150,
                    standing_capacity=300,
                    formatted_capacity="150 seated / 300 standing",
                    suitable_categories=["Dance"],
                    amenities=["Stage Rig"],
                    host_name="Host B",
                    host_role="Provider",
                    host_policy="Strict",
                    image_url="https://example.test/v2.jpg",
                    provider_id=prov_b,
                    is_demonstration=False,
                )
                assert v2 is not None
                assert v2.is_demonstration is False
                await session.commit()

            async with session_factory() as session:
                repo = StageVenuesRepository(session)
                # Case-insensitive name lookup
                by_name = await repo.get_by_name_ci(f"{prefix}courtyard")
                assert by_name is not None and by_name.id == f"{prefix}1"

                # Duplicate PK raises DuplicateEntityError
                with pytest.raises(DuplicateEntityError):
                    await repo.create_venue(
                        venue_id=f"{prefix}1",
                        name="Dup",
                        venue_type="Loft",
                        address="Addr",
                        neighborhood="Hood",
                        city="City",
                        seated_capacity=10,
                        standing_capacity=10,
                        formatted_capacity="10",
                        suitable_categories=[],
                        amenities=[],
                        host_name="Host",
                        host_role="Host",
                        host_policy="Policy",
                        image_url="https://example.test/x.jpg",
                    )
                await session.rollback()

            async with session_factory() as session:
                repo = StageVenuesRepository(session)
                # Provider isolation: prov_b cannot mutate prov_a's venue
                assert await repo.update_venue(
                    venue_id=f"{prefix}1",
                    updates=StageVenueUpdate(city="Delhi"),
                    provider_id=prov_b,
                ) is None

                # Status transition + atomic status_history append
                unpub = await repo.transition_status(
                    venue_id=f"{prefix}1",
                    status="unpublished",
                    is_published=False,
                    status_reason="Renovation",
                    status_history_entry={"action": "unpublish", "actorId": prov_a},
                    provider_id=prov_a,
                )
                assert unpub is not None
                assert unpub.status == "unpublished"
                assert unpub.is_published is False
                assert unpub.status_reason == "Renovation"
                assert len(unpub.status_history) == 1
                assert unpub.updated_at is not None

                # Partial update + explicit None clearing on status_reason
                patched = await repo.update_venue(
                    venue_id=f"{prefix}1",
                    updates=StageVenueUpdate(
                        seated_capacity=75,
                        status_reason=None,
                    ),
                    provider_id=prov_a,
                )
                assert patched is not None
                assert patched.seated_capacity == 75
                assert patched.status_reason is None
                assert patched.city == "Bengaluru"

                # Filters, search, pagination
                mumbai_big = await repo.list_venues(
                    city="mumbai",
                    min_capacity=200,
                    is_published=True,
                    limit=10,
                )
                assert [v.id for v in mumbai_big] == [f"{prefix}2"]

                prov_a_list = await repo.list_by_provider(provider_id=prov_a)
                assert [v.id for v in prov_a_list] == [f"{prefix}1"]

                # FK enforcement
                with pytest.raises(RepositoryIntegrityError):
                    await repo.create_venue(
                        venue_id=f"{prefix}badfk",
                        name="Ghost Venue",
                        venue_type="Loft",
                        address="Addr",
                        neighborhood="Hood",
                        city="City",
                        seated_capacity=10,
                        standing_capacity=10,
                        formatted_capacity="10",
                        suitable_categories=[],
                        amenities=[],
                        host_name="Host",
                        host_role="Host",
                        host_policy="Policy",
                        image_url="https://example.test/x.jpg",
                        provider_id=f"{prefix}ghost",
                    )
                await session.rollback()
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())


def test_live_concurrent_create_and_cache_generation_transaction_coupling() -> None:
    url = _require_live_url()
    prefix = f"ven_15c4_b_{uuid.uuid4().hex[:8]}_"
    prov_id = f"{prefix}p"
    ns = f"{prefix}venues"

    async def _run() -> None:
        engine = create_async_engine(url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session:
                await _seed_user(session, prov_id)
                await session.commit()

            # 1. Concurrent create with same ID (on_conflict_ignore=True)
            barrier = asyncio.Event()
            shared_id = f"{prefix}race"

            async def _worker() -> bool:
                async with session_factory() as session:
                    repo = StageVenuesRepository(session)
                    await barrier.wait()
                    rec = await repo.create_venue(
                        venue_id=shared_id,
                        name="Race Venue",
                        venue_type="Loft",
                        address="Addr",
                        neighborhood="Hood",
                        city="Bengaluru",
                        seated_capacity=40,
                        standing_capacity=80,
                        formatted_capacity="40/80",
                        suitable_categories=["Music"],
                        amenities=["PA"],
                        host_name="Host",
                        host_role="Provider",
                        host_policy="Standard",
                        image_url="https://example.test/r.jpg",
                        provider_id=prov_id,
                        on_conflict_ignore=True,
                    )
                    await session.commit()
                    return rec is not None

            t1 = asyncio.create_task(_worker())
            t2 = asyncio.create_task(_worker())
            await asyncio.sleep(0.02)
            barrier.set()
            assert sorted(await asyncio.gather(t1, t2)) == [False, True]

            # 2. Shared transaction rollback with CacheMetadataRepository
            async with session_factory() as session:
                v_repo = StageVenuesRepository(session)
                c_repo = CacheMetadataRepository(session)
                await c_repo.ensure_initialized(namespace=ns, initial_generation=1)
                await session.commit()

            async with session_factory() as session:
                v_repo = StageVenuesRepository(session)
                c_repo = CacheMetadataRepository(session)
                await v_repo.create_venue(
                    venue_id=f"{prefix}rb",
                    name="Rolled Back Venue",
                    venue_type="Loft",
                    address="Addr",
                    neighborhood="Hood",
                    city="Bengaluru",
                    seated_capacity=20,
                    standing_capacity=40,
                    formatted_capacity="20/40",
                    suitable_categories=["Music"],
                    amenities=[],
                    host_name="Host",
                    host_role="Provider",
                    host_policy="Standard",
                    image_url="https://example.test/rb.jpg",
                    provider_id=prov_id,
                )
                await c_repo.increment_generation(namespace=ns)
                await session.rollback()

            async with session_factory() as session:
                v_repo = StageVenuesRepository(session)
                c_repo = CacheMetadataRepository(session)
                assert await v_repo.get_by_id(f"{prefix}rb") is None
                assert await c_repo.get_generation(namespace=ns) == 1

            # 3. Shared transaction commit visibility
            async with session_factory() as writer_session:
                v_repo = StageVenuesRepository(writer_session)
                c_repo = CacheMetadataRepository(writer_session)
                await v_repo.update_availability(
                    venue_id=shared_id,
                    availability_status="booked_out",
                    provider_id=prov_id,
                )
                await c_repo.increment_generation(namespace=ns)
                await writer_session.commit()

            async with session_factory() as reader_session:
                v_repo = StageVenuesRepository(reader_session)
                c_repo = CacheMetadataRepository(reader_session)
                updated = await v_repo.get_by_id(shared_id)
                assert updated is not None and updated.availability_status == "booked_out"
                assert await c_repo.get_generation(namespace=ns) == 2
        finally:
            await _cleanup_prefix(session_factory, prefix)
            await engine.dispose()

    asyncio.run(_run())
