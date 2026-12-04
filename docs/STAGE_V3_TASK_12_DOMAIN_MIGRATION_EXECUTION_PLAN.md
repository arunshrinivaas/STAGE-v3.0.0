# STAGE v3.0.0 — Task 12: PostgreSQL Domain Migration Execution Plan (M2)

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Architecture Authority:** [STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md)  
**Mode:** Read-only inspection and planning (no source edits, no DB modifications, no migrations executed).

---

## 1. Complete Dependency Graph (32 Tables, 44 Foreign Keys, 18 `users(id)` References)

```mermaid
flowchart TB
    Users["users (18 inbound FKs)"]
    Users --> USess["user_sessions"]
    Users --> USet["user_settings"]
    Users --> URem["user_reminders"]
    Users --> PerfProf["performer_profiles"]
    Users --> Venues["stage_venues"]
    Users --> Causes["causes"]
    Users --> Notif["notifications"]
    Users --> UDev["user_devices"]
    Users --> MunDoc["municipal_intimation_documents"]

    Venues --> PerfReq["performance_requests"]
    Venues --> Events["events"]
    Causes --> CauseHist["cause_change_history"]
    Causes --> Events
    Users --> Events

    Events --> TalentApp["performer_talent_applications"]
    Events --> SavedEvt["user_saved_events"]
    Events --> Bookings["bookings"]

    Bookings --> Passes["digital_passes"]
    Passes --> Checkins["pass_checkins"]

    Bookings --> Contrib["contributions"]
    Causes --> Contrib
    Events --> Contrib

    Contrib --> Settle["financial_settlements"]
    Causes --> Settle
    Events --> Settle
    Settle --> Alloc["settlement_allocations"]
    Settle --> Ledger["settlement_ledger"]

    Notif --> NotifRead["user_notification_reads"]
    UDev --> DevPerm["device_adapter_permissions"]
    UDev --> UcgTok["ucg_approval_tokens"]
    UDev --> UcgAud["ucg_audit_ledger"]

    Outbox["event_outbox"] --> Redrive["outbox_redrive_history"]
    Standalone["platform_cache_metadata | processed_events | event_analytics | consumer_dead_letter_events"]
```

### Critical Transactional Couplings (Tables That Must Share One DB Transaction)
1. **Booking & Settlement Atomic Unit (`routers/events.py:918`):** `events` (seat decrement) + `bookings` + `digital_passes` + `contributions` + `causes` (`current_amount`) + `financial_settlements` + `settlement_allocations` + `settlement_ledger` + `notifications` + `event_outbox`.
2. **Venue Mutation Atomic Unit (`routers/venues.py`):** `stage_venues` + `platform_cache_metadata` (durable cache generation) + `notifications` + `event_outbox`.
3. **Outbox & Kafka Consumer Unit (`outbox_publisher.py`, `kafka_consumers.py`):** `event_outbox` + `outbox_redrive_history` + `processed_events` + `notifications` + `event_analytics` + `consumer_dead_letter_events` + `users` (recipient lookup).

---

## 2. Domain Migration Waves (Dependency-Derived)

Rather than migrating identity first (which breaks the 18 SQLite `users(id)` FKs) or migrating venues before the outbox/cache backbone, M2 builds and tests PostgreSQL repositories/services in **5 dependency-ordered waves** and executes a **single atomic runtime cutover** after ETL & reconciliation:

| Wave | Domain & Tables | Why This Position |
| :--- | :--- | :--- |
| **Wave 0 (Backbone)** | `platform_cache_metadata`, `event_outbox`, `outbox_redrive_history`, `processed_events`, `event_analytics`, `consumer_dead_letter_events`, `notifications`, `user_notification_reads` | Every domain mutation writes to `event_outbox` and `notifications`, and `stage_venues` increments `platform_cache_metadata` inside the same transaction. |
| **Wave 1 (Profiles, Venues, Causes)** | `user_settings`, `user_reminders`, `performer_profiles`, `stage_venues`, `performance_requests`, `causes`, `cause_change_history` | Depends only on `users` and Wave 0; unblocks `events`. |
| **Wave 2 (Events, Talent, Docs)** | `events`, `performer_talent_applications`, `municipal_intimation_documents`, `user_saved_events` | Depends on `stage_venues`, `causes`, `users`, and Wave 0. |
| **Wave 3 (Bookings, Passes, Finance)** | `bookings`, `digital_passes`, `pass_checkins`, `contributions`, `financial_settlements`, `settlement_allocations`, `settlement_ledger` | Tightly coupled atomic transaction unit; depends on `events`, `causes`, `users`, and Wave 0. |
| **Wave 4 (UCG & Devices)** | `user_devices`, `device_adapter_permissions`, `ucg_approval_tokens`, `ucg_audit_ledger` | Independent of events/finance; depends on `users` (`ucg/security.py`). |
| **Wave 5 (ETL + Cutover)** | `users`, `user_sessions` (already built in Tasks 10A–10C) + full 32-table ETL + atomic router/auth cutover | Proves all 18 `users(id)` FKs are satisfied in PostgreSQL before any new user registers in PostgreSQL alone. |

*(Optional `organisations` & `org_memberships` tables in `0004` are deferred to post-M2 or added as a non-breaking additive migration once all 32 parity tables are live.)*

---

## 3. Table-by-Table Migration Matrix (All 32 Application Tables)

| # | Table | Wave | Repository / Service Target | Key Data Transformation / Constraint |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `users` | 5 | `UserRepository`, `PostgresAuthService` (Done) | Normalize `email = strip().lower()`; preserve `bcrypt` & legacy SHA-256 hashes |
| 2 | `user_sessions` | 5 | `UserSessionRepository` (Done) | Migrate active only (`expires_at > NOW()`); `token_hash = sha256(token)`, `token = NULL` |
| 3 | `platform_cache_metadata` | 0 | `venue_cache.py` (async PG port) | `generation BIGINT` |
| 4 | `event_outbox` | 0 | `OutboxRepository` (`outbox.py` port) | `payload JSONB`; claim via `FOR UPDATE SKIP LOCKED` CTE |
| 5 | `outbox_redrive_history` | 0 | `OutboxRepository` | `id BIGINT IDENTITY` |
| 6 | `processed_events` | 0 | `KafkaConsumerRepository` | Composite PK `(consumer_group, event_id)`; `ON CONFLICT DO NOTHING` |
| 7 | `event_analytics` | 0 | `KafkaConsumerRepository` | `payload JSONB`, unique `event_id` |
| 8 | `consumer_dead_letter_events` | 0 | `KafkaConsumerRepository` | `payload JSONB`, unique `(consumer_group, event_id, failure_category)` |
| 9 | `notifications` | 0 | `NotificationRepository` | `read BOOLEAN`, partial unique indexes `idx_notifications_{recipient,role}_dedup` |
| 10 | `user_notification_reads` | 0 | `NotificationRepository` | Composite PK `(user_id, notification_id)` |
| 11 | `user_settings` | 1 | `UserSettingsRepository` | Booleans + `preferred_recommendation_categories JSONB` |
| 12 | `user_reminders` | 1 | `ReminderRepository` | `metadata_json JSONB`, `dedup_key UNIQUE` |
| 13 | `performer_profiles` | 1 | `PerformerProfileRepository` | `verified BOOLEAN`, `handle UNIQUE` |
| 14 | `stage_venues` | 1 | `VenueRepository` (replaces prototype) | `suitable_categories`, `amenities`, `status_history` as `JSONB`; `COALESCE` booleans |
| 15 | `performance_requests` | 1 | `RequestRepository` | `budget NUMERIC(14,2)`, `status_history JSONB` |
| 16 | `causes` | 1 | `CauseRepository` | `target_amount`, `current_amount NUMERIC(14,2)` |
| 17 | `cause_change_history` | 1 | `CauseRepository` | `changed_fields`, `previous_values`, `new_values`, `notification_refs` as `JSONB` |
| 18 | `events` | 2 | `EventRepository` | `ck_events_canonical_matrix`; backfill `event_model`/`ticketing_type` from `STAGE_MODEL` comment; `cause_percentage NUMERIC(5,2)` |
| 19 | `performer_talent_applications` | 2 | `TalentRepository` | `UNIQUE(event_id, performer_id)` |
| 20 | `municipal_intimation_documents` | 2 | `CivicDocumentRepository` | `structured_data_json`, `validation_report_json`, `rag_sources_json`, `status_history_json` as `JSONB` |
| 21 | `user_saved_events` | 2 | `SavedEventRepository` | `UNIQUE(user_id, event_id)` |
| 22 | `bookings` | 3 | `BookingRepository` | `total_paid`, `cause_contribution_amount`, `refund_amount NUMERIC(14,2)`; `FOR UPDATE` on `events` |
| 23 | `digital_passes` | 3 | `PassRepository` | `UNIQUE(booking_id, pass_index)`, `verification_token UNIQUE`; `FOR UPDATE` on check-in |
| 24 | `pass_checkins` | 3 | `PassRepository` | `id BIGINT IDENTITY` |
| 25 | `contributions` | 3 | `ContributionRepository` | `gross_proceeds`, `impact_amount NUMERIC(14,2)`, `pledged_percentage NUMERIC(5,2)` |
| 26 | `financial_settlements` | 3 | `SettlementRepository` | All monetary fields `NUMERIC(14,2)`, pct fields `NUMERIC(5,2)`, `reconciled BOOLEAN` |
| 27 | `settlement_allocations` | 3 | `SettlementRepository` | Exact `NUMERIC(14,2)` & `NUMERIC(5,2)` snapshots |
| 28 | `settlement_ledger` | 3 | `SettlementRepository` | `id BIGINT IDENTITY`, `amount`, `balance_after NUMERIC(14,2)` |
| 29 | `user_devices` | 4 | `UcgDeviceRepository` | `capabilities_json JSONB`, `is_active BOOLEAN` |
| 30 | `device_adapter_permissions` | 4 | `UcgDeviceRepository` | `allow_read`, `allow_mutate BOOLEAN` |
| 31 | `ucg_approval_tokens` | 4 | `UcgDeviceRepository` | `preview_payload_json JSONB`, `is_used BOOLEAN` |
| 32 | `ucg_audit_ledger` | 4 | `UcgDeviceRepository` | `details_json JSONB`, `idempotency_key UNIQUE` |

---

## 4. File & Module Impact

- **New Repositories (`backend/app/repositories/`):** `outbox.py`, `notifications.py`, `venues.py` (replacing `venue_prototype.py`), `causes.py`, `requests.py`, `events.py`, `talent.py`, `civic_documents.py`, `bookings.py`, `passes.py`, `settlements.py`, `ucg.py`, `user_settings.py`.
- **Services Ported to Async PG:** `financial_settlement.py`, `pass_service.py`, `outbox.py`, `outbox_publisher.py`, `kafka_consumers.py`, `venue_cache.py`, `change_history.py`, `municipal_letter_service.py`, `booking_productivity.py`, `reminder_service.py`, `ucg/security.py`.
- **Routers Cut Over (Wave 5):** All 13 auth-dependent routers + `/api/auth/*` + `/api/users/*` switched to `get_async_db` + `get_pg_current_user` / `require_pg_role`.
- **Preserved Unchanged:** `Redis` (`venue_cache.py`), `Kafka` (`kafka_producer.py` + topic contracts), `Google ADK` (`agent_service.py` — tool SQL queries updated in Wave 1/2), and frontend API contracts (`api.ts`).

---

## 5. Identity Cutover & Financial Correctness Gates

### 5.1 Identity Cutover Gate (Zero Broken `users(id)` FKs)
1. **No dual writes.** SQLite remains read/write for legacy routes until Wave 5 cutover.
2. **Pre-cutover check:** All 18 tables referencing `users(id)` have PostgreSQL repositories wired and tested.
3. **ETL & Validation:** Migrate `users` + active `user_sessions` (`token=NULL`, `token_hash=sha256(token)`) + all 30 domain tables in topological order (`ON CONFLICT DO NOTHING`), then assert `0` orphan FKs across all 44 constraints.
4. **Atomic Cutover:** Swap router dependencies to PostgreSQL and disable `X-STAGE-Role` / `ADMIN_DEV_SECRET` in production.

### 5.2 Financial Correctness Gate
- Every monetary column uses `NUMERIC(14, 2)` mapped to Python `Decimal` (`quantize(Decimal("0.01"))`).
- Post-ETL reconciliation query must return `0` rows:
  ```sql
  SELECT settlement_id
  FROM settlement_ledger
  GROUP BY settlement_id
  HAVING SUM(CASE WHEN entry_type IN ('credit', 'allocation') THEN amount ELSE 0 END)
      <> SUM(CASE WHEN entry_type IN ('debit', 'payout', 'reversal') THEN amount ELSE 0 END);
  ```
- Every `financial_settlements` row must satisfy `performer_share + venue_share + cause_share + platform_fee + rounding_remainder = net_distributable_amount`.

---

## 6. Test & Rollback Strategy

- **Test Strategy:**
  - Wave-by-wave repository & service tests against `stage_v3_mig_test` (using `SAVEPOINT` / synthetic cleanup).
  - Concurrency tests: 20 parallel bookings for 5 seats (`FOR UPDATE` -> 5 succeed, 15 fail), 10 parallel pass check-ins (1 `admitted`, 9 `duplicate_rejected`), 2 concurrent outbox publishers (`FOR UPDATE SKIP LOCKED` -> 0 duplicate claims).
  - End-to-end API regression suite + `test_postgres_auth_service.py`.
- **Rollback Strategy:**
  - Snapshot `stage.db` immediately prior to Wave 5 cutover.
  - Pre-cutover: zero impact (legacy routes stay on SQLite).
  - Post-cutover: revert router/service switch to SQLite snapshot if a critical defect occurs before post-cutover data diverges.

---

## 7. Exact Task 13 Implementation Scope

**Task 13 = Wave 0 (Messaging, Cache & Notification Backbone):**
1. Implement `OutboxRepository` (`outbox.py` async PG port using `FOR UPDATE SKIP LOCKED` CTE + `outbox_redrive_history`).
2. Implement `KafkaConsumerRepository` (`processed_events`, `event_analytics`, `consumer_dead_letter_events`).
3. Implement `NotificationRepository` (`notifications` with scoped partial unique indexes + `user_notification_reads`).
4. Port `platform_cache_metadata` durable generation helpers in `venue_cache.py` to support async PostgreSQL alongside sync fallback.
5. Add full unit + live `stage_v3_mig_test` concurrency tests (including 2-worker `FOR UPDATE SKIP LOCKED` outbox claim verification) without altering production router traffic yet.
