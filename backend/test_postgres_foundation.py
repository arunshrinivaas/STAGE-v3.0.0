"""Isolated unit & foundation tests for STAGE v3.0.0 PostgreSQL 16 + pgvector layer."""
import asyncio
import importlib.util
import os
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, Integer

from app import config as app_config
from app import postgres as pg
from app.database import get_db_path, init_db
from app.pgvector_foundation import (
    EMBEDDING_DIMENSION,
    EMBEDDING_MODEL_NAME,
    PostgresBase,
    cosine_distance,
    create_vector_type,
)


def _reset_pg_globals():
    pg._engine = None
    pg._session_factory = None


def test_config_parsing_and_url_masking(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://stage_user:supersecret@db.internal:5432/stage_v3")
    monkeypatch.setenv("PG_POOL_SIZE", "8")
    monkeypatch.setenv("PG_MAX_OVERFLOW", "16")
    monkeypatch.setenv("PG_POOL_TIMEOUT", "45.0")
    monkeypatch.setenv("PG_POOL_RECYCLE", "900")

    s = app_config.Settings()
    assert s.database_url == "postgres://stage_user:supersecret@db.internal:5432/stage_v3"
    assert s.pg_pool_size == 8
    assert s.pg_max_overflow == 16
    assert s.pg_pool_timeout == 45.0
    assert s.pg_pool_recycle == 900

    normalized = app_config.get_postgres_database_url()
    assert normalized == "postgresql+asyncpg://stage_user:supersecret@db.internal:5432/stage_v3"

    masked = app_config.mask_database_url(normalized)
    assert "supersecret" not in masked
    assert "stage_user:***@" in masked
    assert "db.internal:5432/stage_v3" in masked


def test_missing_database_url_preserves_sqlite_startup(monkeypatch, tmp_path):
    _reset_pg_globals()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(app_config.settings, "database_url", None)

    # PostgreSQL remains inactive without raising
    assert pg.is_postgres_configured() is False
    assert pg.init_postgres_engine() is None
    assert pg.get_postgres_engine() is None
    assert pg.get_session_factory() is None

    health = asyncio.run(pg.check_postgres_health())
    assert health["status"] == "not_configured"
    assert health["enabled"] is False

    # SQLite startup continues to work normally against isolated temp DB
    temp_db = str(tmp_path / "sqlite_preserved.db")
    monkeypatch.setenv("STAGE_TEST_MODE", "1")
    monkeypatch.setenv("DATABASE_PATH", temp_db)
    assert get_db_path() == temp_db
    init_db(apply_migrations_flag=False)
    conn = sqlite3.connect(temp_db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()}
    conn.close()
    assert "users" in tables
    assert "financial_settlements" in tables


def test_async_engine_session_factory_and_disposal_with_mocked_driver(monkeypatch):
    _reset_pg_globals()
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@localhost:5432/stage_test")

    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    fake_factory = MagicMock()

    with patch("app.postgres.create_async_engine", return_value=fake_engine) as mock_cae, \
         patch("app.postgres.async_sessionmaker", return_value=fake_factory) as mock_asm:
        engine = pg.init_postgres_engine()
        assert engine is fake_engine
        assert pg.get_postgres_engine() is fake_engine
        assert pg.get_session_factory() is fake_factory

        mock_cae.assert_called_once()
        call_args, call_kwargs = mock_cae.call_args
        assert call_args[0] == "postgresql+asyncpg://user:pw@localhost:5432/stage_test"
        assert call_kwargs["pool_pre_ping"] is True
        assert call_kwargs["pool_size"] == app_config.settings.pg_pool_size

        mock_asm.assert_called_once()

        asyncio.run(pg.dispose_postgres_engine())
        fake_engine.dispose.assert_awaited_once()
        assert pg.get_postgres_engine() is None
        assert pg.get_session_factory() is None


def test_real_asyncpg_engine_construction_and_disposal(monkeypatch):
    pytest.importorskip("asyncpg")
    pytest.importorskip("greenlet")
    _reset_pg_globals()
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pw@127.0.0.1:5432/stage_test")

    engine = pg.init_postgres_engine()
    assert engine is not None
    assert pg.get_session_factory() is not None
    asyncio.run(pg.dispose_postgres_engine())
    assert pg.get_postgres_engine() is None


def test_alembic_config_and_pgvector_revision_loading():
    backend_dir = os.path.abspath(os.path.dirname(__file__))
    alembic_ini = os.path.join(backend_dir, "alembic.ini")
    assert os.path.exists(alembic_ini)

    cfg = Config(alembic_ini)
    cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    script = ScriptDirectory.from_config(cfg)

    revisions = list(script.walk_revisions())
    assert len(revisions) >= 1
    assert "0001_enable_pgvector" in {r.revision for r in revisions}
    head_rev = script.get_current_head()
    assert head_rev is not None


def test_pgvector_type_and_dimension_configuration():
    assert EMBEDDING_MODEL_NAME == "sentence-transformers/all-MiniLM-L6-v2"
    assert EMBEDDING_DIMENSION == 384

    vec_type = create_vector_type()
    assert isinstance(vec_type, Vector)
    assert vec_type.dim == 384

    with pytest.raises(ValueError):
        create_vector_type(0)

    class _SampleVec(PostgresBase):
        __tablename__ = "sample_vec_test"
        id = Column(Integer, primary_key=True)
        embedding = Column(create_vector_type(384), nullable=False)

    assert _SampleVec.__table__.c.embedding.type.dim == 384
    expr = cosine_distance(_SampleVec.embedding, [0.0] * 384)
    assert expr is not None


@pytest.mark.skipif(
    not os.getenv("LIVE_POSTGRES_TEST_URL"),
    reason="LIVE_POSTGRES_TEST_URL not set; live PostgreSQL integration test skipped.",
)
def test_live_postgres_connectivity_and_pgvector():
    pytest.importorskip("asyncpg")
    _reset_pg_globals()
    pg.init_postgres_engine(database_url=os.environ["LIVE_POSTGRES_TEST_URL"])
    try:
        health = asyncio.run(pg.check_postgres_health())
        assert health["status"] == "healthy"
    finally:
        asyncio.run(pg.dispose_postgres_engine())
