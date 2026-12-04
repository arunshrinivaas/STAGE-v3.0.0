from __future__ import annotations

import os
import pytest
from sqlalchemy import text

from app import postgres as pg
from app.services.pg_seed_data import (
    is_synthetic_seeding_allowed,
    seed_postgres_synthetic_data,
)
from app.services.synthetic_validator import validate_postgres_integrity


def _require_live_postgres_url() -> str:
    url = os.environ.get("LIVE_POSTGRES_TEST_URL") or None
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def test_synthetic_seeder_blocks_production_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STAGE_ENV", "production")
    assert is_synthetic_seeding_allowed() is False
    monkeypatch.setenv("STAGE_ENV", "development")
    assert is_synthetic_seeding_allowed() is True


@pytest.mark.asyncio
async def test_task23a2_postgres_integrity_and_dashboard_reconciliation() -> None:
    pg_url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=pg_url)
    factory = pg.get_session_factory()
    assert factory is not None

    async with factory() as session:
        # Run read-only integrity validator across all PostgreSQL tables
        report = await validate_postgres_integrity(session, synthetic_only=False)
        assert report["read_only"] is True
        assert report["summary"]["critical"] == 0, report["findings"]
        assert report["summary"]["high"] == 0, report["findings"]
        assert report["summary"]["total_findings"] == 0, report["findings"]

        # Verify cause current_amount matches SUM(contributions.impact_amount)
        rows = (
            await session.execute(
                text(
                    """
                    SELECT c.id, c.current_amount,
                           COALESCE(SUM(ct.impact_amount), 0) AS contrib_sum
                    FROM causes c
                    LEFT JOIN contributions ct ON ct.cause_id = c.id
                    GROUP BY c.id, c.current_amount
                    """
                )
            )
        ).mappings().all()
        assert len(rows) >= 4
        for r in rows:
            assert float(r["current_amount"]) == pytest.approx(float(r["contrib_sum"]), abs=0.05)

        # Verify production guard inside async seeder call
        prev_env = os.environ.get("STAGE_ENV")
        try:
            os.environ["STAGE_ENV"] = "production"
            res = await seed_postgres_synthetic_data(session)
            assert res["seeded"] is False
            assert res["skipped_reason"] == "environment_restricted"
        finally:
            if prev_env is None:
                os.environ.pop("STAGE_ENV", None)
            else:
                os.environ["STAGE_ENV"] = prev_env

    await pg.dispose_postgres_engine()
