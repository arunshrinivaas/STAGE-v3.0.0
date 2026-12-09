# STAGE v3.0.0 — Task 27.10: Multi-Principal Delegation, Identity Isolation & MCP Test Modernization Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Final Verdict:** **PASS** *(All 29 tests passed across Task 27.10, modernized MCP tests, and Task 24D.1–27.9 regression suites on a disposable PostgreSQL 16 database migrated to `0022_principal_delegations`, with mocked ADK planning and zero live external actions.)*

---

## 1. Initial Architecture Audit

Before Task 27.10:
- **Principal Identity:** Established via `get_pg_current_user` (`stg_tok_...` bearer tokens in `user_sessions`), propagated into `TrustedToolContext(session, current_user, task_id, step_id, ...)`. Untrusted ADK tool arguments could not supply `current_user`, `session`, or `task_id`.
- **Cross-User Delegation Gap:** No `principal_delegations` table or delegation lifecycle existed in Alembic (`0001`–`0021`); `TrustedToolContext` did not distinguish `requesting_user_id`, `executing_user_id`, `target_user_id`, `agent_name`, `delegation_id`, or `approval_reference`; and `AgenticApprovalRecord` always defaulted `user_id=task.user_id` even when a target principal's consent was required.
- **Consent Models:** Only `user_travel_origins.consent_granted` (`0014_travel_intelligence`) and `JourneyCoordinator.revoke_consent` existed.
- **MCP Security Gap:** `backend/app/mcp_server/venue_server.py` is a legacy SQLite read-only `stdio` server (not wired into `pg_agentic_orchestrator.py`), while `backend/app/mcp_server/device_bridge.py` defined `verify_bridge_token` but its 4 `/tools/*` endpoints used `_=Header(None, alias="X-STAGE-Bridge-Token")` instead of `Depends(verify_bridge_token)`, leaving those HTTP endpoints unauthenticated. `backend/test_mcp_integration.py` skipped all 6 tests under pytest strict asyncio mode because they lacked `@pytest.mark.asyncio`.

---

## 2. Existing Identity and Authorization Implementation

- `UserRecord` (`users` table), `get_pg_current_user` / `require_pg_role`, `PolicyEngineService` (`agentic_policies`), `AgenticRepository` (`agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_audit_logs`), `execute_specialist_tool` (`pg_tools_base.py`), and owner-scoped `PerformerOperationsService` / `ProviderOperationsService` were reused directly without building a parallel authorization framework.

---

## 3. Changes Made and Files Modified

- [backend/alembic/versions/20261208_0022_principal_delegations.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/alembic/versions/20261208_0022_principal_delegations.py) *(created)*: Adds `principal_delegations` table and `agentic_task_steps.delegation_id`.
- [backend/app/repositories/delegations.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/delegations.py) *(created)*: `PrincipalDelegationRecord` & `PrincipalDelegationRepository`.
- [backend/app/services/pg_delegation_service.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_delegation_service.py) *(created)*: `DelegationService` (`request_delegation`, `grant_delegation`, `revoke_delegation`, `validate_and_resolve_delegation`).
- [backend/app/schemas/agentic_execution.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/schemas/agentic_execution.py) *(modified)*: Extended `ToolExecutionMetadata` with `requesting_user_id`, `executing_user_id`, `target_user_id`, `delegation_id`, `approval_reference`.
- [backend/app/agents/pg_tools_base.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/pg_tools_base.py) *(modified)*: Extended `TrustedToolContext` with principal/delegation fields and enforced `executing_user_id == current_user.id`, `agent_name == specialist_owner`, and `tool_name in authorization_scope` in `execute_specialist_tool`.
- [backend/app/repositories/agentic.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/agentic.py) *(modified)*: Added `delegation_id` to `AgenticStepRecord`, `_STEP_COLS`, and `create_step`.
- [backend/app/services/pg_agentic_orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_agentic_orchestrator.py) *(modified)*: Stripped forged identity keys from planner JSON, validated `delegation_id` in `create_and_plan_task` and `_execute_step_tool`, bound approvals for delegated steps to `target_user_id` with `_bound_tool`/`_bound_agent`/`_bound_delegation_id` tamper checks, and logged `step.principal_authorized` audit records.
- [backend/app/routers/v3_agentic.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/routers/v3_agentic.py) *(modified)*: Added `POST/GET /delegations`, `POST /delegations/{delegation_id}/approve`, and `POST /delegations/{delegation_id}/revoke` (`get_pg_current_user`).
- [backend/app/mcp_server/device_bridge.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/mcp_server/device_bridge.py) *(modified)*: Enforced `Depends(verify_bridge_token)` on all 4 `/tools/*` routes.
- [backend/test_mcp_integration.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_mcp_integration.py) *(modified)*: Converted to `@pytest.mark.asyncio` with isolated temp SQLite DB (`DATABASE_PATH` in `tmp_path`) + added `device_bridge` token/consent & `venue_server` error/isolation tests.
- [backend/test_postgres_task27_10_multi_principal_delegation.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task27_10_multi_principal_delegation.py) *(created)*: Comprehensive Task 27.10 acceptance test suite.
- Updated authoritative docs: [STAGE_V3_AGENT_ARCHITECTURE.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_AGENT_ARCHITECTURE.md), [STAGE_V3_SECURITY_AND_AUTONOMY.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_SECURITY_AND_AUTONOMY.md), [STAGE_V3_API_REFERENCE.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_API_REFERENCE.md), [STAGE_V3_DATABASE_REFERENCE.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_DATABASE_REFERENCE.md), [STAGE_V3_IMPLEMENTATION_STATUS.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_IMPLEMENTATION_STATUS.md).

---

## 4. Database Migrations and Schema Changes

- Migration `0022_principal_delegations` (`down_revision = "0021_performer_ops"`):
  - `principal_delegations`: `id`, `granting_user_id`, `receiving_user_id`, `target_user_id`, `specialist_agent`, `permitted_actions_json`, `resource_type`, `resource_id`, `objective_scope`, `status` (`PENDING | ACTIVE | REVOKED | EXPIRED`), `consent_evidence_json`, `revocation_history_json`, `expires_at`, `approved_at`, `revoked_at`, `created_at`, `updated_at`.
  - `agentic_task_steps.delegation_id` (`FK -> principal_delegations.id ON DELETE SET NULL`).

---

## 5. Principal Identity Propagation Evidence

- `TrustedToolContext` carries `requesting_user_id`, `executing_user_id`, `target_user_id`, `actor_role`, `agent_name`, `delegation_id`, `authorization_scope`, and `approval_reference`.
- `_parse_adk_plan_json` strips any planner-supplied `requesting_user_id`, `executing_user_id`, `current_user`, `actor_role`, `is_admin`, `user_id` keys from `input_payload`.
- `step.principal_authorized` audit entries record `requesting_user_id == org.id`, `executing_user_id == perf.id`, `target_user_id == perf.id`, `delegation_id == dlg.id`, `specialist_agent`, `tool_name`, `authorization_decision == "ALLOW"`, and `idempotency_key`.

---

## 6. Delegation Lifecycle and Consent Enforcement

- `request_delegation` creates a `PENDING` record (never auto-activated; duplicate requests return the existing pending/active delegation).
- `grant_delegation` enforces `granting_user.id == dlg.granting_user_id` (`403` when `organiser` attempts to self-approve) and records explicit `consent_evidence_json`.
- `validate_and_resolve_delegation` fails closed (`PermissionError`) on `PENDING`, `REVOKED`, `EXPIRED`, wrong receiving principal, wrong action scope, wrong resource scope, or wrong specialist.

---

## 7. Performer Workflow Results

- Organiser requested a `performer_ops` delegation scoped to `eid` -> Performer explicitly granted consent (`ACTIVE`) -> Organiser ran `pg_discover_performer_opportunities` and `pg_prepare_performer_application` under `delegation_id` (`executing_user_id=perf.id`) -> `pg_submit_performer_application` created an `AgenticApprovalRecord` owned by `perf.id` -> `organiser` attempting to approve `perf`'s submission received `HTTPException(403)` -> Performer revoked delegation (`REVOKED`), and replay of the delegated step raised `PermissionError`.

---

## 8. Provider Workflow Results

- Organiser prepared a provisional booking request via `pg_prepare_venue_booking_proposal` (`status != "CONFIRMED"`), could not mutate provider availability blocks (`pg_manage_venue_availability_block` failed closed without provider authorization), and cross-provider `prov2` reading `prov`'s venue profile failed closed.

---

## 9. Seven-Specialist Authorization Matrix

| Agent | Tool Scope | Role Requirement | Resource Ownership | Delegation Scope | Approval Gate | Read vs Mutation |
|---|---|---|---|---|---|---|
| `stage_match` | `pg_search_venues`, `pg_get_venue_details`, `pg_search_performers`, `pg_get_performer_details`, `pg_score_venue_match`, `pg_assess_venue_suitability` | `organiser`, `admin` (`assess_venue_suitability` also `provider`) | Published/verified public registry | Optional if cross-role | No (`read_only`) | Read |
| `civic_assist` | `pg_search_civic_guidance`, `pg_list_civic_cases`, `pg_get_civic_case_status`, `pg_prepare_civic_checklist_and_case`, `pg_prepare_civic_application_document`, `pg_submit_civic_permission_case` | `organiser`, `admin` | `case.user_id == executing_user_id` | Optional if cross-role | `pg_submit_civic_permission_case` (`requires_approval=True`) | Read + Mutation |
| `stage_provider_ops` | `pg_check_venue_availability`, `pg_prepare_venue_booking_proposal`, `pg_get_venue_operations_profile`, `pg_manage_venue_availability_block`, `pg_prepare_venue_infrastructure_checklist`, `pg_track_venue_compliance`, `pg_create_venue_staff_task`, `pg_get_venue_settlement_summary` | `provider`, `admin` (`check_availability` & `booking_proposal` also `organiser`) | `venue.provider_id == executing_user_id` | Required for organiser on provider-only tools | `pg_manage_venue_availability_block` (`requires_approval=True`) | Read + Mutation |
| `performer_ops` | `pg_get_performer_operations_profile`, `pg_discover_performer_opportunities`, `pg_prepare_performer_application`, `pg_submit_performer_application`, `pg_schedule_performer_commitment`, `pg_get_performer_earnings_summary` | `performer`, `admin` | `workflow/profile.user_id == executing_user_id` | Required for organiser (`ACTIVE` `principal_delegations`) | `pg_submit_performer_application` (`requires_approval=True`, bound to `target_user_id`) | Read + Mutation |
| `impact_flow` | `pg_search_verified_causes`, `pg_get_cause_details`, `pg_inspect_event_financial_config`, `pg_calculate_proposed_allocation`, `pg_get_authorized_settlements` | `organiser`, `admin` (`settlements` also `provider`) | Event/cause authorization | Optional if cross-role | No (`read_only`, deterministic `Decimal`) | Read |
| `communications` | `pg_discover_verified_contacts`, `pg_prepare_message_draft`, `pg_get_message_draft_status` | `organiser`, `admin` | `message.user_id == executing_user_id` | Optional if cross-role | `pg_prepare_message_draft` (`requires_approval=True`, SHA-256 hash) | Read + Draft Mutation |
| `local_operator` | `pg_inspect_ucg_devices`, `pg_list_ucg_adapters`, `pg_propose_schedule_or_sync_preview`, `pg_get_schedule_operation_status` | `organiser`, `admin` | `device/schedule.user_id == executing_user_id` | Optional if cross-role | `pg_propose_schedule_or_sync_preview` (`requires_approval=True`) | Read + Preview |

---

## 10. Approval and Replay Security Results

- Cross-user task pause (`org2` on `task_d`) rejected (`403`).
- Wrong approver (`org` on `perf`'s delegated submission approval) rejected (`403`).
- Post-approval tampering (`tool_name` changed after approval) rejected (`PermissionError`).
- Revoked and expired delegation replays rejected (`PermissionError`).
- Caller-supplied identity forgery (`executing_user_id != current_user.id`) and cross-specialist tool invocation (`agent_name != specialist_owner`) rejected (`success=False`).

---

## 11. MCP Test Modernization and Exact Test Results

All 8 tests in `backend/test_mcp_integration.py` now execute under `pytest` (`@pytest.mark.asyncio` + isolated temp SQLite `DATABASE_PATH`), with **0 skipped**:
- `test_mcp_device_bridge_requires_valid_token_and_explicit_consent`: **PASSED** (verifies `401` on missing/invalid `X-STAGE-Bridge-Token`, `400` on `user_consent_granted=False`, `200` with valid token + consent).
- `test_mcp_venue_server_error_propagation_and_pg_orchestrator_isolation`: **PASSED** (verifies nonexistent venue handling and confirms `create_stage_orchestrator()` uses `pg_*` tools and fails closed without `ctx_provider`).
- `test_mcp_server_exposes_exactly_two_tools`: **PASSED**
- `test_mcp_tools_match_direct_python_functions`: **PASSED**
- `test_stagematch_registers_mcp_tools_and_retains_direct_tools`: **PASSED**
- `test_mcp_stdio_client_server_smoke`: **PASSED**
- `test_lifecycle_initializes_once_and_closes_once`: **PASSED**
- `test_fastapi_lifespan_integration`: **PASSED**

*(Boundary note: `venue_server.py` remains a legacy SQLite `stdio` server used only by `StageAgentService` (`/api/ai/command`) and is not wired into the PostgreSQL specialist execution path.)*

---

## 12. Regression Test Commands and Exact Outputs

Executed on disposable PostgreSQL 16 database `stage_v3_task27_10_test` (migrated to `0022_principal_delegations` and dropped afterward):

```bash
createdb -h localhost -U arun stage_v3_task27_10_test && (cd backend && DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_10_test" .venv/bin/alembic -c alembic.ini upgrade head && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_10_test" DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_10_test" .venv/bin/pytest test_postgres_task27_10_multi_principal_delegation.py test_mcp_integration.py test_postgres_task27_9_agentic_e2e_acceptance.py test_postgres_task27_8_orchestrator_delegation.py test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py test_postgres_task24d1_execution_context.py -v); rc=$?; dropdb -h localhost -U arun --if-exists stage_v3_task27_10_test; exit $rc
```

**Result:** `29 passed, 44 warnings in 16.84s` (exit code `0`).

---

## 13. Skipped Tests

None (`0` skipped across all 29 tests).

---

## 14. Known Limitations

- Live Gemini `Runner` LLM calls were mocked via `adk_runner_factory`; no live Gemini API, Gmail, payment, government portal, or macOS UCG device actions were executed.
- `device_bridge.py` `--stdio` mode remains a proof-of-concept bridge and is not wired into the PostgreSQL specialist execution path.
- `venue_server.py` serves legacy SQLite venue reads for `/api/ai/command` only and is isolated from PostgreSQL v3 specialist tools.

---

## 15. Final Verdict

**PASS** — Multi-principal identity isolation, persistent scoped & revocable delegation, target-principal approval routing, anti-forgery & replay protections, and modernized MCP security/stdio tests are implemented and verified (`29 passed in 16.84s`).
