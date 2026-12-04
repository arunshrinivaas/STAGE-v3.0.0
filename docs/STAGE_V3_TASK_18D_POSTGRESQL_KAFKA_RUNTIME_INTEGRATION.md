# STAGE v3.0.0 — Task 18D: PostgreSQL-Native Transactional Outbox & Kafka Runtime Integration

**Status:** Complete (PostgreSQL-native outbox publisher & Kafka consumers integrated alongside isolated legacy SQLite workers)

---

## 1. Files Created & Modified

- [`backend/app/services/pg_outbox_publisher.py`](../backend/app/services/pg_outbox_publisher.py) (created): `PgOutboxPublisher` + singleton `pg_outbox_publisher`.
- [`backend/app/services/pg_kafka_consumers.py`](../backend/app/services/pg_kafka_consumers.py) (created): `process_pg_notification_event`, `process_pg_analytics_event`, `PgKafkaConsumerWorker`, `PgConsumerManager`, and singleton `pg_consumer_manager`.
- [`backend/app/main.py`](../backend/app/main.py) (modified): Starts `pg_outbox_publisher` and `pg_consumer_manager` during FastAPI `lifespan` only when `settings.kafka_enabled` is `True` and PostgreSQL `get_session_factory()` is initialized; stops both gracefully before `dispose_postgres_engine()`.
- [`backend/test_postgres_event_runtime.py`](../backend/test_postgres_event_runtime.py) (created): Live PostgreSQL + mocked Kafka producer/consumer tests against `stage_v3_mig_test`.

---

## 2. Publisher Architecture

- **Claiming Strategy (`FOR UPDATE SKIP LOCKED`):** `PgOutboxPublisher.publish_pending_batch()` calls `OutboxRepository.claim_pending_batch(publisher_id=..., limit=..., claim_timeout_seconds=30, max_attempts=...)` inside a short PostgreSQL `AsyncSession` transaction, preventing concurrent publisher instances from claiming the same row.
- **Non-Blocking Kafka Relay:** Synchronous `confluent_kafka` `publish_event` (which routes partitions by `aggregate_id`) runs via `asyncio.to_thread(...)` outside any database transaction, keeping DB locks short and avoiding cross-loop `asyncpg` errors.
- **Delivery Confirmation & Failure Persistence:** `OutboxRepository.mark_published` runs in a separate short transaction **only after** `publish_event` returns delivery confirmation. On exception, `OutboxRepository.record_failure` increments `attempts`, persists `last_error`, and transitions to `dead_letter` once `attempts >= max_attempts`.
- **Crash/Interruption Recovery:** Claimed rows whose `claimed_at` lease exceeds `claim_timeout_seconds` are automatically reclaimable by surviving publishers.

---

## 3. Consumer Architecture & Offset Guarantees

- **Consumer Groups:** `PgConsumerManager` manages `stage-notifications-pg` and `stage-analytics-pg` workers (isolated from legacy SQLite `stage-notifications` and `stage-analytics` workers).
- **Transaction & Offset Ordering:** `PgKafkaConsumerWorker.process_raw_message` opens a PostgreSQL `AsyncSession`, executes the handler (`process_pg_notification_event` or `process_pg_analytics_event`) alongside `KafkaConsumerRepository.record_event_processed`, commits the PostgreSQL transaction, and **only after `session.commit()` succeeds** calls `consumer.commit(msg, asynchronous=False)`. If database operations fail, `session.rollback()` runs and the Kafka offset is **not** committed.
- **Idempotency & DLQ:** `processed_events` composite PK `(consumer_group, event_id)` suppresses duplicate deliveries without creating duplicate `notifications` or `event_analytics` rows. Malformed JSON, missing `event_id`, missing entities, and unknown event types are recorded in `consumer_dead_letter_events` via `DeadLetterRepository`.

---

## 4. Legacy Compatibility

- `outbox_publisher.py` and `kafka_consumers.py` (SQLite) were not modified or redirected.
- No dual-writing between SQLite and PostgreSQL was introduced.
- When `DATABASE_URL` is unset or `settings.kafka_enabled` is `False`, `pg_outbox_publisher` and `pg_consumer_manager` do not start.

---

## 5. Exact Test Commands, Results & Untested Assumptions

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_event_runtime.py \
  test_postgres_booking_workflow.py \
  test_postgres_financial_workflow.py \
  test_postgres_outbox_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_analytics_repository.py \
  test_postgres_dead_letter_repository.py \
  test_runtime_readiness.py
```

- **Result:** **44 passed in 6.12s** (0 failed, 0 skipped).
- **Verified Functionality:** PostgreSQL `SKIP LOCKED` concurrent claiming, lease-expiry recovery, delivery confirmation, failure/retry persistence, consumer `processed_events` deduplication, DB rollback preventing Kafka offset commit, DLQ recording, and graceful start/stop lifecycle.
- **Untested Assumptions:** Live network delivery through a running Apache Kafka broker cluster (Kafka producer/consumer calls were exercised using deterministic mocks/stubs in `test_postgres_event_runtime.py` because no live Kafka broker was started or modified during this task).

---

## 6. Remaining Limitations

- Live broker-backed E2E smoke test with both Kafka and PostgreSQL running remains to be executed in an integrated staging environment.
- Legacy SQLite `outbox_publisher` / `consumer_manager` remain active until final SQLite retirement.
