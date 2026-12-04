# STAGE v3.0.0 — Task 16C: Wave 2 Consolidated Acceptance Audit

**Status:** Complete (Read-Only Acceptance Audit; SQLite Remains Active Runtime)  
**Scope:** Wave 2 PostgreSQL Repositories (`EventsRepository`, `TalentApplicationsRepository`, `MunicipalDocumentsRepository`, `UserSavedEventsRepository`)  
**Verdict:** **PASS WITH DEFERRED ITEMS**

---

## 1. Executive Summary

All four Wave 2 PostgreSQL repositories (`events`, `performer_talent_applications`, `municipal_intimation_documents`, `user_saved_events`) pass schema fidelity, public export, ownership isolation, transaction-neutrality, concurrency safety, and regression verification against `stage_v3_mig_test`.

Wave 2 is **safe to close at the repository layer**. Runtime router/service integration, ETL/backfill, and Wave 3 tables (`bookings`, `passes`, `payments`, `settlements`) remain explicitly deferred.

---

## 2. Acceptance Matrix

| Repository | Table (`0002` Alembic) | Exports in `__init__.py` | Ownership / Isolation | Transaction-Neutral | Concurrency & Constraints | Live & Unit Tests | Status |
|---|---|---|---|---|---|---|---|
| `EventsRepository` (`events.py`) | `events` (33 cols, `canonical_matrix`, `status`, `event_model`, `ticketing_type`, FKs `SET NULL`) | `EventStatus`, `EventModelType`, `TicketingType`, `EventRecord`, `EventUpdate`, `EventsRepository` | `get_for_organiser`, `update_event(..., organiser_id=...)`, `transition_status(..., organiser_id=...)` | Verified (0 `commit`/`rollback` calls) | Atomic conditional `decrement_available_seats` & `restore_available_seats`; `canonical_matrix` enforced by PG | 4/4 passed (`test_postgres_events_repository.py`) | **PASS** |
| `TalentApplicationsRepository` (`talent_applications.py`) | `performer_talent_applications` (14 cols, `UNIQUE(event_id, performer_id)`, FKs `CASCADE`) | `TalentApplicationStatus`, `TalentApplicationRecord`, `TalentApplicationUpdate`, `TalentApplicationsRepository` | `get_for_performer`, `list_for_performer`, `list_for_organiser_or_provider`, `update_application(..., performer_id=...)` | Verified (0 `commit`/`rollback` calls) | `UNIQUE(event_id, performer_id)` -> `DuplicateEntityError`; withdrawn immutability; shared tx with `OutboxRepository` & `NotificationRepository` | 4/4 passed (`test_postgres_talent_applications_repository.py`) | **PASS** |
| `MunicipalDocumentsRepository` (`municipal_documents.py`) | `municipal_intimation_documents` (21 cols, 4 `JSONB` cols, `status` CHECK, `version`, FKs `SET NULL`/`CASCADE`) | `MunicipalDocumentStatus`, `MunicipalDocumentRecord`, `MunicipalDocumentUpdate`, `MunicipalDocumentsRepository` | `get_for_organiser`, `list_documents(organiser_id=...)`, `update_document(..., organiser_id=...)`, `transition_status(..., organiser_id=...)` | Verified (0 `commit`/`rollback` calls) | Concurrent atomic `version = version + 1`; `status_history_json` append; NOT NULL `JSONB`/`version` guards; shared tx with `EventsRepository` & `OutboxRepository` | 7/7 passed (`test_postgres_municipal_documents_repository.py`) | **PASS** |
| `UserSavedEventsRepository` (`user_saved_events.py`) | `user_saved_events` (4 cols, `UNIQUE(user_id, event_id)`, FKs `CASCADE`) | `UserSavedEventRecord`, `SavedEventWithDetails`, `UserSavedEventsRepository` | All operations scoped by `user_id` | Verified (0 `commit`/`rollback` calls) | Idempotent `ON CONFLICT (user_id, event_id) DO NOTHING`; concurrent duplicate saves -> 1 row; `ON DELETE CASCADE` on event delete; `JOIN events` ordered `created_at DESC, id DESC` | 5/5 passed (`test_postgres_user_saved_events_repository.py`) | **PASS** |

---

## 3. Verification Commands & Actual Test Counts

### 3.1 Consolidated Wave 0 + Wave 1 + Wave 2 + Schema + Foundation Suite

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_events_repository.py \
  test_postgres_talent_applications_repository.py \
  test_postgres_municipal_documents_repository.py \
  test_postgres_user_saved_events_repository.py \
  test_postgres_user_settings_repository.py \
  test_postgres_user_reminders_repository.py \
  test_postgres_performer_profiles_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_performance_requests_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_cache_metadata_repository.py \
  test_postgres_analytics_repository.py \
  test_postgres_dead_letter_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **90 passed in 4.07s** (0 failed, 0 skipped).
  - **Wave 2:** 20 passed (`events`: 4, `talent_applications`: 4, `municipal_documents`: 7, `user_saved_events`: 5)
  - **Wave 1:** 24 passed (`user_settings`: 4, `user_reminders`: 4, `performer_profiles`: 4, `stage_venues`: 4, `performance_requests`: 4, `causes`: 4)
  - **Wave 0:** 34 passed (`outbox`: 9, `kafka_consumer`: 7, `notification`: 5, `cache_metadata`: 5, `analytics`: 4, `dead_letter`: 4)
  - **Foundation & Core Schema:** 12 passed (`repository_foundation`: 6, `core_schema`: 6)

### 3.2 Transaction-Neutrality Check

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0" && grep -rn "\.commit(\|\.rollback(" backend/app/repositories/
```

- **Result:** Exit code `1` (0 matches). No repository in `backend/app/repositories/` calls `.commit()` or `.rollback()`.

---

## 4. Failed Attempts & Root Causes (Task 16B History)

During this audit (`Task 16C`), **0 test failures** occurred (all 90 tests passed on the first run).  
Prior test failures recorded and resolved during `Task 16B3` / `Task 16B4` development:
- **16B3:** Initial test fixture mismatches (`mock_result` as `AsyncMock` instead of `MagicMock`, wrong `stage_venues` column `capacity`, missing `event_model`/`ticketing_type` args on `EventsRepository.create_event`, and `ticketing_type='ticketed'` instead of `'paid_pass'`). All corrected in test fixtures without weakening assertions.
- **16B4:** Test fixture `users.role` used `'patron'`/`'user'` instead of `'audience'` (`ck_users_role` CHECK constraint), and two consecutive expected-FK-failure calls shared one `_session_scope` causing PostgreSQL `InFailedSQLTransactionError` on the second call. Corrected in test fixtures.

---

## 5. Schema & Transaction Findings

1. **PostgreSQL Constraint Enforcement:** `EventsRepository` relies on PostgreSQL's `canonical_matrix` CHECK constraint; `TalentApplicationsRepository` relies on `uq_talent_apps_event_performer`; `MunicipalDocumentsRepository` enforces `status` CHECK and `NOT NULL` `JSONB`/`version` guards; `UserSavedEventsRepository` relies on `uq_saved_events_user_event` (`ON CONFLICT DO NOTHING`) and `ON DELETE CASCADE` FKs.
2. **Caller-Owned Transactions:** All four repositories accept `AsyncSession`, execute parameterized SQL via `sqlalchemy.text(...)`, and never call `commit()` or `rollback()`. Multi-repository atomicity (e.g., `EventsRepository` + `MunicipalDocumentsRepository` + `OutboxRepository`; `TalentApplicationsRepository` + `OutboxRepository` + `NotificationRepository`) is verified under live rollback and commit.
3. **Runtime Boundary Intact:** SQLite (`stage.db`) remains the active runtime database. No routers, services, Alembic migrations, or SQLite files were altered.

---

## 6. Deferred Runtime Integration Dependencies

1. **Router & Service Cutover:** Wiring `app/routers/events.py`, `talent.py`, `civic_documents.py`, `users.py`, `municipal_letter_service.py`, and `kafka_consumers.py` to PostgreSQL repositories.
2. **Router-Level Serialization & Cache Invalidation:** CamelCase API response mapping (e.g., `row_to_event`) and post-commit Redis `invalidate_venue_cache()` calls remain at the router/service boundary.
3. **Wave 3 & Data Migration:** Bookings, digital passes, payments, settlements, and SQLite-to-PostgreSQL ETL/cutover remain deferred.

---

## 7. Final Verdict

**PASS WITH DEFERRED ITEMS** — All four Wave 2 PostgreSQL repositories are accepted at the repository layer.
