# TASK 3.6 — EXECUTION RELIABILITY & DEMO READINESS

**Date:** 2026-12-13
**Target Environment:** Isolated STAGE Demo (`http://localhost:3001` → `http://127.0.0.1:8001` → `stage_v3_ops_demo`)
**Mode:** `deterministic_data_mode` (`gemini_configured = false`)
**Root `q` Integrity:** `0` bytes (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)

---

## 1. Root Cause of Previous Timeout

1. **Client Timeout (`frontend/src/services/api.ts`)**: `request()` enforces a `15000ms` `AbortController` timeout across API requests so hanging requests fail deterministically instead of stalling the UI.
2. **Synchronous Blocking (`backend/app/routers/v3_operations.py`, `backend/app/services/pg_agent_operations.py`)**: `POST /api/v3/operations/events/{event_id}/run` previously awaited the entire 5-step operational DAG synchronously before returning an HTTP response. During cold `sentence-transformers` + ChromaDB RAG initialization (`15.68s`), the request exceeded the `15s` client timeout even though the backend completed and persisted the assessment.
3. **Lack of Idempotency & Refresh Recovery**: Retrying a timed-out `POST` could create duplicate `agentic_tasks` rows, and reloading the page while a run was in progress lost the active `task_id` reference in UI state.

---

## 2. Implemented Reliability & Presentation Changes

### Backend (`backend/app/services/pg_agent_operations.py`, `backend/app/routers/v3_operations.py`)
- **Plan-First + Background Execution**: Split `run_event_operations` into `_create_operations_plan(...)` (persists `agentic_tasks` + 5 `agentic_task_steps` immediately), `execute_operations_plan(...)`, `start_event_operations_async(...)`, and `run_operations_background_task(...)`.
- **Async Dispatch Mode**: `OperationsRunRequest` now accepts `idempotency_key: str | None = None` and `async_mode: bool = False`. When `async_mode=True`, the route commits the queued plan immediately, launches `asyncio.create_task(run_operations_background_task(...))`, and returns the `task_id` promptly without waiting for cold RAG initialization.
- **Server-Side Idempotency Deduplication**: `_create_operations_plan` checks `self.repo.get_task_by_idempotency(user_id=current_user.id, idempotency_key=clean_key)` before creating a new task, returning the existing task without creating duplicates and enforcing owner/admin isolation (`403` on cross-user key collision).
- **Active Run Indicator**: `get_run_detail(...)` includes `is_active` for active lifecycle polling.

### Frontend (`frontend/src/services/api.ts`, `frontend/src/app/dashboard/operations/page.tsx`)
- **`runEventOperations` Options**: Accepts `{ idempotencyKey, asyncMode }` and defaults `async_mode` to `true`.
- **Live Polling & Lifecycle Badge**: Polls active runs every `1200ms` (`ACTIVE_TASK_STATUSES`) and renders explicit lifecycle states (`Queued`, `Running`, `Completed`, `Failed`, `Status temporarily unavailable`) in `[data-testid="ops-lifecycle-status"]`.
- **Refresh Recovery**: Persists the active `task_id` in `sessionStorage` (`OPS_STORAGE_KEY = "stage_ops_active_run_id"`) so `Page.reload()` reattaches to the running or completed assessment.
- **Duplicate-Click Prevention**: Generates a per-attempt `idempotencyKey` and disables the trigger button (`[data-testid="ops-run-readiness-btn"]`) while an assessment is active.
- **Readiness Presentation (`[data-testid="ops-candidate-summary"]`)**: Groups ranked candidates into `Ready to Shortlist`, `Needs More Info`, and `Schedule Conflict`.

---

## 3. Live Browser Acceptance Results (`http://localhost:3001` → `http://127.0.0.1:8001`)

Executed via Chrome DevTools Protocol against `stage_v3_ops_demo` (`ops-demo-org@stage.demo` on `evt-ops-demo-01`):

- **Time to First `task_id` (`POST /run`)**: `757.31 ms` (well below `15,000 ms` timeout; no `AbortError`)
- **Active Polling State (`+0.7s`)**: `storedRunId = "atask-d0b5c21c2bba"`, `lifecycle = "Queued"`, `btnDisabled = true`
- **Page Refresh Recovery**: `sessionStorage` retained `stage_ops_active_run_id = "atask-d0b5c21c2bba"` across `Page.reload()` and resumed tracking to completion
- **Time to Final Result**: `10,172.96 ms` (`poll_count = 5`)
- **Final DOM State**:
  - `lifecycle`: `"Completed"`
  - `verdict`: `"GO · 100/100"`
  - `candidateSummary`:
    - `Ready to Shortlist`: `[DEMO] Ananya Sen Ensemble`
    - `Needs More Info`: `[DEMO] Rohan Das Acoustic`
    - `Schedule Conflict`: `[DEMO] Kabir Folk Collective`
  - `alerts`: `[]`
  - `CONSOLE_ERRORS`: `[]`

### Captured Screenshots (`docs/acceptance/task-3.6/`)
- `01-operations-active-polling.png` — Immediate post-click queued/polling state
- `02-operations-completed-readiness.png` — Completed assessment header with updated `Approval Center (4)` count
- `03-operations-pending-approval.png` — `F. Organiser Approval Center` showing all 4 `PENDING` approvals (none approved/rejected)
- `04-operations-mobile.png` — Mobile (`390x844`) responsive layout verification

---

## 4. Database & Isolation Verification

- **`stage_v3_ops_demo`**:
  - Total `agentic_tasks`: `4` (all 3 prior runs `atask-a86e4cf4f0b6`, `atask-97adb04e9b48`, `atask-90db93ee63d2` preserved + new run `atask-d0b5c21c2bba` with `idempotency_key = "ops-readiness_assessment-evt-ops-demo-01-a7033c52-9630-4f51-ba3e-d72f23cb75fe"`).
  - `agentic_task_steps` for `atask-d0b5c21c2bba`: `5`.
  - `agentic_approvals`: `4` rows, all `PENDING`.
  - `agentic_audit_logs` for `atask-d0b5c21c2bba`: `10`.
- **`stage_v3_mig_test`** (untouched):
  - `events = 15`, `agentic_tasks = 61`, `agentic_approvals = 84`, `agentic_audit_logs = 549`.

---

## 5. Automated Checks Summary

- **Task 3 Agent Operations Unit Suite** (`backend/test_postgres_task3_agent_operations.py`): `9 passed in 9.37s`
- **Frontend TypeScript & Unit Suite** (`./node_modules/.bin/tsc --noEmit && node --test tests/*.test.mjs`): `0` TypeScript errors, `77 passed, 0 failed`
- **Git Whitespace Check** (`git diff --check`): Clean (`exit 0`)
- **Note on Combined Security Run in Sandbox**: When running `test_postgres_task27_12_security_remediation.py` inside the terminal sandbox, `test_f_high_05_stdio_bridge_consent_and_payload_sanitization` failed (`KeyError: 'result'`) and 7 live-DB tests skipped without `STAGE_TEST_DATABASE_URL`.
