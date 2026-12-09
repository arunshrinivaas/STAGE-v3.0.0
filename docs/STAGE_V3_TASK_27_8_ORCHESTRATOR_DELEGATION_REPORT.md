# STAGE v3.0.0 — Task 27.8: Autonomous Orchestrator Delegation & Specialist Reachability Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Status:** Implemented and Verified (Mocked ADK Runner + Deterministic PostgreSQL 16 Execution; No Live Gemini/External API Calls)

---

## 1. Initial Architecture and Execution-Flow Findings

Tracing the PostgreSQL agentic orchestration path:

`User objective -> AgenticOrchestratorService.create_and_plan_task -> _plan_with_adk_orchestrator -> _parse_adk_plan_json -> AgenticStepRecord creation -> _run_task_cycle_inner -> _execute_step_tool -> Deterministic PostgreSQL service / SpecialistToolSpec -> Audit log & status update`

revealed four concrete gaps:

1. **Missing Specialists in `_ALLOWED_AGENTS` (`pg_agentic_orchestrator.py`):** `_ALLOWED_AGENTS` contained only `stage_orchestrator`, `stage_match`, `civic_assist`, `impact_flow`, `local_operator`, and `communications`, excluding `stage_provider_ops` and `performer_ops` even though the planner prompt named them.
2. **Silent Agent Rewriting (`_parse_adk_plan_json`):** Unregistered or disallowed `specialist_agent` values were silently rewritten to `"stage_orchestrator"` instead of being rejected, and there was no role-based specialist eligibility check (`_SPECIALIST_ALLOWED_ROLES`).
3. **Unwired PostgreSQL `FunctionTool`s on 4 Specialists:** `stage_match`, `civic_assist`, `impact_flow`, and `local_operator` `LlmAgent` constructors did not accept `ctx_provider` and wired legacy `tools.py` functions instead of their `pg_tools.py` `SpecialistToolSpec` ADK `FunctionTool`s (`get_*_adk_tools`), and `create_stage_orchestrator()` did not forward `ctx_provider` to them.
4. **Dispatcher Fall-Through & Missing `SpecialistToolSpec` Dispatch (`_execute_step_tool`):** `_ALLOWED_TOOLS` only listed the 10 legacy task-level tool names, and `_execute_step_tool` had no dispatch path for the 38 `SpecialistToolSpec` tools — any unknown tool fell through to `return {"status": "completed", "note": f"Executed {tool}"}` (a silent no-op).

---

## 2. Actual Root Causes

- `pg_agentic_orchestrator.py` was originally authored for Task 21A with a fixed 6-agent allowlist and 10 hardcoded `if tool == ...:` handlers, and was not updated when Tasks 24D.2, 27.2, and 27.3 added `SpecialistToolSpec` toolsets and `stage_provider_ops` / `performer_ops`.
- `stage_match`, `civic_assist`, `impact_flow`, and `local_operator` `agent.py` constructors predated the Task 27.6 `ctx_provider` + `_unauthenticated_ctx_provider()` pattern.

---

## 3. Specialists Audited and Final Reachability Status

| Specialist | Registered | Tools wired | Planner eligible | Dispatcher reachable | Tested |
|---|---|---|---|---|---|
| `stage_match` | Yes (1x in `create_stage_orchestrator`) | Yes (`6` `FunctionTool`s via `get_stage_match_adk_tools`; preserves `mcp_toolset` mode when `mcp_toolset` is passed without `ctx_provider`) | Yes (`organiser`, `provider`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` + legacy `pg_discover_performers_and_venues`) | Yes (`pg_search_venues`, `pg_get_venue_details`, fail-closed `PermissionError`) |
| `civic_assist` | Yes (1x in `create_stage_orchestrator`) | Yes (`6` `FunctionTool`s via `get_civic_assist_adk_tools`) | Yes (`organiser`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` + legacy `civic_research_and_checklist`) | Yes (`pg_search_civic_guidance`, fail-closed `PermissionError`) |
| `impact_flow` | Yes (1x in `create_stage_orchestrator`) | Yes (`5` `FunctionTool`s via `get_impact_flow_adk_tools`) | Yes (`organiser`, `provider`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` + legacy `pg_evaluate_causes_and_allocation`) | Yes (`pg_calculate_proposed_allocation` 70/15/15, fail-closed `PermissionError`) |
| `local_operator` | Yes (1x in `create_stage_orchestrator`) | Yes (`4` `FunctionTool`s via `get_local_operator_adk_tools`) | Yes (`organiser`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` + legacy `ucg_inspect_workspace`) | Yes (`pg_list_ucg_adapters`, fail-closed `PermissionError`) |
| `communications` | Yes (1x in `create_stage_orchestrator`) | Yes (`3` `FunctionTool`s via `get_communications_adk_tools`, Task 27.6) | Yes (`organiser`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` + legacy comms tools) | Yes (Task 27.6 & 27.8) |
| `stage_provider_ops` | Yes (1x in `create_stage_orchestrator`) | Yes (`8` `FunctionTool`s via `get_provider_ops_adk_tools`, Task 27.6) | Yes (`provider`, `organiser`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` via `execute_specialist_tool`) | Yes (Mocked ADK Runner -> `COMPLETED` + cross-user `403`, fail-closed) |
| `performer_ops` | Yes (1x in `create_stage_orchestrator`) | Yes (`6` `FunctionTool`s via `get_performer_ops_adk_tools`, Task 27.6) | Yes (`performer`, `admin`) | Yes (`_SPECIALIST_TOOL_REGISTRY` via `execute_specialist_tool`) | Yes (Mocked ADK Runner -> `COMPLETED` read + `AWAITING_APPROVAL` mutation, fail-closed) |

---

## 4. Tools Registered per Specialist

- **`stage_match` (6):** `pg_search_venues`, `pg_get_venue_details`, `pg_search_performers`, `pg_get_performer_details`, `pg_score_venue_match`, `pg_assess_venue_suitability`.
- **`civic_assist` (6):** `pg_search_civic_guidance`, `pg_list_civic_cases`, `pg_get_civic_case_status`, `pg_prepare_civic_checklist_and_case`, `pg_prepare_civic_application_document`, `pg_submit_civic_permission_case`.
- **`impact_flow` (5):** `pg_search_verified_causes`, `pg_get_cause_details`, `pg_inspect_event_financial_config`, `pg_calculate_proposed_allocation`, `pg_get_authorized_settlements`.
- **`local_operator` (4):** `pg_inspect_ucg_devices`, `pg_list_ucg_adapters`, `pg_propose_schedule_or_sync_preview`, `pg_get_schedule_operation_status`.
- **`communications` (3):** `pg_discover_verified_contacts`, `pg_prepare_message_draft`, `pg_get_message_draft_status`.
- **`stage_provider_ops` (8):** `pg_get_venue_operations_profile`, `pg_check_venue_availability`, `pg_prepare_venue_booking_proposal`, `pg_manage_venue_availability_block`, `pg_prepare_venue_infrastructure_checklist`, `pg_track_venue_compliance`, `pg_create_venue_staff_task`, `pg_get_venue_settlement_summary`.
- **`performer_ops` (6):** `pg_get_performer_operations_profile`, `pg_discover_performer_opportunities`, `pg_prepare_performer_application`, `pg_submit_performer_application`, `pg_schedule_performer_commitment`, `pg_get_performer_earnings_summary`.

---

## 5. Context Propagation and Authorization Behavior

- `create_stage_orchestrator(..., ctx_provider=...)` propagates `ctx_provider` to all 7 specialist constructors.
- All 7 specialist constructors default `ctx_provider` to `_unauthenticated_ctx_provider()`, raising `PermissionError` if invoked without an authenticated `TrustedToolContext` (except `stage_match` when explicitly invoked with `mcp_toolset` and `ctx_provider=None` for legacy `/api/ai/command`).
- `_execute_step_tool` validates `step.specialist_agent in _ALLOWED_AGENTS`, loads `task.user_id` from `UserRepository`, enforces `_SPECIALIST_ALLOWED_ROLES[step.specialist_agent]`, verifies `spec.metadata.specialist_owner == step.specialist_agent`, and invokes `execute_specialist_tool(spec, trusted_ctx=ctx, raw_input=...)`.
- Failed `SpecialistToolResponse` (`success=False`) raises `RuntimeError`, propagating failures cleanly rather than returning false success.
- Mutation tools with `spec.metadata.requires_approval=True` force `requires_approval=True` on `AgenticStepRecord` during `create_and_plan_task`.

---

## 6. Planner and Dispatcher Changes

- **Allowlists (`pg_agentic_orchestrator.py`):**
  - Added `stage_provider_ops` and `performer_ops` to `_ALLOWED_AGENTS`.
  - Added `_SPECIALIST_ALLOWED_ROLES` enforcing role-based specialist eligibility.
  - Built `_SPECIALIST_TOOL_REGISTRY` from all 7 `*_PG_TOOLS` tuples (38 tools) and merged them into `_ALLOWED_TOOLS` alongside `_LEGACY_ORCHESTRATOR_TOOLS`.
- **Planner Validation (`_parse_adk_plan_json`):**
  - Rejects unregistered `specialist_agent` values instead of rewriting them to `stage_orchestrator`.
  - Rejects role-unauthorized specialist selections when `user_role` is known.
  - Rejects `tool_name` values owned by a different specialist than `specialist_agent`.
- **Dispatcher (`_execute_step_tool`):**
  - Rejects unregistered `specialist_agent` (`HTTPException(400)`), unauthorized role (`PermissionError`), tool-owner mismatch (`PermissionError`), and unknown tools (`ValueError` instead of returning a fake `"completed"` dict).

---

## 7. Tests Executed and Exact Results

### Disposable PostgreSQL 16 Suite (`stage_v3_task27_8_test`, migrated to `0021_performer_ops`, dropped after run)

```bash
createdb -h localhost -U arun stage_v3_task27_8_test && (cd backend && DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_8_test" .venv/bin/alembic -c alembic.ini upgrade head && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_8_test" DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_8_test" .venv/bin/pytest test_postgres_task27_8_orchestrator_delegation.py test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py -v); rc=$?; dropdb -h localhost -U arun --if-exists stage_v3_task27_8_test; exit $rc
```

**Result:** `15 passed, 39 warnings in 12.31s` (exit code `0`):
- `test_postgres_task27_8_orchestrator_delegation.py` (4/4 PASSED):
  - `test_task27_8_all_seven_specialists_registered_with_pg_tools`
  - `test_task27_8_all_specialists_fail_closed_without_ctx_provider`
  - `test_task27_8_planner_allowlist_and_role_validation`
  - `test_task27_8_newly_wired_specialists_and_orchestrator_dispatch`
- `test_postgres_task27_6_adk_tool_wiring.py` (3/3 PASSED)
- `test_postgres_task27_3_performer_ops.py` (2/2 PASSED)
- `test_postgres_task27_2_provider_ops.py` (2/2 PASSED)
- `test_postgres_task27_1_civic_lifecycle.py` (2/2 PASSED)
- `test_postgres_task24d2_specialist_toolsets.py` (2/2 PASSED)

### Diff Hygiene Check

```bash
git diff --check
```

**Result:** Exit code `0`.

---

## 8. Failures, Skipped Tests, and Unresolved Limitations

- **Pre-existing Task 24D.1 assertion (`test_postgres_task24d1_execution_context.py`):** In an earlier combined run (`task-7521`), 3 of 4 tests passed and `test_communications_specialist_registered_once_and_no_unrestricted_dispatch` failed because it still asserts the pre-Task 27.6 expectation `assert comms_agent.tools == []`. That historical test file was left unmodified.
- **MCP Integration Tests (`test_mcp_integration.py`):** In the earlier combined run, all 6 tests were skipped (`RUN_MCP_TESTS` / async coroutine plugin configuration).
- **Deterministic Fallback Planner (`_decompose_objective`):** When `GEMINI_API_KEY` is absent and no custom `adk_runner_factory` is supplied, `_decompose_objective` still generates plans using the 10 legacy task-level tool names rather than `stage_provider_ops` / `performer_ops` tools (which are reachable via ADK-planned JSON or direct v3 REST routes).

---

## 9. Files Changed

- [backend/app/agents/stage_match/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/stage_match/agent.py)
- [backend/app/agents/civic_assist/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/civic_assist/agent.py)
- [backend/app/agents/impact_flow/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/impact_flow/agent.py)
- [backend/app/agents/local_operator/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/local_operator/agent.py)
- [backend/app/agents/orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/orchestrator.py)
- [backend/app/services/pg_agentic_orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_agentic_orchestrator.py)
- [backend/test_postgres_task27_8_orchestrator_delegation.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task27_8_orchestrator_delegation.py)
- [docs/STAGE_V3_TASK_27_8_ORCHESTRATOR_DELEGATION_REPORT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_27_8_ORCHESTRATOR_DELEGATION_REPORT.md)

---

## 10. External Action Confirmation

Confirmed: **no live Gemini API calls, no live Gmail dispatches, no live payment transactions, and no external government portal submissions** were executed during Task 27.8. All ADK orchestration tests used a mocked `adk_runner_factory` and a disposable PostgreSQL 16 database.

---

## 11. Remaining Implementation Gaps

1. Live Gemini `Runner` end-to-end LLM tool-selection turns remain unverified in automated tests (no `GEMINI_API_KEY` configured).
2. `test_postgres_task24d1_execution_context.py::test_communications_specialist_registered_once_and_no_unrestricted_dispatch` still asserts `comms_agent.tools == []` (superseded by Tasks 27.6 & 27.8).
3. `_decompose_objective` keyword fallback planner emits legacy task-level tools for organiser objectives; provider/performer autonomous workflows primarily enter via `/api/v3/provider-ops/*`, `/api/v3/performer-ops/*`, or ADK-planned steps.
