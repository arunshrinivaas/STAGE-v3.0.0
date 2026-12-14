# STAGE v3.0.0 — Task 3: Autonomous Agent Operations Center Acceptance Report

## 1. Executive Summary

Task 3 implements STAGE's **Autonomous Agent Operations Center** (`/dashboard/operations`), backed by a unified PostgreSQL-persisted orchestration service (`backend/app/services/pg_agent_operations.py`) and RBAC-gated API router (`backend/app/routers/v3_operations.py` mounted at `/api/v3/operations`).

- **Active Operational Agents (3):**
  1. `event_operations_agent` (**Event Operations Agent** — Primary Orchestrator)
  2. `performer_curation_agent` (**Performer Curation Agent** — Lineup & Talent Specialist)
  3. `civic_compliance_agent` (**Civic Compliance Agent** — Regulatory & Venue Guidelines Specialist)
- **Future-Ready Expansion Agents (2, explicitly `FUTURE_READY` / `not_implemented`):**
  1. `audience_demand_agent` (**Audience Demand & Capacity Optimisation Agent**)
  2. `financial_impact_auditor` (**Financial & Social Impact Auditor Agent**)

All runs persist DAG steps, dependencies, execution timings, evidence references, approval requests, and audit logs in the existing PostgreSQL `agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, and `agentic_audit_logs` tables via `AgenticRepository` (no new Alembic migrations required).

---

## 2. Implemented Files & Components

| Component | Path | Purpose |
| :--- | :--- | :--- |
| Operations Service | `backend/app/services/pg_agent_operations.py` | `AGENT_REGISTRY`, `get_operations_capabilities()`, `AgentOperationsService` (DAG execution, Wave 1–3 orchestration, scoring, approvals, journeys) |
| Operations API Router | `backend/app/routers/v3_operations.py` | `/api/v3/operations/{overview,events,events/{event_id}/run,runs/{task_id},approvals/{approval_id}/decide,journeys}` gated by `require_pg_role(["organiser", "admin"])` |
| Backend App Mounting | `backend/app/main.py` | Mounts `v3_operations.router` |
| Frontend API Client | `frontend/src/services/api.ts` | `getOperationsOverview`, `getOperationsEvents`, `runEventOperations`, `getOperationsRunDetail`, `decideOperationsApproval`, `getOperationsJourneys` |
| Dashboard Navigation | `frontend/src/components/dashboard/DashboardShell.tsx` | Adds `"Agent Operations"` (`/dashboard/operations`) tab to `NAV_TABS` |
| Operations Center UI | `frontend/src/app/dashboard/operations/page.tsx` | Unified organiser-facing dashboard covering Sections A–G |
| Backend Tests | `backend/test_postgres_task3_agent_operations.py` | 5 unit/router tests for overview, DAG waves, missing-data gaps, approval RBAC/replay, and role gating |
| Frontend Tests | `frontend/tests/task3_agent_operations_center.test.mjs` | 2 Node test assertions verifying UI test IDs, mode labels, no chatbot-first UI, and API/nav wiring |

---

## 3. Agentic Architecture & Concurrency DAG

Each `run_event_operations()` execution constructs and executes a persisted 3-wave dependency DAG:

1. **Wave 1 — Context Inspection (`event_operations_agent` / `load_event_operations_context`):**
   - Queries `events`, `stage_venues`, `venue_layout_versions` (published layout), `bookings`, `performer_talent_applications`, and `performer_profiles`.
2. **Wave 2 — Concurrent Specialist Delegation (`asyncio.gather(*coros)` with `asyncio.Lock` serializing `AsyncSession` DB writes):**
   - `performer_curation_agent` (`curate_event_performers`, `depends_on_step_ids=[s_context.id]`, `requires_approval=True`): Scores and ranks applications or candidate profiles, checks same-date event conflicts, flags missing metadata, and proposes a shortlist without auto-publishing or mutating performer records.
   - `civic_compliance_agent` (`evaluate_civic_compliance`, `depends_on_step_ids=[s_context.id]`): Runs `classify_venue()`, `generate_permission_checklist()`, and `retrieve_civic_guidance_rag()`, surfacing explicit `unknowns` and a non-legal-approval disclaimer.
3. **Wave 3 — Readiness Synthesis (`event_operations_agent` / `synthesize_event_readiness`, `depends_on_step_ids=[specialist_step_ids]`, `requires_approval=True`):**
   - Computes a 100-point breakdown (`venue_and_layout`, `ticketing_and_capacity`, `performer_curation`, `civic_compliance`), produces `GO` / `CONDITIONAL` / `NO-GO`, enumerates `gaps` and `corrective_actions`, and creates `PENDING` records in `agentic_approvals` via `AgenticRepository.create_approval()`.

---

## 4. Security, RBAC & Approval Integrity

- **Role-Based Access Control:** All `/api/v3/operations/*` endpoints enforce `require_pg_role(["organiser", "admin"])`. `audience` and `performer` roles receive `403 Forbidden`.
- **Approval Ownership & Single-Use Enforcement:** `AgentOperationsService.decide_approval()` verifies `appr.user_id == current_user.id` (or `admin`), rejects non-`PENDING` approvals with `409 Conflict`, updates via `AgenticRepository.decide_approval()`, and logs `approval.approved` / `approval.rejected` in `agentic_audit_logs`.
- **No Silent Mutations:** Performer shortlisting and readiness remediation proposals require explicit organiser approval; civic compliance never submits official municipal applications.

---

## 5. Portability & Execution Modes

`get_operations_capabilities()` honestly reports runtime capabilities without requiring macOS apps, Gmail OAuth, UCG pairing, or live Gemini:

- `execution_mode`: `"adk_llm_assisted"` when `is_valid_gemini_api_key(settings.gemini_api_key)` is true, otherwise `"deterministic_data_mode"`.
- `macos_ucg.available`: `False` (`optional: True`), allowing full Operations Center execution on any OS/container.
- `gmail_oauth.available`: reflects `settings.google_oauth_client_id` and `settings.google_oauth_client_secret` (`optional: True`).

---

## 6. Verification Results

### Backend Pytest Suite
Command:
```bash
cd backend && .venv/bin/pytest \
  test_postgres_task3_agent_operations.py \
  test_postgres_task2_5_post_booking_journey.py \
  test_postgres_task2_5_settings_reliability.py \
  test_postgres_task1_adaptive_venue_booking.py \
  test_postgres_batch2_product_workflows.py -v -W ignore
```
Result: **22 passed in 12.47s** (0 failed, 0 skipped), using mocked `AsyncSession` / `AgenticRepository` and mocked `retrieve_civic_guidance_rag` with no live Gemini calls and no persistent DB mutations.

### Frontend TypeScript, Unit Tests & Production Build
Command:
```bash
cd frontend && ./node_modules/.bin/tsc --noEmit && node --test tests/*.test.mjs && npm run build
```
- `tsc --noEmit`: 0 errors.
- `node --test tests/*.test.mjs`: **77 passed, 0 failed** (including 2 new tests in `tests/task3_agent_operations_center.test.mjs`).
- `npm run build`: succeeded (`next build --webpack`, generating static route `/dashboard/operations`).

### Repository Hygiene & Root `q` Integrity
Command:
```bash
git diff --check && shasum -a 256 q && wc -c q
```
- `git diff --check`: exited 0 (no whitespace errors).
- Root `q`: `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (unchanged).

---

## 7. Suggested 3–5 Minute Live Demo Sequence

1. **Sign in as Organiser** and open **Agent Operations** (`/dashboard/operations`) from the Dashboard navigation (`DashboardShell`).
2. **Inspect Section A (Agent Overview & Portability):** Show the 3 `ACTIVE` agents (`event_operations_agent`, `performer_curation_agent`, `civic_compliance_agent`), the 2 `FUTURE READY` agents (`audience_demand_agent`, `financial_impact_auditor`), and the live `execution_mode` badge (`deterministic_data_mode` or `adk_llm_assisted`).
3. **Trigger Readiness Run (Section B):** Select an event in **Event Operations Control** and click **Run Readiness Assessment** (`ops-run-readiness-btn`).
4. **Inspect DAG & Timeline (Sections C & D):** Show Wave 1 Context -> Wave 2 concurrent Performer Curation + Civic Compliance -> Wave 3 Readiness Synthesis in `ops-execution-graph` and the persisted audit entries in `ops-execution-timeline`.
5. **Inspect Evidence & Verdict (Section E):** Review the dynamic readiness score, `GO` / `CONDITIONAL` / `NO-GO` verdict (`ops-readiness-verdict`), ranked candidates, and CivicAssist RAG sources/unknowns in `ops-results-evidence`.
6. **Review & Decide Approval (Section F):** Open the **Organiser Approval Center** (`ops-approval-center`) and approve/reject a pending lineup or remediation proposal, verifying the persisted audit trail.
7. **Inspect Post-Booking Journeys (Section G):** Switch to `ops-journeys-view` to show audience post-booking journey DAG executions in the same operations console.
