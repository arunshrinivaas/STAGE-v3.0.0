# STAGE v3.0.0 — Batch 1: Core Agentic Engine Implementation Report

**Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`

---

## 1. Executive Summary

Batch 1 completed and hardened STAGE's core ADK and PostgreSQL-backed agentic execution lifecycle across authentication, context propagation, planning-safe tool separation, worker lease fencing, and approval enforcement without introducing duplicate orchestration frameworks or breaking deterministic fallbacks.

---

## 2. Existing Architecture Discovered

- **ADK Root Orchestrator:** `create_stage_orchestrator()` (`backend/app/agents/orchestrator.py`) coordinates 7 specialist `LlmAgent` sub-agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, `stage_provider_ops`, `performer_ops`).
- **Dual Execution Entry Points:**
  - `StageAgentService` (`backend/app/services/agent_service.py`) serving `POST /api/ai/command` and `POST /api/ai/command/stream` (`backend/app/routers/ai.py`).
  - `AgenticOrchestratorService` & `PgAgenticWorker` (`backend/app/services/pg_agentic_orchestrator.py`) serving `/api/v3/agentic/*` (`backend/app/routers/v3_agentic.py`).
- **Tool Registries:** 38 `SpecialistToolSpec` PostgreSQL tools across the 7 specialists (`_SPECIALIST_TOOL_REGISTRY`) plus 10 legacy inline tools (`_LEGACY_ORCHESTRATOR_TOOLS`), and `PLANNING_SAFE_READ_ONLY_TOOLS` (`backend/app/agents/pg_tools_base.py`).

---

## 3. Root Causes Identified

1. **Missing ADK Authenticated Context (`StageAgentService` & `/api/ai/command`):**
   - `StageAgentService.initialize()` constructed `create_stage_orchestrator(mcp_toolset=self.mcp_toolset)` with `ctx_provider=None`, causing live ADK specialist tool calls to hit `_unauthenticated_ctx_provider()` and fail with `PermissionError`.
   - `POST /api/ai/command` and `POST /api/ai/command/stream` accepted `payload.user_id` without Bearer token authentication or cross-user spoofing checks.
   - `StageAgentService._execute_deterministic_adk` only routed 4 of 7 specialists (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`).
2. **Phantom Planning-Safe Tools (`PLANNING_SAFE_READ_ONLY_TOOLS`):**
   - Contained 3 non-existent tool names (`pg_classify_venue_type`, `pg_get_event_impact_summary`, `pg_list_local_productivity_adapters`) instead of actual registered `read_only` tools.
3. **Worker Lease Renewal Stale Transaction Timestamp (`F-HIGH-01`):**
   - `AgenticRepository.renew_lease`, `reclaim_expired_leases`, and `transition_task` used PostgreSQL `NOW()` (`transaction_timestamp()`), and `_run_task_cycle_inner` fell back to `self.repo.renew_lease` on `exec_session` even when `hb_session` returned `renewed=False`.
4. **Approval & Autonomy Policy Bypasses (`F-HIGH-02`):**
   - `CivicPermissionService.submit_permission_case` consumed `approval_id` before `provider.submit(req)`, burning approvals when external channels returned `MANUAL_ACTION_REQUIRED`.
   - `PerformerOperationsService.submit_application_workflow` (`auto_submit_predefined_model2`) and `ProviderOperationsService.confirm_booking_request` / `reschedule_booking_request` (`auto_confirm_routine_bookings`) allowed autonomy-policy flags to bypass `verify_persisted_approval`.

---

## 4. Files Changed

- [backend/app/routers/ai.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/routers/ai.py)
- [backend/app/services/agent_service.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/agent_service.py)
- [backend/app/agents/pg_tools_base.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/pg_tools_base.py)
- [backend/app/repositories/agentic.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/agentic.py)
- [backend/app/services/pg_agentic_orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_agentic_orchestrator.py)
- [backend/app/services/pg_civic_permission_service.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_civic_permission_service.py)
- [backend/app/services/pg_performer_ops_service.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_performer_ops_service.py)
- [backend/app/services/pg_provider_ops_service.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_provider_ops_service.py)
- [backend/test_postgres_batch1_core_agentic_engine.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_batch1_core_agentic_engine.py) *(new)*

---

## 5. Agent and Tool Registry Status

- All **8 ADK `LlmAgent`s** (`stage_orchestrator` + 7 specialists) are registered in `create_stage_orchestrator` and `_ALLOWED_AGENTS`.
- All **38 `SpecialistToolSpec` PG tools** are registered in `_SPECIALIST_TOOL_REGISTRY` and exposed via `build_adk_function_tools()`.
- `PLANNING_SAFE_READ_ONLY_TOOLS` now contains **15 verified `read_only`, `requires_approval=False` tools** (removed `pg_classify_venue_type`, `pg_get_event_impact_summary`, `pg_list_local_productivity_adapters`; added `pg_list_ucg_adapters`). Zero phantom entries remain.

---

## 6. Before / After Execution Architecture

- **Before:** `/api/ai/command` trusted `payload.user_id`; `StageAgentService._execute_live_adk` used `self.runner` with `ctx_provider=None`; deterministic mode covered 4/7 specialists; `hb_session` lease expiry fell back to `exec_session` `NOW()`.
- **After:** `/api/ai/command` & `/command/stream` authenticate Bearer tokens via `_resolve_ai_principal`, reject cross-user `user_id` spoofing (`403`), and fail closed (`401`) for unauthenticated live calls. `StageAgentService._execute_live_adk` constructs a per-request, principal-bound `ctx_provider` via `_build_live_ctx_provider()` (failing closed with `PermissionError` if unauthenticated) and passes it to `create_stage_orchestrator(...)` so every specialist receives `_bind_agent_ctx(...)`. Deterministic mode routes all 7 specialists. Worker leases use `clock_timestamp()` and abort immediately if `hb_session` fails.

---

## 7. Authentication and Authorization Changes

- `_resolve_ai_principal` in [ai.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/routers/ai.py) verifies PostgreSQL or SQLite Bearer tokens and rejects `payload.user_id != authenticated_user.id` (`403`).
- `StageAgentService._build_live_ctx_provider` binds `TrustedToolContext` (`requesting_user_id == executing_user_id == current_user.id`) and raises `PermissionError` when unauthenticated or mismatched.

---

## 8. Objective / Task / Approval Lifecycle Changes

- `AgenticRepository.renew_lease`, `reclaim_expired_leases`, and `transition_task` use `clock_timestamp()`.
- `AgenticOrchestratorService._run_task_cycle_inner` no longer falls back to `exec_session` when `hb_session` lease renewal fails.
- `CivicPermissionService.submit_permission_case` verifies approval (`consume=False`) before `provider.submit(req)` and only consumes (`consume=True`) when `result.outcome_status != "MANUAL_ACTION_REQUIRED"`.
- `PerformerOperationsService.submit_application_workflow` and `ProviderOperationsService.confirm_booking_request` / `reschedule_booking_request` always require and verify `approval_id` regardless of `auto_submit_predefined_model2` / `auto_confirm_routine_bookings`.

---

## 9. Tests Executed (Exact Counts)

1. `PYTHONPATH=backend DATABASE_PATH=/tmp/stage_batch1_test.db backend/.venv/bin/pytest backend/test_postgres_batch1_core_agentic_engine.py backend/test_ai_performance.py backend/test_postgres_task27_6_adk_tool_wiring.py backend/test_postgres_task27_8_orchestrator_delegation.py -W ignore -q`:
   - **17 passed, 2 skipped** (live PG tests skipped because `LIVE_POSTGRES_TEST_URL` is unset).
2. `PYTHONPATH=backend DATABASE_PATH=/tmp/stage_batch1_test.db backend/.venv/bin/pytest backend/test_postgres_task24d1_execution_context.py backend/test_postgres_task24d2_specialist_toolsets.py -W ignore -q`:
   - **4 passed, 2 skipped** (live PG tests skipped because `LIVE_POSTGRES_TEST_URL` is unset).

---

## 10. Remaining Defects and Limitations

- **Carried-forward from Task 27.12.7 (outside Batch 1 scope):**
  - `F-HIGH-02` residual: `ProviderOperationsService.submit_booking_request(hold_provisional=True)` still creates `PROVISIONAL_HOLD` slots without an `approval_id` (existing Task 27.2/27.12 tests depend on this proposal flow).
  - `F-HIGH-03`: UCG `booking_productivity.py` pre-authz `check_idempotency_key`, SQLite/PG `user_devices` split-brain, and `verify_and_consume_approval_token` missing `AND is_used = 0`.
  - `F-HIGH-05`: `device_bridge.py` post-consent `_strip_crlf` and unstripped `\x00`/`\u2028`/`\u2029`.
  - `F-HIGH-06`: `pg_venueview_service.py` NULL `organiser_id` bypass and `pg_venueview_holds.py` missing `opportunity_status` check.
- Live PostgreSQL integration tests in the 27.x suites were skipped because `LIVE_POSTGRES_TEST_URL` was not set in the sandboxed run.

---

## 11. Items Requiring Gemini Credentials, OAuth, or External Consent

- Live Gemini ADK inference (`GEMINI_API_KEY` / `GOOGLE_API_KEY`).
- Gmail OAuth2 dispatch & inbox sync (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, user OAuth consent).
- Live UCG macOS Calendar/Reminders/Notes execution (paired `stage_daemon.py` + macOS TCC permissions).
- External municipal portal/API submissions (remain fail-closed at `MANUAL_ACTION_REQUIRED`).

---

## 12. Implemented vs. Tested vs. Externally Activated

- **Implemented & Mock-Tested:** ADK authenticated `ctx_provider` propagation, `/api/ai/command` Bearer auth + anti-spoofing, `PLANNING_SAFE_READ_ONLY_TOOLS` cleanup, deterministic routing for all 7 specialists, `clock_timestamp()` lease fencing + no-fallback abort, non-consumption of civic approvals on `MANUAL_ACTION_REQUIRED`, and removal of autonomy-flag approval bypasses.
- **Implemented, Not Live-Runtime-Verified:** Live Gemini ADK tool-calling loop, live PostgreSQL `LIVE_POSTGRES_TEST_URL` execution of Batch 1/Task 27.6/27.8 tests.
- **Not Externally Activated:** Live Gemini API, Gmail OAuth dispatch, municipal portals, real payment gateways.

---

## 13. Git Diff Summary

Ran `git diff --stat` on the 6 tracked modified Batch 1 files (alongside pre-existing uncommitted workspace changes):
- `backend/app/agents/pg_tools_base.py`
- `backend/app/repositories/agentic.py`
- `backend/app/routers/ai.py`
- `backend/app/services/agent_service.py`
- `backend/app/services/pg_agentic_orchestrator.py`
- `backend/app/services/pg_civic_permission_service.py`
- Plus untracked `backend/app/services/pg_performer_ops_service.py`, `backend/app/services/pg_provider_ops_service.py`, `backend/test_postgres_batch1_core_agentic_engine.py`, and this report.
- `git diff --check` exited with code `0`.

---

## 14. Confirmation on Root File `q`

Confirmed untouched:
- `ls -la q`: `0` bytes (`-rw-r--r--@ 1 arun staff 0 Dec 6 17:56 q`)
- `shasum -a 256 q`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  q`
