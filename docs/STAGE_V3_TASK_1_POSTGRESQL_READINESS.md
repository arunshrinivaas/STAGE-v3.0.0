# STAGE v3.0.0 — Task 1: PostgreSQL Foundation Readiness Audit

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Audit Mode:** Strictly read-only inspection (no source/migration edits, no dependency installs, no service starts, no database connections/mutations).

---

## 1. Current-State Architecture

- **Database Engine:** Synchronous `sqlite3` (`backend/app/database.py`), defaulting to `backend/stage.db` via `Settings.database_path` (`backend/app/config.py:16-19`). Note: `aiosqlite==0.22.1` is listed in `backend/requirements.txt:6`, but `backend/app/database.py` uses synchronous `sqlite3.connect(...)` with `check_same_thread=False`, `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA busy_timeout = 30000`.
- **Test Isolation Guard:** `is_test_execution()` and `get_db_path()` (`backend/app/database.py:12-40`) block test runs from falling back to `backend/stage.db`.
- **Connection Pattern:** Every router, service, and agent tool opens a short-lived connection via `with get_db() as conn:` (`@contextmanager`), which commits on exit or rolls back on exception.
- **Migration Engine:** Custom file-based Python runner (`backend/app/migrations/runner.py`) tracking SHA-256 checksums in `schema_migrations` across `m001`–`m008`. Live `stage.db` migrations are skipped unless `STAGE_APPLY_LIVE_MIGRATIONS` or `force_live=True` is set. Additionally, `init_db()` (`backend/app/database.py:69-898`) embeds inline `PRAGMA table_info` / `sqlite_master` table-rebuild logic for `users`, `performance_requests`, `digital_passes`, and `user_devices`.
- **Vector Store / RAG:** Local `chromadb==1.5.9` (`PersistentClient` at `backend/data/chroma_db`) + `sentence-transformers==6.3.0` (`all-MiniLM-L6-v2`, **384 dimensions**) in `backend/app/agents/civic_assist/rag.py`, indexing 4 JSON files (`DOC-CIVIC-001`–`DOC-CIVIC-004`).
- **Agent Sessions:** Ephemeral `InMemorySessionService()` in `backend/app/services/agent_service.py:387` (no database persistence).

---

## 2. Complete Database Inventory

All **28** tables (27 domain/infra tables in `init_db()` + `schema_migrations` in `runner.py`) use `TEXT` primary keys (except 4 `INTEGER PRIMARY KEY AUTOINCREMENT` tables) and `TIMESTAMP DEFAULT CURRENT_TIMESTAMP`:

| Domain Group | Table | Primary Key | Key Foreign Keys & Constraints | Key Indexes |
| :--- | :--- | :--- | :--- | :--- |
| **Identity** | `users` | `id TEXT` | `email UNIQUE`, `role CHECK IN (5 roles)` | — |
| | `user_sessions` | `token TEXT` | `user_id -> users(id) ON DELETE CASCADE` | `idx_sessions_user_id` |
| | `user_settings` | `user_id TEXT` | `user_id -> users(id) ON DELETE CASCADE` | — |
| | `performer_profiles` | `id TEXT` | `user_id -> users(id) ON DELETE SET NULL`, `handle UNIQUE` | — |
| **Venues & Events** | `stage_venues` | `id TEXT` | `provider_id -> users(id) ON DELETE SET NULL`, `status CHECK` | `idx_stage_venues_provider`, `idx_stage_venues_published` |
| | `performance_requests` | `id TEXT` | `venue_id -> stage_venues(id) ON DELETE SET NULL`, `status CHECK` | — |
| | `causes` | `id TEXT` | `title UNIQUE`, `organizer_id -> users(id) ON DELETE SET NULL`, `status CHECK` | `idx_causes_status`, `idx_causes_organizer_id` |
| | `cause_change_history` | `id TEXT` | `cause_id -> causes(id)`, `actor_id -> users(id) ON DELETE CASCADE` | `idx_cause_change_history_cause` |
| | `events` | `id TEXT` | `venue_id -> stage_venues`, `cause_id -> causes`, `organiser_id -> users`, `m001` triggers + `event_model`/`ticketing_type` CHECKs | — |
| | `performer_talent_applications` | `id TEXT` | `event_id -> events(id)`, `performer_id -> users(id)`, `UNIQUE(event_id, performer_id)` | `idx_talent_apps_event`, `idx_talent_apps_performer` |
| | `municipal_intimation_documents` | `id TEXT` | `cause_id -> causes`, `event_id -> events`, `venue_id -> stage_venues`, `organiser_id -> users` | `idx_municipal_docs_organiser`, `idx_municipal_docs_cause` |
| **Bookings & Passes** | `bookings` | `id TEXT` | `booking_code UNIQUE`, `event_id -> events(id)`, `user_id -> users(id)` | `idx_bookings_user_id`, `idx_bookings_event_status` (m004) |
| | `digital_passes` | `id TEXT` | `booking_id -> bookings(id) ON DELETE CASCADE`, `event_id -> events`, `user_id -> users`, `verification_token UNIQUE`, `UNIQUE(booking_id, pass_index)` | `idx_passes_token`, `idx_passes_booking` |
| | `pass_checkins` | `id INTEGER AUTOINCREMENT` | `pass_id -> digital_passes(id)`, `action CHECK` | `idx_checkins_pass` |
| **Finance** | `contributions` | `id TEXT` | `cause_id -> causes(id)`, `event_id -> events(id)`, `booking_id -> bookings(id)` | — |
| | `financial_settlements` | `id TEXT` | `contribution_id -> contributions`, `campaign_id -> causes`, `event_id -> events`, monetary fields stored as `TEXT` | `idx_settlements_status` |
| | `settlement_allocations` | `settlement_id TEXT` | `settlement_id -> financial_settlements(id) ON DELETE CASCADE`, monetary/pct fields as `TEXT` | — |
| | `settlement_ledger` | `id INTEGER AUTOINCREMENT` | `settlement_id -> financial_settlements(id)`, `entry_type`/`account` `CHECK`s, `amount`/`balance_after` as `TEXT` | `idx_ledger_settlement` |
| **Outbox & Kafka** | `platform_cache_metadata` | `namespace TEXT` | — | — |
| | `event_outbox` | `event_id TEXT` | `status CHECK IN ('pending','claimed','published','dead_letter')` | `idx_outbox_published`, `idx_outbox_status_claim`, `idx_outbox_aggregate` |
| | `outbox_redrive_history` | `id INTEGER AUTOINCREMENT` | `event_id -> event_outbox(event_id) ON DELETE CASCADE` | `idx_redrive_event` |
| | `processed_events` | `(consumer_group, event_id)` | Composite PK | — |
| | `event_analytics` | `id INTEGER AUTOINCREMENT` | `event_id` unique index | `idx_event_analytics_event_id`, `idx_analytics_event_type` |
| | `consumer_dead_letter_events` | `id TEXT` | `UNIQUE(consumer_group, event_id, failure_category)` | `idx_consumer_dlq_group`, `idx_consumer_dlq_category`, `idx_consumer_dlq_status`, `idx_consumer_dlq_event` |
| **User UX** | `notifications` | `id TEXT` | `recipient_id -> users(id) ON DELETE CASCADE` | `idx_notifications_recipient`, `idx_notifications_recipient_dedup` (partial), `idx_notifications_role_dedup` (partial) |
| | `user_notification_reads` | `(user_id, notification_id)` | Composite PK, FKs to `users`, `notifications` | `idx_user_notif_reads_user`, `idx_user_notif_reads_notif` |
| | `user_reminders` | `id TEXT` | `user_id -> users(id) ON DELETE CASCADE`, `dedup_key UNIQUE` | `idx_reminders_user_status` |
| | `user_saved_events` | `id TEXT` | `user_id -> users`, `event_id -> events`, `UNIQUE(user_id, event_id)` | `idx_saved_events_user`, `idx_saved_events_event` |
| **UCG** | `user_devices` | `id TEXT` | `user_id -> users(id) ON DELETE CASCADE`, `device_token_hash UNIQUE` | `idx_devices_user`, `idx_devices_token_hash`, `idx_devices_pairing_code` |
| | `device_adapter_permissions` | `(device_id, adapter_name)` | Composite PK, FK to `user_devices` | — |
| | `ucg_approval_tokens` | `id TEXT` | `user_id -> users`, `device_id -> user_devices` | `idx_approval_tokens_user`, `idx_approval_tokens_device`, `idx_approval_tokens_digest` |
| | `ucg_audit_ledger` | `id TEXT` | `user_id -> users`, `device_id -> user_devices`, `idempotency_key UNIQUE` | `idx_ucg_audit_user`, `idx_ucg_audit_device`, `idx_ucg_audit_idempotency`, `idx_ucg_audit_op` |
| **Meta** | `schema_migrations` | `version INTEGER` | `checksum TEXT` (SHA-256) | — |

### Migration Dependency Graph (`m001`–`m008`)
- `m001_slice1_discriminators`: Adds `event_model`, `ticketing_type` + SQLite `RAISE(ABORT, ...)` triggers on `events`.
- `m002_unified_listing_foundation`: Depends on `users`; adds ownership FKs (`organizer_id`, `provider_id`, `organiser_id`), `notifications` dedup columns, `user_saved_events`.
- `m003_security_and_notification_isolation`: Depends on `m002` (`notifications.recipient_id`, `dedup_key`); creates `user_notification_reads` and scoped partial unique indexes.
- `m004_booking_ownership_and_cancellation`: Depends on `bookings` & `digital_passes`; backfills `bookings.user_id` from `digital_passes`.
- `m005_cause_lifecycle_and_history`: Depends on `m002` (`causes.status`, `organizer_id`); adds `cause_change_history`.
- `m006_performer_and_venue_lifecycle`: Depends on `m002` (`stage_venues.provider_id`); adds venue publishing columns and `performer_talent_applications`.
- `m007_outbox_reliability_and_dlq`: Evolves `event_outbox` with claim-lease & DLQ columns; adds `outbox_redrive_history`.
- `m008_consumer_observability_and_analytics`: Adds `consumer_dead_letter_events` and unique `event_analytics(event_id)`.

---

## 3. SQLite-Specific Compatibility Findings

| Pattern | Occurrences in Codebase | PostgreSQL Incompatibility & Required Fix |
| :--- | :--- | :--- |
| **`?` Positional Placeholders** | All routers, services, migrations, `ucg/security.py`, `agents/*/tools.py` | `asyncpg` uses `$1, $2` (or SQLAlchemy `:param` bindparams). |
| **`PRAGMA` Statements** | `database.py` (`foreign_keys`, `journal_mode`, `busy_timeout`, `table_info`), `runner.py` (`database_list`, `integrity_check`), `routers/{events,venues,causes,users,talent,requests}.py` | Invalid in PostgreSQL. Replace `PRAGMA table_info` runtime checks with static Alembic schema; replace `busy_timeout`/`WAL` with pool config. |
| **`sqlite_master` Introspection** | `database.py:93,230,574`, `routers/notifications.py:63,126,155` | Replace with `information_schema.tables` or remove runtime DDL checks. |
| **`INSERT OR IGNORE` / `INSERT OR REPLACE`** | `routers/{users,events,venues,talent,requests}.py`, `services/{venue_cache,kafka_consumers,seed_data}.py`, `ucg/security.py`, `m003` | Replace with `INSERT ... ON CONFLICT (...) DO NOTHING` or `DO UPDATE SET ...`. |
| **`BEGIN IMMEDIATE;`** | `runner.py:190`, `routers/events.py:926,1348,1550` | Invalid in PostgreSQL. Replace with `SELECT ... FOR UPDATE` row locks inside `BEGIN`. |
| **`INTEGER PRIMARY KEY AUTOINCREMENT`** | `database.py` (`pass_checkins`, `settlement_ledger`, `outbox_redrive_history`, `event_analytics`), `m007`, `m008` | Replace with `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` (or `SERIAL`). |
| **`datetime('now', ...)` & `julianday()`** | `services/outbox.py:164,185-190,417,439` | Replace `datetime('now', '+' \|\| ? \|\| ' seconds')` with `NOW() + ($1 * INTERVAL '1 second')` and `julianday()` diff with `EXTRACT(EPOCH FROM (NOW() - created_at))::INTEGER`. |
| **`CURRENT_TIMESTAMP` String Comparisons** | `services/auth.py:70` (`s.expires_at > CURRENT_TIMESTAMP`), `ucg/security.py:87` | Stored as `TEXT` in SQLite via `strftime`; in PostgreSQL use `TIMESTAMPTZ` and `NOW()`. |
| **SQLite Triggers (`RAISE(ABORT, ...)`)** | `m001_slice1_discriminators.py:73-107` | Replace with PostgreSQL `CHECK ((event_model = 'model_1_commercial' AND ticketing_type = 'paid_pass') OR ...)` table constraint (simpler and faster than PL/pgSQL triggers). |
| **JSON & Boolean as `TEXT`/`INTEGER`** | `is_demonstration INTEGER`, `read INTEGER`, `suitable_categories TEXT`, `payload TEXT` | Convert booleans to `BOOLEAN` and JSON strings to `JSONB` (enabling GIN indexing and native operators). |
| **Monetary Amounts as `TEXT` / `REAL`** | `financial_settlements`, `settlement_allocations`, `settlement_ledger` (`TEXT`); `bookings.total_paid`, `causes.target_amount` (`REAL`) | Use `NUMERIC(14, 2)` for all monetary columns and `NUMERIC(5, 2)` for percentages to eliminate float drift while preserving exact `Decimal` semantics. |

---

## 4. Proposed PostgreSQL Schema & Migration Strategy

1. **Core Driver & ORM Layer:** Introduce `sqlalchemy[asyncio]>=2.0`, `asyncpg`, `alembic`, and `pgvector` in v3.0.0; replace `database.py` with an async `AsyncEngine` + `async_sessionmaker`.
2. **Schema Enhancements:**
   - Convert all `TEXT` timestamps to `TIMESTAMPTZ` (`DEFAULT NOW()`).
   - Convert `events` discriminators (`event_model`, `ticketing_type`) into `NOT NULL` columns with a composite `CHECK` constraint enforcing `CANONICAL_EVENT_MATRIX` (eliminating `<!-- STAGE_MODEL: ... -->` HTML comment parsing in `event_metadata.py` for new rows).
   - Convert `financial_settlements`, `settlement_allocations`, and `settlement_ledger` amounts to `NUMERIC(14, 2)`.
   - Add `organisations` and v3 Agentic Control Plane tables (`agent_manifests`, `agent_sessions`, `workflow_runs`, `workflow_tasks`, `tool_invocations`, `agent_traces`, `human_approvals`, `memory_records`, `knowledge_documents`, `knowledge_chunks`).
3. **Alembic Strategy:** Replace `backend/app/migrations/runner.py` with Alembic (`0001`–`0006` baseline sequence). Keep `m001`–`m008` untouched for legacy reference until cutover is complete.

---

## 5. pgvector Integration Requirements

- **Current State (`backend/app/agents/civic_assist/rag.py`):**
  - Embedding model: `sentence-transformers/all-MiniLM-L6-v2` (**384 dimensions**).
  - Distance metric: Cosine (`hnsw:space: cosine`), similarity `1.0 - distance >= 0.30`.
  - Corpus: 4 JSON documents (`DOC-CIVIC-001`–`DOC-CIVIC-004`) chunked at `max_chars=260` sentence boundaries.
- **pgvector Compatibility:**
  - Enable `CREATE EXTENSION IF NOT EXISTS vector;` in Alembic `0001`.
  - Store chunks in `knowledge_chunks` with `embedding vector(384) NOT NULL`, `embedding_model TEXT DEFAULT 'all-MiniLM-L6-v2'`, `applicable_regions TEXT[]`, and `applicable_venue_types TEXT[]`.
  - Create HNSW index: `CREATE INDEX idx_knowledge_chunks_hnsw ON knowledge_chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);`.
  - Query with SQL pre-filtering (`WHERE :city = ANY(applicable_regions)`) and cosine similarity (`1 - (embedding <=> :query_vec) >= 0.30`), matching `civic_assist/rag.py` behavior without ChromaDB.

---

## 6. Concurrency, Locking & Transaction Semantics

| Workflow | Current SQLite Mechanism | Required PostgreSQL Mechanism |
| :--- | :--- | :--- |
| **Event Booking & Seat Decrement** (`routers/events.py:926`) | `BEGIN IMMEDIATE` (DB-wide write lock) | `SELECT available_seats, status FROM events WHERE id = $1 FOR UPDATE;` + atomic `UPDATE events SET available_seats = available_seats - $2 WHERE id = $1 AND available_seats >= $2`. |
| **Model 2 Duplicate RSVP** (`routers/events.py:952-963`) | `BEGIN IMMEDIATE` + `SELECT ... LIMIT 1` | Add partial unique index: `CREATE UNIQUE INDEX uq_bookings_model2_rsvp ON bookings (event_id, LOWER(TRIM(attendee_email))) WHERE status != 'cancelled';` (or `pg_advisory_xact_lock` scoped to `(event_id, email)` for Model 2). |
| **Booking / Event Cancellation** (`routers/events.py:1348,1550`) | `BEGIN IMMEDIATE` | `SELECT ... FOR UPDATE` on `bookings` and `events` in deterministic lock order (`events` then `bookings`) to prevent deadlocks. |
| **Digital Pass Check-In** (`services/pass_service.py:229`) | SQLite transaction | `SELECT * FROM digital_passes WHERE verification_token = $1 FOR UPDATE;` ensuring single-use `valid -> used` transition cannot race across scanners. |
| **Outbox Batch Claiming** (`services/outbox.py:130-225`) | `SELECT` + `UPDATE ... WHERE status = 'pending'` | Single atomic CTE using `FOR UPDATE SKIP LOCKED`: `WITH cte AS (SELECT event_id FROM event_outbox WHERE ... ORDER BY created_at ASC LIMIT $1 FOR UPDATE SKIP LOCKED) UPDATE event_outbox SET status = 'claimed', ... FROM cte WHERE event_outbox.event_id = cte.event_id RETURNING *;`. |
| **Settlement Execution** (`services/financial_settlement.py`) | SQLite transaction | `SELECT ... FOR UPDATE` on `financial_settlements` before appending to `settlement_ledger`, preserving `SUM(credit) == SUM(debit)`. |

---

## 7. Configuration & Secret Handling

- **Current Findings (`backend/app/config.py`, `backend/.env.example`, `services/auth.py`, `services/pass_service.py`):**
  - `DATABASE_PATH` points to SQLite file; PostgreSQL will require `DATABASE_URL` (`postgresql+asyncpg://...`) with pool settings (`pool_size`, `max_overflow`).
  - `Settings` lacks `secret_key` / `jwt_signing_key` / `pass_hmac_secret`; `pass_service.py:14` falls back to a hardcoded string, and `auth.py:10` hardcodes `ADMIN_DEV_SECRET`.
  - **Requirement:** Fail fast on startup in non-test environments if `DATABASE_URL`, `JWT_SIGNING_KEY`, or `PASS_HMAC_SECRET` are unset. Never log connection strings containing passwords (note `venue_cache.py` already masks Redis URLs in logs).

---

## 8. Affected Files & Modules

- **Core & Migrations:** `backend/app/config.py`, `backend/app/database.py`, `backend/app/main.py`, `backend/app/migrations/*`
- **Routers (all 13 DB-touching routers):** `auth.py`, `causes.py`, `civic_documents.py`, `events.py`, `events_stats.py`, `notifications.py`, `passes.py`, `reminders.py`, `requests.py`, `settlements.py`, `talent.py`, `ucg.py`, `users.py`, `venues.py`
- **Services:** `auth.py`, `booking_productivity.py`, `change_history.py`, `financial_settlement.py`, `kafka_consumers.py`, `municipal_letter_service.py`, `outbox.py`, `outbox_publisher.py`, `pass_service.py`, `reminder_service.py`, `seed_data.py`, `venue_cache.py`, `agent_service.py`
- **Agents & UCG:** `agents/stage_match/tools.py`, `agents/impact_flow/tools.py`, `agents/civic_assist/rag.py`, `ucg/security.py`

---

## 9. Data Migration, Rollback & Risks

- **Controlled ETL:** Migrate `stage.db` -> PostgreSQL via an idempotent Python ETL script (`ON CONFLICT DO NOTHING`) preserving primary keys, `Decimal` ledger strings -> `NUMERIC(14,2)`, and `<!-- STAGE_MODEL: ... -->` -> explicit columns. Run a post-ETL reconciliation check (`SUM(credit) == SUM(debit)`, row counts per table, pass signature verification) before switching traffic.
- **Rollback:** Keep `stage.db` read-only and unmodified during migration; rollback is a config revert to `stage.db` prior to v3 write traffic cutover.
- **Risks:**
  1. **Deadlocks on multi-row updates** (booking + event + pass + settlement + outbox): Mitigate with consistent lock ordering (`events` -> `bookings` -> `digital_passes` -> `causes` -> `financial_settlements`).
  2. **Timezone mismatch:** Convert naive SQLite `CURRENT_TIMESTAMP` strings to UTC `TIMESTAMPTZ` during ETL.
  3. **Synchronous vs Async:** Moving from sync `sqlite3` to `asyncpg` requires converting sync router/tool DB calls to `async def` or using a dedicated sync/async boundary for ADK tools.

---

## 10. Ordered Implementation Checklist & Acceptance Tests

### Checklist
1. Add `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pgvector`, `psycopg[binary]` (for Alembic sync runner) to v3 dependencies.
2. Add `DATABASE_URL`, `JWT_SIGNING_KEY`, `PASS_HMAC_SECRET` to `core/config.py` with fail-fast validation.
3. Author Alembic migrations `0001`–`0006` (including `vector` extension and HNSW index).
4. Implement async repository layer replacing `get_db()` and SQLite-specific SQL (`PRAGMA`, `INSERT OR IGNORE`, `BEGIN IMMEDIATE`, `julianday`).
5. Replace `outbox.py` claim query with `FOR UPDATE SKIP LOCKED` CTE.
6. Port `civic_assist/rag.py` to `pgvector` `knowledge_chunks` and ingest `DOC-CIVIC-001`–`004`.
7. Implement PostgreSQL `BaseSessionService` for Google ADK.
8. Run idempotent `stage.db` -> PostgreSQL ETL + reconciliation verification.

### Acceptance Tests
- **Schema & Constraints:** Alembic `upgrade head` and `downgrade base` succeed cleanly; invalid `(event_model, ticketing_type)` combinations are rejected by PostgreSQL `CHECK` constraint.
- **Concurrency:** 20 parallel booking requests for 5 remaining seats result in exactly 5 confirmed bookings (`available_seats = 0`) and 15 rejections; 10 parallel check-ins on 1 pass result in 1 `admitted` and 9 `duplicate_rejected`.
- **Outbox:** 2 concurrent `OutboxPublisher` workers claiming batches via `FOR UPDATE SKIP LOCKED` process zero overlapping `event_id`s.
- **Financial Invariants:** Post-ETL and post-settlement tests confirm exact cent reconciliation (`cause_share + performer_share + venue_share == net_distributable_amount`) and `SUM(credit) == SUM(debit)` in `settlement_ledger`.
- **pgvector RAG:** Queries for Chennai coastal curfews return `DOC-CIVIC-001` with cosine similarity `>= 0.30` and `insufficient_evidence=False`; unmatched queries return `insufficient_evidence=True`.
