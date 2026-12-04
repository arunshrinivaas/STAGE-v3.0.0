# STAGE v3.0.0 — Task 14B2: PostgreSQL DeadLetterRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `consumer_dead_letter_events` (`20261203_0002_core_application_schema.py`)

---

## 1. Implemented Methods & Upsert Semantics

### [`backend/app/repositories/dead_letters.py`](../backend/app/repositories/dead_letters.py)
- **Typed Models:** `DeadLetterStatus = Literal["unresolved", "resolved", "ignored"]`, `DeadLetterResolutionAction = Literal["resolved", "ignored"]`, `ConsumerDeadLetterRecord`.
- **`DeadLetterRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; never calls `commit()` or `rollback()`):
  - `record_failure(...) -> ConsumerDeadLetterRecord` — Inserts or atomically upserts on the composite unique key `(consumer_group, event_id, failure_category)` (`idx_consumer_dlq_event`). When `upsert_on_conflict=True` (default), `ON CONFLICT (consumer_group, event_id, failure_category) DO UPDATE` increments `attempts`, updates `last_seen_at = NOW()` and `error_message`, and preserves existing `payload` when the new payload is `None` (`COALESCE(EXCLUDED.payload, consumer_dead_letter_events.payload)`). When `upsert_on_conflict=False`, duplicate keys raise `DuplicateEntityError`.
  - `get_by_id(failure_id) -> ConsumerDeadLetterRecord | None` — Retrieves a DLQ record by primary key `id`.
  - `get_by_key(consumer_group, event_id, failure_category) -> ConsumerDeadLetterRecord | None` — Retrieves by composite unique key.
  - `list_failures(consumer_group=None, event_id=None, failure_category=None, status="unresolved", limit=50, offset=0) -> list[ConsumerDeadLetterRecord]` — Lists filtered DLQ records ordered by `last_seen_at DESC, id DESC`.
  - `count_failures(consumer_group=None, failure_category=None, status="unresolved") -> int` — Counts matching DLQ records.
  - `resolve_failure(failure_id, resolved_by, action="resolved", note=None) -> ConsumerDeadLetterRecord` — Validates `action in ("resolved", "ignored")` (`ValueError` otherwise), sets `status`, `resolved_by`, `resolved_at = NOW()`, and `resolution_note`, raising `EntityNotFoundError` if missing.

Exported `DeadLetterStatus`, `DeadLetterResolutionAction`, `ConsumerDeadLetterRecord`, and `DeadLetterRepository` from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 2. Critical Failure-Persistence Limitation & Future Safe Integration Design

### Observed Current Behavior (`process_notification_event`)
In [`backend/app/services/kafka_consumers.py`](../backend/app/services/kafka_consumers.py#L1289-L1309), when an unexpected exception occurs during recipient resolution, `process_notification_event` calls `record_consumer_failure(..., failure_category="processing_exception")` **on the same database connection (`conn`)**, and immediately executes `raise exc`. Because the caller wraps `self.handler_fn(conn, event_dict)` in `with get_db() as conn:`, raising `exc` rolls back `conn` — discarding both the partial business work **and** the `processing_exception` DLQ row.

`DeadLetterRepository` intentionally remains strictly transaction-neutral (using only the caller's `AsyncSession` with no internal commits) so it does not mask this behavior or break caller-owned transactions.

### Future Safe Runtime Integration Design
When migrating `KafkaConsumerWorker` to PostgreSQL in a later runtime task:
1. **Separate Transaction Boundaries:** Roll back the failed business/notification `AsyncSession` first, then open a **separate, bounded `AsyncSession` transaction** to call `DeadLetterRepository.record_failure(...)` and commit only the DLQ record.
2. **Terminal vs. Transient Categories:**
   - For terminal/poison-pill categories (`invalid_payload`, `unknown_event_type`, `missing_entity`, `recipient_resolution_failure`), persist the DLQ record (and `KafkaConsumerRepository.record_event_processed` where appropriate), commit PostgreSQL, and **then** commit the Kafka offset.
   - For transient `processing_exception` failures, commit the DLQ record in the separate bounded transaction and **do not** commit the Kafka offset until retry policy or max-attempt threshold dictates skipping/dead-lettering.
3. **Crash Window & Duplicate Prevention:** If the process crashes after committing the DLQ record and before committing the Kafka offset, Kafka redelivery will re-trigger `DeadLetterRepository.record_failure`; the atomic `ON CONFLICT (consumer_group, event_id, failure_category) DO UPDATE` upsert guarantees no duplicate DLQ rows are created.

---

## 3. Verification Results

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_dead_letter_repository.py \
  test_postgres_analytics_repository.py \
  test_postgres_cache_metadata_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **53 passed in 2.06s** (0 failed, 0 skipped).
- **Runtime Boundary Check:** `kafka_consumers.py`, DLQ failure-handling flow, Kafka offset commits, existing repositories, and Alembic migrations remain untouched.
