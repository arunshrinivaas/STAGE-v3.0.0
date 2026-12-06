# STAGE v3.0.0 — Task 24C: Specialist Agent Execution & Delegation Architecture Audit

**Audit Type:** Read-only, evidence-based architecture & execution audit  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Date:** 2026-12-04

---

## 1. Executive Summary

STAGE v3.0.0 currently operates **two distinct agentic execution architectures** side by side:

1. **PostgreSQL Agentic Operating Core (`AgenticOrchestratorService` + `PgAgenticWorker`, `/api/v3/agentic/*`)** — the durable, production-facing backend behind `/dashboard/command`.
2. **Legacy Interactive Command Bar (`StageAgentService`, `/api/ai/*`)** — a session-bound Google ADK `Runner` wrapper bound to SQLite specialist tools.

Within the **PostgreSQL Agentic Operating Core**, the core architectural finding is unambiguous:

> **Google ADK is used optionally and solely during initial task planning (`create_and_plan_task()` -> `_plan_with_adk_orchestrator()`), and even then only when `GEMINI_API_KEY`/`GOOGLE_API_KEY` or a test `adk_runner_factory` is supplied. During task execution (`_run_task_cycle_inner()` -> `_execute_step_tool()`), STAGE does NOT invoke Google ADK or any specialist `LlmAgent`. All step execution is performed by deterministic Python `if tool == ...` branches calling PostgreSQL repositories, deterministic domain services, or plain Python helper functions.**

Key strengths already in place:
- Durable PostgreSQL persistence (`agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_policies`, `agentic_audit_logs`) with `FOR UPDATE SKIP LOCKED` lease claiming, heartbeats, crash recovery, and idempotency keys.
- All **Task 24B** security guarantees (organiser/admin RBAC, ownership isolation, mandatory approval for outbound email & civic correspondence, SHA-256 `content_hash` integrity, strict `COMPLETED`-only dependency satisfaction, and policy enforcement) remain intact.

Key architectural gaps identified:
- **No specialist LLM execution at runtime** (all 5 specialists are bypassed in `_execute_step_tool()`).
- **No cross-step data flow** (`steps_so_far` is passed into `_execute_step_tool()` but never read; downstream steps ignore upstream outputs and use hardcoded defaults such as `expected_audience=100` and `"Selected {city} Venue"`).
- **`communications` specialist has `tools=[]`** and is omitted from both `ORCHESTRATOR_INSTRUCTION` and `_plan_with_adk_orchestrator()`'s planning prompt.
- **SQLite vs PostgreSQL split:** `stage_match/tools.py` and `impact_flow/tools.py` still target legacy SQLite tables, preventing the ADK `LlmAgent` definitions from being safely invoked against PostgreSQL.
- **Sequential-only step execution** (`ready_steps[0]`), **no step-output schema validation**, **duplicate lease methods in `AgenticRepository`**, and **frontend `runAsync: false`** blocking HTTP task creation.

---

## 2. Current Architecture & Component Map

| Layer | Component / File | Role in Current System |
| :--- | :--- | :--- |
| **Frontend UI** | `frontend/src/app/dashboard/command/page.tsx` | Organiser Command Centre; submits objectives (`runAsync: false`), views steps/activity, decides approvals, toggles policy `enabled`, triggers schedule sync, Gmail inbox sync, message send, and civic correspondence prep. |
| **Frontend API Client** | `frontend/src/services/api.ts` (L648–738) | Typed client for `/api/v3/agentic/*`. |
| **V3 Agentic Router** | `backend/app/routers/v3_agentic.py` | 30+ FastAPI endpoints under `/api/v3/agentic/*`, gated by `_require_agentic_operator = require_pg_role(["organiser", "admin"])`. |
| **PG Orchestrator & Worker** | `backend/app/services/pg_agentic_orchestrator.py` | `AgenticOrchestratorService` (planning, cycle execution, deterministic tool dispatch, approval decisions) and `PgAgenticWorker` (background lease loop). |
| **Policy Engine** | `backend/app/services/pg_agentic_policy.py` | `PolicyEngineService.evaluate_action()` with `DEFAULT_POLICIES`, `_MANDATORY_APPROVAL_CATEGORIES`, and `_ALWAYS_APPROVAL_KEYWORDS`. |
| **Domain Services** | `pg_comms_engine.py`, `pg_scheduling_engine.py`, `pg_civic_permission_service.py`, `pg_financial_workflow.py` | Pure deterministic PostgreSQL + adapter services (zero ADK/LLM calls). |
| **ADK Agent Definitions** | `backend/app/agents/orchestrator.py`, `stage_match/agent.py`, `civic_assist/agent.py`, `impact_flow/agent.py`, `local_operator/agent.py`, `communications/agent.py` | Google ADK `LlmAgent` + `Gemini` definitions. Used in planning (optional) and legacy `/api/ai/*` (`StageAgentService`). |
| **Repositories** | `backend/app/repositories/agentic.py`, `agentic_comms.py`, `agentic_schedules.py`, `civic_cases.py` | Async SQLAlchemy PostgreSQL repositories (no commits inside repos). |
| **Migrations** | `20261203_0005_agentic_operating_core.py`, `20261203_0006_agentic_leases.py`, `20261203_0007_autonomous_scheduling.py`, `20261204_0010_civic_permission_cases.py` | PostgreSQL schema for tasks, steps, approvals, policies, audit logs, leases, schedules, comms, civic cases. |
| **Legacy ADK Service** | `backend/app/services/agent_service.py`, `backend/app/routers/ai.py` | Separate `/api/ai/*` chat/SSE ADK `Runner` execution path using SQLite tools. |

---

## 3. End-to-End Execution Lifecycle (Current State)

```mermaid
flowchart TD
    U["Organiser UI (/dashboard/command)"] -->|"POST /api/v3/agentic/tasks (runAsync: false)"| R["v3_agentic.py: create_agentic_task_v3"]
    R --> O["AgenticOrchestratorService.create_and_plan_task"]
    O --> DB1["Persist task (SUBMITTED -> PLANNING) + audit_log"]
    O --> P{"GEMINI_API_KEY or adk_runner_factory?"}
    P -->|"Yes"| ADK["ADK Runner.run_async(stage_orchestrator) -> JSON plan"]
    ADK -->|"Valid JSON"| S["Persist agentic_task_steps + policy eval (READY/PENDING)"]
    ADK -->|"Timeout / Error / Invalid JSON"| DET["_decompose_objective() keyword/regex planner"]
    P -->|"No"| DET
    DET --> S
    S --> T["Transition task -> READY + outbox event"]
    T -->|"runAsync=false"| CYC["run_task_cycle() -> _run_task_cycle_inner()"]
    T -->|"runAsync=true"| BG["dispatch_task_background() / PgAgenticWorker.process_once()"]
    BG --> CYC
    CYC -->|"Pop ready_steps[0]"| POL["PolicyEngineService.evaluate_action()"]
    POL -->|"requires_approval & no APPROVED row"| APR["Create agentic_approvals -> Step AWAITING_APPROVAL -> Task AWAITING_APPROVAL"]
    POL -->|"allowed & approved/AUTO_ALLOW"| EXEC["_execute_step_tool() (Deterministic Python if/elif)"]
    EXEC -->|"Success"| DONE["Step COMPLETED + output_payload"]
    EXEC -->|"Exception <= max_retries"| RETRY["Step READY + retry_count++"]
    EXEC -->|"Exception > max_retries"| FAIL["Step FAILED -> Task FAILED"]
    APR -->|"POST /approvals/{id}/decision"| DEC["decide_approval() -> run_task_cycle()"]
    DEC --> CYC
    CYC -->|"No READY/AWAITING/FAILED/BLOCKED steps"| VER["VERIFYING -> COMPLETED + notification + outbox"]
```

### Stage-by-Stage Trace

1. **Objective submission:** `frontend/src/app/dashboard/command/page.tsx` (L143–147) calls `api.createAgenticTask({ ..., runAsync: false })` -> `POST /api/v3/agentic/tasks` (`v3_agentic.py:create_agentic_task_v3`, L113–144).
2. **Persistence & idempotency:** `AgenticOrchestratorService.create_and_plan_task()` (`pg_agentic_orchestrator.py`, L137–262) sanitizes inputs, checks `get_task_by_idempotency()`, seeds `DEFAULT_POLICIES`, inserts `agentic_tasks` (`SUBMITTED`), logs `task.submitted`, and transitions `SUBMITTED -> PLANNING`.
3. **Orchestrator receives objective & plans:** `_plan_with_adk_orchestrator()` (L436–574) checks `has_live_key or adk_runner_factory`.
   - If neither exists, logs `adk.fallback` and runs `_decompose_objective()` (L264–434).
   - If present, instantiates `Runner(agent=create_stage_orchestrator(mcp_toolset=None), session_service=InMemorySessionService())`, sends `planning_prompt` (25s timeout), logs any `transfer_to_agent` / non-orchestrator `event.author` to `adk_trace`, and parses JSON via `_parse_adk_plan_json()` (L576–626). On failure/invalid schema, falls back to `_decompose_objective()`.
4. **Specialist selection & step persistence:** Each planned spec is evaluated by `PolicyEngineService.evaluate_action()` (L213–218) and persisted via `AgenticRepository.create_step()` as `READY` (if no dependencies) or `PENDING` (with `depends_on_step_ids`). Task transitions `PLANNING -> READY`, recording `agentic_task.created` in `outbox_events`.
5. **Delegation & execution:** `run_task_cycle()` -> `_run_task_cycle_inner()` (L654–1029) picks `ready_steps[0]` sequentially, re-evaluates policy, requests approval if needed, and invokes `_execute_step_tool()` (L1035–1424) under a 20s `asyncio.wait_for`. **No ADK `LlmAgent` is invoked during execution.**
6. **Approval gating:** When `decision.requires_approval` is true and no `APPROVED` approval exists for the step, `_run_task_cycle_inner()` creates an `agentic_approvals` row, sets step and task to `AWAITING_APPROVAL`, creates a notification, and emits `agentic_task.approval_required`. (`pg_prepare_communications_drafts` also creates per-message `agentic_approvals` rows via `AutonomousCommsService.prepare_draft()`.)
7. **Results, retries, recovery, completion:** Step outputs are saved in `agentic_task_steps.output_payload` (JSONB). Exceptions increment `retry_count` up to `task.max_retries` (default 2). `PgAgenticWorker` (`pg_agentic_orchestrator.py`, L1596–1759) uses `FOR UPDATE SKIP LOCKED`, 45s leases, heartbeats, and `recover_abandoned_tasks()` to resume interrupted tasks. When all steps finish, task transitions `RUNNING -> VERIFYING -> COMPLETED` with a static template summary (`_synthesize_completion_summary()`, L1426–1437).

---

## 4. Specialist-by-Specialist Assessment

| Specialist | ADK Definition & Model | ADK Tools Configured | Runtime Execution in `pg_agentic_orchestrator.py` | Can Delegate? | Reads Prior Step Output? | Output Validated? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`stage_match`** | `backend/app/agents/stage_match/agent.py` (`LlmAgent`, `settings.ai_model`, 20s timeout) | `search_stages`, `get_stage_details` (or `McpToolset`), `calculate_match_score`, `get_performer_requests` **(SQLite!)** | **Bypassed.** `_execute_step_tool` runs `pg_discover_performers_and_venues` (L1045–1094) directly against PostgreSQL `StageVenuesRepository` & `PerformerProfilesRepository` with inline `+30/+25/+20/+10/+15` scoring. | No | No | No |
| **`civic_assist`** | `backend/app/agents/civic_assist/agent.py` (`LlmAgent`, `settings.ai_model`, 20s timeout) | `classify_venue`, `retrieve_permission_guidelines`, `retrieve_civic_guidance_rag`, `generate_permission_checklist`, `draft_permission_letter` | **Agent bypassed; helpers reused.** Calls Python functions `classify_venue`, `retrieve_civic_guidance_rag`, `generate_permission_checklist`, `draft_permission_letter` + `CivicPermissionService.create_case_from_assessment()` (L1096–1132, L1400–1416). | No | **No** (hardcodes `expected_audience=100`, `Selected {city} Venue`) | No |
| **`impact_flow`** | `backend/app/agents/impact_flow/agent.py` (`LlmAgent`, `settings.ai_model`, 20s timeout) | `get_campaign_details`, `get_contribution_ledger`, `calculate_contribution_allocation`, `generate_impact_report` **(SQLite!)** | **Bypassed.** Runs `pg_evaluate_causes_and_allocation` (L1134–1184) directly against `CausesRepository` + `PostgresFinancialWorkflowService.preview_model1_allocation()`. | No | No | No |
| **`local_operator`** | `backend/app/agents/local_operator/agent.py` (`LlmAgent`, `settings.ai_model`, 20s timeout) | `inspect_local_device`, `search_local_workspace`, `read_local_file`, `sync_booking_to_device` | **Agent bypassed.** Calls `inspect_local_device()` directly (`ucg_inspect_workspace`, L1418–1422) or `AutonomousSchedulingService` (`pg_build_and_sync_schedule`, `pg_sync_external_schedule`, L1233–1308). `search_local_workspace` & `read_local_file` are never called. | No | No | No |
| **`communications`** | `backend/app/agents/communications/agent.py` (`LlmAgent`, `settings.ai_model`, 20s timeout) | **`tools=[]` (empty!)**; omitted from `ORCHESTRATOR_INSTRUCTION` & `planning_prompt` | **Bypassed.** Runs `pg_prepare_communications_drafts` (hardcoded email templates) & `pg_dispatch_approved_communications` via `AutonomousCommsService` (L1310–1398). | No | **No** (re-queries `discover_verified_contacts` independently) | `content_hash` checked at dispatch only |

**Test evidence:**
- `test_postgres_agentic_operating_core.py::test_live_agentic_chennai_fundraising_scenario_policies_approvals_and_retry` exercises the deterministic planner + `_execute_step_tool()` branches.
- `test_postgres_agentic_durability_acceptance.py::test_adk_runner_delegation_and_fallback_distinction` uses `_ScriptedAdkRunner` (a test double) to verify ADK planning-phase `transfer_to_agent` audit logging and fallback distinction; no test invokes live Gemini or specialist `LlmAgent` execution during `_execute_step_tool()`.

---

## 5. ADK Orchestration & Delegation Assessment

1. **Is Google ADK the primary orchestrator?** **No.** `AgenticOrchestratorService` (a deterministic Python state machine + PostgreSQL loop) is the primary orchestrator. Google ADK (`create_stage_orchestrator()` + `Runner`) is only invoked as an optional **plan generator** in `_plan_with_adk_orchestrator()`.
2. **Are specialist agents independently invoked?** **No** in the v3 PostgreSQL core. Only `stage_orchestrator` is passed to `Runner` during planning, and during execution no `LlmAgent` runs at all. (Only the legacy `/api/ai/*` `StageAgentService` runs `Runner.run_async` end-to-end with SQLite tools.)
3. **Delegation pattern:** During planning (when ADK is active), delegation is whatever ADK's `transfer_to_agent` emits while generating the JSON plan. During execution, steps execute **strictly sequentially** (`ready_steps[0]`, L866), even when multiple independent steps are `READY` simultaneously.
4. **Persistence & crash recovery:** Task, step, approval, policy, and audit log state is durably persisted in PostgreSQL. `PgAgenticWorker` + `AgenticRepository` support `FOR UPDATE SKIP LOCKED` claiming, 45s leases, heartbeat renewal, expired lease reclamation, and idempotent step recovery (`step.output_payload is not None` -> `COMPLETED` without re-execution).
5. **Deterministic fallback vs live model:** Clearly distinguished on `agentic_tasks.execution_mode` (`"adk_gemini_live"` vs `"deterministic_adk_tools"`) and via `adk.fallback` vs `adk.plan_synthesized` audit logs.
6. **Tool execution vs model reasoning:** Completely separated at runtime — tools execute deterministically in `_execute_step_tool()` without any model reasoning loop.
7. **CrewAI integration:** **None exists.** Searching `backend/app/` confirms zero `crewai` imports or references.

---

## 6. Deterministic Execution vs Genuine Agent Reasoning

| Phase / Capability | Current Mechanism | Classification |
| :--- | :--- | :--- |
| Objective decomposition (no API key) | `_decompose_objective()` keyword/regex matching (`"chennai"`, `"fundrais"`, `"email"`, etc.) | **100% Deterministic Python** |
| Objective decomposition (with API key / runner factory) | `_plan_with_adk_orchestrator()` via ADK `Runner` -> JSON plan validated against `_ALLOWED_TOOLS` | **ADK LLM Planning (optional)** |
| Venue/performer discovery & scoring | `pg_discover_performers_and_venues` SQL + fixed point rubric | **100% Deterministic Python** |
| Civic classification, RAG, checklist, letter | `classify_venue`, `retrieve_civic_guidance_rag` (ChromaDB/keyword), `generate_permission_checklist`, `draft_permission_letter` | **Deterministic Python + Local RAG** |
| Cause & revenue allocation | `CausesRepository` + `PostgresFinancialWorkflowService.preview_model1_allocation()` | **100% Deterministic Python** |
| Schedule extraction & sync | `AutonomousSchedulingService` regex/dateparser + UCG adapter | **100% Deterministic Python** |
| Email drafting, reply classification, dispatch | `AutonomousCommsService` static templates + keyword reply classifier + Gmail OAuth | **100% Deterministic Python** |
| Completion summary | `_synthesize_completion_summary()` string interpolation | **100% Deterministic Python** |

---

## 7. Persistence, Recovery & Observability Assessment

- **Strengths:** Atomic PostgreSQL transactions, `uq_agentic_tasks_user_idem` idempotency index, `FOR UPDATE SKIP LOCKED` worker claiming, lease expiry reclamation (`reclaim_expired_leases()`), step `retry_count` bounded by `task.max_retries`, `agentic_audit_logs` timeline, `outbox_events` emission, and `user_notifications` deduplication.
- **Defects / Gaps in Persistence Layer:**
  - `AgenticRepository` (`backend/app/repositories/agentic.py`) defines `claim_runnable_task`, `renew_lease`, `release_lease`, and `reclaim_expired_leases` **twice** (L359–477 and L494–611), where the second block silently shadows the first.
  - ADK planning uses `InMemorySessionService()` (`pg_agentic_orchestrator.py`, L468), so ADK conversation/reasoning state is ephemeral and discarded immediately after planning.

---

## 8. Task 24B Security Regression Assessment

Verified by direct inspection of current code (no modifications made):

| Guarantee | Verified Implementation | Status |
| :--- | :--- | :--- |
| Organiser/admin authorization | `v3_agentic.py` L52: `_require_agentic_operator = require_pg_role(["organiser", "admin"])` applied across all `/api/v3/agentic/*` routes. | **Intact** |
| User ownership isolation | `_load_owned_task()` (L102–110) and service-layer `user_id != current_user.id` checks with `admin` override. | **Intact** |
| Mandatory external comms approval | `pg_agentic_policy.py` L138–143 (`_MANDATORY_APPROVAL_CATEGORIES`: `external_email_send`, `civic_authority_correspondence`) enforced even when `AUTO_ALLOW` is configured. | **Intact** |
| Exact-content approval integrity | `pg_comms_engine.py`: SHA-256 `content_hash` stored in `proposed_payload` at `prepare_draft()` and verified in `dispatch_message()` (`409 Conflict` on mismatch). | **Intact** |
| Rejected/failed/cancelled dependencies | `pg_agentic_orchestrator.py` L751–780: only `COMPLETED` satisfies `depends_on_step_ids`; `SKIPPED`/`FAILED`/`CANCELLED` propagate `CANCELLED` (`step.blocked_by_dependency`) and transition task to `REQUIRES_INPUT`. | **Intact** |
| No implicit batch email approval | `pg_dispatch_approved_communications` (L1377–1382) & Task 24B.1 `decide_approval()` fix (L1553–1569) dispatch only explicitly `APPROVED` messages with `auto_approved_by_step=False`. | **Intact** |
| Policy enforcement & revocation | `PolicyEngineService.evaluate_action()` checks `DENY` -> mandatory categories -> keyword overrides -> user policy rules on every step execution cycle. | **Intact** |
| Auditability & idempotency | `agentic_audit_logs` records all transitions/decisions; `idempotency_key` deduplicates task creation, drafts, reminders, and civic cases. | **Intact** |

---

## 9. Findings & Severity Classification

| ID | Severity | Title | Evidence |
| :--- | :--- | :--- | :--- |
| **F-24C-01** | **High** | No specialist `LlmAgent` execution at runtime (all specialists bypassed) | `pg_agentic_orchestrator.py:L1035–1424` (`_execute_step_tool`) |
| **F-24C-02** | **High** | No cross-step data flow (`steps_so_far` unused; downstream steps use hardcoded defaults) | `pg_agentic_orchestrator.py:L1040, L1105–1107, L1315–1351` |
| **F-24C-03** | **High** | `stage_match` & `impact_flow` ADK tools still target legacy SQLite instead of PostgreSQL | `stage_match/tools.py`, `impact_flow/tools.py`, `stage_match/agent.py:L25` |
| **F-24C-04** | **Medium** | `communications` specialist has `tools=[]` and is omitted from orchestrator & planning prompts | `communications/agent.py:L34`, `orchestrator.py:L34–46`, `pg_agentic_orchestrator.py:L486` |
| **F-24C-05** | **Medium** | Strictly sequential execution (`ready_steps[0]`) blocks parallel independent steps | `pg_agentic_orchestrator.py:L866` |
| **F-24C-06** | **Medium** | No structured output schema validation on step outputs or completion synthesis | `pg_agentic_orchestrator.py:L977–981, L1426–1437` |
| **F-24C-07** | **Medium** | Duplicate lease-management method definitions in `AgenticRepository` | `backend/app/repositories/agentic.py:L359–477` vs `L494–611` |
| **F-24C-08** | **Low** | Frontend Command Centre forces `runAsync: false`, blocking HTTP POST on full execution | `frontend/src/app/dashboard/command/page.tsx:L146` |

### Detailed Finding Breakdown

- **F-24C-01 (High) — Specialists Bypassed at Runtime:**
  - *Current behavior:* `_execute_step_tool()` routes `tool_name` through hardcoded `if tool == ...:` blocks.
  - *Risk/Limitation:* Even when `GEMINI_API_KEY` is configured (`execution_mode="adk_gemini_live"`), specialist agents cannot reason over retrieved venues, draft personalized outreach tailored to prior findings, or synthesize nuanced civic/impact recommendations.
  - *Correction:* Introduce a bounded specialist-execution adapter (invoked per step when `adk_gemini_live` is active, with deterministic fallback) where each specialist `LlmAgent` receives sanitized upstream step outputs and PostgreSQL-backed read/draft tools, returning validated structured JSON.
  - *Dependencies:* F-24C-02, F-24C-03, F-24C-04.
  - *Acceptance criteria:* When `adk_runner_factory` or live Gemini is enabled, specialist step execution invokes the assigned specialist `LlmAgent`, logs specialist tool calls/reasoning events, and preserves deterministic fallback when unavailable.
  - *Test coverage:* `test_adk_runner_delegation_and_fallback_distinction` currently only tests planning-phase ADK delegation; step-level specialist execution tests are missing.

- **F-24C-02 (High) — Missing Cross-Step Context Propagation:**
  - *Current behavior:* `_execute_step_tool()` accepts `steps_so_far`, ignores it, and passes `venue_name=f"Selected {city} Venue"` and `expected_audience=100` to `generate_permission_checklist()` (L1105–1107).
  - *Risk/Limitation:* Civic checklists, permission letters, and outreach drafts ignore the actual venue, capacity, and performers discovered in Step 1.
  - *Correction:* Build a deterministic `upstream_context` dict from `COMPLETED` dependency `output_payload`s and inject it into both deterministic tool handlers and specialist prompts.
  - *Acceptance criteria:* Step 2 (`civic_assist`) and Step 4 (`communications`) use the top-ranked venue/capacity/performers from Step 1 when present.

- **F-24C-03 (High) — SQLite Coupling in Specialist Tool Modules:**
  - *Current behavior:* `stage_match/tools.py` and `impact_flow/tools.py` query SQLite; `StageAgentService` (`/api/ai/*`) still uses them.
  - *Risk/Limitation:* Passing `create_stage_orchestrator()`'s specialists into PostgreSQL execution would query stale/empty SQLite data.
  - *Correction:* Create PostgreSQL-bound async tool wrappers (backed by `StageVenuesRepository`, `PerformerProfilesRepository`, `CausesRepository`, `PostgresFinancialWorkflowService`) for v3 specialist execution without breaking legacy `/api/ai/*` until retired.

- **F-24C-04 (Medium) — Incomplete `communications` Agent Registration:**
  - *Current behavior:* `communications/agent.py` sets `tools=[]`; `ORCHESTRATOR_INSTRUCTION` and `planning_prompt` list only 4 agents.
  - *Correction:* Register PostgreSQL-backed read/draft tools (`discover_verified_contacts`, `prepare_draft` — never direct send!) on `communications` and include `communications` in both prompts.

- **F-24C-05 (Medium) — Sequential Execution Bottleneck:**
  - *Current behavior:* `_run_task_cycle_inner()` executes `ready_steps[0]` one at a time.
  - *Correction:* Keep `ready_steps[0]` or bounded `asyncio.gather` over independent `READY` steps only after ensuring `AsyncSession` safety (note: SQLAlchemy `AsyncSession` is NOT safe for concurrent queries on a single session; parallel step execution requires separate sessions per concurrent step).

- **F-24C-06 (Medium) — Unvalidated Step Outputs & Static Completion Summary:**
  - *Current behavior:* `_execute_step_tool()` returns untyped `Dict[str, Any]` and `_synthesize_completion_summary()` formats a static string.
  - *Correction:* Validate step outputs against per-tool Pydantic models before persisting `output_payload`.

- **F-24C-07 (Medium) — Duplicate Lease Methods in `AgenticRepository`:**
  - *Current behavior:* `backend/app/repositories/agentic.py` has duplicate `claim_runnable_task`, `renew_lease`, `release_lease`, `reclaim_expired_leases` definitions (L359–477 shadowed by L494–611).
  - *Correction:* Remove the dead duplicate block (L359–477).

- **F-24C-08 (Low) — Blocking Frontend Task Submission:**
  - *Current behavior:* `command/page.tsx` L146 sends `runAsync: false`.
  - *Correction:* Switch to `runAsync: true` with polling/refresh so `PgAgenticWorker` executes tasks asynchronously.

---

## 10. Recommended Target Architecture (Proposed — Not Yet Implemented)

```mermaid
flowchart LR
    UI["Command Centre (runAsync: true)"] --> API["/api/v3/agentic/tasks"]
    API --> PG["PostgreSQL + PgAgenticWorker (Leases & Outbox)"]
    PG --> ORCH["AgenticOrchestratorService (State Machine + Policy Gate)"]
    ORCH -->|"Planning (optional ADK)"| PLAN["stage_orchestrator -> Validated DAG"]
    ORCH -->|"Step Execution"| CTX["Build upstream_context from COMPLETED deps"]
    CTX --> MODE{"adk_gemini_live?"}
    MODE -->|"Yes"| SPEC["Scoped Specialist LlmAgent (PG read/draft tools only)"]
    MODE -->|"No / Fallback"| DET["Deterministic PG Tool Adapter"]
    SPEC --> VAL["Pydantic Output Validation"]
    DET --> VAL
    VAL -->|"Mutating / External Action"| POL["PolicyEngineService + agentic_approvals (content_hash)"]
    POL -->|"Approved"| SVC["AutonomousCommsService / SchedulingService / CivicService"]
```

Design principles for Task 24D:
- **Keep `AgenticOrchestratorService` + PostgreSQL as the durable control plane** (do not replace with `InMemorySessionService`).
- **Keep all mutating/external actions deterministic and server-gated** (`PolicyEngineService`, `agentic_approvals`, `content_hash`, `dispatch_message`). Specialists only reason, retrieve via PG-backed read tools, and propose structured drafts/recommendations.

---

## 11. Prioritized Implementation Roadmap

1. **Phase 1 (Quick Wins & Hygiene — Low Risk):**
   - Remove duplicate lease methods in `backend/app/repositories/agentic.py` (F-24C-07).
   - Propagate `steps_so_far` outputs (`upstream_context`) into `_execute_step_tool()` so `civic_assist` and `communications` use actual discovered venues, capacity, and performers (F-24C-02).
   - Update `ORCHESTRATOR_INSTRUCTION` and `planning_prompt` to include `communications` (F-24C-04).
2. **Phase 2 (PostgreSQL Specialist Tooling & Validation):**
   - Add Pydantic output schemas for each `_ALLOWED_TOOLS` output (F-24C-06).
   - Build PostgreSQL-backed read/draft toolsets for `stage_match`, `impact_flow`, `civic_assist`, `local_operator`, and `communications` (F-24C-03, F-24C-04).
3. **Phase 3 (Scoped Specialist `LlmAgent` Execution):**
   - Add a bounded specialist-runner path in `_execute_step_tool()` for `adk_gemini_live` tasks with deterministic fallback on timeout/error, preserving all Task 24B policy and `content_hash` gates (F-24C-01).
4. **Phase 4 (Async UX & Optional Parallelism):**
   - Enable `runAsync: true` + status polling in `frontend/src/app/dashboard/command/page.tsx` (F-24C-08).
   - Optionally parallelize independent `READY` steps using isolated per-step `AsyncSession`s (F-24C-05).

---

## 12. Test & Acceptance Strategy

- **Existing Regression Baseline (must stay 15/15 passing):**
  `test_postgres_task24b_security_orchestration.py`, `test_postgres_agentic_operating_core.py`, `test_postgres_agentic_durability_acceptance.py`, `test_postgres_autonomous_comms.py`, `test_postgres_autonomous_scheduling.py`, `test_postgres_civic_permission_management.py`.
- **New Tests Needed for Task 24D:**
  1. **Cross-step context propagation test:** Verify Step 2 (`civic_assist`) receives and uses Step 1's top-ranked venue name and expected capacity rather than hardcoded defaults.
  2. **Scoped specialist execution test (with scripted ADK runner):** Verify specialist `LlmAgent` is invoked during `_execute_step_tool()`, emits `step.specialist_reasoned` audit logs, validates output schema, and falls back cleanly on timeout/invalid JSON.
  3. **Task 24B invariant preservation tests:** Confirm specialist output cannot bypass `PolicyEngineService`, `AUTO_ALLOW` cannot bypass `external_email_send`/`civic_authority_correspondence`, and `content_hash` still blocks post-approval tampering.
