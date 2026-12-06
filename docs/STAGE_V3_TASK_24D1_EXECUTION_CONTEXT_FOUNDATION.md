# STAGE v3.0.0 — Task 24D.1: Agentic Execution Context, Specialist Registration & Repository Integrity

**Date:** 2026-12-04  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`

---

## 1. Original Defects Addressed

1. **Unused Cross-Step Context (`F-24C-02`):** `AgenticOrchestratorService._execute_step_tool()` accepted `steps_so_far` but never consumed it. Downstream steps (`civic_research_and_checklist`, `draft_outreach_and_submissions`, `pg_prepare_communications_drafts`) used hardcoded placeholders (`"Selected {city} Venue"`, `expected_audience=100`) instead of upstream discovered venues, capacities, or civic case IDs.
2. **Missing Step Output Contracts (`F-24C-06`):** Step `output_payload` JSONB records were persisted without schema validation, risking silent downstream consumption of malformed data.
3. **Incomplete Communications Registration (`F-24C-04`):** `communications` was in `sub_agents` of `create_stage_orchestrator()`, but omitted from `ORCHESTRATOR_INSTRUCTION` (`backend/app/agents/orchestrator.py`) and `_plan_with_adk_orchestrator()`'s planning prompt (`pg_agentic_orchestrator.py`).
4. **Duplicate Repository Lease Methods (`F-24C-07`):** `AgenticRepository` (`backend/app/repositories/agentic.py`) contained identical duplicate definitions of `claim_runnable_task`, `renew_lease`, `release_lease`, and `reclaim_expired_leases` (lines 359–477 shadowed by lines 494–611).

---

## 2. Implementation Changes

- **Created [`backend/app/schemas/agentic_execution.py`](../backend/app/schemas/agentic_execution.py):**
  - Versioned `EXECUTION_CONTRACT_VERSION = "1.0"`.
  - `UpstreamStepReference`, `StepExecutionContext`, `BaseStepOutput`, per-tool output models (`DiscoverPerformersVenuesOutput`, `CivicResearchChecklistOutput`, `EvaluateCausesAllocationOutput`, `ScheduleRemindersOutput`, `BuildAndSyncScheduleOutput`, `SyncExternalScheduleOutput`, `PrepareCommsDraftsOutput`, `DispatchApprovedCommsOutput`, `DraftOutreachSubmissionsOutput`, `UcgInspectWorkspaceOutput`), and `validate_step_output()`.
- **Updated [`backend/app/services/pg_agentic_orchestrator.py`](../backend/app/services/pg_agentic_orchestrator.py):**
  - Added `_build_step_execution_context()` which reloads persisted steps from PostgreSQL (`self.repo.list_steps(task.id)`), enforces `st.task_id == task.id` and `st.id in step.depends_on_step_ids`, excludes any non-`COMPLETED` or schema-invalid outputs (`excluded_dependency_ids`), and populates `StepExecutionContext`.
  - Validated tool outputs via `validate_step_output()` in `_run_task_cycle_inner()` before persisting `COMPLETED` (invalid outputs raise `ValueError` and enter bounded retry/failure handling).
  - Updated `civic_research_and_checklist`, `draft_outreach_and_submissions`, `pg_evaluate_causes_and_allocation`, and `pg_prepare_communications_drafts` to consume `upstream_context` and explicitly report `missing_upstream_fields` instead of fabricating `"Selected {city} Venue"`.
  - Updated `_plan_with_adk_orchestrator()` `planning_prompt` to include `communications`.
- **Updated [`backend/app/agents/orchestrator.py`](../backend/app/agents/orchestrator.py):**
  - Added `communications` as the 5th specialist in `ORCHESTRATOR_INSTRUCTION` with explicit approval-gating boundaries (contact discovery and draft preparation only; outbound dispatch always requires server-enforced human approval).
- **Updated [`backend/app/repositories/agentic.py`](../backend/app/repositories/agentic.py):**
  - Removed the shadowed duplicate lease methods (lines 359–477), retaining the single active set (`FOR UPDATE SKIP LOCKED` claiming, heartbeat/lease renewal, release, and expired-lease reclamation).
- **Created [`backend/test_postgres_task24d1_execution_context.py`](../backend/test_postgres_task24d1_execution_context.py):**
  - Covers output validation, specialist registration, repository AST uniqueness, live PostgreSQL context propagation, worker crash-recovery reconstruction from DB, failed/malformed dependency exclusion, missing-upstream handling, and cross-user isolation.

---

## 3. Execution Context Data Contract & Lifecycle

1. Before `_execute_step_tool()` runs, `_run_task_cycle_inner()` calls `_build_step_execution_context(task=task, step=step)`.
2. `_build_step_execution_context()` queries PostgreSQL `agentic_task_steps` for `task.id` (never relying solely on in-memory `steps_so_far`), ensuring worker crash recovery reconstructs identical context.
3. Only dependencies in `step.depends_on_step_ids` with `status == "COMPLETED"` and valid `validate_step_output()` results are admitted into `upstream_steps`; `FAILED`, `SKIPPED`/`REJECTED`, `CANCELLED`, or malformed outputs are recorded in `excluded_dependency_ids` and never trusted.
4. Extracted fields (`selected_venue_id`, `selected_venue_name`, `selected_venue_capacity`, `discovered_performers`, `expected_attendance`, `civic_case_id`, `verified_cause_titles`, `schedule_id`, `anchor_at`, `local_device_connected`) are passed into `_execute_step_tool()`.
5. After `_execute_step_tool()` returns, `validate_step_output()` validates and stamps `schema_version = "1.0"` before persisting `output_payload`.

---

## 4. Security Invariants Preserved

All Task 24B security guarantees remain untouched and verified:
- Organiser/admin RBAC (`_require_agentic_operator`), user ownership isolation, mandatory approval for `external_email_send` and `civic_authority_correspondence`, SHA-256 `content_hash` verification, no implicit batch email approval, strict `COMPLETED`-only dependency satisfaction, policy revocation, and idempotent dispatch.
- `communications` `LlmAgent` retains `tools=[]` and has no unrestricted dispatch capability.

---

## 5. Verification Results

- **Command:**
  `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task24d1_execution_context.py test_postgres_task24b_security_orchestration.py test_postgres_agentic_operating_core.py test_postgres_agentic_durability_acceptance.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py test_postgres_civic_permission_management.py -v`
- **Result:** **19 collected, 19 passed, 0 failed, 0 skipped, 72 warnings in 17.04s**.

---

## 6. Remaining Limitations & Next Milestone (Task 24D.2)

- **No runtime specialist LLM execution yet:** `_execute_step_tool()` remains deterministic Python (`if tool == ...:`).
- **Legacy SQLite tools (`F-24C-03`):** `stage_match/tools.py` and `impact_flow/tools.py` still target SQLite; Task 24D.2 should provide PostgreSQL-backed read/draft toolsets before enabling scoped runtime `LlmAgent` execution.
- **Sequential execution (`F-24C-05`) & Frontend `runAsync: false` (`F-24C-08`):** Deferred to later phases.
