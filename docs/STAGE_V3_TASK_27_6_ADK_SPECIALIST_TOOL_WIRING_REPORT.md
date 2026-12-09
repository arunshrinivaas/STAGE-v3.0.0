# STAGE v3.0.0 — Task 27.6: ADK Specialist Tool Wiring & Runtime Integration Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Status:** Implemented and Verified (Deterministic PostgreSQL + ADK Tool Invocation)

---

## 1. Initial Audit & Root Cause

During Task 27.5 independent documentation verification, three Google ADK specialist agents under `backend/app/agents/orchestrator.py` were identified as having `tools=[]` in their `LlmAgent(...)` constructors despite having implemented PostgreSQL `SpecialistToolSpec` definitions and ADK `FunctionTool` adapter factories:

1. `communications` (`backend/app/agents/communications/agent.py`)
2. `stage_provider_ops` (`backend/app/agents/provider_ops/agent.py`)
3. `performer_ops` (`backend/app/agents/performer_ops/agent.py`)

Additionally:
- `create_stage_orchestrator(...)` in `backend/app/agents/orchestrator.py` did not accept or propagate `ctx_provider: Optional[Callable[[], TrustedToolContext]]` to these three specialist constructors.
- `PostgresAgenticOrchestrator._plan_with_adk_orchestrator(...)` in `backend/app/services/pg_agentic_orchestrator.py` instantiated `create_stage_orchestrator(mcp_toolset=None)` without a `ctx_provider` bound to the active task's PostgreSQL session and authenticated user, and its planning prompt did not list `stage_provider_ops` or `performer_ops`.

---

## 2. Wiring Pattern & Security Boundaries

Each specialist's PostgreSQL toolset (`COMMUNICATIONS_PG_TOOLS`, `PROVIDER_OPS_PG_TOOLS`, `PERFORMER_OPS_PG_TOOLS`) is wrapped into ADK `FunctionTool` instances via `build_adk_function_tools(..., ctx_provider=...)` in `backend/app/agents/pg_tools_base.py`:

- `TrustedToolContext` (`session`, `current_user`, `task_id`, `step_id`, `email_provider`) is injected server-side via `ctx_provider` and is never exposed as an LLM-controllable tool parameter.
- `build_adk_function_tools` sets `FunctionTool(wrapper_fn, require_confirmation=spec.metadata.requires_approval)` and returns `SpecialistToolResponse.model_dump(mode="json")` (`success`, `data`, `error`, `source`, `warnings`, `execution_metadata`).
- **Fail-closed default:** When `ctx_provider` is omitted (`None`), each constructor (`create_communications_agent`, `create_provider_ops_agent`, `create_performer_ops_agent`) defaults to `_unauthenticated_ctx_provider()`, which raises `PermissionError` if any tool is invoked without an authenticated `TrustedToolContext`.

---

## 3. Modified Files

| File | Change Summary |
| :--- | :--- |
| [backend/app/agents/communications/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/communications/agent.py) | Added `ctx_provider` parameter, `_unauthenticated_ctx_provider()` fail-closed default, and `tools=get_communications_adk_tools(ctx_provider=resolved_ctx_provider)` on `LlmAgent`. |
| [backend/app/agents/provider_ops/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/provider_ops/agent.py) | Added `ctx_provider` parameter, `_unauthenticated_ctx_provider()` fail-closed default, and `tools=get_provider_ops_adk_tools(ctx_provider=resolved_ctx_provider)` on `LlmAgent`. |
| [backend/app/agents/performer_ops/agent.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/performer_ops/agent.py) | Added `ctx_provider` parameter, `_unauthenticated_ctx_provider()` fail-closed default, and `tools=get_performer_ops_adk_tools(ctx_provider=resolved_ctx_provider)` on `LlmAgent`. |
| [backend/app/agents/orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/orchestrator.py) | Added `ctx_provider: Optional[Callable[[], TrustedToolContext]] = None` to `create_stage_orchestrator(...)`, propagated it to `create_communications_agent`, `create_provider_ops_agent`, and `create_performer_ops_agent`, and documented `stage_provider_ops` and `performer_ops` in `ORCHESTRATOR_INSTRUCTION`. |
| [backend/app/services/pg_agentic_orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_agentic_orchestrator.py) | Bound `_task_ctx_provider()` in `_plan_with_adk_orchestrator(...)` and passed `ctx_provider=_task_ctx_provider` to `create_stage_orchestrator(mcp_toolset=None, ctx_provider=_task_ctx_provider)`; updated planner prompt to include `stage_provider_ops, performer_ops`. |
| [backend/test_postgres_task27_6_adk_tool_wiring.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task27_6_adk_tool_wiring.py) | Added runtime integration tests covering tool registration parity, fail-closed unauthenticated invocation, orchestrator `ctx_provider` propagation, cross-user isolation, role enforcement, and approval-gated draft/submission behaviour. |

---

## 4. Verification & Test Results

### 4.1 Disposable PostgreSQL Runtime & Regression Suite

Executed against a clean disposable PostgreSQL database (`stage_v3_task27_6_test`) migrated to Alembic `head` (`0021_performer_ops`) and dropped immediately after completion:

```bash
createdb -h localhost -U arun stage_v3_task27_6_test && (cd backend && DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_6_test" .venv/bin/alembic -c alembic.ini upgrade head && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_6_test" DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_6_test" .venv/bin/pytest test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py -v); rc=$?; dropdb -h localhost -U arun --if-exists stage_v3_task27_6_test; exit $rc
```

**Result:** `11 passed, 39 warnings in 11.97s` (exit code `0`):

1. `test_postgres_task27_6_adk_tool_wiring.py::test_task27_6_affected_agents_have_non_empty_adk_tools_and_fail_closed_default` — **PASSED**
2. `test_postgres_task27_6_adk_tool_wiring.py::test_task27_6_fail_closed_without_ctx_provider` — **PASSED**
3. `test_postgres_task27_6_adk_tool_wiring.py::test_task27_6_orchestrator_context_propagation_isolation_and_approvals` — **PASSED**
4. `test_postgres_task27_3_performer_ops.py::test_task27_3_performer_ops_end_to_end` — **PASSED**
5. `test_postgres_task27_3_performer_ops.py::test_task27_3_adk_orchestrator_and_routes_registered` — **PASSED**
6. `test_postgres_task27_2_provider_ops.py::test_task27_2_provider_ops_end_to_end` — **PASSED**
7. `test_postgres_task27_2_provider_ops.py::test_task27_2_adk_orchestrator_and_routes_registered` — **PASSED**
8. `test_postgres_task27_1_civic_lifecycle.py::test_task27_1_authority_registry_assessment_docs_and_channels` — **PASSED**
9. `test_postgres_task27_1_civic_lifecycle.py::test_task27_1_adk_tools_and_v3_routes_registered` — **PASSED**
10. `test_postgres_task24d2_specialist_toolsets.py::test_adk_adapters_hide_trusted_context_and_enforce_confirmation_flags` — **PASSED**
11. `test_postgres_task24d2_specialist_toolsets.py::test_all_five_postgres_specialist_toolsets_and_security_boundaries` — **PASSED**

### 4.2 Diff Hygiene Check

```bash
git diff --check
```

**Result:** Exit code `0` (no whitespace or conflict-marker issues).

---

## 5. Verification Boundaries & Remaining Limitations

- **Registered & Callable via ADK `FunctionTool`:** Verified directly on `create_stage_orchestrator(...)` sub-agents (`stage_provider_ops`, `performer_ops`, `communications`) and standalone constructors. Tool names match `PROVIDER_OPS_PG_TOOLS`, `PERFORMER_OPS_PG_TOOLS`, and `COMMUNICATIONS_PG_TOOLS` 1-to-1, and `tool.func(...)` executes deterministically against live PostgreSQL via propagated `TrustedToolContext`.
- **Security Enforcement Verified:** Unauthenticated tool invocation fails closed (`PermissionError`); cross-provider venue profile read returns `success=False` (`403` / `Forbidden`); provider role calling organiser-scoped `pg_discover_verified_contacts` returns `success=False`; `pg_prepare_message_draft` returns `dispatched=False` and `requires_explicit_approval=True`.
- **Live Gemini LLM Execution Not Tested:** Per workspace constraints (no paid API calls / no live Gemini requirement), end-to-end ADK `Runner` LLM-driven tool-selection turns against live Gemini models were not executed.
