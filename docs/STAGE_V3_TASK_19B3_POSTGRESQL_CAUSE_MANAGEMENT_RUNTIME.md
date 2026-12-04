# STAGE v3.0.0 — Task 19B3: PostgreSQL-Native Cause Management Runtime

## 1. Initial Audit & Repository Capabilities

Inspected `CausesRepository` (`backend/app/repositories/causes.py`), Pydantic schemas (`backend/app/schemas/cause.py`), legacy router (`backend/app/routers/causes.py`), change-history service (`backend/app/services/change_history.py`), discovery service (`backend/app/services/pg_discovery.py`), financial repositories (`FinancialSettlementsRepository`), and frontend API client (`frontend/src/services/api.ts`).

- **`CausesRepository` already supports:** `create_cause`, `get_by_id`, `get_by_title_ci`, `list_causes`, `update_cause`, `transition_status`, `increment_current_amount`, `record_change_history`, and `get_change_history`. No repository or schema changes were required.
- **Discovery gap identified and resolved:** `pg_discovery.py` previously hid `withdrawn` causes from public discovery while still exposing `paused` causes. Updated `PostgresDiscoveryService.list_causes` and `get_cause` so both `paused` and `withdrawn` causes are hidden from anonymous and non-owning callers (only visible to owning `organiser` or `admin`).

## 2. Exact Files Created & Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| `backend/app/services/pg_cause_management.py` | Created | `PostgresCauseManagementService` implementing cause creation, organiser-scoped listing, updates, pause/resume/withdraw lifecycle, audit history, notifications, outbox events, and cache generation increments |
| `backend/app/routers/v3_causes.py` | Created | FastAPI router under `/api/v3/causes` for `/my`, `POST ""`, `PUT /{cause_id}`, `POST /{cause_id}/pause`, `POST /{cause_id}/resume`, `POST /{cause_id}/withdraw`, `GET /{cause_id}/history` |
| `backend/app/services/pg_discovery.py` | Modified | Restricted public visibility for `paused` and `withdrawn` causes to owning `organiser` or `admin` |
| `backend/app/main.py` | Modified | Registered `v3_causes_router` before `v3_discovery_router` so `/api/v3/causes/my` is not shadowed by `/api/v3/causes/{cause_id}` |
| `backend/test_postgres_cause_management_api.py` | Created | Route registration, fail-closed `503`, auth/ownership, CRUD, pause/resume/withdraw safeguards, Model 3 100% allocation, outbox, history, and rollback tests |
| `docs/STAGE_V3_TASK_19B3_POSTGRESQL_CAUSE_MANAGEMENT_RUNTIME.md` | Created | Task 19B3 completion report |

## 3. Endpoint Inventory & Request/Response Contracts

| Method | Path | Auth / Role | Request / Response |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v3/causes` | Optional Bearer (`get_pg_optional_user`) | `List[CauseResponse]` — hides `paused`/`withdrawn` unless owning `organiser` or `admin` (via `v3_discovery.py`) |
| `GET` | `/api/v3/causes/{cause_id}` | Optional Bearer (`get_pg_optional_user`) | `CauseResponse` — `404` if missing or `paused`/`withdrawn` for non-owner/non-admin (via `v3_discovery.py`) |
| `GET` | `/api/v3/causes/my` | Bearer + `organiser` (or `admin`) | `List[CauseResponse]` — lists all causes owned by `current_user.id` (filterable by `status`) |
| `POST` | `/api/v3/causes` | Bearer + `organiser` (or `admin`) | `CauseCreate` -> `CauseResponse` (`201`) |
| `PUT` | `/api/v3/causes/{cause_id}` | Bearer + owning `organiser` or `admin` | `CauseUpdate` -> `CauseResponse` (`200`) |
| `POST` | `/api/v3/causes/{cause_id}/pause` | Bearer + owning `organiser` or `admin` | Optional `CauseActionRequest` -> `CauseResponse` (`200`) |
| `POST` | `/api/v3/causes/{cause_id}/resume` | Bearer + owning `organiser` or `admin` | Optional `CauseActionRequest` -> `CauseResponse` (`200`) |
| `POST` | `/api/v3/causes/{cause_id}/withdraw` | Bearer + owning `organiser` or `admin` | Optional `CauseActionRequest` -> `CauseResponse` (`200`) |
| `GET` | `/api/v3/causes/{cause_id}/history` | Optional Bearer (`get_pg_optional_user`) | `List[CauseChangeHistoryResponse]` (`404` if missing or `paused`/`withdrawn` for non-owner/non-admin) |

## 4. Cause Lifecycle Transition Rules

- **Create:** Starts in `active` status with `targetAmount > 0` (`400` otherwise) and case-insensitive unique title (`409` on duplicate).
- **Update (`PUT`):** Rejected (`400`) when `status == "withdrawn"`. No-op updates return the existing record without creating duplicate history/outbox rows. Changing `organizer.verified` requires `admin` role (`403` otherwise).
- **Pause (`POST /pause`):** Allowed from `active`; rejected (`400`) if `withdrawn`; idempotent if already `paused`. Sets `paused_at = NOW()`.
- **Resume (`POST /resume`):** Allowed from `paused`; rejected (`400`) if `withdrawn`; idempotent if already `active`. Requires `organizer_verified == True` (`400` if unverified). Clears `paused_at = NULL`.
- **Withdraw (`POST /withdraw`):** Idempotent if already `withdrawn`. Blocked (`409`) if active linked events (`status NOT IN ('cancelled', 'completed')`) or pending settlements (`financial_settlements.status = 'pending'`) exist. Sets `withdrawn_at = NOW()`.

## 5. Ownership & Authorization Rules

- Missing or invalid Bearer token -> `401` (`get_pg_current_user`).
- Non-organiser/non-admin callers (`audience`, `provider`) -> `403` (`require_pg_role(["organiser"])`).
- Cause mutations verify `cause.organizer_id == current_user.id` unless `current_user.role == "admin"`.
- Legacy/unassigned causes (`organizer_id IS NULL`) can only be modified by `admin` (`403` for non-admin organisers).
- PostgreSQL unavailability fails closed with `503` (`get_pg_db_required`), with zero SQLite fallback.

## 6. Financial-Integrity Safeguards

- Withdrawal checks `EventsRepository.list_events(cause_id=...)` and `FinancialSettlementsRepository.list_by_cause(cause_id=..., status="pending")` and refuses withdrawal (`409`) while active events or pending settlements remain.
- Historical `contributions`, `financial_settlements`, `settlement_allocations`, and `settlement_ledger` rows are never deleted or mutated by cause lifecycle operations.
- Model 3 voluntary contributions via `POST /api/v3/causes/{cause_id}/contribute` continue to allocate `100%` (`cause_share == gross_amount`, `performer_share == "0.00"`, `venue_share == "0.00"`).

## 7. Transaction, Outbox & Notification Behavior

- All mutations run inside the request-scoped `AsyncSession` transaction managed by `get_pg_db_required()`. Repositories never call `commit()` or `rollback()`.
- `create_cause` records `created` in `cause_change_history`, increments `causes` cache generation in `platform_cache_metadata`, and records `campaign.created` in `event_outbox`.
- `update_cause`, `pause_cause`, `resume_cause`, and `withdraw_cause` atomically append `cause_change_history`, notify the cause organiser and performers of active linked events via `NotificationRepository`, increment `causes` cache generation, and record `cause.modified`, `cause.paused`, `cause.active`, or `cause.withdrawn` in `event_outbox`.
- Idempotent lifecycle calls (`pause` when already `paused`, `resume` when already `active`, `withdraw` when already `withdrawn`, no-op `PUT`) emit no duplicate history, notification, or outbox rows.

## 8. Frontend Compatibility Findings

- `frontend/src/services/api.ts` currently calls legacy `/api/causes*` endpoints (`getCauses`, `getCause`, `createCause`, `updateCause`, `pauseCause`, `resumeCause`, `withdrawCause`, `getCauseHistory`) using camelCase payloads matching `CauseCreate`, `CauseUpdate`, `CauseActionRequest`, `CauseResponse`, and `CauseChangeHistoryResponse`.
- `/api/v3/causes*` preserves these exact camelCase request and response contracts and adds `GET /api/v3/causes/my` for organiser-scoped dashboards.

## 9. Exact Test Commands & Results

Executed against isolated PostgreSQL database `stage_v3_mig_test` (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`):

1. `pytest backend/test_postgres_cause_management_api.py -v -W ignore --tb=short`
   - **Result:** `2 passed in 3.31s`
2. Regression suite (`test_postgres_cause_management_api.py`, `test_postgres_causes_repository.py`, `test_postgres_venue_management_api.py`, `test_postgres_discovery_api.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`, `test_postgres_auth_service.py`):
   - **Result:** `18 passed in 10.94s`

## 10. Deferred Items & Limitations

- Switching `frontend/src/services/api.ts` from `/api/causes*` to `/api/v3/causes*` is deferred to the frontend migration phase.
- Legacy SQLite router (`backend/app/routers/causes.py`) remains untouched for backward compatibility.

## 11. Final Acceptance Verdict

**PASS**
