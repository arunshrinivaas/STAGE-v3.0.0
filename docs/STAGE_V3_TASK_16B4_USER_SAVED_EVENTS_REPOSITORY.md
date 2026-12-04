# STAGE v3.0.0 — Task 16B4: PostgreSQL `UserSavedEventsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `user_saved_events` (Alembic revision `20261203_0002_core_application_schema.py`)  
**Scope:** PostgreSQL async repository implementation, package export, unit & live PostgreSQL verification.

---

## 1. Schema Findings

- **PostgreSQL DDL (`20261203_0002_core_application_schema.py` L770–779):**
  - `id TEXT PRIMARY KEY`
  - `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`
  - `event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`
  - `UNIQUE (user_id, event_id)` named `uq_saved_events_user_event`
  - Indexes: `idx_saved_events_user (user_id)` and `idx_saved_events_event (event_id)`
- **SQLite & Caller Parity (`app/routers/users.py` L396–455, `app/database.py` L791–801, `app/migrations/m002_unified_listing_foundation.py` L131–141):**
  - `POST /me/saved-events/{event_id}` uses `INSERT OR IGNORE` on `UNIQUE(user_id, event_id)` — idempotent save.
  - `DELETE /me/saved-events/{event_id}` deletes by `(user_id, event_id)` — idempotent unsave.
  - `GET /me/saved-events` joins `user_saved_events se` with `events e` for `se.user_id` ordered by `se.created_at DESC`, returning `savedEventIds` and event rows.
  - No outbox or notification side effects exist.

---

## 2. Implemented Repository & Exports

Implemented in [`backend/app/repositories/user_saved_events.py`](../backend/app/repositories/user_saved_events.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- `UserSavedEventRecord(BaseModel)`: `id`, `user_id`, `event_id`, `created_at`.
- `SavedEventWithDetails(BaseModel)`: `saved_id`, `user_id`, `event_id`, `saved_at`, `event: EventRecord`.
- `UserSavedEventsRepository(BaseAsyncRepository)`:
  - `save_event(*, user_id: str, event_id: str, save_id: str | None = None) -> UserSavedEventRecord`
  - `unsave_event(*, user_id: str, event_id: str) -> bool`
  - `is_saved(*, user_id: str, event_id: str) -> bool`
  - `list_saved_event_ids(*, user_id: str, limit: int = 100, offset: int = 0) -> list[str]`
  - `list_saved_events(*, user_id: str, limit: int = 50, offset: int = 0) -> list[SavedEventWithDetails]`

### Idempotency, Ownership & Transaction Behaviour

- **Idempotency:** `save_event` executes `INSERT INTO user_saved_events (...) VALUES (...) ON CONFLICT (user_id, event_id) DO NOTHING RETURNING ...`; when a conflict suppresses insertion, it queries and returns the existing `(user_id, event_id)` row. Concurrent duplicate saves resolve cleanly to a single row. `unsave_event` returns `True` if deleted and `False` if already absent.
- **User isolation:** Every read, write, and delete is scoped by `user_id`.
- **Deterministic ordering & pagination:** `list_saved_events` and `list_saved_event_ids` order by `created_at DESC, id DESC` with bounded `limit` (`1..500`) and `offset` (`>= 0`).
- **Associated event retrieval:** `list_saved_events` performs an inner `JOIN events e ON se.event_id = e.id` and validates rows with `EventRecord` from `app.repositories.events` without duplicating event business logic.
- **Transaction ownership:** Uses the caller-provided `AsyncSession` and never calls `commit()` or `rollback()`.
- **Exception translation:** Maps PK `id` collisions (`23505`) to `DuplicateEntityError`, FK violations (`23503`) to `RepositoryIntegrityError`, empty `user_id`/`event_id` to `ValueError`, and driver/SQLAlchemy errors to `RepositoryQueryError`.

---

## 3. Test Execution & Recorded Failures

Test file: [`backend/test_postgres_user_saved_events_repository.py`](../backend/test_postgres_user_saved_events_repository.py)  
Target database: `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`

### Failed Test Executions (Subsequently Corrected)

1. **Run 1 (`3 failed, 18 passed`):** `test_live_save_idempotency_unsave_user_isolation_and_fk`, `test_live_listing_ordering_pagination_and_cascade_delete`, and `test_live_concurrent_duplicate_saves_and_rollback` failed during test-fixture user seeding with `CheckViolationError` on `ck_users_role` because `_seed_user` passed `role='patron'`, which is not in `('performer', 'provider', 'audience', 'organiser', 'admin')`.
2. **Run 2 (`3 failed, 18 passed`):** Updated `_seed_user` to `role='user'`, which still violated `ck_users_role` (`'audience'` is the canonical non-organiser user role). Fixed by changing `_seed_user` to `role='audience'`.
3. **Run 3 (`1 failed, 20 passed`):** `test_live_save_idempotency_unsave_user_isolation_and_fk` failed on the second FK assertion (`nonexistent-event`) with `RepositoryQueryError: DBAPIError` because the preceding `RepositoryIntegrityError` (`nonexistent-user`) had aborted the PostgreSQL transaction in the same `_session_scope`. Fixed by placing each expected-FK-failure call in its own `_session_scope` so the aborted transaction rolls back cleanly.

### Final Passing Run

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_user_saved_events_repository.py \
  test_postgres_events_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** `21 passed in 1.44s` (5 tests in `test_postgres_user_saved_events_repository.py`: 2 unit + 3 live; 16 regression tests across `events`, `repository_foundation`, and `core_schema`).

---

## 4. Limitations & Runtime Boundary

- SQLite (`stage.db`) remains the active runtime database; `backend/app/routers/users.py` still queries SQLite directly until runtime cutover.
- `list_saved_events` returns `EventRecord` models; router-level JSON camelCase serialization (`row_to_event` shape) remains in `app/routers/events.py` / `app/routers/users.py` and is out of scope for the repository layer.
