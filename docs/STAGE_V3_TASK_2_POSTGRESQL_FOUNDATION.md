# STAGE v3.0.0 — Task 2: PostgreSQL Infrastructure Foundation

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)

---

## 1. Files Created and Modified

### Modified
- `backend/requirements.txt` — Pinned SQLAlchemy 2.x (with asyncio extra), `asyncpg`, `alembic`, and `pgvector`.
- `backend/app/config.py` — Added optional `DATABASE_URL`, `PG_POOL_SIZE`, `PG_MAX_OVERFLOW`, `PG_POOL_TIMEOUT`, `PG_POOL_RECYCLE` settings plus `mask_database_url()` and `get_postgres_database_url()`.
- `backend/app/main.py` — Added non-blocking `init_postgres_engine()` on startup (no-op when `DATABASE_URL` is unset) and `await dispose_postgres_engine()` on shutdown.

### Created
- `backend/app/postgres.py` — Isolated PostgreSQL async engine, `async_sessionmaker`, `get_async_db` FastAPI dependency, lifecycle management, and `check_postgres_health()`.
- `backend/app/pgvector_foundation.py` — `PostgresBase` declarative base with constraint naming convention, `EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"`, `EMBEDDING_DIMENSION = 384`, `create_vector_type(dim=384)`, and `cosine_distance()`.
- `backend/alembic.ini` — Isolated Alembic configuration reading `DATABASE_URL` dynamically from application settings.
- `backend/alembic/env.py` — Async Alembic migration environment (`async_engine_from_config` + `PostgresBase.metadata`).
- `backend/alembic/script.py.mako` — Standard Alembic revision template.
- `backend/alembic/versions/20261203_0001_enable_pgvector_extension.py` — Initial revision `0001_enable_pgvector` enabling `CREATE EXTENSION IF NOT EXISTS vector;`.
- `backend/test_postgres_foundation.py` — Isolated unit and foundation tests.

---

## 2. Dependency Versions Selected

Added to `backend/requirements.txt`:
- `sqlalchemy[asyncio]==2.0.52` (matches installed SQLAlchemy 2.0.52; `[asyncio]` includes `greenlet` without adding another DB driver)
- `asyncpg==0.30.0` (single async PostgreSQL driver)
- `alembic==1.19.1` (matches installed Alembic 1.19.1)
- `pgvector==0.5.0` (matches installed pgvector 0.5.0)

---

## 3. PostgreSQL Architecture and Connection Lifecycle

- **Lazy & Optional Initialization:** `init_postgres_engine()` in `backend/app/postgres.py` checks `get_postgres_database_url()`. When `DATABASE_URL` is unset, it logs that SQLite-only mode remains active and returns `None` without opening connections or failing startup.
- **Pooling:** When `DATABASE_URL` is set, `create_postgres_engine()` normalizes `postgres://` or `postgresql://` to `postgresql+asyncpg://` and constructs an `AsyncEngine` with `pool_size` (default `5`), `max_overflow` (default `10`), `pool_timeout` (default `30.0`), `pool_recycle` (default `1800`), and `pool_pre_ping=True`.
- **Session Management:** `create_postgres_session_factory()` binds `async_sessionmaker(class_=AsyncSession, expire_on_commit=False, autoflush=False)`. `get_async_db()` yields a transactional session with automatic commit/rollback.
- **Disposal & Health:** `dispose_postgres_engine()` cleanly disposes the engine during FastAPI `lifespan` shutdown. `check_postgres_health()` verifies `SELECT 1` and `pg_extension` for `vector` without exposing credentials (`mask_database_url()`).

---

## 4. Alembic Configuration and Migration Details

- `backend/alembic.ini` leaves `sqlalchemy.url` blank and configures `script_location = alembic`, `path_separator = os`.
- `backend/alembic/env.py` resolves `DATABASE_URL` via `app.config.get_postgres_database_url()`, targets `PostgresBase.metadata`, and supports both offline SQL generation and online `asyncpg` execution.
- `backend/alembic/versions/20261203_0001_enable_pgvector_extension.py` (`revision = "0001_enable_pgvector"`, `down_revision = None`) executes `CREATE EXTENSION IF NOT EXISTS vector;` on `upgrade()` and `DROP EXTENSION IF EXISTS vector;` on `downgrade()`.
- Existing SQLite migrations `backend/app/migrations/m001`–`m008` were **not** modified or removed.

---

## 5. Tests Executed and Exact Results

Command executed in `backend/`:
```bash
python3 -m pytest -v test_postgres_foundation.py
```

Result: **`5 passed, 2 skipped in 0.44s`**
- `test_config_parsing_and_url_masking` — **PASSED**
- `test_missing_database_url_preserves_sqlite_startup` — **PASSED**
- `test_async_engine_session_factory_and_disposal_with_mocked_driver` — **PASSED**
- `test_real_asyncpg_engine_construction_and_disposal` — **SKIPPED**
- `test_alembic_config_and_pgvector_revision_loading` — **PASSED**
- `test_pgvector_type_and_dimension_configuration` — **PASSED**
- `test_live_postgres_connectivity_and_pgvector` — **SKIPPED**

---

## 6. Skipped Tests and Reasons

1. `test_real_asyncpg_engine_construction_and_disposal`: Skipped via `pytest.importorskip("asyncpg")` because `asyncpg` (and `greenlet`) are not installed in the current system Python environment (dependency installation is prohibited in this task). Engine construction, session factory binding, and disposal wiring are still verified via `test_async_engine_session_factory_and_disposal_with_mocked_driver`.
2. `test_live_postgres_connectivity_and_pgvector`: Skipped because `LIVE_POSTGRES_TEST_URL` is not set and no live PostgreSQL server is running/started in this task.

---

## 7. Confirmation That SQLite Behavior Remains Unchanged

- `backend/app/database.py`, `get_db()`, `init_db()`, `backend/app/migrations/m001`–`m008`, all routers, and all domain services remain completely untouched.
- `test_missing_database_url_preserves_sqlite_startup` verified that when `DATABASE_URL` is unset, PostgreSQL remains inactive while SQLite `init_db(apply_migrations_flag=False)` initializes `users`, `financial_settlements`, and all core tables against an isolated temporary SQLite file.

---

## 8. `git status --short`

```text
 M backend/app/config.py
 M backend/app/main.py
 M backend/requirements.txt
?? backend/alembic.ini
?? backend/alembic/
?? backend/app/pgvector_foundation.py
?? backend/app/postgres.py
?? backend/test_postgres_foundation.py
?? docs/STAGE_V3_MILESTONE_0_BASELINE_AUDIT.md
?? docs/STAGE_V3_MILESTONE_1_ARCHITECTURE_BLUEPRINT.md
?? docs/STAGE_V3_TASK_1_POSTGRESQL_READINESS.md
?? docs/STAGE_V3_TASK_2_POSTGRESQL_FOUNDATION.md
```
