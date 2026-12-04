# STAGE v3.0.0 — Task 15A: PostgreSQL Runtime Integration Architecture & Migration Strategy

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Status:** Architecture & Execution Plan Only (SQLite remains the active runtime; no runtime changes applied)

---

## 1. Executive Architecture Decision

**Decision:** Migrate STAGE v3.0.0 from its current SQLite runtime (`app/database.py:get_db()`) to a **PostgreSQL-first modular repository/service architecture** built on SQLAlchemy 2.0 `AsyncEngine` + `asyncpg` (`app/postgres.py:get_async_db()`), executing a **dependency-ordered repository buildout (Waves 0–4)** followed by a **controlled write-drain, ETL backfill, reconciliation, and atomic runtime cutover (Wave 5)**.

**Why PostgreSQL-First Over Dual-Database Operation:**
- Maintaining two active transactional databases (SQLite + PostgreSQL) with independent business writes creates split-brain state, breaks foreign-key integrity across the 18 inbound `users(id)` references, and violates financial and seat-inventory atomicity.
- **No unsafe dual writes:** During Waves 0–4, PostgreSQL repositories are built and tested against isolated `stage_v3_mig_test` while SQLite remains the sole runtime database. At Wave 5 cutover, authoritative read/write ownership transfers cleanly to PostgreSQL.

---

## 2. Current-State Architecture

### 2.1 Current Database Ownership & Transaction Boundaries

| Component | Active Files | Current DB Owner | Transaction Boundary |
|---|---|---|---|
| **HTTP Lifespan & Startup** | `app/main.py` | SQLite (`init_db()`, `seed_database()`) + optional `init_postgres_engine()` | Startup initializes SQLite schema & seed data; PostgreSQL pool is idle unless `/api/v3/auth/*` is invoked |
| **Legacy Auth & Users** | `app/routers/auth.py`, `users.py`, `app/services/auth.py` | SQLite (`users`, `user_sessions`) | Sync `with get_db() as conn:` |
| **v3 Auth Prototype** | `app/routers/v3_auth.py`, `app/services/pg_auth.py`, `UserRepository`, `UserSessionRepository` | PostgreSQL (`users`, `user_sessions`) | Async `Depends(get_async_db)` |
| **Venues & Cache** | `app/routers/venues.py`, `app/services/venue_cache.py`, `app/agents/stage_match/tools.py` | SQLite (`stage_venues`, `platform_cache_metadata`, `notifications`, `event_outbox`) + Redis (`stage:venues:g{gen}:v{ver}:{hash}`) | Sync `with get_db() as conn:` increments `platform_cache_metadata`; post-commit `invalidate_venue_cache()` |
| **Events, Bookings & Finance** | `app/routers/events.py`, `causes.py`, `passes.py`, `settlements.py`, `app/services/financial_settlement.py`, `pass_service.py` | SQLite (`events`, `bookings`, `digital_passes`, `pass_checkins`, `contributions`, `causes`, `financial_settlements`, `settlement_allocations`, `settlement_ledger`, `event_outbox`, `notifications`) | Sync `with get_db() as conn:` single atomic SQLite transaction |
| **Profiles, Requests, Talent, Docs, Reminders** | `app/routers/requests.py`, `talent.py`, `civic_documents.py`, `reminders.py`, `help.py`, `app/services/change_history.py`, `municipal_letter_service.py`, `reminder_service.py` | SQLite | Sync `with get_db() as conn:` |
| **Notifications** | `app/routers/notifications.py` | SQLite (`notifications`, `user_notification_reads`) | Sync `with get_db() as conn:` |
| **Outbox & Kafka Workers** | `app/services/outbox.py`, `outbox_publisher.py`, `kafka_consumers.py`, `app/routers/events_stats.py` | SQLite (`event_outbox`, `outbox_redrive_history`, `processed_events`, `event_analytics`, `consumer_dead_letter_events`) | Background threads polling SQLite via `get_db()` |
| **AI & Multi-Agent Runtime** | `app/routers/ai.py`, `app/services/agent_service.py` | SQLite (via tool calls); **Note:** `/api/ai/command` & `/api/ai/command/stream` currently accept `payload.user_id` with **no** Bearer auth dependency | Async FastAPI endpoints calling sync/async agent tools |
| **UCG & Local Device Runtime** | `app/routers/ucg.py`, `app/ucg/security.py`, `gateway.py`, `app/services/booking_productivity.py` | SQLite (`user_devices`, `device_adapter_permissions`, `ucg_approval_tokens`, `ucg_audit_ledger`) | Sync `get_db()` + WebSocket gateway |
| **Accepted Wave 0 PG Repositories** | `app/repositories/{outbox,kafka_consumers,notifications,cache_metadata,analytics,dead_letters}.py` | PostgreSQL (isolated, not yet wired to runtime) | Caller-owned `AsyncSession` |

```mermaid
flowchart LR
    Client["Frontend / Clients"] --> FastAPI["FastAPI (app/main.py)"]
    FastAPI --> LegacyRouters["Routers (auth, venues, events, bookings, causes, notifications, ucg, ai)"]
    FastAPI --> V3Auth["/api/v3/auth (v3_auth.py)"]
    LegacyRouters --> SQLite["SQLite (stage.db via get_db)"]
    LegacyRouters --> Redis["Redis (venue_cache.py)"]
    OutboxPub["outbox_publisher.py (thread)"] --> SQLite
    OutboxPub --> Kafka["Apache Kafka"]
    Kafka --> Consumers["kafka_consumers.py (threads)"]
    Consumers --> SQLite
    V3Auth --> PG["PostgreSQL 16 + pgvector (asyncpg)"]
    Wave0Repos["6 Accepted Wave 0 PG Repos (Unwired)"] -.-> PG
```

---

## 3. Target-State Architecture

```mermaid
flowchart LR
    Client["Frontend / Clients (Bearer stg_tok_...)"] --> FastAPI["FastAPI Async Routers + Auth Dependencies"]
    FastAPI --> Services["Async Domain Services (Transaction Owners)"]
    Services --> Repos["PostgreSQL Async Repositories (BaseAsyncRepository)"]
    Repos --> PG["PostgreSQL 16 + pgvector (Authoritative Store)"]
    Services -->|Post-Commit Only| Redis["Redis (Read-Through Cache + TTL)"]
    AsyncOutbox["Async Outbox Publisher"] -->|FOR UPDATE SKIP LOCKED| PG
    AsyncOutbox --> Kafka["Apache Kafka"]
    Kafka --> AsyncConsumers["Async Consumer Workers (DB Commit -> Offset Commit)"]
    AsyncConsumers --> Repos
    UCG["UCG Gateway & MCP / ADK Agents"] --> Services
```

- **Authoritative Transactional Store:** PostgreSQL 16 + `pgvector` (`app/postgres.py`). SQLite is retired from runtime after Wave 5 cutover.
- **Session Lifecycle & DI:** `get_async_db()` (`app/postgres.py:100`) provides a request-scoped `AsyncSession` (`expire_on_commit=False`, `autoflush=False`), committing on clean return and rolling back on exception. Background workers (outbox publisher, Kafka consumers) create explicit bounded sessions via `get_session_factory()()`.
- **Connection Pooling:** Configured via `settings.pg_pool_size`, `pg_max_overflow`, `pg_pool_timeout`, `pg_pool_recycle`, and `pool_pre_ping=True`.
- **Health & Readiness:** Extend `/health` (currently static `{"status": "healthy"}` in `app/main.py:99-101`) with `/health/ready` checking `check_postgres_health()`, Kafka connectivity, and non-blocking Redis status (degraded-safe).
- **Schema Version Control:** Alembic (`backend/alembic/versions/0001`–`0003`) remains the sole schema authority; no runtime `CREATE TABLE IF NOT EXISTS` in PostgreSQL.

---

## 4. Database Ownership & Transaction Model

1. **Repository Rule:** Repositories inherit `BaseAsyncRepository`, accept `AsyncSession`, execute parameterized SQL (`sqlalchemy.text`), translate exceptions via `app/repositories/exceptions.py`, and **never** call `session.commit()` or `session.rollback()`.
2. **Service / Router Rule:** Domain services (or FastAPI route handlers via `get_async_db`) own the transaction boundary. Multiple repositories participate in one `AsyncSession` so business mutations, outbox inserts, cache generation increments, and consumer idempotency commit or roll back atomically.
3. **External Side-Effect Rule:** Kafka broker publishes, Kafka offset commits, and Redis cache invalidations happen **strictly outside/after** PostgreSQL `commit()`.
4. **Error & Retry Strategy:** Transient DB serialization/deadlock errors use bounded exponential backoff at the service/worker boundary; unique and FK constraint violations map to `DuplicateEntityError` / `RepositoryIntegrityError` and HTTP `409`/`400`/`422`.

---

## 5. Domain Dependency Map (32 Tables, 18 `users(id)` FKs)

```mermaid
flowchart TB
    W5["Wave 5: users + user_sessions (18 inbound FKs) + ETL & Cutover"]
    W0["Wave 0 (Repos Accepted): event_outbox, outbox_redrive_history, processed_events, event_analytics, consumer_dead_letter_events, notifications, user_notification_reads, platform_cache_metadata"]
    W1["Wave 1: user_settings, user_reminders, performer_profiles, stage_venues, performance_requests, causes, cause_change_history"]
    W2["Wave 2: events, performer_talent_applications, municipal_intimation_documents, user_saved_events"]
    W3["Wave 3: bookings, digital_passes, pass_checkins, contributions, financial_settlements, settlement_allocations, settlement_ledger"]
    W4["Wave 4: user_devices, device_adapter_permissions, ucg_approval_tokens, ucg_audit_ledger"]

    W5 --> W1
    W5 --> W4
    W0 --> W1
    W1 --> W2
    W2 --> W3
```

---

## 6. Migration Phases

### Phase A — PostgreSQL Foundation (Completed / Remaining Prerequisites)
- **Completed:** `app/postgres.py`, `app/pgvector_foundation.py`, Alembic `0001`–`0003`, `UserRepository`, `UserSessionRepository`, `PostgresAuthService`, and all 6 Wave 0 repositories (`OutboxRepository`, `KafkaConsumerRepository`, `NotificationRepository`, `CacheMetadataRepository`, `AnalyticsRepository`, `DeadLetterRepository`).
- **Remaining Prerequisites:** `/health/ready` readiness endpoint; async worker runner lifecycle hooks in `app/main.py` for cutover.

### Phase B — Domain Repository Migration (Waves 1–4)
Implement `BaseAsyncRepository` subclasses (with unit + `stage_v3_mig_test` live tests) in dependency order:
- **Wave 1:** `UserSettingsRepository`, `ReminderRepository`, `PerformerProfileRepository`, `VenueRepository` (upgrading `venue_prototype.py`), `PerformanceRequestRepository`, `CauseRepository` (`causes` + `cause_change_history`).
- **Wave 2:** `EventRepository` (`events` + `user_saved_events`), `TalentApplicationRepository`, `MunicipalDocumentRepository`.
- **Wave 3:** `BookingRepository`, `DigitalPassRepository` (`digital_passes` + `pass_checkins`), `ContributionRepository`, `SettlementRepository` (`financial_settlements`, `settlement_allocations`, `settlement_ledger`).
- **Wave 4:** `DeviceRepository` (`user_devices`, `device_adapter_permissions`), `UcgAuditRepository` (`ucg_approval_tokens`, `ucg_audit_ledger`).

### Phase C — Atomic Business Workflow Migration
Every workflow commits its domain mutation + outbox/cache/notification writes in **one PostgreSQL `AsyncSession` transaction**:
1. **Venue mutations:** `VenueRepository` + `CacheMetadataRepository.increment_generation('venues')` + `NotificationRepository` + `OutboxRepository.record_event`.
2. **Event creation / updates:** `EventRepository` + `OutboxRepository.record_event`.
3. **Booking, pass issuance & settlement:** `EventRepository` (atomic seat decrement `CHECK seats_available >= 0`) + `BookingRepository` + `DigitalPassRepository` + `ContributionRepository` + `CauseRepository` (`current_amount`) + `SettlementRepository` (with `Decimal` `NUMERIC(14,2)`) + `NotificationRepository` + `OutboxRepository.record_event`.
4. **Performer applications & requests:** `TalentApplicationRepository` / `PerformanceRequestRepository` + `NotificationRepository` + `OutboxRepository.record_event`.
5. **Causes & change history:** `CauseRepository` (`causes` + `cause_change_history`) + `NotificationRepository` + `OutboxRepository.record_event`.

### Phase D — Kafka Migration
- **Outbox Publisher:** Async loop using `OutboxRepository.claim_pending_batch` (`FOR UPDATE SKIP LOCKED`) → publish to Kafka outside DB tx → `mark_published` or `record_failure` (dead-letter at `max_attempts`, preserving `outbox_redrive_history`).
- **Consumer Workers (`stage-notifications`, `stage-analytics`):**
  - Open `AsyncSession` → `KafkaConsumerRepository.is_event_processed` → execute `NotificationRepository` or `AnalyticsRepository` + `KafkaConsumerRepository.record_event_processed` → `commit()` PostgreSQL → `consumer.commit(msg)`.
  - **Failure & DLQ Persistence:** On `processing_exception`, roll back the failed business `AsyncSession` first, then open a **separate bounded `AsyncSession`** to call `DeadLetterRepository.record_failure` and commit before deciding whether to commit the Kafka offset (terminal categories commit offset; transient exceptions leave offset uncommitted for retry).
  - **Crash Window:** Crash between DB commit and Kafka offset commit causes redelivery, absorbed idempotently by `processed_events`, `event_analytics(event_id)`, and `consumer_dead_letter_events(consumer_group, event_id, failure_category)`.

### Phase E — Redis Migration
- PostgreSQL `platform_cache_metadata` (`CacheMetadataRepository`) is authoritative; Redis holds derived read-through keys (`stage:venues:g{gen}:v{ver}:{hash}`).
- Venue mutations increment generation inside the PostgreSQL transaction; `invalidate_venue_cache()` runs **only after** `session.commit()` succeeds.
- On Redis outage, `venue_cache.py` fails open to PostgreSQL queries without blocking mutations; stale writes are prevented by verifying `CacheMetadataRepository.get_generation` before `SETEX`.

### Phase F — Identity & Security Cutover
- Preserve `stg_tok_...` opaque bearer tokens (`sha256(token)` in `user_sessions.token_hash`), 14-day expiry, and `bcrypt` + legacy salted SHA-256 verification (`pg_auth.py` / `UserRepository`).
- Remove legacy auth bypasses: add `get_current_user` / `require_role` to `/api/ai/command` and `/api/ai/command/stream` (`app/routers/ai.py`) so `user_id` is derived from the authenticated session rather than untrusted `payload.user_id`, and remove any hardcoded frontend user ID fallbacks.

---

## 7. Data Migration & Reconciliation Design (ETL)

1. **Extraction & Load Order:** Read from a consistent SQLite backup/snapshot and load in strict topological parent-before-child order:
   `users` → `user_sessions` (active `expires_at > NOW()` with `token_hash = sha256(token)`) → Wave 0 (`platform_cache_metadata`, `event_outbox`, `outbox_redrive_history`, `processed_events`, `event_analytics`, `consumer_dead_letter_events`, `notifications`, `user_notification_reads`) → Wave 1 → Wave 2 → Wave 3 → Wave 4.
2. **Type & Identity Preservation:** Preserve all deterministic string/UUID primary keys; reset PostgreSQL `IDENTITY` sequences (`setval`) for `outbox_redrive_history.id` and `event_analytics.id`; convert SQLite `0/1` to `BOOLEAN`, ISO/SQLite timestamps to UTC `TIMESTAMPTZ`, JSON strings to `JSONB`, and monetary values via `Decimal(str(val)).quantize(Decimal("0.01"))` into `NUMERIC(14,2)`.
3. **Idempotency & Checkpointing:** Track per-table ETL checkpoints (`last_id`, `row_count`) and load via `ON CONFLICT DO NOTHING` (or staged verification) so interrupted runs resume cleanly.
4. **Measurable Acceptance Gates (Must Pass 100% Before Cutover):**
   - **Row-count parity:** Exact match across all 32 tables (excluding expired `user_sessions`).
   - **FK orphan check:** `0` orphaned rows across all 44 FKs and 18 `users(id)` references.
   - **Financial cent-level reconciliation:** `SUM(amount_cents / NUMERIC(14,2))` for `causes.current_amount`, `contributions`, `financial_settlements`, `settlement_allocations`, and `settlement_ledger` matches SQLite to `$0.00`.
   - **Digital-pass integrity:** Exact count & `pass_code` / signature parity for `digital_passes` and `pass_checkins`.
   - **Outbox & consumer parity:** `event_outbox` counts by `status` and `processed_events` counts by `consumer_group` match SQLite.

---

## 8. Cutover & Rollback Strategy

**Note:** This is a **controlled maintenance-window cutover** (not zero-downtime), preventing split-brain writes between SQLite and PostgreSQL.

1. **Pre-Cutover:** Back up SQLite `stage.db` and PostgreSQL; run dry-run ETL on `stage_v3_mig_test` and verify all 5 reconciliation gates.
2. **Write Drain & Freeze:** Enable maintenance mode / stop API write traffic, drain `outbox_publisher` pending claims, and pause `kafka_consumers`.
3. **Final Delta ETL & Verification:** Run final incremental ETL into production PostgreSQL, reset `IDENTITY` sequences, and pass all reconciliation gates.
4. **Ownership Transfer:** Switch runtime configuration (`DATABASE_URL` authoritative, async routers/services/workers active) and verify `/health/ready` + smoke tests (auth, venue read/write, booking + pass + settlement, outbox -> Kafka -> notification).
5. **Rollback Rules:**
   - **Before PostgreSQL accepts new writes:** Rollback is safe by reverting runtime config to SQLite and restoring pre-cutover `stage.db` snapshot.
   - **After PostgreSQL accepts new writes:** Do **not** blindly switch back to SQLite (would lose or split new transactions, bookings, passes, and settlements); either roll forward with a targeted fix or execute a deliberate reverse-delta reconciliation before any fallback.

---

## 9. Task-by-Task Implementation Roadmap

| Task | Objective | Primary Files | Tables | Prerequisites | Acceptance Criteria |
|---|---|---|---|---|---|
| **15B** | `/health/ready` & async worker lifecycle scaffolding | `app/main.py`, `app/postgres.py` | — | Task 14C | Readiness endpoint reports PG, pgvector, Kafka, Redis without breaking SQLite |
| **16A** | Wave 1 repositories (`UserSettings`, `Reminder`, `PerformerProfile`, `Venue`, `PerformanceRequest`, `Cause`) | `app/repositories/*.py`, `test_postgres_wave1_*.py` | Wave 1 (7 tables) | 14C | Unit + live `stage_v3_mig_test` tests pass; caller-owned tx |
| **16B** | Wave 2 repositories (`Event`, `TalentApplication`, `MunicipalDocument`) | `app/repositories/*.py`, `test_postgres_wave2_*.py` | Wave 2 (4 tables) | 16A | Unit + live tests pass |
| **16C** | Wave 3 repositories (`Booking`, `DigitalPass`, `Contribution`, `Settlement`) | `app/repositories/*.py`, `test_postgres_wave3_*.py` | Wave 3 (7 tables) | 16B | Atomic seat decrement, `Decimal` `NUMERIC(14,2)`, immutable settlements |
| **16D** | Wave 4 repositories (`Device`, `UcgAudit`) | `app/repositories/*.py`, `test_postgres_wave4_*.py` | Wave 4 (4 tables) | 14C | Unit + live tests pass |
| **17A** | Async service ports: Venues + Cache invalidation + Outbox | `app/routers/venues.py`, `app/services/venue_cache.py`, `outbox_publisher.py` | `stage_venues`, `platform_cache_metadata`, `event_outbox` | 16A, 15B | Post-commit Redis invalidation & `FOR UPDATE SKIP LOCKED` publisher verified |
| **17B** | Async service ports: Events, Bookings, Passes, Finance | `app/routers/{events,causes,passes,settlements}.py`, `app/services/{financial_settlement,pass_service}.py` | Waves 2–3 + `event_outbox`, `notifications` | 16B, 16C | Single-tx booking + pass + settlement + outbox verified |
| **17C** | Async service ports: Kafka Consumers (`stage-notifications`, `stage-analytics`) + DLQ | `app/services/kafka_consumers.py`, `app/routers/events_stats.py` | `processed_events`, `notifications`, `event_analytics`, `consumer_dead_letter_events` | 14C, 15B | DB-commit-before-offset-commit & separate-tx `processing_exception` DLQ verified |
| **17D** | Async service ports: Auth/Users cutover, `/api/ai/*` auth, UCG & remaining routers | `app/routers/{auth,users,ai,ucg,notifications,requests,talent,reminders,civic_documents}.py`, frontend auth | `users`, `user_sessions`, Wave 1/4 | 16A, 16D, 10C | All routers use PostgreSQL + Bearer auth on `/api/ai/*` |
| **18A** | Idempotent SQLite -> PostgreSQL ETL & Reconciliation CLI | `backend/scripts/migrate_sqlite_to_postgres.py`, `test_etl_reconciliation.py` | All 32 tables | 16A–16D | 100% row-count, FK, financial-cent, and pass parity on `stage_v3_mig_test` |
| **18B** | Controlled Cutover & Smoke Verification | Runtime config, cutover runbook | All 32 tables | 17A–17D, 18A | Cutover gates pass; SQLite retired |
| **19+** | **VenueView** (seat-map inventory & concurrent reservations) | `stage_venues` + `events` + `bookings` extensions | VenueView tables | 18B | Built natively on PostgreSQL venue & booking foundations |

---

## 10. Risks, Assumptions & Unresolved Decisions

- **Sync-to-Async Transition:** Existing `confluent_kafka` and `redis` clients are synchronous; during Tasks 17A–17C, worker threads must invoke async PostgreSQL operations via a dedicated event loop or `asyncio.run` / `asyncpg` bridge without sharing connections across loops.
- **Zero-Downtime Constraint:** Not claimed; a brief maintenance write-drain is required at Wave 5 cutover to preserve exact financial and seat-inventory consistency.
- **UCG / MCP / ADK Agents:** `agent_service.py` and `ucg` tools must be updated in Task 17D to query PostgreSQL via async services instead of `app/database.py:get_db()`.
