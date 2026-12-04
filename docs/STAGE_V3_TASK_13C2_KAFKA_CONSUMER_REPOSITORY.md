# STAGE v3.0.0 — Task 13C2: PostgreSQL KafkaConsumerRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `processed_events` (`20261203_0002_core_application_schema.py`)

---

## 1. Summary of Changes

1. **Implemented [`backend/app/repositories/kafka_consumers.py`](../backend/app/repositories/kafka_consumers.py)**
   - Typed Pydantic models:
     - `ProcessedEventRecord` (`consumer_group`, `event_id`, `processed_at`)
     - `RecordProcessedResult` (`inserted: bool`, `record: ProcessedEventRecord | None`)
   - `KafkaConsumerRepository(BaseAsyncRepository)`:
     - `is_event_processed(consumer_group, event_id) -> bool` — Checks composite PK `(consumer_group, event_id)` in `processed_events`.
     - `record_event_processed(consumer_group, event_id, on_conflict_ignore=True) -> RecordProcessedResult` — Atomically inserts `(consumer_group, event_id)` using `ON CONFLICT (consumer_group, event_id) DO NOTHING RETURNING ...` when `on_conflict_ignore=True` (returning `inserted=False` on duplicates without aborting the caller's transaction), or raises `DuplicateEntityError` on `IntegrityError` when `on_conflict_ignore=False`.
     - `get_processed_event(consumer_group, event_id) -> ProcessedEventRecord | None` — Fetches a single record by composite PK.
     - `list_processed_events(consumer_group=None, event_id=None, limit=50) -> list[ProcessedEventRecord]` — Lists processed event records filtered by consumer group and/or event ID.
     - `count_processed_events(consumer_group=None) -> int` — Counts processed events globally or per consumer group.

2. **Exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py)**
   - Added `ProcessedEventRecord`, `RecordProcessedResult`, and `KafkaConsumerRepository` to package exports and `__all__`.

3. **Added [`backend/test_postgres_kafka_consumer_repository.py`](../backend/test_postgres_kafka_consumer_repository.py)**
   - Unit tests for caller transaction ownership (never calls `commit()` or `rollback()`) and exception translation (`IntegrityError` → `DuplicateEntityError`, `SQLAlchemyError` → `RepositoryQueryError`).
   - Live PostgreSQL integration tests on `stage_v3_mig_test` covering new record insertion, duplicate detection, PK uniqueness enforcement, independent `stage-notifications` and `stage-analytics` processing of the same `event_id`, concurrent duplicate insertion idempotency, transaction rollback isolation, caller-controlled commit visibility, and check-then-record consumer idempotency semantics.

---

## 2. Idempotency, Concurrency & Transaction Ownership

- **Composite Identity:** Uses the existing `PRIMARY KEY (consumer_group, event_id)` on `processed_events`, allowing `stage-notifications` and `stage-analytics` to track processing independently for the same `event_id`.
- **Concurrency Safety:** `INSERT ... ON CONFLICT (consumer_group, event_id) DO NOTHING RETURNING ...` ensures concurrent deliveries for the same `(consumer_group, event_id)` never create duplicate rows and never poison the caller's PostgreSQL transaction.
- **Database-Commit-Before-Offset-Commit:** `KafkaConsumerRepository` never calls `session.commit()` or `session.rollback()`. Callers (such as notification creation in `stage-notifications` or analytics ingestion in `stage-analytics`) execute domain writes and `record_event_processed` inside a single `AsyncSession` transaction, commit the PostgreSQL transaction first, and only then commit the Kafka offset. If the database transaction rolls back, `processed_events` is not recorded.

---

## 3. Verification Results

Executed against `stage_v3_mig_test` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test`):

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** `35 passed in 1.53s` (0 failed, 0 skipped).
- **Runtime Boundary Check:** Existing SQLite runtime (`backend/app/services/kafka_consumers.py`, notification processing, outbox, Redis, routers, Alembic migrations, and `stage.db`) remain untouched.
