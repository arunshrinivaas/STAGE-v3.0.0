# STAGE v3.0.0 — Task 13A: Wave 0 Implementation-Readiness Review

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Reviewed Plan:** [STAGE_V3_TASK_12_DOMAIN_MIGRATION_EXECUTION_PLAN.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_12_DOMAIN_MIGRATION_EXECUTION_PLAN.md)  
**Mode:** Strictly read-only architecture review (zero source, migration, config, or database changes).

---

## 1. Executive Verdict

**Wave 0 repositories can be implemented and tested in isolation in Task 13, but Wave 0 runtime traffic CANNOT be cut over to PostgreSQL independently of its SQLite producers and `users`.**

Direct source inspection proves that every Wave 0 table is transactionally coupled to SQLite business mutations (`events.py`, `venues.py`, `causes.py`, `requests.py`, `talent.py`, `change_history.py`, `pass_service.py`) or `users(id)` foreign keys. Cutting over Wave 0 runtime writes before those producers migrate would break transactional outbox atomicity, violate `users(id)` foreign keys, or desynchronize Redis venue cache invalidation.

---

## 2. Actual Wave 0 Dependency Graph

```mermaid
flowchart TB
    Users["users (SQLite until Wave 5)"] -->|"FK recipient_id CASCADE"| Notif["notifications"]
    Users -->|"FK user_id CASCADE"| NotifRead["user_notification_reads"]
    Notif -->|"FK notification_id CASCADE"| NotifRead

    Producers["SQLite Business Writers\n(events, venues, causes, requests, talent, pass_service, change_history)"] -->|"SAME TX"| Outbox["event_outbox"]
    Producers -->|"SAME TX"| Notif
    VenuesRouter["venues.py"] -->|"SAME TX"| CacheMeta["platform_cache_metadata"]

    Outbox -->|"FK event_id CASCADE"| Redrive["outbox_redrive_history"]
    Outbox -->|"OutboxPublisher -> Kafka"| Kafka["stage.events topic"]

    Kafka -->|"stage-notifications (SAME TX)"| Notif
    Kafka -->|"stage-notifications (SAME TX)"| ProcEv["processed_events"]
    Kafka -->|"stage-analytics (SAME TX)"| EvAna["event_analytics"]
    Kafka -->|"stage-analytics (SAME TX)"| ProcEv
    Kafka -->|"DLQ on error"| CDL["consumer_dead_letter_events"]
    CacheMeta -->|"generation key"| Redis["Redis Venue Cache"]
```

---

## 3. Table-by-Table Readiness Matrix

| Table | PK / FKs / Unique Indexes | Read & Write Callers | Transaction / Infra Coupling | Classification (1–5) |
| :--- | :--- | :--- | :--- | :--- |
| **`platform_cache_metadata`** | PK: `namespace`. FKs: `0`. | `venue_cache.py` (`_query_generation`, `_do_increment_generation`), `venues.py:196,455,560,648`. | Incremented **inside** `venues.py` SQLite TX; read by `venue_cache.py` before Redis `GET`/`SETEX`. | **1** (Repo independent) / **4** (Runtime cutover must move atomically with `stage_venues`) |
| **`event_outbox`** | PK: `event_id`. FKs: `0`. Indexes: `idx_outbox_published`, `idx_outbox_status_claim`, `idx_outbox_aggregate`. | **Writers:** `events.py` (6x + `payment_idempotency`), `venues.py` (4x), `causes.py` (2x + `donation_idempotency`), `talent.py` (3x), `requests.py` (5x), `change_history.py` (2x), `pass_service.py` (1x). **Publisher:** `outbox_publisher.py`. **Admin:** `events_stats.py`. | **Must** commit/rollback in the exact same DB TX as the business mutation. | **1** (Repo independent) / **3 & 4** (Runtime cutover must wait for/move with each producer) |
| **`outbox_redrive_history`** | PK: `id` (`IDENTITY`). FK: `event_id -> event_outbox(event_id) CASCADE`. | `outbox.py:redrive_outbox_event`, `events_stats.py:184`. | Coupled to `event_outbox`. | **1** (Repo) / **3** (Runtime follows `event_outbox`) |
| **`processed_events`** | PK: `(consumer_group, event_id)`. FKs: `0`. | `kafka_consumers.py` (`stage-notifications`, `stage-analytics`), `events_stats.py`. | Written in **same TX** as `notifications` (`stage-notifications`) or `event_analytics` (`stage-analytics`) before Kafka offset commit. | **1** (Repo) / **4** (Must move atomically with each consumer's target table) |
| **`event_analytics`** | PK: `id` (`IDENTITY`). FKs: `0`. Unique: `idx_event_analytics_event_id`. | `kafka_consumers.py` (`stage-analytics`), `events_stats.py:147`. | Coupled in same TX as `processed_events` for `stage-analytics`. | **1** (Repo) / **5** (Can stay in SQLite until outbox/consumers cut over without affecting correctness) |
| **`consumer_dead_letter_events`** | PK: `id`. FKs: `0`. Unique: `(consumer_group, event_id, failure_category)`. | `kafka_consumers.py`, `events_stats.py:91,115`. | Written on consumer failure; read/resolved by admin `events_stats.py`. | **1** (Repo) / **5** (Follows Kafka consumers) |
| **`notifications`** | PK: `id`. FK: `recipient_id -> users(id) CASCADE`. Partial uniques: `idx_notifications_recipient_dedup`, `idx_notifications_role_dedup`. | **Writers:** `events.py`, `venues.py`, `talent.py`, `requests.py`, `change_history.py`, `seed_data.py`, `kafka_consumers.py`. **Readers:** `routers/notifications.py`. | Depends on `users(id)` FK **and** synchronous business TXs + `stage-notifications` consumer. | **1** (Repo) / **2 & 3** (Data needs `users`; runtime waits for `users` + producers) |
| **`user_notification_reads`** | PK: `(user_id, notification_id)`. FKs: `user_id -> users(id) CASCADE`, `notification_id -> notifications(id) CASCADE`. | `routers/notifications.py:75,129,169`. | Depends on both `users(id)` and `notifications(id)`. | **1** (Repo) / **2 & 3** (Data & runtime wait for `users` + `notifications`) |

---

## 4. Resolution of Critical Architecture Questions

### A. Identity Dependency (`notifications` & `user_notification_reads`)
- Creating the empty `users` table in PostgreSQL (`0002_core_schema`) does **not** satisfy runtime FK constraints for SQLite users (`usr-aarav`, `usr-heritage`, etc.).
- **Prerequisite:** `users` rows must be migrated into PostgreSQL (ETL) **before** any `notifications` or `user_notification_reads` data migration or runtime writes can succeed without `ForeignKeyViolationError`.

### B. Transactional Outbox Dependency
- **23+ `record_outbox_event` / direct `event_outbox` call sites** execute inside SQLite transactions across `events.py`, `venues.py`, `causes.py`, `talent.py`, `requests.py`, `change_history.py`, and `pass_service.py` (including `payment_idempotency` and `donation_idempotency` checks in `events.py:1017` and `causes.py:608`).
- **Invariant:** Business mutation and its outbox event **must** commit or roll back together in one ACID transaction. Splitting `event_outbox` into PostgreSQL while producers remain in SQLite is **unsafe** and rejected.

### C. Kafka Consumer Idempotency
- PostgreSQL preserves `(consumer_group, event_id)` PK via `INSERT INTO processed_events ... ON CONFLICT DO NOTHING`, executes the business/analytics insert in the same `AsyncSession` transaction, commits PostgreSQL **before** `consumer.commit(msg, asynchronous=False)`, and records poison messages via `ON CONFLICT (consumer_group, event_id, failure_category) DO UPDATE` in `consumer_dead_letter_events`.
- **Cutover Rule:** `stage-notifications` cannot switch to PostgreSQL until `users` and `notifications` are in PostgreSQL.

### D. Redis Cache Consistency (`platform_cache_metadata`)
- `venue_cache.py` builds keys as `stage:venues:g{generation}:v{version}:{sha256}`.
- While `venues.py` mutates `stage_venues` in SQLite, `platform_cache_metadata` **must** remain in SQLite.
- **Cutover Strategy:** When `stage_venues` + `platform_cache_metadata` cut over to PostgreSQL, initialize PostgreSQL `platform_cache_metadata.generation` to `sqlite_generation + 1` (and call `invalidate_venue_cache()` to bump Redis `stage:venues:version`) so zero stale SQLite-era cache entries can be hit.

### E. Analytics & Observability (`event_analytics`, `consumer_dead_letter_events`)
- Neither table has FKs, so their repositories are simple to implement, **but** their runtime cutover should stay aligned with `kafka_consumers.py` and `events_stats.py` so admin observability dashboards never read a split-brain view.

---

## 5. Corrected Implementation Sequence & Recommended Task 13 Scope

### Corrected Sequence
1. **Task 13 (Corrected Wave 0 — Repositories Only, Zero Runtime Cutover):**
   Implement and test PostgreSQL async repositories against `stage_v3_mig_test` without modifying SQLite writers, `outbox_publisher.py`, `kafka_consumers.py`, or `venue_cache.py` runtime paths:
   - `OutboxRepository` (`backend/app/repositories/outbox.py`): `record_event`, `claim_pending_batch` (`FOR UPDATE SKIP LOCKED` CTE), `mark_published`, `record_failure`, `redrive_event`, `get_dead_letter_events`, `get_metrics`.
   - `KafkaConsumerRepository` (`backend/app/repositories/kafka_consumers.py`): `is_event_processed`, `record_event_processed`, `record_analytics_event`, `get_analytics_summary`, `record_consumer_failure`, `get_dead_letter_events`, `resolve_consumer_failure`.
   - `NotificationRepository` (`backend/app/repositories/notifications.py`): `create_notification` (`ON CONFLICT DO NOTHING` respecting partial unique indexes), `list_for_user` (with `user_notification_reads` left join), `mark_read`, `mark_all_read`.
   - `CacheMetadataRepository` (`backend/app/repositories/cache_metadata.py`): `get_generation`, `increment_generation` for `platform_cache_metadata`.
2. **Waves 1–4 (Domain Repositories & Services):** Build async PostgreSQL repositories/services for Profiles/Venues/Causes, Events/Talent/Docs, Bookings/Passes/Finance, and UCG.
3. **Wave 5 (ETL + Reconciliation + Atomic Cutover):** Migrate all 32 tables (`users` first, active `user_sessions` hashed, `platform_cache_metadata` generation `+1`, `bump Redis version`), verify `0` orphan FKs & `Decimal` cent reconciliation, and switch all routers, `outbox_publisher`, `kafka_consumers`, and `venue_cache` to PostgreSQL together.

---

## 6. Acceptance Tests, Rollback & Unresolved Risks

- **Task 13 Acceptance Tests (on `stage_v3_mig_test`):**
  - 2 concurrent `OutboxRepository.claim_pending_batch` workers claim disjoint `event_id` sets (`FOR UPDATE SKIP LOCKED`), lease expiry recovers crashed claims, `attempts >= 10` transitions to `dead_letter`, and `redrive_event` rejects already-published events.
  - `KafkaConsumerRepository`: duplicate `(consumer_group, event_id)` is idempotent; `consumer_dead_letter_events` increments `attempts` on conflict; rollback leaves zero phantom `processed_events`.
  - `NotificationRepository`: partial unique indexes deduplicate direct vs. role-broadcast notifications independently; FK to `users(id)` enforced.
  - `CacheMetadataRepository`: atomic `increment_generation` inside `AsyncSession`.
- **Rollback:** Since Task 13 adds repositories only (zero runtime cutover), rollback is simply not wiring them.
- **Unresolved Risks:**
  1. `events.py:1017` and `causes.py:608` use `event_outbox` as an ad-hoc idempotency store (`payment_idempotency`, `donation_idempotency`); Wave 3/Wave 1 must preserve that exact query in `OutboxRepository` or a dedicated idempotency check.
  2. `seed_data.py` inserts default notifications at startup; post-cutover seeding must target PostgreSQL idempotently.
