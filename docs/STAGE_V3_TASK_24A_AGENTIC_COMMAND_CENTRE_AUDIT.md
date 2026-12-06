# STAGE v3.0.0 — Task 24A: Agentic Command Centre Architecture & Functional Acceptance Audit

> **Audit Scope:** Strictly read-only architectural and functional assessment inside `/Users/arun/Documents/STAGE/STAGE v3.0.0`. No source files, database schemas, migrations, or configurations were modified.

---

## 1. Executive Assessment

STAGE's Agentic Command Centre has a **strong, durable PostgreSQL-native operating core** (`agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_policies`, `agentic_audit_logs`, `agentic_schedules`, `agentic_schedule_items`, `communication_*`, `civic_permission_cases`) with `FOR UPDATE SKIP LOCKED` worker leases, crash recovery, server-side policy evaluation, and Gmail OAuth2 + UCG local-device adapters.

However, the end-to-end product experience has **material architectural and UI gaps** that prevent it from operating as a complete autonomous organiser workspace:
1. **Planning vs. Execution Split:** Google ADK (`create_stage_orchestrator`) is invoked *only* during initial step-plan synthesis when `GEMINI_API_KEY` is configured (falling back to keyword-based `_decompose_objective()`). Step execution (`_execute_step_tool`) is **100% deterministic Python** — ADK specialist subagents are never invoked during execution.
2. **Coarse Approval Payloads & Dependency Handling:** Approvals are generated with `proposed_payload = step.input_payload` (planning-time inputs) rather than the actual generated draft emails/letters/calendar items, and rejecting a step marks it `SKIPPED`, which still satisfies `depends_on_step_ids` (`status in ("COMPLETED", "SKIPPED")`) and allows downstream steps to run.
3. **Significant "Backend-Only" Surface in the Frontend:** The backend exposes Gmail OAuth start/callback, schedule date recalculation, schedule item cancellation, policy creation & autonomy-level editing, civic case creation/transition/activity logs, and manual comms drafting, **none of which are wired in `frontend/src/app/dashboard/command/page.tsx`**.
4. **Missing Role Guard on Task Creation:** `POST /api/v3/agentic/tasks` uses `get_pg_current_user` rather than restricting to `organiser` / `admin`.

---

## 2. Existing Architecture and Component Map

```mermaid
flowchart TD
    UI["frontend/src/app/dashboard/command/page.tsx"] --> API["frontend/src/services/api.ts (/api/v3/agentic/*)"]
    API --> Router["backend/app/routers/v3_agentic.py"]
    Router --> Orch["AgenticOrchestratorService (pg_agentic_orchestrator.py)"]
    Router --> Pol["PolicyEngineService (pg_agentic_policy.py)"]
    Router --> Sched["AutonomousSchedulingService (pg_scheduling_engine.py)"]
    Router --> Comms["AutonomousCommsService (pg_comms_engine.py)"]
    Router --> Civic["CivicPermissionService (pg_civic_permission_service.py)"]
    Orch -->|Planning only if GEMINI_API_KEY| ADK["Google ADK Runner (agents/orchestrator.py)"]
    Orch -->|Execution| Tools["Deterministic Tool Branches (_execute_step_tool)"]
    Orch --> Repo["AgenticRepository (PostgreSQL 0005-0006)"]
    Sched --> UCG["UCG Gateway (Apple Calendar / Reminders)"]
    Comms --> Gmail["GmailOAuthProvider (Gmail REST + OAuth2)"]
    Civic --> RAG["CivicAssist RAG + Checklist"]
```

---

## 3. Actual End-to-End Execution Flow

```mermaid
sequenceDiagram
    participant U as Organiser UI
    participant R as v3_agentic.py
    participant O as AgenticOrchestratorService
    participant A as Google ADK / Fallback
    participant P as PolicyEngineService
    participant DB as PostgreSQL

    U->>R: POST /api/v3/agentic/tasks (runAsync=false hardcoded in UI)
    R->>O: create_and_plan_task()
    O->>A: _plan_with_adk_orchestrator() (25s timeout; fallback _decompose_objective)
    O->>DB: Persist agentic_tasks (READY) + agentic_task_steps (PENDING/READY)
    R->>O: run_task_cycle()
    loop For each READY step
        O->>P: evaluate_action(user_id, action_category, objective, instructions)
        alt REQUIRE_APPROVAL & not approved
            O->>DB: Create agentic_approvals (PENDING), set step/task AWAITING_APPROVAL
        else AUTO_ALLOW or APPROVED
            O->>O: _execute_step_tool() (20s timeout, deterministic Python)
            O->>DB: Persist output_payload, audit log, outbox
        end
    end
```

---

## 4. Frontend Functional Assessment (`command/page.tsx`)

| Area | Status | Evidence & Notes |
|---|---|---|
| Objective input & presets | **IMPLEMENTED** | Submits `createAgenticTask`, but hardcodes `runAsync: false` (line 146), blocking HTTP request during planning + execution. |
| Task monitor & detail | **PARTIALLY IMPLEMENTED** | Polls every 2s for active tasks; status filter omits `SUBMITTED`, `PLANNING`, `READY`, `VERIFYING`; no pagination controls. |
| Pause / Resume / Cancel | **IMPLEMENTED** | Calls `/pause`, `/resume`, `/cancel` with `actionBusy` loading state. |
| Approval Centre | **PARTIALLY IMPLEMENTED** | Approve/Reject works, but hardcodes `decisionNote` (lines 179–183) and does not render `proposed_payload` or actual draft message previews. |
| Autonomy Policies | **PARTIALLY IMPLEMENTED** | Only toggles `enabled` (line 210); cannot edit `autonomyLevel` (`AUTO_ALLOW`/`REQUIRE_APPROVAL`/`DENY`) or create policies. |
| Schedule & Sync tab | **PARTIALLY IMPLEMENTED** | Shows UCG status and `"Retry Sync"`, but lacks `"Cancel"` (`cancelAgenticScheduleItem`), `"Recalculate"`, and inline error handling (`try/catch`). |
| Communications tab | **PARTIALLY IMPLEMENTED** | Lists accounts, drafts, follow-ups; has `"Sync Inbox"`, `"Disconnect"`, `"Send Now"`, **missing Gmail OAuth `"Connect"` flow**, manual draft form, and `try/catch`. |
| Civic Permissions tab | **PARTIALLY IMPLEMENTED** | Renders cases, RAG sources, checklist, `"Prepare Enquiry Draft"`; missing case creation, status transitions, activity log, and `try/catch`. |
| Responsive layout | **PARTIALLY IMPLEMENTED** | Tab bar wraps, but `SCENARIO_PRESETS` container (line 309) uses `flex gap-2` without `flex-wrap`. |

---

## 5. Backend Orchestration Assessment

- **LLM vs. Deterministic Planning (`_plan_with_adk_orchestrator`, lines 436–575):** Live ADK `Runner` (`create_stage_orchestrator`) is invoked *only* when `GEMINI_API_KEY` / `GOOGLE_API_KEY` or test `adk_runner_factory` is present, with a 25s timeout and JSON parser (`_parse_adk_plan_json`). Otherwise it deterministically decomposes via `_decompose_objective()`.
- **Step Execution (`_execute_step_tool`, lines 978–1364):** Strictly deterministic Python branches keyed by `step.tool_name`. Specialist agent names (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`) are metadata labels on steps, not live LLM subagent invocations.
- **Dependency & Rejection Semantics (lines 740–750):** `PENDING` steps promote to `READY` when all `depends_on_step_ids` are in `("COMPLETED", "SKIPPED")`. Because rejecting an approval sets the step to `SKIPPED`, **downstream dependent steps still execute**.
- **Consequential Worker Reliability (`PgAgenticWorker`, lines 1504–1667):** Uses `FOR UPDATE SKIP LOCKED` lease claiming (`claim_runnable_task`), lease renewal (`renew_lease`), startup expired-lease reclamation (`recover_abandoned_tasks`), and crash recovery of interrupted `RUNNING` steps without re-executing steps that already have `output_payload`.

---

## 6. Specialist-Agent Capability Matrix

| Agent | Implementation | ADK Tools | Execution-Time Logic | Persisted Output | Limitations |
|---|---|---|---|---|---|
| **StageMatch** | `agents/stage_match/agent.py` + `pg_discover_performers_and_venues` | MCP venue toolset (planning only) | Deterministic PostgreSQL query & match scoring on `stage_venues` & `performer_profiles` | `step.output_payload` | Fixed scoring weights; attendance defaults to 100 if omitted. |
| **CivicAssist** | `agents/civic_assist/agent.py` + `civic_research_and_checklist` + `pg_civic_permission_service.py` | ChromaDB RAG + checklist + letter tools | Deterministic RAG retrieval + case creation (`civic_permission_cases`) | `civic_permission_cases` + `step.output_payload` | Corpus is sample/demo guidance; authority emails require manual input. |
| **ImpactFlow** | `agents/impact_flow/agent.py` + `pg_evaluate_causes_and_allocation` | Allocation preview tools | Deterministic `causes` query + Model 1/3 sample allocation preview | `step.output_payload` | Computes preview on `expected_attendance * 500` rather than persisted event pricing. |
| **LocalOperator** | `agents/local_operator/agent.py` + `pg_build_and_sync_schedule` / `pg_sync_external_schedule` / `ucg_inspect_workspace` | UCG tools | Deterministic `AutonomousSchedulingService` + `ucg_dispatcher` | `agentic_schedules` + `agentic_schedule_items` | Requires paired local macOS UCG daemon for Apple Calendar/Reminders. |
| **Communications** | `agents/communications/agent.py` + `pg_prepare_communications_drafts` / `pg_dispatch_approved_communications` | `tools=[]` (no ADK tools) | Deterministic `AutonomousCommsService` + `GmailOAuthProvider` | `communication_*` tables | ADK agent has `tools=[]`; batch dispatch sends all task drafts under one step approval. |

---

## 7. API and Data-Contract Assessment

- **Unused / Backend-Only Endpoints in `command/page.tsx`:**
  - `POST /api/v3/agentic/comms/oauth/gmail/start` & `/callback` (**BACKEND ONLY** — no UI button or callback handler in `command/page.tsx`).
  - `POST /api/v3/agentic/schedules/{id}/recalculate` & `POST /api/v3/agentic/schedule-items/{id}/cancel` (**BACKEND ONLY** — `cancelAgenticScheduleItem` is in `api.ts` line 708 but unused in `command/page.tsx`).
  - `POST /api/v3/agentic/policies` & `PATCH` `autonomyLevel` (**BACKEND ONLY** — UI only toggles `enabled`).
  - `POST /api/v3/agentic/civic-cases/assess`, `POST /civic-cases`, `GET /civic-cases/{id}`, `POST /civic-cases/{id}/transition` (**BACKEND ONLY**).
- **UIFragility:** `Financial Preview` card (`command/page.tsx` line 579) reads `detail.steps.find((s) => s.tool_name === "pg_evaluate_causes_and_allocation")?.output_payload?.model_1_allocation_sample?.gross_amount` — returns `"Pending"` if a different tool name or Model 2/3 plan is generated.

---

## 8. Authorization and Approval Security Assessment

- **Strong Ownership Isolation:** `tasks`, `approvals`, `policies`, `schedules`, `comms`, and `civic_cases` all filter by `user_id` or check `current_user.role != "admin" and record.user_id != current_user.id` (`403 Forbidden`).
- **Server-Side Policy Enforcement:** `PolicyEngineService.evaluate_action()` evaluates strictest-wins (`DENY > REQUIRE_APPROVAL > AUTO_ALLOW`) and fail-safe defaults unknown categories to `REQUIRE_APPROVAL`. `dispatch_message` and `sync_schedule_item` re-evaluate policy immediately before external dispatch.
- **High-Priority Security Findings:**
  1. **Missing Role Guard on Task Creation (`v3_agentic.py:116`):** `create_agentic_task_v3` (and other `/api/v3/agentic/*` endpoints) only checks `get_pg_current_user`, allowing `audience` or `performer` accounts to launch organiser agentic workflows.
  2. **Blanket Step Approval for Batch Email Dispatch (`pg_agentic_orchestrator.py:1318-1324`):** `pg_dispatch_approved_communications` passes `auto_approved_by_step=True` for *all* outbound `DRAFTED`/`AWAITING_APPROVAL` messages on `task.id` without per-recipient confirmation or showing the rendered message bodies in `agentic_approvals.proposed_payload`.
  3. **Keyword Override Gap (`pg_agentic_policy.py:138-142`):** `_ALWAYS_APPROVAL_KEYWORDS` covers `external_communication`, `application_submission`, and `financial_commitment`, but omits `external_email_send` and `civic_authority_correspondence`.

---

## 9. Scheduling, Communications and Civic Integration Assessment

- **Scheduling (`pg_scheduling_engine.py`):** **LOCAL + EXTERNAL (UCG-GATED).** Schedules and items persist cleanly in PostgreSQL; external Apple Calendar/Reminders sync uses UCG (`_dispatch_ucg`) and records `FAILED` + `last_error` when UCG daemon is offline, supporting manual retry.
- **Communications (`pg_comms_engine.py`):** **IMPLEMENTED BACKEND / PARTIAL UI.** `GmailOAuthProvider` implements OAuth2 state validation, token encryption (`decrypt_secret`), token refresh, Gmail send, and incremental `historyId` inbox sync. Unusable from UI alone because `command/page.tsx` has no Gmail OAuth connect button.
- **Civic Workflows (`pg_civic_permission_service.py`):** **IMPLEMENTED BACKEND / PARTIAL UI.** Generates cases, RAG-grounded checklists, and draft enquiry correspondence; clearly states corpus is demonstration-only and never claims a permit is issued.

---

## 10. Database and Reliability Assessment

- **Migrations (`0005`–`0010`):** Clean relational design with foreign keys, lease columns (`locked_by`, `lease_expires_at`, `heartbeat_at`), idempotency keys, and audit logs.
- **Reliability:** `PgAgenticWorker` handles lease contention (`FOR UPDATE SKIP LOCKED`) and crash recovery. Main reliability risk is synchronous execution (`runAsync: false` in UI) holding HTTP connections open for multi-step cycles.

---

## 11. Existing Test Coverage Matrix

| Test File | Coverage | Evidence Status |
|---|---|---|
| `backend/test_postgres_agentic_operating_core.py` | Task creation, planning, policy engine, approval lifecycle, ownership isolation | **Test exists & inspected** |
| `backend/test_postgres_agentic_durability_acceptance.py` | Worker leases, crash recovery, retries, idempotency | **Test exists & inspected** |
| `backend/test_postgres_autonomous_scheduling.py` | Schedule creation, UCG sync/failure, recalculation, cancellation | **Test exists & inspected** |
| `backend/test_postgres_autonomous_comms.py` | Gmail OAuth state, draft/approval/send, inbound sync, revocation | **Test exists & inspected** |
| `backend/test_postgres_civic_permission_management.py` | Civic RAG assessment, case lifecycle, correspondence drafts | **Test exists & inspected** |
| `frontend/e2e/command_workspace_21f.spec.ts` | Login, 500-attendee preset, pause/resume, tab inspection, reject approval, 401 recovery | **Test exists & inspected** |

*Recommended verification commands (not executed during this read-only audit):*
- `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_agentic_operating_core.py test_postgres_agentic_durability_acceptance.py test_postgres_autonomous_scheduling.py test_postgres_autonomous_comms.py test_postgres_civic_permission_management.py -v`
- `cd frontend && npx playwright test e2e/command_workspace_21f.spec.ts`

---

## 12. Evaluation of All Five Acceptance Scenarios

1. **Scenario 1 — Event Planning (Chennai, 500 attendees):** **PARTIALLY IMPLEMENTED.** Creates multi-step plan (ADK if key set, else deterministic), queries PostgreSQL venues/performers/causes, runs CivicAssist RAG + creates civic case, and builds schedule. Gap: execution uses deterministic rules only and `ImpactFlow` preview uses static `expected_attendance * 500`.
2. **Scenario 2 — Approval-Gated Communication:** **PARTIALLY IMPLEMENTED.** Drafts are prepared and blocked prior to approval (`409`); after approval Gmail send works if OAuth is connected. Gap: UI has no Gmail OAuth connect button, and approval card doesn't preview generated email bodies.
3. **Scenario 3 — Autonomous Scheduling:** **PARTIALLY IMPLEMENTED.** Generates/persists schedules, records UCG offline failures, and supports retry. Gap: UI lacks schedule recalculation and item cancellation buttons.
4. **Scenario 4 — Rejection and Recovery:** **PARTIALLY IMPLEMENTED.** Rejection audits `approval.rejected` and marks step `SKIPPED` without sending external emails; however, `depends_on_step_ids` treats `SKIPPED` as satisfied (`pg_agentic_orchestrator.py:744`), allowing dependent steps to proceed anyway.
5. **Scenario 5 — Failure and Resume:** **IMPLEMENTED.** Step errors increment `retry_count` up to `max_retries`, persist `error_message` and audit logs, and worker lease recovery avoids duplicating already-completed steps.

---

## 13. Consolidated Findings

| ID | Area | Severity | Status | Location | Summary & Recommended Resolution |
|---|---|---|---|---|---|
| **F-01** | Security | **High** | MISSING | `v3_agentic.py:116` | `/api/v3/agentic/*` uses `get_pg_current_user` instead of `require_pg_role(["organiser", "admin"])`. Enforce role guard on organiser endpoints. |
| **F-02** | Approval Security | **High** | PARTIALLY IMPLEMENTED | `pg_agentic_orchestrator.py:865,1318-1324` | Batch email dispatch auto-approves all task outbound drafts without per-message payload preview in `agentic_approvals.proposed_payload`. Populate actual draft IDs/subjects/recipients in approval payload and require per-draft or explicit batch review. |
| **F-03** | Orchestration | **High** | PARTIALLY IMPLEMENTED | `pg_agentic_orchestrator.py:743-747` | Rejected (`SKIPPED`) steps satisfy `depends_on_step_ids`, letting dependent steps execute. Distinguish `SKIPPED_REJECTED` or block dependent steps unless marked optional. |
| **F-04** | Policy Engine | **Medium** | PARTIALLY IMPLEMENTED | `pg_agentic_policy.py:138-142` | `_ALWAYS_APPROVAL_KEYWORDS` omits `external_email_send` and `civic_authority_correspondence`. Add both categories to keyword overrides. |
| **F-05** | Comms UI | **High** | BACKEND ONLY | `command/page.tsx:766-812` | No Gmail OAuth `"Connect"` button or callback route in UI despite backend `/comms/oauth/gmail/start` & `/callback`. Wire OAuth connect flow in Comms tab. |
| **F-06** | UX / Reliability | **Medium** | PARTIALLY IMPLEMENTED | `command/page.tsx:146` | `runAsync: false` hardcoded on task creation; should default to `runAsync: true` and rely on existing 2s polling. |
| **F-07** | UI Error Handling | **Medium** | PARTIALLY IMPLEMENTED | `command/page.tsx:746-913` | Inline async handlers (`sync`, `revoke`, `send`, `prepareCivicCorrespondence`) lack `try/catch` and `actionBusy` states. Wrap in `try/catch` with `setError`. |
| **F-08** | Schedules / Policies / Civic UI | **Medium** | BACKEND ONLY | `command/page.tsx:395-423,717-758,884-965` | Backend supports policy `autonomyLevel` updates, schedule recalculation/cancel, and civic case creation/transition, none exposed in UI. |
| **F-09** | Approval UX | **Low** | PARTIALLY IMPLEMENTED | `command/page.tsx:179-183,359-390` | Hardcoded approval decision note; no editable note input or `proposed_payload` preview. |
| **F-10** | Responsive UI | **Low** | PARTIALLY IMPLEMENTED | `command/page.tsx:309` | Preset buttons row missing `flex-wrap`. Add `flex-wrap`. |

---

## 14. Prioritized Implementation Roadmap

1. **Task 24B — Security & Orchestration Correctness Fixes (Required First):**
   - *Objective:* Restrict `/api/v3/agentic/*` to `organiser`/`admin`, fix `SKIPPED` dependency propagation on rejected approvals, attach rendered draft details to `agentic_approvals.proposed_payload`, and extend `_ALWAYS_APPROVAL_KEYWORDS`.
   - *Modules:* `v3_agentic.py`, `pg_agentic_orchestrator.py`, `pg_agentic_policy.py`.
   - *Acceptance Criteria:* `audience`/`performer` receive `403`; rejecting a step blocks non-optional dependent steps; approvals show exact recipients/subjects.
   - *Tests:* Extend `test_postgres_agentic_operating_core.py`.
2. **Task 24C — Gmail OAuth & Communications UI Completion:**
   - *Objective:* Wire `"Connect Gmail"` (`/comms/oauth/gmail/start` + callback page), manual draft composer, and `try/catch` error handling in `command/page.tsx`.
   - *Modules:* `frontend/src/app/dashboard/command/page.tsx`, OAuth callback route, `frontend/src/services/api.ts`.
   - *Acceptance Criteria:* Organiser can connect Gmail, prepare/approve/send drafts, and see clear error banners on failure.
   - *Tests:* Playwright E2E + `test_postgres_autonomous_comms.py`.
3. **Task 24D — Scheduling, Policy & Civic Controls + Async Execution UX:**
   - *Objective:* Switch task submission to `runAsync: true`, add schedule cancel/recalculate buttons, policy `autonomyLevel` editor, approval note input, civic case transition controls, and `flex-wrap` on presets.
   - *Modules:* `frontend/src/app/dashboard/command/page.tsx`.
   - *Acceptance Criteria:* All backend-only endpoints have usable UI controls and zero silent promise rejections.
   - *Tests:* Extended `command_workspace_21f.spec.ts`.

---

## 15. Recommended Implementation Sequence and Dependencies

`Task 24B (Security & Dependency Semantics)` → `Task 24C (Gmail OAuth & Comms UI)` → `Task 24D (Scheduling/Policy/Civic UI & Async UX)`.

---

## 16. Explicit Out-of-Scope Items and Unresolved Questions

- **Out of Scope:** Modifying ADK to execute live multi-turn LLM tool calls mid-step (current deterministic tool execution provides stronger safety/latency guarantees and is intentionally preserved unless explicitly requested).
- **Unresolved Questions:** Should `performer` or `provider` roles ever be granted a scoped subset of `/api/v3/agentic/*` (e.g., for schedule sync), or should the Command Centre remain strictly `organiser` + `admin`?
