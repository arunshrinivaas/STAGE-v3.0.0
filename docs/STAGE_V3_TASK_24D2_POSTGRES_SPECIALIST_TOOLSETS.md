# STAGE v3.0.0 — Task 24D.2: PostgreSQL-Backed Specialist Toolsets & Secure Tool Contracts

**Date:** 2026-12-04  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`

---

## 1. Executive Summary

Task 24D.2 establishes a unified, PostgreSQL-backed, typed tool layer for all five STAGE specialist agents (**StageMatch**, **CivicAssist**, **ImpactFlow**, **Communications**, and **LocalOperator**), eliminating legacy SQLite dependencies in the v3 specialist tool layer and preparing Google ADK `FunctionTool` adapters for Task 24D.3.

**Scope boundary:** This milestone implements the specialist toolsets and ADK adapters only; runtime specialist `LlmAgent` execution is NOT enabled in this task.

---

## 2. Existing Architecture Reused

- **Repositories:** `StageVenuesRepository`, `PerformerProfilesRepository`, `CausesRepository`, `EventsRepository`, `ContributionsRepository`, `CivicCasesRepository`, `AgenticCommsRepository`, `AgenticSchedulesRepository`, `AgenticRepository`.
- **Services:** `PostgresFinancialWorkflowService` (`preview_model1_allocation`, `list_event_settlements`), `CivicPermissionService` (`create_case_from_assessment`), `AutonomousCommsService` (`discover_verified_contacts`, `prepare_draft`, `compute_message_content_hash`), `AutonomousSchedulingService` (`create_schedule_from_objective`, `get_integration_status`).
- **RAG & UCG:** `retrieve_civic_guidance_rag` (ChromaDB/keyword corpus `DOC-CIVIC-001`..`004`), `classify_venue`, `retrieve_permission_guidelines`, `generate_permission_checklist`, `ucg_gateway`, `local_sync_booking`.

---

## 3. Common Tool Foundation

- **Contracts ([`backend/app/schemas/agentic_execution.py`](../backend/app/schemas/agentic_execution.py)):** Added `ToolMetadata`, `ToolExecutionMetadata`, and `SpecialistToolResponse` (`success`, `data`, `error`, `source`, `warnings`, `execution_metadata`).
- **Executor & ADK Adapters ([`backend/app/agents/pg_tools_base.py`](../backend/app/agents/pg_tools_base.py)):**
  - `TrustedToolContext`: backend-injected `session`, `current_user`, `task_id`, `step_id`, `email_provider`, `ucg_dispatcher`.
  - `execute_specialist_tool()`: enforces `required_permissions` from `current_user.role`, validates inputs against `input_model`, applies `asyncio.wait_for` timeout (15s), catches `HTTPException`/`RepositoryError`/`ValidationError`, and validates outputs against `output_model`.
  - `build_adk_function_tools()`: wraps each `SpecialistToolSpec` into `google.adk.tools.FunctionTool(..., require_confirmation=spec.metadata.requires_approval)` exposing **only** `input_model` fields in the LLM-visible function signature.

---

## 4. Specialist-by-Specialist Tool Inventory

| Specialist | Tool Name | Purpose | Mode | PostgreSQL / Service Source | Authorization | Approval Required |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **StageMatch** | `pg_search_venues` | Search published (or own unpublished) venues by city, capacity, availability, category | `read_only` | `postgresql:stage_venues` | `organiser`, `admin` | No |
| **StageMatch** | `pg_get_venue_details` | Retrieve venue details respecting publication & provider ownership | `read_only` | `postgresql:stage_venues` | `organiser`, `admin` | No |
| **StageMatch** | `pg_search_performers` | Search performer profiles by art form, verification, text | `read_only` | `postgresql:performer_profiles` | `organiser`, `admin` | No |
| **StageMatch** | `pg_get_performer_details` | Retrieve performer profile by ID | `read_only` | `postgresql:performer_profiles` | `organiser`, `admin` | No |
| **StageMatch** | `pg_score_venue_match` | Deterministic venue scoring with missing-data indicators | `read_only` | `postgresql:stage_venues` | `organiser`, `admin` | No |
| **CivicAssist** | `pg_search_civic_guidance` | Search source-attributed RAG corpus & venue classification | `read_only` | `rag:civic_guidance_corpus` | `organiser`, `admin` | No |
| **CivicAssist** | `pg_list_civic_cases` | List civic permission cases owned by authenticated user | `read_only` | `postgresql:civic_permission_cases` | `organiser`, `admin` | No |
| **CivicAssist** | `pg_get_civic_case_status` | Retrieve civic case status, citations, unknowns, permitted transitions | `read_only` | `postgresql:civic_permission_cases` | `organiser`, `admin` (owner/admin) | No |
| **CivicAssist** | `pg_prepare_civic_checklist_and_case` | Generate checklist & persist/retrieve civic case (no external send) | `proposed_action` | `postgresql:civic_permission_cases` | `organiser`, `admin` | No (internal prep) |
| **ImpactFlow** | `pg_search_verified_causes` | Search active verified social-impact causes | `read_only` | `postgresql:causes` | `organiser`, `admin` | No |
| **ImpactFlow** | `pg_get_cause_details` | Retrieve cause details & confirmed contribution totals | `read_only` | `postgresql:causes`, `contributions` | `organiser`, `admin` | No |
| **ImpactFlow** | `pg_inspect_event_financial_config` | Inspect event model, cause linkage, and pricing config | `read_only` | `postgresql:events` | `organiser`, `admin` (owner/admin) | No |
| **ImpactFlow** | `pg_calculate_proposed_allocation` | Compute Model 1 (70/15/15/0), Model 2 (free), Model 3 (100% cause) projections | `read_only` | `service:pg_financial_workflow` | `organiser`, `admin` | No |
| **ImpactFlow** | `pg_get_authorized_settlements` | List event settlements when authorized by ownership | `read_only` | `postgresql:financial_settlements` | `organiser`, `admin`, `provider` | No |
| **Communications** | `pg_discover_verified_contacts` | Discover verified STAGE & civic contacts | `read_only` | `postgresql:communication_contacts`, `performer_profiles`, `stage_venues` | `organiser`, `admin` | No |
| **Communications** | `pg_prepare_message_draft` | Persist outbound draft (`AWAITING_APPROVAL`) + SHA-256 `content_hash` | `proposed_action` | `postgresql:communication_messages`, `agentic_approvals` | `organiser`, `admin` | **Yes** |
| **Communications** | `pg_get_message_draft_status` | Retrieve exact draft preview, `content_hash`, and approval state | `read_only` | `postgresql:communication_messages`, `agentic_approvals` | `organiser`, `admin` (owner/admin) | No |
| **LocalOperator** | `pg_inspect_ucg_devices` | Inspect user-owned connected UCG devices & integration status | `read_only` | `ucg:gateway`, `service:pg_scheduling_engine` | `organiser`, `admin` | No |
| **LocalOperator** | `pg_list_ucg_adapters` | List supported UCG productivity adapters & approval requirements | `read_only` | `ucg:gateway` | `organiser`, `admin` | No |
| **LocalOperator** | `pg_propose_schedule_or_sync_preview` | Prepare schedule plan or single-use UCG booking sync preview | `proposed_action` | `postgresql:agentic_schedules`, `ucg:compact_tools` | `organiser`, `admin` | **Yes** |
| **LocalOperator** | `pg_get_schedule_operation_status` | Retrieve persisted schedule & item sync status | `read_only` | `postgresql:agentic_schedules`, `agentic_schedule_items` | `organiser`, `admin` (owner/admin) | No |

---

## 5. Security Boundaries (Communications & LocalOperator)

- **Communications:** Draft preparation creates `AWAITING_APPROVAL` rows and single-message `agentic_approvals` records with SHA-256 `content_hash`; no specialist tool can set `APPROVED`, call `decide_approval()`, invoke an email provider, or expose OAuth tokens.
- **LocalOperator:** Device inspection and schedule queries enforce `user_id` ownership; `pg_propose_schedule_or_sync_preview` passes `approval_token=None` so desktop Calendar/Reminders/Notes are never mutated by a specialist tool directly; arbitrary shell/filesystem access is excluded.

---

## 6. Test Coverage & Results

- **Added:** [`backend/test_postgres_task24d2_specialist_toolsets.py`](../backend/test_postgres_task24d2_specialist_toolsets.py)
- **Combined Verification Command:**
  `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task24d2_specialist_toolsets.py test_postgres_task24d1_execution_context.py test_postgres_task24b_security_orchestration.py test_postgres_agentic_operating_core.py test_postgres_agentic_durability_acceptance.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py test_postgres_civic_permission_management.py -v`
- **Observed Result:** **21 collected, 21 passed, 0 failed, 0 skipped, 45 warnings in 21.35s**.

---

## 7. Remaining Gaps Before Runtime Specialist Execution (Task 24D.3)

- Specialist `LlmAgent` instances are not yet invoked during `AgenticOrchestratorService._execute_step_tool()`; Task 24D.3 will wire `get_*_adk_tools()` into scoped runtime specialist execution with deterministic fallback.
- Legacy `/api/ai/*` (`StageAgentService`) still uses the older SQLite `tools.py` modules until retired or migrated.
