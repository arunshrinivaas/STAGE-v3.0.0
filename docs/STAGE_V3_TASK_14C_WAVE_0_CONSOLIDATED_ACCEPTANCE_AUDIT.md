# STAGE v3.0.0 — Task 14C: Consolidated Wave 0 Repository Acceptance Audit

**Audit Scope:** `OutboxRepository`, `KafkaConsumerRepository`, `NotificationRepository`, `CacheMetadataRepository`, `AnalyticsRepository`, `DeadLetterRepository`  
**Audit Type:** Read-Only Acceptance Audit  
**Live Verification Target:** `stage_v3_mig_test` (Alembic `0001`–`0003`)

---

## 1. Executive Verdict

- **Wave 0 Repository Implementation & Test Readiness:** **PASS**
- **Wave 0 Runtime Integration & Production Cutover:** **NOT IMPLEMENTED** (SQLite remains the active runtime across all routers, outbox publishers, Kafka consumers, and `venue_cache.py`).

All six Wave 0 PostgreSQL repositories (`OutboxRepository`, `KafkaConsumerRepository`, `NotificationRepository`, `CacheMetadataRepository`, `AnalyticsRepository`, `DeadLetterRepository`) pass acceptance at the persistence layer: they share caller-owned `AsyncSession` transactions without internal commits/rollbacks, translate database exceptions consistently, match Alembic `0002` schemas and indexes with zero additional migrations required, and pass all 53 unit and live integration tests on `stage_v3_mig_test`.

---

## 2. Six-Repository Status Matrix

| Component | Repo Impl | Test Coverage | Schema Readiness | Data Migration | Runtime Integration | Prod Cutover |
|---|---|---|---|---|---|---|
| `OutboxRepository` (`event_outbox`, `outbox_redrive_history`) | **PASS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |
| `KafkaConsumerRepository` (`processed_events`) | **PASS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |
| `NotificationRepository` (`notifications`, `user_notification_reads`) | **PASS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |
| `CacheMetadataRepository` (`platform_cache_metadata`) | **PASS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |
| `AnalyticsRepository` (`event_analytics`) | **PASS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |
| `DeadLetterRepository` (`consumer_dead_letter_events`) | **PASS WITH LIMITATIONS** | **PASS** | **PASS** | **NOT IMPLEMENTED** | **NOT IMPLEMENTED** | **DEFER** |

*(Note: `DeadLetterRepository` is marked `PASS WITH LIMITATIONS` for full consumer lifecycle readiness because runtime `processing_exception` handling requires a separate bounded transaction and no automated DLQ replay exists.)*

---

## 3. Cross-Repository Transaction Analysis

- **Session Ownership:** Verified `grep -rn "\.commit(\|\.rollback(" app/repositories/` returns zero matches (`NO_TX_CONTROL_IN_REPOS`). Every repository accepts the caller's `AsyncSession`.
- **Exception Translation:** All repositories consistently wrap `IntegrityError` into `DuplicateEntityError` or `RepositoryIntegrityError`, missing required entities into `EntityNotFoundError`, and `SQLAlchemyError` into `RepositoryQueryError` with `__cause__` preserved.
- **Shared Transaction Verification:**
  - `NotificationRepository.create_notification` + `KafkaConsumerRepository.record_event_processed` verified in a single caller-owned transaction (commit & rollback) in `test_live_kafka_transaction_atomicity_and_rollback`.
  - `AnalyticsRepository.record_event` + `KafkaConsumerRepository.record_event_processed` verified in a single caller-owned transaction (commit & rollback) in `test_live_transaction_atomicity_with_kafka_consumer_repository`.
- **Cache Metadata & Venue Coupling:** `CacheMetadataRepository.increment_generation` participates in the caller's transaction and rolls back cleanly; Redis invalidation (`invalidate_venue_cache()`) remains post-commit and non-authoritative.

---

## 4. Concurrency and Idempotency Analysis

Verified live on `stage_v3_mig_test`:
- **Outbox:** 2-worker `FOR UPDATE SKIP LOCKED` batch claim (`claim_pending_batch`) yields zero overlap across 4 events.
- **Kafka Consumer Idempotency:** 2-worker concurrent `record_event_processed` on the same `(consumer_group, event_id)` yields one `inserted=True`, one `inserted=False`, and 1 persisted row; independent consumer groups (`stage-notifications`, `stage-analytics`) process the same `event_id` independently.
- **Cache Metadata:** 6-worker concurrent `ensure_initialized` yields `generation == 1`; 10-worker concurrent `increment_generation` produces generations `2..11` with zero lost updates; `get_generation` performs a non-blocking MVCC `SELECT` before initializing absent namespaces.
- **Analytics:** Append-only `ON CONFLICT (event_id) DO NOTHING` suppresses duplicates while preserving original `JSONB` payloads.
- **Dead-Letter Queue:** 6-worker concurrent `record_failure` on `(consumer_group, event_id, failure_category)` yields 1 row with `attempts == 6`.

---

## 5. Kafka Delivery and Failure-Recovery Analysis

- **Outbox Publisher Window:** Between `claim_pending_batch` (status `'claimed'`, lease `claim_expires_at`) and `mark_published`, a publisher crash leaves the row claimed until `claim_expires_at < NOW()`, after which another worker re-claims and re-publishes it. If the crash occurs *after* Kafka broker ack and *before* `mark_published`, at-least-once redelivery occurs and is absorbed by downstream `processed_events` (`KafkaConsumerRepository`).
- **Consumer Offset Commit Window:** DB commit (`NotificationRepository`/`AnalyticsRepository` + `KafkaConsumerRepository.record_event_processed`) strictly precedes `consumer.commit(msg)`. A crash between DB commit and Kafka offset commit causes redelivery, which `is_event_processed` and `ON CONFLICT DO NOTHING` absorb idempotently.

---

## 6. DLQ Durability and Crash-Window Analysis

- **Existing SQLite Rollback Bug:** In `process_notification_event` ([`kafka_consumers.py`](../backend/app/services/kafka_consumers.py#L1289-L1309)), `record_consumer_failure(..., 'processing_exception')` runs on the same `conn` that is rolled back when `exc` is re-raised, losing the failure record.
- **Required Runtime Design:** Roll back the failed business transaction first, then persist `DeadLetterRepository.record_failure(...)` in a **separate, bounded `AsyncSession` transaction** before deciding whether to commit the Kafka offset.
- **Crash Window:** A crash after committing the DLQ record and before committing the Kafka offset causes redelivery; `ON CONFLICT (consumer_group, event_id, failure_category) DO UPDATE` prevents duplicate DLQ rows.
- **Upsert Semantics Note:** `attempts` counts **repeated DLQ observations** for a given `(consumer_group, event_id, failure_category)`, not total delivery attempts across categories. `DO UPDATE` overwrites `error_message` with the latest message and preserves prior non-null `payload` via `COALESCE(EXCLUDED.payload, consumer_dead_letter_events.payload)`.

---

## 7. Schema Compatibility

All six repositories map directly to existing tables, columns, `JSONB`/`TIMESTAMPTZ`/`BIGINT` types, partial unique indexes, and foreign keys in [`20261203_0002_core_application_schema.py`](../backend/alembic/versions/20261203_0002_core_application_schema.py) (plus `0003_identity_sessions`). **No additional Alembic migrations are required.**

---

## 8. Test Commands and Exact Results

- **Static Hygiene Check:**
  - `grep -rn "\.commit(\|\.rollback(" app/repositories/` → `NO_TX_CONTROL_IN_REPOS`
  - `grep -rn "stage_v3_test\|stage\.db" test_postgres_*_repository.py` → `NO_PROTECTED_DB_REFS`
- **Consolidated Suite:**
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
  - **Result:** **53 passed in 2.16s** (0 failed, 0 skipped).

---

## 9. Outstanding Defects and Risks

1. **Runtime Wiring Not Yet Implemented:** Repository tests verify persistence semantics only; end-to-end runtime delivery/recovery awaits service integration.
2. **Sync-to-Async Consumer Bridge:** `kafka_consumers.py` and `outbox_publisher.py` run synchronous loops; PostgreSQL integration requires an explicit async session runner.
3. **`processing_exception` Separate-Tx Isolation:** Must be implemented in the consumer worker wrapper during runtime integration, not inside `DeadLetterRepository`.
4. **No Automated Consumer DLQ Replay:** `consumer_dead_letter_events` supports administrative `'resolved'` / `'ignored'` status only.

---

## 10. Recommended Runtime Integration Sequence

1. Implement Wave 1 domain repositories (starting with `stage_venues` write path).
2. Wire `CacheMetadataRepository.increment_generation` into PostgreSQL venue mutations with strict post-commit Redis invalidation.
3. Wire `OutboxRepository` into PostgreSQL domain mutations and `outbox_publisher.py`.
4. Wire `KafkaConsumerRepository`, `NotificationRepository`, `AnalyticsRepository`, and `DeadLetterRepository` (with separate-tx `processing_exception` handling) into `kafka_consumers.py` preserving DB-commit-before-offset-commit ordering.
5. Execute data migration, reconciliation, and feature-flagged cutover.

---

## 11. Explicit Wave 0 Completion Decision

**WAVE 0 REPOSITORY LAYER: ACCEPTED (PASS).**  
All six Wave 0 PostgreSQL repositories are complete, exported, schema-verified, and passing all 53 consolidated tests. Wave 0 **runtime cutover** remains **DEFERRED** to the controlled runtime-integration tasks.
