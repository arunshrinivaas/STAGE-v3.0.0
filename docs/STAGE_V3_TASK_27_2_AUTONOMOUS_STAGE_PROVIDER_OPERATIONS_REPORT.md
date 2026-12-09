# STAGE v3.0.0 — Task 27.2: Autonomous Stage Provider Operations Agent Report

**Status:** Completed and Verified  
**Scope:** Autonomous Stage Provider Operations Agent (`0020_provider_ops`)

---

## 1. Initial Architecture Audit

- **Venues & Discovery:** `stage_venues` (`StageVenuesRepository`, `PostgresVenueManagementService`, `v3_venues.py`) handled basic venue creation, listing, and publish/unpublish lifecycle, without structured operational constraints, setup/teardown buffers, recurring availability, or slot-level conflict locking.
- **Bookings & Requests:** `BookingsRepository` + `pg_booking_workflow.py` handle audience ticket/pass bookings; `PerformanceRequestsRepository` + `v3_requests.py` + `EventsRepository` handle performance pitches/events. Task 27.2 integrates a transactional slot & booking-request coordination layer (`venue_availability_slots`, `venue_booking_requests`) rather than duplicating audience booking or event systems.
- **ADK & StageMatch:** `backend/app/agents/orchestrator.py` registers Google ADK specialist agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`). Task 27.2 registers `stage_provider_ops` in the shared orchestrator and extends `StageMatch` (`pg_assess_venue_suitability`).
- **Scheduling, Compliance, Timezone & Finance:** Reused `UserRemindersRepository`, `timezone_service` (`get_user_timezone`, `parse_local_date_time_to_utc`, `utc_to_local`), `FinancialSettlementsRepository` (Model 1 70/15/15, Model 2 0.00, Model 3 100% cause-only), and Task 27.1 `CivicPermissionService` boundary.

## 2. Existing Components Reused

- `StageVenuesRepository`, `EventsRepository`, `FinancialSettlementsRepository`, `UserRemindersRepository`, `NotificationRepository`, `AgenticRepository`, `PolicyEngineService`
- `timezone_service.py` (Task 26.4)
- `pg_tools_base.py` (`SpecialistToolSpec`, `TrustedToolContext`, `build_adk_function_tools`)
- `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`)
- `frontend/src/app/dashboard/provider/page.tsx` and `frontend/src/services/api.ts`

## 3. New Components and Files

- `backend/alembic/versions/20261208_0020_provider_operations.py`
- `backend/app/repositories/provider_operations.py`
- `backend/app/services/pg_provider_ops_service.py`
- `backend/app/agents/provider_ops/__init__.py`
- `backend/app/agents/provider_ops/agent.py`
- `backend/app/agents/provider_ops/pg_tools.py`
- `backend/app/routers/v3_provider_ops.py`
- `frontend/src/lib/providerOpsStatus.ts`
- `frontend/src/components/provider/ProviderOperationsWorkspace.tsx`
- `backend/test_postgres_task27_2_provider_ops.py`
- `frontend/tests/providerOps.test.mjs`

## 4. Database Migrations

- `0020_provider_ops` (revises `0019_civic_lifecycle`) creates:
  - `venue_operations_profiles`
  - `venue_recurring_availability`
  - `venue_availability_slots` (with index `ix_venue_avail_slots_window`)
  - `venue_booking_requests` (with unique idempotency index `uq_venue_booking_req_idem`)
  - `venue_compliance_documents`
  - `venue_preparation_checklists`
  - `venue_staff_tasks`

## 5. API Endpoints (`/api/v3/provider-ops`)

- `GET /venues/{venue_id}/profile`, `PUT /venues/{venue_id}/profile`
- `GET /venues/{venue_id}/availability`, `POST /venues/{venue_id}/availability/recurring`, `POST /venues/{venue_id}/availability/slots`, `POST /venues/{venue_id}/availability/check`
- `GET /booking-requests`, `POST /venues/{venue_id}/booking-requests`, `POST /booking-requests/{booking_request_id}/confirm`, `POST /booking-requests/{booking_request_id}/cancel`, `POST /booking-requests/{booking_request_id}/reschedule`
- `GET /venues/{venue_id}/compliance`, `POST /venues/{venue_id}/compliance`, `POST /compliance/{doc_id}/reminder`
- `GET /venues/{venue_id}/checklists`, `POST /venues/{venue_id}/checklists`
- `GET /venues/{venue_id}/staff-tasks`, `POST /venues/{venue_id}/staff-tasks`, `PATCH /staff-tasks/{task_id}/status`
- `GET /venues/{venue_id}/settlements`

## 6. ADK Agent and Tool Changes

- Added `stage_provider_ops` specialist agent and 8 tools in `PROVIDER_OPS_PG_TOOLS`:
  - `pg_get_venue_operations_profile`, `pg_check_venue_availability`, `pg_prepare_venue_booking_proposal`, `pg_manage_venue_availability_block`, `pg_prepare_venue_infrastructure_checklist`, `pg_track_venue_compliance`, `pg_create_venue_staff_task`, `pg_get_venue_settlement_summary`.
- Extended `ToolMetadata.specialist_owner` in `backend/app/schemas/agentic_execution.py` to include `"stage_provider_ops"`.
- Extended `STAGE_MATCH_PG_TOOLS` with `pg_assess_venue_suitability`.

## 7. Frontend Implementation

- Added `ProviderOperationsWorkspace` under the **Autonomous Operations** tab in `frontend/src/app/dashboard/provider/page.tsx`, backed by `/api/v3/provider-ops/*` endpoints via `frontend/src/services/api.ts`.
- Status badges in `frontend/src/lib/providerOpsStatus.ts` distinguish booking requests, provisional holds, awaiting provider approval, confirmed bookings, cancelled slots, unverified compliance documents, and verified/expired licences.

## 8. Availability and Booking Consistency Model

- `ProviderOperationsRepository.create_slot_atomic` acquires a row lock (`SELECT id FROM stage_venues WHERE id = :vid FOR UPDATE`) and checks `ACTIVE` non-exception slots against `[start_utc - setup_minutes, end_utc + teardown_minutes)`.
- Overlapping reservations raise `VenueSlotConflictError` -> HTTP 409.
- Cancellations and reschedules atomically release prior slots before reserving or freeing the window.

## 9. Autonomy and Approval Controls

- Commercial commitments and non-routine bookings require explicit `approval_id` (HTTP 409 `AWAITING_PROVIDER_APPROVAL` if missing).
- Constraint violations (capacity, category, notice, slot conflict) always block automatic confirmation.
- Venue compliance uploads default to `UNVERIFIED` and never grant event-level legal clearance (`event_legal_clearance_granted: false`).
- Staff task completion records `confirmed_by` and `confirmed_at` for the authenticated provider/assignee.

## 10. Test Commands and Exact Results

- **PostgreSQL Migration & Pytest Suite (Disposable DB `stage_v3_task27_2_test`, dropped after run):**
  - `alembic -c alembic.ini upgrade head`: `0001_enable_pgvector` through `0020_provider_ops` applied cleanly.
  - `pytest test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py -v`: **6 passed, 0 failed** (10.06s).
- **Frontend Unit Tests:**
  - `node --test tests/*.test.mjs`: **56 passed, 0 failed** (including `tests/providerOps.test.mjs`).
- **Frontend TypeScript & Production Build:**
  - `npx tsc --noEmit && npm run build`: **Passed** (0 errors, 16 routes built).
- **Diff Hygiene:**
  - `git diff --check`: **Passed** (exit code 0).

## 11. Known Limitations

- External Apple Calendar / UCG device synchronization requires an active UCG local daemon connection; in test environments without a live daemon, external calendar conflicts are represented via `EXTERNAL_CALENDAR` slots.
- Financial settlements reflect deterministic PostgreSQL `financial_settlements` / `settlement_allocations` records (`is_simulated = true`); no live payment processor or bank transfer is executed.

## 12. Features Requiring External Credentials or Human Intervention

- Provider approval (`approval_id`) for commercial booking confirmations.
- External Apple Calendar / UCG device pairing on macOS/Linux.
- Human verification of uploaded venue compliance licences and physical equipment installation/inspection.

## 13. Implemented vs. Mocked vs. Live Functionality

- **Implemented & Live (PostgreSQL + FastAPI + Next.js):** Operational profiles, recurring rules, concurrency-locked slot reservations & buffers, booking request lifecycle, compliance document tracking & timezone-aware renewal reminders, infrastructure checklists, staff task assignments, Model 1/2/3 financial settlement aggregation, ADK `stage_provider_ops` & `StageMatch` suitability tools, and Organiser/Provider UI workspaces.
- **Simulated / Local-Only:** Financial ledger allocations (`simulated_ledger_only = true`, no live bank payouts).
- **Mocked / External-Gated:** Live external calendar daemon writes and real external email delivery.
