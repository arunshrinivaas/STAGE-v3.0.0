# STAGE v3.0.0 — Task 13C1: PostgreSQL OutboxRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `event_outbox`, `outbox_redrive_history` (`20261203_0002_core_application_schema.py`)

---

## 1. Summary of Changes

1. **Implemented [`backend/app/repositories/outbox.py`](../backend/app/repositories/outbox.py)**
   - Pydantic record models:
     - `OutboxEventRecord` (validates and coerces `JSONB` `payload` dicts)
     - `OutboxRedriveRecord`
     - `OutboxMetricsRecord`
     - `OutboxStatus = Literal["pending", "claimed", "published", "dead_letter"]`
   - `OutboxRepository(BaseAsyncRepository)` (caller-owned transactions; never calls `commit()` or `rollback()`):
     - `record_event(...)` — Inserts into `event_outbox` with `CAST(:payload AS jsonb)` and `RETURNING`; translates `IntegrityError` to `DuplicateEntityError` and `SQLAlchemyError` to `RepositoryQueryError`.
     - `get_by_id(event_id)` — Fetches a single outbox event or `None`.
     - `list_events(status, event_type, aggregate_type, aggregate_id, limit)` — Supports aggregate/type/status filtering.
     - `get_pending_events(limit, max_attempts)` — Returns claimable pending or expired-claim events ordered by `created_at ASC`.
     - `claim_pending_batch(publisher_id, limit, claim_timeout_seconds, max_attempts)` — Atomic `WITH candidates AS (... FOR UPDATE SKIP LOCKED) UPDATE event_outbox ... RETURNING` batch claim.
     - `mark_published(event_id, publisher_id)` — Transitions event to `'published'` with `published_at = NOW()`.
     - `record_failure(event_id, error_message, max_attempts, publisher_id)` — Truncates `last_error` to 500 characters, increments `attempts`, clears claim columns, and transitions to `'dead_letter'` when `attempts + 1 >= max_attempts`.
     - `redrive_event(event_id, redriven_by, reason)` — Locks row with `FOR UPDATE`, enforces `EntityNotFoundError` if missing and `ValueError` if already published, appends audit record to `outbox_redrive_history`, and resets `event_outbox` to `'pending'` with `attempts = 0`.
     - `get_redrive_history(event_id, limit)` — Returns redrive audit entries newest first.
     - `get_dead_letter_events(limit)` — Lists dead-lettered events.
     - `get_metrics()` — Aggregates counts, `oldest_pending_age_seconds`, and `last_published_at`.

2. **Exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py)**
   - Added `OutboxStatus`, `OutboxEventRecord`, `OutboxRedriveRecord`, `OutboxMetricsRecord`, and `OutboxRepository` to package exports and `__all__`.

3. **Added [`backend/test_postgres_outbox_repository.py`](../backend/test_postgres_outbox_repository.py)**
   - Unit tests for caller transaction ownership (no commit/rollback), `DuplicateEntityError` wrapping on `IntegrityError`, `RepositoryQueryError` wrapping on `SQLAlchemyError`, and `redrive_event` missing/already-published guards.
   - Live PostgreSQL integration tests (scoped to `LIVE_POSTGRES_TEST_URL` targeting `stage_v3_mig_test` with per-test cleanup by unique prefix) covering insert/fetch/filter, duplicate `event_id`, pending/claim lifecycle, 2-worker concurrent `FOR UPDATE SKIP LOCKED` claim isolation, publish & metrics, failure/retry/500-char truncation/dead-letter/redrive history, and transaction rollback isolation.

---

## 2. Verification Results

Executed against `stage_v3_mig_test` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test`):

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** `28 passed in 1.41s` (0 failed, 0 skipped).
- **Runtime Boundary Check:** Existing SQLite runtime (`backend/app/services/outbox.py`, `backend/app/services/outbox_publisher.py`, routers, Alembic migrations, and `stage.db`) remain untouched.
