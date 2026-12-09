# STAGE v3.0.0 — Task 26.2: Legacy SQLite Backend Deprecation & PostgreSQL Consolidation Report

## 1. Complete Legacy SQLite Component Inventory & Dependency Analysis

### Legacy Routers (`backend/app/routers/`)
| Component | Prefix | Direct Callers / Consumers | Internal / Cross-Router Imports | PostgreSQL Replacement |
| :--- | :--- | :--- | :--- | :--- |
| `venues.py` | `/api/venues` | Legacy `test_phase*` suites; `/api/venues/cache/stats` in `api.ts` | `services/venue_cache.py`, `outbox.py`, `auth.py` | `v3_venues.py`, `v3_discovery.py` |
| `requests.py` | `/api/requests` | Legacy `test_phase*` & `test_auth_and_requests.py` | `services/outbox.py`, `auth.py`, `event_metadata.py`, `change_history.py` | `v3_requests.py` |
| `events.py` | `/api` | Legacy `test_phase*` suites | Imported by `users.py:414`, `talent.py:14`, `test_slice1_compatibility.py:24` (`row_to_event`) | `v3_events.py`, `v3_discovery.py`, `v3_bookings.py` |
| `causes.py` | `/api` | Legacy `test_phase*` suites | `services/outbox.py`, `auth.py`, `change_history.py` | `v3_causes.py`, `v3_discovery.py`, `v3_financial.py` |
| `notifications.py` | `/api/notifications` | Legacy `test_phase3_2*` | `services/auth.py` | `v3_notifications.py` |
| `passes.py` | `/api/passes` | Legacy `test_digital_passes.py`, `test_phase5_6*` | `services/pass_service.py`, `auth.py` | `v3_bookings.py` (`/api/v3/passes/*`) |
| `reminders.py` | `/api/reminders` | Legacy reminder tests | Imports `users.get_current_user`; `services/reminder_service.py` | `v3_reminders.py` |
| `settlements.py` | `/api/settlements` | Legacy `test_financial_settlement.py`; `/api/settlements/audit/formula-impact` in `api.ts` | `services/financial_settlement.py`, `auth.py` | `v3_financial.py` |
| `talent.py` | `/api/talent` | Legacy `test_phase5_4*` | Imports `events.row_to_event`, `extract_and_sanitize_event_metadata` | `v3_talent.py` |
| `auth.py` | `/api/auth` | Frontend `api.ts` (`/api/auth/oauth/providers`, `/api/auth/phone/*`) | `services/auth.py` | `v3_auth.py` (core login/register/demo-login/me/logout) |
| `users.py` | `/api/users` | Frontend `api.ts` (`/api/users/me/calendar.ics`); `reminders.py:6` | Imports `events.row_to_event` | `v3_auth.py` (`/api/v3/users/me/*`) |
| `civic_documents.py` | `/api/civic/intimation-letters` | Frontend `api.ts`; `test_phase_financial_and_municipal_letter.py` | `services/municipal_letter_service.py`, `auth.py` | None yet (out of core cutover scope) |
| `ucg.py` | `/api/ucg` | Frontend `api.ts`, local macOS daemon, `test_ucg_*` | `ucg/security.py`, `ucg/pg_security.py`, `services/booking_productivity.py` | Hybrid PostgreSQL (`ucg/pg_security.py`) + SQLite compatibility |
| `ai.py` | `/api/ai` | Frontend `api.ts` (`/api/ai/command`, `/api/ai/performance-metrics`) | `services/agent_service.py` | `v3_agentic.py` (coexists) |
| `help.py` | `/api/help` | Frontend `api.ts` (`/api/help/faqs`, `/api/help/ask`) | `services/help_faq_service.py` | Stateless/FAQ service |
| `events_stats.py` | `/api/events` | Frontend `api.ts` (`/api/events/stats`) | `services/outbox.py`, `kafka_consumers.py`, `kafka_producer.py` | `v3_events.py` (`/outbox/stats`) |

### Legacy Services & Infrastructure (`backend/app/services/`, `backend/app/ucg/`, `backend/app/database.py`)
- **`app/ucg/security.py`**: Imported by `app/routers/ucg.py`, `app/ucg/pg_security.py`, `app/ucg/compact_tools.py`, `app/services/booking_productivity.py`, `app/services/pg_scheduling_engine.py:347`, `test_ucg_milestone1.py`, `test_ucg_milestone2.py`, `test_postgres_ucg_e2e_acceptance.py`.
- **`app/services/financial_settlement.py`**: Imported by PostgreSQL repository `app/repositories/financial_settlements.py:20` (`DEFAULT_MODEL_1_ALLOCATION`, `calculate_exact_allocation`, `quantize_currency`), `app/agents/impact_flow/tools.py`, `app/services/municipal_letter_service.py`.
- **`app/services/pass_service.py`**: Imported by `app/services/pg_booking_workflow.py:49` (token generation/signing/verification helpers).
- **`app/services/event_metadata.py`**: Imported by `app/agents/impact_flow/tools.py`, `app/services/municipal_letter_service.py`, `app/services/pass_service.py`.
- **`app/services/booking_productivity.py`**: Imported by `app/routers/ucg.py` and `app/ucg/compact_tools.py`.
- **`app/database.py`, `seed_data.py`, `outbox.py`, `outbox_publisher.py`, `kafka_consumers.py`, `readiness.py`, `venue_cache.py`, `change_history.py`, `auth.py`, `reminder_service.py`**: Used by `app/main.py` lifespan (`init_db()`, `seed_database()`, `outbox_publisher`, `consumer_manager`), `/health` (`evaluate_runtime_readiness()`), and retained/deprecated routers.

## 2. Four-Group Classification

### Group A — Safe to Remove Now
- **None deleted in this pass** because every legacy router/service either:
  1. Has active internal/PostgreSQL/UCG/agent imports (`ucg/security.py`, `financial_settlement.py`, `pass_service.py`, `event_metadata.py`, `booking_productivity.py`),
  2. Serves non-migrated frontend routes (`civic_documents.py`, `ucg.py`, `ai.py`, `help.py`, `events_stats.py`, `auth.py` OAuth/phone, `users.py` `.ics`, `settlements.py` `/audit/formula-impact`, `venues.py` `/cache/stats`), or
  3. Is directly imported/tested by `test_phase*.py` (24 legacy integration test suites) or cross-router helpers (`events.row_to_event`, `users.get_current_user`).
- Per Section 4 ("Where immediate removal is unsafe, add explicit deprecation documentation and prevent new frontend dependencies"), superseded business routers were deprecated in OpenAPI rather than destructively deleted.

### Group B — Deprecate but Retain Temporarily
Marked `deprecated=True` in FastAPI `APIRouter` (surfaced in OpenAPI & `/docs`) with explicit `/api/v3/*` replacement notices:
- `backend/app/routers/venues.py` -> `/api/v3/venues*`
- `backend/app/routers/requests.py` -> `/api/v3/requests*`
- `backend/app/routers/events.py` -> `/api/v3/events*` & `/api/v3/bookings*`
- `backend/app/routers/causes.py` -> `/api/v3/causes*` & `/api/v3/contributions`
- `backend/app/routers/notifications.py` -> `/api/v3/notifications*`
- `backend/app/routers/passes.py` -> `/api/v3/passes/*`
- `backend/app/routers/reminders.py` -> `/api/v3/reminders*`
- `backend/app/routers/settlements.py` -> `/api/v3/settlements*`
- `backend/app/routers/talent.py` -> `/api/v3/talent/*`
- `backend/app/routers/auth.py` & `backend/app/routers/users.py` (core auth/settings superseded by `v3_auth.py`; retained temporarily for `/api/auth/oauth/providers`, `/api/auth/phone/*`, `/api/users/me/calendar.ics`, and legacy test compatibility).

### Group C — Retain
- `backend/app/ucg/security.py`, `backend/app/ucg/pg_security.py`, `backend/app/ucg/compact_tools.py`, `backend/app/ucg/gateway.py`, `backend/app/routers/ucg.py`, `backend/app/services/booking_productivity.py` (required by UCG, macOS daemon, and `pg_scheduling_engine.py`).
- `backend/app/services/financial_settlement.py`, `pass_service.py`, `event_metadata.py` (pure domain/cryptographic helpers imported by PostgreSQL repositories/services and ImpactFlow agent).
- `backend/app/routers/civic_documents.py`, `help.py`, `ai.py`, `events_stats.py`, `services/readiness.py`, `services/agent_service.py`, `services/help_faq_service.py`, `services/municipal_letter_service.py`.

### Group D — Requires Further Investigation
- `backend/app/services/outbox_publisher.py` & `kafka_consumers.py` vs `pg_outbox_publisher.py` & `pg_kafka_consumers.py`: legacy SQLite outbox/consumer loops still start in `main.py` when `settings.kafka_enabled` is true; retiring them requires confirming zero remaining SQLite outbox producers (`civic_documents.py` / legacy tests).

## 3. Components Removed vs Retained & Deprecated Endpoints

- **Removed:** 0 files deleted (preserves `app.main` startup, UCG/daemon, `test_phase*` suites, and existing user databases/tables).
- **Deprecated Endpoints:** All operations under `venues.py`, `requests.py`, `events.py`, `causes.py`, `notifications.py`, `passes.py`, `reminders.py`, `settlements.py`, `talent.py` now emit `deprecated: true` in OpenAPI.
- **Frontend Guard Added:** `frontend/tests/v3Cutover.test.mjs` enforces that no new `/api/*` calls are introduced outside `/api/v3/*` and the explicit non-v3 allowlist.

## 4. Consolidated PostgreSQL Replacement Mapping

| Business Operation | Authoritative PostgreSQL Endpoint(s) |
| :--- | :--- |
| User & session management | `/api/v3/auth/{register,login,demo-login,me,logout}`, `/api/v3/users/me/{profile,change-password,settings,reminders}` |
| Venue creation & management | `/api/v3/venues*`, `/api/v3/venueview/*` |
| Event creation, updates & cancellation | `/api/v3/events*` |
| Performer applications | `/api/v3/talent/*`, `/api/v3/opportunities/*`, `/api/v3/applications/*` |
| Audience bookings & RSVPs | `/api/v3/bookings`, `/api/v3/bookings/{booking_id}/cancel` |
| Digital pass issuance & check-in | `/api/v3/passes/{my-passes,my-passes/details,check-in,verify/{token},audit/check-ins}` |
| Cause & campaign management | `/api/v3/causes*` |
| Voluntary contributions | `/api/v3/causes/{cause_id}/contribute`, `/api/v3/contributions` |
| Financial calculations & settlements | `/api/v3/settlements*` |
| Notifications & reminders | `/api/v3/notifications*`, `/api/v3/reminders*` |
| Autonomous journey creation & cancellation | `/api/v3/journeys*` |

## 5. Tests Executed and Results

- **Backend Deprecation, Contract & UCG Suite:**
  `cd backend && DATABASE_PATH=/tmp/stage_ucg_task26_2.db .venv/bin/python -m pytest test_postgres_task26_2_sqlite_deprecation.py test_postgres_task26_1_v3_cutover.py test_postgres_auth_service.py test_postgres_booking_workflow.py test_postgres_financial_workflow.py test_ucg_milestone1.py test_ucg_milestone2.py -v`
  - **Result:** **38 passed, 5 skipped, 0 failed**.
  - **Skipped:** 5 live PostgreSQL tests (`test_v3_cutover_reminders_passes_and_models_live_postgres`, `test_live_pg_auth_end_to_end_and_security`, `test_live_end_to_end_booking_passes_cancel_checkin_and_isolation`, `test_live_concurrent_bookings_no_oversell_and_rollback`, `test_live_voluntary_donation_model1_model2_isolation_and_ledger`) skipped in this run because `LIVE_POSTGRES_TEST_URL` was unset (note: 8/8 tests across `test_postgres_task26_1_v3_cutover.py`, `test_postgres_booking_workflow.py`, and `test_postgres_financial_workflow.py` passed against an isolated disposable PostgreSQL DB in Task 26.1.1).
- **Frontend Regression, TypeScript & Production Build:**
  - `cd frontend && node --test tests/*.test.mjs`: **50 passed, 0 failed** (includes new Task 26.2 legacy-endpoint allowlist guard).
  - `cd frontend && npx tsc --noEmit`: **Passed** (0 errors).
  - `cd frontend && npm run build`: **Passed** (exit code 0, all 16 routes compiled).
- **Formatting:** `git diff --check`: **Passed** (no output).

## 6. Remaining Migration Dependencies, Risks & Follow-Up Tasks

1. **Extract shared helpers from `events.py` & `users.py`:** Move `row_to_event` out of `events.py` into a shared schema/mapper module and migrate `users.py` `.ics` export to PostgreSQL before removing `events.py` / `users.py`.
2. **Migrate remaining non-core legacy endpoints:** Add PostgreSQL v3 equivalents for `/api/civic/intimation-letters*`, `/api/auth/phone/*`, `/api/settlements/audit/formula-impact`, and `/api/venues/cache/stats`.
3. **Retire legacy `test_phase*.py` SQLite fixtures:** Port or archive the 24 legacy phase test suites once physical deletion of the Group B routers is scheduled.
4. **Extract pure domain helpers:** Keep `financial_settlement.py`, `pass_service.py`, and `event_metadata.py` SQLite-free or move their pure functions into shared domain modules so PostgreSQL repositories have zero imports from SQLite-coupled modules.
