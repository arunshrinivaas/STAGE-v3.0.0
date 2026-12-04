# STAGE v3.0.0 — Task 9: PostgreSQL Repository Layer Foundation

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)

---

## 1. Architecture & Layer Separation

The v3.0.0 PostgreSQL data-access architecture separates responsibilities into four layers:

1. **Session & Pool Management (`backend/app/postgres.py`):**
   - Owns the single `AsyncEngine` (`pool_size`, `max_overflow`, `pool_timeout`, `pool_recycle`, `pool_pre_ping=True`) and `async_sessionmaker(expire_on_commit=False, autoflush=False)`.
   - `get_async_db()` yields an `AsyncSession` per request, commits on clean exit, rolls back on exception, and closes the session on context exit.
2. **Repository Layer (`backend/app/repositories/`):**
   - `exceptions.py`: `RepositoryError`, `EntityNotFoundError`, `DatabaseUnavailableError`, `RepositoryQueryError`.
   - `base.py`: `BaseAsyncRepository` (takes an injected `AsyncSession`, executes parameterized queries via `_fetch_one_mapping` / `_fetch_all_mappings`, wraps `SQLAlchemyError` into `RepositoryQueryError` with `__cause__`, and **never** calls `commit()` or `rollback()`), plus `get_repository(repo_cls)` FastAPI dependency factory (`Depends(get_async_db)`).
   - `venue_prototype.py`: **PROTOTYPE** `VenueReadPrototypeRepository` + typed `VenueRecord` Pydantic model demonstrating `get_by_id(venue_id)` against PostgreSQL `stage_venues`.
3. **Domain / Business Services (Unchanged in Task 9):**
   - Own multi-repository orchestration, `Decimal` financial invariants, outbox recording, and explicit transaction boundaries.
4. **API Routers (Unchanged in Task 9):**
   - Own HTTP serialization, auth/RBAC (`ActorContext`), and dependency injection (`Depends(get_repository(...))`).

---

## 2. Session Lifecycle & Transaction Ownership

- **Startup:** `app/main.py` (`lifespan`) calls `init_postgres_engine()` (no-op if `DATABASE_URL` is unset).
- **Per-Request / Unit of Work:** `get_async_db()` opens a session from `_session_factory`, yields it to the router/service/repositories, commits on success, or rolls back on any raised exception.
- **Shutdown:** `lifespan` calls `await dispose_postgres_engine()`.
- **Synchronous/Asynchronous Boundary:** Existing SQLite `database.py` (`get_db()`) remains synchronous and untouched. New PostgreSQL repositories are strictly `async def` using `AsyncSession`.

---

## 3. Files Created

- `backend/app/repositories/__init__.py`
- `backend/app/repositories/exceptions.py`
- `backend/app/repositories/base.py`
- `backend/app/repositories/venue_prototype.py` *(explicitly labeled PROTOTYPE)*
- `backend/test_postgres_repository_foundation.py`
- `docs/STAGE_V3_TASK_9_POSTGRESQL_REPOSITORY_FOUNDATION.md`

*(No existing routers, domain services, SQLite files, `.env` files, or migrations were modified.)*

---

## 4. Test Results

Command executed in `backend/`:
```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/python -m pytest -v test_postgres_repository_foundation.py test_postgres_foundation.py test_postgres_core_schema.py
```

Result: **`19 passed in 1.06s`** (`0` failed, `0` skipped)
- `test_postgres_repository_foundation.py` (**6 passed**):
  - `test_repository_construction_requires_session`
  - `test_typed_return_and_parameterized_query_without_commit`
  - `test_missing_record_and_empty_id_behavior`
  - `test_exception_propagation_wraps_sqlalchemy_error`
  - `test_session_injection_and_transaction_ownership_commit_and_rollback`
  - `test_live_prototype_venue_read_on_stage_v3_mig_test` *(read-only query against `stage_v3_mig_test`, no data inserted)*
- `test_postgres_foundation.py` (**7 passed**)
- `test_postgres_core_schema.py` (**6 passed**)

---

## 5. Remaining SQLite Dependencies & Limitations

- All 16 production routers (`auth`, `events`, `venues`, `causes`, `settlements`, `passes`, `ucg`, etc.), all domain services, `outbox_publisher`, `kafka_consumers`, and ADK specialist tools still use synchronous `app.database.get_db()` (SQLite).
- `VenueReadPrototypeRepository` is a read-only prototype; no write repositories or domain service ports exist yet.

---

## 6. Recommended Domain Migration Sequence

1. **Identity & Sessions (`users`, `user_sessions`, `user_settings`)** — paired with Argon2id + JWT/refresh cookie hardening.
2. **Venues & Causes (`stage_venues`, `causes`, `cause_change_history`)** — low write contention, clean read/write repository extraction.
3. **Events, Requests & Talent (`events`, `performance_requests`, `performer_talent_applications`)** — enforce `ck_events_canonical_matrix` and `SELECT ... FOR UPDATE`.
4. **Bookings, Passes & Settlements (`bookings`, `digital_passes`, `pass_checkins`, `contributions`, `financial_settlements`, `settlement_allocations`, `settlement_ledger`)** — atomic `FOR UPDATE` locking + exact `NUMERIC(14, 2)` `Decimal` parity.
5. **Outbox, Kafka Consumers & UCG (`event_outbox`, `processed_events`, `user_devices`, `ucg_*`)** — `FOR UPDATE SKIP LOCKED` outbox claiming.
6. **pgvector Civic RAG & ADK Durable Sessions** — replace ChromaDB & `InMemorySessionService`.
