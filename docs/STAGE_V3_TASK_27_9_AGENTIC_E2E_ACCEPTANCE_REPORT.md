# STAGE v3.0.0 — Task 27.9: Agentic End-to-End Workflow Acceptance Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Verdict:** **PARTIAL PASS** *(All 7 specialists executed and audited through the real PostgreSQL-backed `AgenticOrchestratorService`; single-organiser task exercises 6/7 because `performer_ops` is intentionally role-restricted to `performer`/`admin` and executes under the `performer` actor, and ADK `Runner` planning used a mocked `adk_runner_factory` with no live Gemini API calls.)*

---

## 1. Architecture and Execution Path Inspected

- **Orchestrator & Planner:** `AgenticOrchestratorService` (`backend/app/services/pg_agentic_orchestrator.py`) -> `create_and_plan_task` -> `_plan_with_adk_orchestrator` -> `_parse_adk_plan_json` -> `AgenticRepository` (`agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_audit_logs`).
- **Execution & Dispatch:** `run_task_cycle` -> `_run_task_cycle_inner` -> `_execute_step_tool` -> `_SPECIALIST_TOOL_REGISTRY` -> `execute_specialist_tool(..., trusted_ctx=ctx, ...)` (`backend/app/agents/pg_tools_base.py`) -> PostgreSQL domain services (`StageVenuesRepository`, `PerformerProfilesRepository`, `CivicPermissionService`, `ProviderOperationsService`, `PerformerOperationsService`, `PostgresFinancialWorkflowService`, `AutonomousCommsService`, `AutonomousSchedulingService`).
- **Security & Policy:** `PolicyEngineService`, `_ALLOWED_AGENTS`, `_SPECIALIST_ALLOWED_ROLES`, `_ALLOWED_TOOLS`, `TrustedToolContext` isolation, and `AgenticRepository` approval records.

---

## 2. Objective, Plan, and Workflow Used

**Organiser Objective:**
> "Plan a Model 1 fundraising performance event for a registered cause at a suitable venue, identify a suitable performer, verify the relevant civic requirements, check venue availability and preparation requirements, coordinate the performer application, calculate the financial allocation, prepare communications and prepare local productivity actions."

**Execution Boundary:**
- The single organiser task (`task_org`, `idempotency_key="idem-279-<suffix>"`) planned and executed an 8-step dependency-ordered DAG across the 6 organiser-eligible specialists (`stage_match`, `stage_provider_ops`, `civic_assist`, `impact_flow`, `local_operator`, `communications`).
- Provider-only venue preparation & compliance (`pg_prepare_venue_infrastructure_checklist`, `pg_track_venue_compliance`) executed through `AgenticOrchestratorService` under `provider` (`task_prov`).
- Performer opportunity discovery, application preparation, and approval-gated submission (`performer_ops`) executed through `AgenticOrchestratorService` under `performer` (`task_perf`), because `_SPECIALIST_ALLOWED_ROLES["performer_ops"]` intentionally restricts `performer_ops` to `{"performer", "admin"}`.

---

## 3. All Seven Specialists and Actual Tools Executed Through Orchestration

| Specialist | Actor | Registered Tool(s) Executed via `AgenticOrchestratorService` | Outcome & Verification |
|---|---|---|---|
| **1. `stage_match`** | `organiser` (`task_org`) | `pg_search_venues`, `pg_search_performers` | `COMPLETED`; returned seeded `Kalakshetra Acoustic Hall` (`vid`) and verified `Meera Krishnan Ensemble` (`pid`). |
| **2. `civic_assist`** | `organiser` (`task_org`) | `pg_prepare_civic_checklist_and_case`, `pg_submit_civic_permission_case` | `pg_prepare_civic_checklist_and_case` `COMPLETED` (checklist generated, `case_status != "APPROVED"`, `external_correspondence_sent=False`); `pg_submit_civic_permission_case` halted at `AWAITING_APPROVAL`. |
| **3. `stage_provider_ops`** | `organiser` (`task_org`) & `provider` (`task_prov`) | `pg_check_venue_availability` (`organiser`); `pg_prepare_venue_infrastructure_checklist`, `pg_track_venue_compliance` (`provider`) | `COMPLETED`; `available=True`, `event_legal_clearance_granted=False` (unverified compliance never grants clearance). |
| **4. `performer_ops`** | `performer` (`task_perf`) | `pg_discover_performer_opportunities`, `pg_prepare_performer_application`, `pg_submit_performer_application` | Discovery & application preparation `COMPLETED` (`event_id=eid`); `pg_submit_performer_application` halted at `AWAITING_APPROVAL`. Blocked (`PermissionError`) when attempted by `organiser`. |
| **5. `impact_flow`** | `organiser` (`task_org`) | `pg_calculate_proposed_allocation` | `COMPLETED`; deterministic Model 1 `Decimal` split on `1000.00`: `cause_share="700.00"`, `performer_share="150.00"`, `venue_share="150.00"`, `settlement_executed=False`. |
| **6. `communications`** | `organiser` (`task_org`) | `pg_prepare_message_draft` | Halted at `AWAITING_APPROVAL`; after explicit single-step approval by `org`, persisted draft with `dispatched=False`, `message_status="AWAITING_APPROVAL"`, 64-char SHA-256 `content_hash`, no email sent. |
| **7. `local_operator`** | `organiser` (`task_org`) | `pg_propose_schedule_or_sync_preview` | Halted at `AWAITING_APPROVAL`; no local macOS/UCG action dispatched. |

---

## 4. Database Records Created and Relationships

- `users`: `org` (`organiser`), `other_org` (`organiser`), `prov` (`provider`), `perf` (`performer`).
- `stage_venues` (`vid`, `provider_id=prov.id`), `performer_profiles` (`pid`, `user_id=perf.id`), `causes` (`cid`, `organizer_id=org.id`), `events` (`eid`, `organiser_id=org.id`, `venue_id=vid`, `cause_id=cid`).
- `agentic_tasks` (`task_org`, `task_prov`, `task_perf`), `agentic_task_steps` (8 steps on `task_org`, 2 on `task_prov`, 3 on `task_perf`), `agentic_approvals` (3 pending approvals on `task_org`, bound to `user_id=uid_org`, `task_id=task_org.id`, `step_id`), `agentic_audit_logs` (`>= 10` entries on `task_org`).
- Domain rows created by orchestrated tools: `civic_permission_cases` (1 row for `uid_org`), `venue_preparation_checklists` (`vid`), `performer_opportunity_matches` & `performer_application_workflows` (`uid_perf`, `eid`), `communication_messages` (1 `AWAITING_APPROVAL` draft after explicit approval of Step 7).
- Side-effect tables verified empty: `venue_booking_requests` count = `0`; no sent emails (`dispatched=False`).

---

## 5. Dependency and Execution-Order Evidence

- `task_org` steps 2–5 (`depends_on_keys: ["sm_venues"]`) executed only after Step 1 (`sm_venues`) `COMPLETED`.
- Steps 6–7 (`depends_on_keys: ["prov_avail"]`) and Step 8 (`depends_on_keys: ["civic_rag"]`) transitioned from `PENDING` to `READY`/`AWAITING_APPROVAL` only after their upstream prerequisites `COMPLETED`.
- `task_perf` step `perf_prep` ran after `perf_disc`, and `perf_sub` remained `AWAITING_APPROVAL`.

---

## 6. Approval and Authorization Test Results

- **Default-to-approval:** `local_sched`, `comms_draft`, `civic_submit` (`task_org`), and `perf_sub` (`task_perf`) halted at `AWAITING_APPROVAL`.
- **No consolidated bypass:** Approving `comms_draft` (`decide_approval(..., approved=True, current_user=org)`) allowed only `pg_prepare_message_draft` to execute (persisting an unsent `AWAITING_APPROVAL` draft with SHA-256 `content_hash`), while `local_sched` and `civic_submit` remained `AWAITING_APPROVAL`.
- **Cross-user isolation:** `other_org` calling `decide_approval` on `org`'s approval raised `HTTPException(403)`.
- **Role-specialist boundaries:** `org` attempting `performer_ops` was rejected by `_parse_adk_plan_json` and `_execute_step_tool` (`PermissionError`); `org` attempting provider-only `pg_prepare_venue_infrastructure_checklist` was rejected (`RuntimeError`).
- **Fail-closed unauthenticated context & unknown tool:** Verified in `test_postgres_task24d1_execution_context.py` (`PermissionError`) and `test_task27_9` (`ValueError` on `fabricated_tool`).

---

## 7. Failure, Retry, and Replay Results

- **Idempotency:** Re-calling `create_and_plan_task(..., idempotency_key="idem-279-<suffix>")` returned the exact same `task_org.id` and 8 steps with zero duplicate rows.
- **Simulated interruption & crash recovery:** Resetting completed `civic_rag` step to `RUNNING` (with `output_payload` intact) and re-running `run_task_cycle` recovered cleanly to `AWAITING_APPROVAL` without duplicating `civic_permission_cases` (`COUNT(*) == 1`).

---

## 8. Regression Test Commands and Exact Results

Executed against disposable PostgreSQL 16 database `stage_v3_task27_9_test` (migrated to Alembic `0021_performer_ops` and dropped afterward):

```bash
createdb -h localhost -U arun stage_v3_task27_9_test && (cd backend && DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_9_test" .venv/bin/alembic -c alembic.ini upgrade head && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_9_test" DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_9_test" .venv/bin/pytest test_postgres_task27_9_agentic_e2e_acceptance.py test_postgres_task27_8_orchestrator_delegation.py test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py test_postgres_task24d1_execution_context.py -v); rc=$?; dropdb -h localhost -U arun --if-exists stage_v3_task27_9_test; exit $rc
```

**Result:** `20 passed, 39 warnings in 10.04s` (exit code `0`):
- `test_postgres_task27_9_agentic_e2e_acceptance.py`: 1/1 PASSED
- `test_postgres_task27_8_orchestrator_delegation.py`: 4/4 PASSED
- `test_postgres_task27_6_adk_tool_wiring.py`: 3/3 PASSED
- `test_postgres_task27_3_performer_ops.py`: 2/2 PASSED
- `test_postgres_task27_2_provider_ops.py`: 2/2 PASSED
- `test_postgres_task27_1_civic_lifecycle.py`: 2/2 PASSED
- `test_postgres_task24d2_specialist_toolsets.py`: 2/2 PASSED
- `test_postgres_task24d1_execution_context.py`: 4/4 PASSED (including updated `test_communications_specialist_registered_once_and_no_unrestricted_dispatch`)

---

## 9. MCP Skipped-Test Investigation (`backend/test_mcp_integration.py`)

In Task 27.8's combined run (`task-7521`), all 6 tests in `backend/test_mcp_integration.py` were skipped with `PytestUnhandledCoroutineWarning: async def functions are not natively supported and have been skipped`.
- **Root cause:** `test_mcp_integration.py` was written as a standalone `asyncio.run(...)` script for Milestone 7.1 and lacks `@pytest.mark.asyncio` decorators under `asyncio: mode=Mode.STRICT`. It also targets legacy SQLite `init_db()` / `seed_database()` + the stdio `venue_server` subprocess rather than PostgreSQL v3.
- **Conclusion:** Skipping under `pytest` is expected due to missing `@pytest.mark.asyncio` markers on a standalone legacy MCP script (not a PostgreSQL v3 regression).

---

## 10. Files Changed and Why

- [backend/test_postgres_task27_9_agentic_e2e_acceptance.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task27_9_agentic_e2e_acceptance.py) *(created)*: End-to-end PostgreSQL acceptance test across all 7 specialists, dependency ordering, approvals, cross-user isolation, crash recovery, and idempotency.
- [backend/test_postgres_task24d1_execution_context.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task24d1_execution_context.py) *(modified)*: Updated `test_communications_specialist_registered_once_and_no_unrestricted_dispatch` from obsolete `comms_agent.tools == []` to verify `COMMUNICATIONS_PG_TOOLS` registration, no unrestricted send tool, `require_confirmation=True`, and fail-closed `PermissionError` without `ctx_provider`.
- [docs/STAGE_V3_TASK_27_9_AGENTIC_E2E_ACCEPTANCE_REPORT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_27_9_AGENTIC_E2E_ACCEPTANCE_REPORT.md) *(created)*: This acceptance report.

*(All pre-existing uncommitted user changes were preserved untouched.)*

---

## 11. Limitations & Mocked External Boundaries

- **Mocked ADK Runner (`adk_runner_factory`):** Used deterministic mocked Gemini/ADK planning JSON; no live Gemini API calls were made.
- **No external side effects:** No live Gmail dispatches, no live payment/settlement transfers, no external government portal transmissions, and no macOS UCG device writes were executed.
- **Cross-actor boundary on `performer_ops`:** Because `performer_ops` is strictly role-restricted to `performer`/`admin`, an `organiser` cannot execute `performer_ops` tools directly; the performer application step is coordinated under the `performer` actor via `AgenticOrchestratorService`.

---

## 12. Final Verdict

**PARTIAL PASS** — Deterministic PostgreSQL orchestration, dependency ordering, role-specialist boundaries, approval gates, crash recovery, idempotency, and all 7 specialist tool executions are verified (`20 passed in 10.04s`), with mocked ADK planning and intentional cross-actor separation between `organiser` and `performer_ops`.
