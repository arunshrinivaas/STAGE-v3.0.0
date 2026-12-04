# STAGE v3.0.0 — Task 18C: Integrated PostgreSQL Runtime & Event-Flow Acceptance Audit

**Status:** Complete (Read-Only Acceptance Audit)  
**Scope:** Integrated PostgreSQL `/api/v3` runtime (`v3_auth`, `v3_bookings`, `v3_financial`), transactional outbox, Kafka publisher/consumer lifecycle, readiness diagnostics, and frontend migration boundary

---

## 1. Executive Verdict

**PASS WITH DEFERRED ITEMS**

**Summary:** The `/api/v3` PostgreSQL runtime vertical slices for **Authentication (`v3_auth`)**, **Event-to-Booking / Digital Passes / Check-in (`v3_bookings`)**, and **Voluntary Contributions / Financial Settlements (`v3_financial`)** are verified end-to-end at the HTTP + PostgreSQL transaction level against `stage_v3_mig_test` (`44/44` targeted tests passing). All domain mutations share one caller-owned PostgreSQL `AsyncSession` transaction with `event_outbox` and `notifications`, fail closed (`503`) when PostgreSQL is unavailable, and enforce strict ownership and financial invariants.

However, **live Kafka relay from PostgreSQL `event_outbox` to `OutboxPublisher` and `kafka_consumers` is NOT yet wired**: both `OutboxPublisher` (`outbox_publisher.py`) and `kafka_consumers.py` still poll and persist to **SQLite** (`get_db()`). Thus, v3 outbox events are durably persisted in PostgreSQL `event_outbox`, while end-to-end PostgreSQL-to-Kafka-to-PostgreSQL consumer delivery remains deferred.

---

## 2. Actual Runtime Architecture & API Call Paths

- **Router Registration (`backend/app/main.py` L74–92):**
  - Legacy `/api/*` routers remain bound to SQLite (`get_db()`).
  - `/api/v3` routers (`v3_auth_router`, `v3_bookings_router`, `v3_financial_router`) are mounted alongside `/api/*` without dual writes or SQLite fallback.
- **PostgreSQL Request Lifecycle (`app/services/pg_auth.py` L45–63 & L249–285):**
  - `get_pg_db_required()` yields a single `AsyncSession` per HTTP request, commits on normal return, rolls back on `HTTPException` or `Exception`, and fails closed with `503` if `get_session_factory()` is `None`.
  - `get_pg_current_user` / `require_pg_role` authenticate `Bearer stg_tok_...` tokens via SHA-256 hash lookup in PostgreSQL `user_sessions` + `users`, ignoring `X-STAGE-Role` and `ADMIN_DEV_SECRET`.
- **Call Paths:**
  - `v3_bookings.py` -> `PostgresBookingWorkflowService` -> `EventsRepository`, `BookingsRepository`, `DigitalPassesRepository`, `PassCheckinsRepository`, `CausesRepository`, `ContributionsRepository`, `FinancialSettlementsRepository`, `NotificationRepository`, `OutboxRepository`.
  - `v3_financial.py` -> `PostgresFinancialWorkflowService` -> `CausesRepository`, `ContributionsRepository`, `FinancialSettlementsRepository`, `EventsRepository`, `StageVenuesRepository`, `NotificationRepository`, `OutboxRepository`.

---

## 3. Authentication-to-Booking-to-Pass Workflow Findings (Verified)

- **Authentication & Ownership:** Unauthenticated `GET /api/v3/events/{id}` returns `401`. `POST /api/v3/bookings` requires `audience` role and binds `bookings.user_id` and `digital_passes.user_id` strictly to `current_user.id`. `User B` receives `403` on `GET /api/v3/bookings/{id}`, `GET /api/v3/bookings/{id}/passes`, and `POST /api/v3/bookings/{id}/cancel`, and sees `[]` on `GET /api/v3/passes/my-passes`.
- **Capacity & Concurrency:** `EventsRepository.decrement_available_seats` executes an atomic conditional `UPDATE ... WHERE available_seats >= :count`. Under 3-way concurrent booking (`2` tickets each on `3` remaining seats), exactly `1` succeeds (`201`) and `2` fail (`400`), with zero overselling.
- **Pass Issuance & HMAC Compatibility:** `ticketCount=3` issues `3` `digital_passes` rows (`pass_index=1,2,3`), each signed with `sign_token` and verified with `verify_token_signature`.
- **Cancellation & Check-in:** `POST /api/v3/bookings/{id}/cancel` atomically restores `available_seats`, revokes remaining `valid` passes (`cancelled`), reverses Model 1 settlements, and emits `booking.cancelled` + `payment.refund_simulated` outbox events. `POST /api/v3/passes/check-in` performs atomic CAS `valid -> used` (`200`), rejects duplicates (`409`), rejects cancelled passes (`400`), and explicitly commits rejection audit rows in `pass_checkins` before raising `HTTPException`.
- **Rollback:** Verified that a mid-workflow `session.rollback()` restores `available_seats` and leaves zero `bookings`, `digital_passes`, or `event_outbox` rows.

---

## 4. Contribution-to-Settlement Workflow Findings (Verified)

- **Model 1 (`70/15/15/0`):** Reuses `calculate_exact_allocation` (`Decimal`, `ROUND_DOWN` party shares + remainder to Cause; `100.01` -> `70.01 / 15.00 / 15.00 / 0.00`).
- **Model 2:** Free RSVP bookings create zero settlements; `FinancialSettlementsRepository.create_settlement` rejects `model_2_open_talent` (`ValueError`).
- **Model 3 (`100%` Cause):** `POST /api/v3/causes/{cause_id}/contribute` enforces verified & active causes, increments `causes.current_amount`, inserts `contributions` (`tickets_sold=0`, `booking_id=None`), creates a `settled` `financial_settlements` row (`cause_share=amount`, `performer_share=0.00`, `venue_share=0.00`), `settlement_allocations`, `settlement_ledger` (`credit` to `cause_endowment`), `event_outbox`, and organiser `notifications`.
- **Idempotency & Immutability:** Locking the parent `causes` row `FOR UPDATE` before checking `event_outbox` (`donation_idempotency`) serializes 3 concurrent requests with the same `idempotencyKey` (`1` `201`, `2` `409`). Executing a pending Model 1 settlement appends balanced `debit` + `allocation` ledger entries, transitions to `settled`, and blocks subsequent `settled -> pending` transitions (`400`).

---

## 5. Transactional Outbox & Kafka Lifecycle Findings (Code-Level + Repo Tests)

- **PostgreSQL Outbox Persistence (Verified):** All v3 booking, check-in, contribution, and settlement mutations insert `event_outbox` rows inside the same `AsyncSession` transaction as the domain mutation. `OutboxRepository` (`test_postgres_outbox_repository.py`, 9/9 passed) verifies `SKIP LOCKED` concurrent batch claiming, delivery-confirmed `mark_published`, failure retries, `dead_letter` transition, and `redrive_event`.
- **Background Publisher Gap (Code-Level Observation):** `OutboxPublisher` (`backend/app/services/outbox_publisher.py` L90–125) starts/stops with FastAPI lifespan when `settings.kafka_enabled=True`, claims batches, publishes to Kafka outside the DB transaction, and marks published only after `kafka_producer.publish_event` succeeds — **but it still reads from SQLite (`with get_db() as conn:`) rather than PostgreSQL `OutboxRepository`**.

---

## 6. Consumer Idempotency & Failure-Recovery Findings (Code-Level + Repo Tests)

- **PostgreSQL Repositories Ready (Verified):** `KafkaConsumerRepository` (7/7), `NotificationRepository` (5/5), `AnalyticsRepository` (4/4), and `DeadLetterRepository` (4/4) enforce `PRIMARY KEY (consumer_group, event_id)` idempotency, transactional notification/analytics writes, and DLQ recording/resolution in PostgreSQL.
- **Runtime Consumer Gap (Code-Level Observation):** `kafka_consumers.py` (`stage-notifications` and `stage-analytics` consumer groups) still executes against SQLite (`get_db()`). Therefore, Kafka events originating from PostgreSQL `/api/v3` workflows are **not yet processed into PostgreSQL `notifications` or `analytics_events` by the background consumer workers**.
- **Readiness Diagnostics (`backend/app/services/readiness.py`):** `/health/ready` (`main.py` L115–119) probes SQLite, PostgreSQL (`check_postgres_health()` + `pgvector`), Redis, Kafka, `OutboxPublisher`, and `consumer_manager`, returning `503` if any required dependency is unhealthy.

---

## 7. Exact Test Commands, Results & Skipped Tests

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_auth_service.py \
  test_postgres_booking_workflow.py \
  test_postgres_financial_workflow.py \
  test_postgres_outbox_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_analytics_repository.py \
  test_postgres_dead_letter_repository.py \
  test_runtime_readiness.py
```

- **Result:** **44 passed in 7.57s** (0 failed, 0 skipped).
- **Not run / Excluded:** Legacy SQLite integration/end-to-end tests that mutate or reset `stage.db` were intentionally not run per read-only audit restrictions. Live Kafka broker delivery from PostgreSQL `event_outbox` to `OutboxPublisher` / `kafka_consumers` was not run because the background workers are still wired to SQLite.

---

## 8. Confirmed Defects, Risks & Missing Integrations

1. **Missing Integration (Primary Deferred Item):** `OutboxPublisher` (`outbox_publisher.py`) and `kafka_consumers.py` are still wired to SQLite (`get_db()`), so PostgreSQL `event_outbox` rows written by `/api/v3` are not yet relayed to Kafka or consumed into PostgreSQL `notifications`/`analytics_events`.
2. **Untested Assumption (Live Broker + PG):** End-to-end live Kafka broker -> PostgreSQL consumer group offset commit (`consumer.commit()` after `AsyncSession.commit()`) has not yet been exercised against a running Kafka broker.
3. **Minor Non-Blocking Observation:** `contributions.py:219` emits a Python 3.12 `DeprecationWarning` for `datetime.utcnow()`.
4. **Concurrency Note:** `event_outbox` lacks a unique index on `(aggregate_type, aggregate_id)` for `payment_idempotency` / `donation_idempotency`; currently mitigated in `v3_financial` via `FOR UPDATE` on `causes`, and in `v3_bookings` via `FOR UPDATE` / seat decrement serialization.

---

## 9. Frontend Migration Readiness & Remaining Dependencies

- **Centralized Client (`frontend/src/services/api.ts`):** All frontend API calls currently target legacy `/api/*` SQLite endpoints.
- **Minimum Safe Frontend Migration Boundary:**
  1. Switch auth (`login`, `register`, `me`, `logout`) to `/api/v3/auth/*` (note: remove/gate `demo-login` which is SQLite-only).
  2. Switch bookings, passes, check-in, contributions, and settlements to `/api/v3/*`, adapting response unwrapping (`POST /api/v3/bookings` returns `{ booking, passes }`; `POST /api/v3/causes/{id}/contribute` returns `{ contribution, settlement }`).
  3. **Blocker before full frontend cutover:** `/api/v3` CRUD/listing endpoints for **venues, performance requests, talent applications, causes, events (create/update/cancel), notifications, reminders, settings, and municipal documents** (Waves 1 & 2) are not yet exposed under `/api/v3`, and `GET /api/v3/events` currently returns snake_case `EventRecord` rather than camelCase `EventResponse`.

---

## 10. Prioritised Next Implementation Tasks

1. **Task 19A — PostgreSQL Outbox Publisher & Kafka Consumer Cutover:** Wire `OutboxPublisher` and `kafka_consumers.py` (`stage-notifications`, `stage-analytics`, DLQ) to `OutboxRepository`, `KafkaConsumerRepository`, `NotificationRepository`, `AnalyticsRepository`, and `DeadLetterRepository` with post-commit Kafka offset commits.
2. **Task 19B — `/api/v3` Wave 1 & Wave 2 Domain Endpoints:** Expose `/api/v3` routes for venues, causes, events (create/update/cancel + camelCase serializer parity), requests, talent, notifications, reminders, settings, and municipal documents.
3. **Task 19C — SQLite-to-PostgreSQL ETL / Data Backfill & Verification:** Migrate existing `stage.db` data to PostgreSQL and verify parity.
4. **Task 19D — Frontend `/api/v3` Cutover & E2E Smoke Suite:** Update `frontend/src/services/api.ts` and validate full UI flows against PostgreSQL.
