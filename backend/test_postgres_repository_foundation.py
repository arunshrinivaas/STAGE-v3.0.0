"""Tests for STAGE v3.0.0 PostgreSQL asynchronous repository foundation."""
import asyncio
import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app import postgres as pg
from app.repositories import (
    BaseAsyncRepository,
    RepositoryQueryError,
    VenueReadPrototypeRepository,
    VenueRecord,
    get_repository,
)


def _make_mock_session(row_mapping=None):
    session = MagicMock()
    result = MagicMock()
    mappings = MagicMock()
    mappings.first.return_value = row_mapping
    mappings.all.return_value = [row_mapping] if row_mapping is not None else []
    result.mappings.return_value = mappings
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    session.close = AsyncMock()
    return session


def test_repository_construction_requires_session():
    with pytest.raises(ValueError):
        BaseAsyncRepository(None)  # type: ignore[arg-type]

    session = _make_mock_session()
    repo = VenueReadPrototypeRepository(session)
    assert repo.session is session


def test_typed_return_and_parameterized_query_without_commit():
    sample_row = {
        "id": "venue-01",
        "name": "The Vault Amphitheater",
        "venue_type": "Historic Brick Amphitheater",
        "address": "14 River Heritage Way",
        "neighborhood": "South Waterfront",
        "city": "Kolkata",
        "seated_capacity": 140,
        "standing_capacity": 200,
        "formatted_capacity": "140 seated · 200 total",
        "suitable_categories": ["Music", "Theatre"],
        "amenities": ["Natural Stone Acoustics"],
        "availability_notice": "Open for Weekend Dusk slots",
        "availability_status": "open_slots",
        "host_name": "Heritage Arts Trust",
        "host_role": "Non-profit cultural steward",
        "host_policy": "85% box-office proceeds retained by performer",
        "image_url": "https://example.com/vault.jpg",
        "is_demonstration": True,
        "provider_id": "usr-heritage",
        "is_published": True,
        "status": "published",
    }
    session = _make_mock_session(row_mapping=sample_row)
    repo = VenueReadPrototypeRepository(session)

    record = asyncio.run(repo.get_by_id("  venue-01  "))
    assert isinstance(record, VenueRecord)
    assert record.id == "venue-01"
    assert record.city == "Kolkata"
    assert record.suitable_categories == ["Music", "Theatre"]

    # Verify parameterized execution & no repository-level commit/rollback
    session.execute.assert_awaited_once()
    stmt, params = session.execute.call_args[0]
    assert ":venue_id" in str(stmt)
    assert params == {"venue_id": "venue-01"}
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_missing_record_and_empty_id_behavior():
    session = _make_mock_session(row_mapping=None)
    repo = VenueReadPrototypeRepository(session)

    assert asyncio.run(repo.get_by_id("venue-missing")) is None
    session.execute.assert_awaited_once()

    session.execute.reset_mock()
    assert asyncio.run(repo.get_by_id("   ")) is None
    session.execute.assert_not_called()


def test_exception_propagation_wraps_sqlalchemy_error():
    session = _make_mock_session()
    orig = OperationalError("SELECT 1", {}, Exception("connection lost"))
    session.execute = AsyncMock(side_effect=orig)
    repo = VenueReadPrototypeRepository(session)

    with pytest.raises(RepositoryQueryError) as exc_info:
        asyncio.run(repo.get_by_id("venue-01"))

    assert exc_info.value.operation == "venue_prototype.get_by_id"
    assert exc_info.value.__cause__ is orig
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_session_injection_and_transaction_ownership_commit_and_rollback(monkeypatch):
    mock_session = _make_mock_session()

    class _SessionCM:
        async def __aenter__(self):
            return mock_session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pg, "_session_factory", lambda: _SessionCM())

    # 1. Normal request commits via get_async_db
    app = FastAPI()

    @app.get("/proto/venues/{venue_id}")
    async def read_proto(
        venue_id: str,
        repo: VenueReadPrototypeRepository = Depends(get_repository(VenueReadPrototypeRepository)),
    ):
        res = await repo.get_by_id(venue_id)
        return {"found": res is not None}

    client = TestClient(app)
    resp = client.get("/proto/venues/venue-01")
    assert resp.status_code == 200
    assert resp.json() == {"found": False}
    mock_session.commit.assert_awaited_once()
    mock_session.rollback.assert_not_called()

    # 2. Failing request rolls back via get_async_db
    mock_session.commit.reset_mock()
    mock_session.rollback.reset_mock()

    async def _failing_flow():
        gen = pg.get_async_db()
        sess = await gen.__anext__()
        assert sess is mock_session
        with pytest.raises(RuntimeError, match="boom"):
            await gen.athrow(RuntimeError("boom"))

    asyncio.run(_failing_flow())
    mock_session.rollback.assert_awaited_once()
    mock_session.commit.assert_not_called()


@pytest.mark.skipif(
    not os.getenv("LIVE_POSTGRES_TEST_URL"),
    reason="LIVE_POSTGRES_TEST_URL not set; live PostgreSQL repository check skipped.",
)
def test_live_prototype_venue_read_on_stage_v3_mig_test():
    url = os.environ["LIVE_POSTGRES_TEST_URL"]
    assert "stage_v3_mig_test" in url, "Live repository test must target isolated stage_v3_mig_test only."

    async def _run():
        pg._engine = None
        pg._session_factory = None
        pg.init_postgres_engine(database_url=url)
        try:
            factory = pg.get_session_factory()
            assert factory is not None
            async with factory() as session:
                repo = VenueReadPrototypeRepository(session)
                missing = await repo.get_by_id("venue-nonexistent-task9")
                assert missing is None
        finally:
            await pg.dispose_postgres_engine()

    asyncio.run(_run())
