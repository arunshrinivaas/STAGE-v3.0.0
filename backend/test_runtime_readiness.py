"""Tests for Task 15B runtime readiness foundation (/health/live, /health/ready)."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

import app.postgres as pg
from app.main import app
from app.services import readiness


def _create_temp_sqlite_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE IF NOT EXISTS probe_check (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()


def _request_app(method: str, url: str) -> tuple[int, dict[str, Any]]:
    async def _call() -> tuple[int, dict[str, Any]]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.request(method, url)
            return resp.status_code, resp.json()

    return asyncio.run(_call())


def test_health_and_health_live_preserved() -> None:
    code_h, body_h = _request_app("GET", "/health")
    assert code_h == 200
    assert body_h == {"status": "healthy"}

    code_l, body_l = _request_app("GET", "/health/live")
    assert code_l == 200
    assert body_l["status"] == "alive"
    assert "service" in body_l
    assert "version" in body_l


def test_health_ready_with_sqlite_healthy_and_optional_deps_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "readiness_ok.db"
    _create_temp_sqlite_db(db_file)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setattr(readiness, "is_postgres_configured", lambda: False)
    monkeypatch.setattr(readiness.settings, "redis_url", "")
    monkeypatch.setattr(readiness.settings, "kafka_enabled", False)

    code, body = _request_app("GET", "/health/ready")
    assert code == 200
    assert body["status"] == "ready"
    assert body["ready"] is True
    assert body["dependencies"]["sqlite"]["status"] == "healthy"
    assert body["dependencies"]["postgres"]["status"] == "disabled"
    assert body["dependencies"]["redis"]["status"] == "disabled"
    assert body["dependencies"]["kafka"]["status"] == "disabled"


def test_health_ready_returns_503_when_sqlite_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing_db = tmp_path / "does_not_exist.db"
    monkeypatch.setenv("DATABASE_PATH", str(missing_db))
    monkeypatch.setattr(readiness, "is_postgres_configured", lambda: False)
    monkeypatch.setattr(readiness.settings, "redis_url", "")
    monkeypatch.setattr(readiness.settings, "kafka_enabled", False)

    code, body = _request_app("GET", "/health/ready")
    assert code == 503
    assert body["status"] == "not_ready"
    assert body["ready"] is False
    assert body["dependencies"]["sqlite"]["status"] == "unhealthy"
    # Read-only check must never create the missing SQLite file
    assert not missing_db.exists()


def test_health_ready_postgres_unavailable_and_no_sensitive_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "readiness_pg_down.db"
    _create_temp_sqlite_db(db_file)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://secretuser:supersecret@db.internal:5432/prod")
    monkeypatch.setattr(readiness, "is_postgres_configured", lambda: True)
    monkeypatch.setattr(
        readiness,
        "check_postgres_health",
        AsyncMock(return_value={"status": "unhealthy", "enabled": True, "pgvector_enabled": False, "error": "OperationalError"}),
    )
    monkeypatch.setattr(readiness.settings, "redis_url", "")
    monkeypatch.setattr(readiness.settings, "kafka_enabled", False)

    code, body = _request_app("GET", "/health/ready")
    assert code == 503
    assert body["ready"] is False
    assert body["dependencies"]["postgres"]["status"] == "unhealthy"

    serialized = json.dumps(body)
    for secret in ("supersecret", "secretuser", "db.internal", "postgresql://", "OperationalError"):
        assert secret not in serialized


def test_health_ready_redis_and_kafka_optional_vs_required_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "readiness_rk.db"
    _create_temp_sqlite_db(db_file)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setattr(readiness, "is_postgres_configured", lambda: False)

    mock_redis_client = MagicMock()
    mock_redis_client.ping.side_effect = ConnectionError("redis down")
    mock_redis_cls = MagicMock()
    mock_redis_cls.Redis.from_url.return_value = mock_redis_client
    monkeypatch.setattr(readiness, "redis_lib", mock_redis_cls)
    monkeypatch.setattr(readiness.settings, "redis_url", "redis://secret-host:6379/0")
    monkeypatch.setattr(readiness.settings, "kafka_enabled", True)
    monkeypatch.setattr(readiness.kafka_producer, "is_connected", lambda timeout=1.5: False)

    # Optional (default): overall readiness remains 200
    monkeypatch.setattr(readiness.settings, "redis_required", False)
    monkeypatch.setattr(readiness.settings, "kafka_required", False)
    code_opt, body_opt = _request_app("GET", "/health/ready")
    assert code_opt == 200
    assert body_opt["ready"] is True
    assert body_opt["dependencies"]["redis"]["status"] == "unhealthy"
    assert body_opt["dependencies"]["kafka"]["status"] == "unhealthy"
    mock_redis_client.close.assert_called()

    # Required: fails with 503
    monkeypatch.setattr(readiness.settings, "redis_required", True)
    monkeypatch.setattr(readiness.settings, "kafka_required", True)
    code_req, body_req = _request_app("GET", "/health/ready")
    assert code_req == 503
    assert body_req["ready"] is False


def test_dependency_timeout_isolation() -> None:
    async def _slow_pg() -> dict[str, Any]:
        await asyncio.sleep(0.3)
        return {"status": "healthy", "enabled": True, "pgvector_enabled": True}

    async def _run() -> None:
        orig_cfg = readiness.is_postgres_configured
        orig_health = readiness.check_postgres_health
        try:
            readiness.is_postgres_configured = lambda: True
            readiness.check_postgres_health = _slow_pg
            res = await readiness.check_postgres_readiness(timeout_seconds=0.05)
            assert res["status"] == "timeout"
            assert res["enabled"] is True
            assert res["required"] is True
            assert res["duration_ms"] >= 40.0
        finally:
            readiness.is_postgres_configured = orig_cfg
            readiness.check_postgres_health = orig_health

    asyncio.run(_run())


def test_live_postgres_readiness_on_stage_v3_mig_test(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_url = os.environ.get("LIVE_POSTGRES_TEST_URL")
    if not live_url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set")

    db_file = tmp_path / "readiness_live_pg.db"
    _create_temp_sqlite_db(db_file)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setattr(readiness.settings, "redis_url", "")
    monkeypatch.setattr(readiness.settings, "kafka_enabled", False)

    async def _run() -> None:
        await pg.dispose_postgres_engine()
        pg.init_postgres_engine(database_url=live_url)
        try:
            payload = await readiness.evaluate_runtime_readiness()
            assert payload["ready"] is True
            assert payload["dependencies"]["postgres"]["status"] == "healthy"
            assert payload["dependencies"]["postgres"]["pgvector_enabled"] is True
            assert payload["dependencies"]["sqlite"]["status"] == "healthy"
        finally:
            await pg.dispose_postgres_engine()
            assert pg.get_postgres_engine() is None

    asyncio.run(_run())
