"""Migration & live catalog tests for 0003_identity_sessions."""
import asyncio
import contextlib
import hashlib
import io
import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import postgres as pg

BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
ALEMBIC_INI = os.path.join(BACKEND_DIR, "alembic.ini")


def _make_offline_config(stdout_buf: io.StringIO) -> Config:
    cfg = Config(ALEMBIC_INI, stdout=stdout_buf)
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    return cfg


def test_alembic_revision_chain_includes_0003():
    cfg = Config(ALEMBIC_INI)
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    script = ScriptDirectory.from_config(cfg)

    rev_ids = [r.revision for r in script.walk_revisions()]
    assert rev_ids == [
        "0003_identity_sessions",
        "0002_core_schema",
        "0001_enable_pgvector",
    ]
    assert script.get_current_head() == "0003_identity_sessions"
    assert script.get_revision("0003_identity_sessions").down_revision == "0002_core_schema"


def test_0003_offline_upgrade_and_downgrade_sql():
    up_buf = io.StringIO()
    with contextlib.redirect_stdout(up_buf):
        command.upgrade(_make_offline_config(up_buf), "0002_core_schema:0003_identity_sessions", sql=True)
    up_sql = up_buf.getvalue()

    for col in ("id", "token_hash", "last_used_at", "revoked_at", "revoked_reason"):
        assert f"ADD COLUMN {col}" in up_sql
    assert "uq_user_sessions_token_hash" in up_sql
    assert "idx_user_sessions_user_active" in up_sql
    assert "idx_user_sessions_expires_at" in up_sql
    assert "ALTER COLUMN token DROP NOT NULL" in up_sql
    assert "PRIMARY KEY (id)" in up_sql
    assert "refresh_sessions" not in up_sql

    down_buf = io.StringIO()
    with contextlib.redirect_stdout(down_buf):
        command.downgrade(_make_offline_config(down_buf), "0003_identity_sessions:0002_core_schema", sql=True)
    down_sql = down_buf.getvalue()

    assert "DROP INDEX idx_user_sessions_expires_at" in down_sql
    assert "DROP INDEX idx_user_sessions_user_active" in down_sql
    assert "DROP CONSTRAINT uq_user_sessions_token_hash" in down_sql
    assert "PRIMARY KEY (token)" in down_sql
    for col in ("revoked_reason", "revoked_at", "last_used_at", "token_hash", "id"):
        assert f"DROP COLUMN {col}" in down_sql


@pytest.mark.skipif(
    not os.getenv("LIVE_POSTGRES_TEST_URL"),
    reason="LIVE_POSTGRES_TEST_URL not set; live PostgreSQL 0003 test skipped.",
)
def test_live_0003_catalog_uniqueness_and_fk_cascade():
    url = os.environ["LIVE_POSTGRES_TEST_URL"]
    assert "stage_v3_mig_test" in url, "Live 0003 test must target stage_v3_mig_test only."

    async def _run():
        pg._engine = None
        pg._session_factory = None
        engine = pg.init_postgres_engine(database_url=url)
        assert engine is not None

        uid = f"usr-t10a-{uuid.uuid4().hex[:8]}"
        sess1 = f"sess-{uuid.uuid4().hex[:8]}"
        sess2 = f"sess-{uuid.uuid4().hex[:8]}"
        tok_hash = hashlib.sha256(f"stg_tok_{uuid.uuid4().hex}".encode("utf-8")).hexdigest()

        try:
            async with engine.begin() as conn:
                # 1. Verify catalog columns & nullability
                cols_res = await conn.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'user_sessions'"
                    )
                )
                cols = {r[0]: r[1] for r in cols_res.fetchall()}
                assert cols["id"] == "NO"
                assert cols["token"] == "YES"
                assert cols["token_hash"] == "NO"
                assert cols["user_id"] == "NO"
                assert cols["role"] == "NO"
                assert cols["last_used_at"] == "YES"
                assert cols["revoked_at"] == "YES"
                assert cols["revoked_reason"] == "YES"

                # 2. Verify no refresh_sessions table
                rs_exists = (
                    await conn.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename='refresh_sessions')"
                        )
                    )
                ).scalar()
                assert rs_exists is False

                # 3. Insert synthetic user + session with NULL plaintext token
                await conn.execute(
                    text(
                        "INSERT INTO users (id, name, email, role) "
                        "VALUES (:id, 'Task10A Synthetic', :email, 'performer')"
                    ),
                    {"id": uid, "email": f"{uid}@example.test"},
                )
                await conn.execute(
                    text(
                        "INSERT INTO user_sessions (id, user_id, token_hash, role, expires_at) "
                        "VALUES (:sid, :uid, :th, 'performer', NOW() + INTERVAL '14 days')"
                    ),
                    {"sid": sess1, "uid": uid, "th": tok_hash},
                )

            # 4. Verify unique token_hash rejects duplicate
            with pytest.raises(IntegrityError):
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO user_sessions (id, user_id, token_hash, role, expires_at) "
                            "VALUES (:sid, :uid, :th, 'performer', NOW() + INTERVAL '14 days')"
                        ),
                        {"sid": sess2, "uid": uid, "th": tok_hash},
                    )

            # 5. Verify ON DELETE CASCADE removes session when synthetic user is deleted
            async with engine.begin() as conn:
                await conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
                rem = (
                    await conn.execute(
                        text("SELECT count(*) FROM user_sessions WHERE user_id = :uid"),
                        {"uid": uid},
                    )
                ).scalar()
                assert rem == 0
        finally:
            async with engine.begin() as conn:
                await conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
            await pg.dispose_postgres_engine()

    asyncio.run(_run())
