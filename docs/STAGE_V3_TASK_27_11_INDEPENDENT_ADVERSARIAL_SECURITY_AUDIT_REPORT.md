# STAGE v3.0.0 — Task 27.11: Independent Adversarial Security Audit Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Mode:** Strictly Read-Only Adversarial Security Audit (no source, test, migration, config, or database modifications; no live external calls; no git staging/commits)  
**Overall Security Verdict:** **FAIL** *(1 Critical, 6 High, 8 Medium, 2 Low, 1 Info findings confirmed directly in code, despite existing Task 27.10 tests passing.)*

---

## 1. Executive Summary

An independent, line-by-line adversarial security audit of STAGE v3.0.0's multi-agent orchestration, multi-principal delegation, identity isolation, approval enforcement, and MCP/device bridge boundaries found **substantive security gaps** that are not caught by the existing Task 27.10 test suite:

- **Critical:** `device_bridge.py` exposes `POST /pair` completely unauthenticated, returning `BRIDGE_TOKEN` directly to any caller on loopback or allowed CORS origins (`localhost:3000` / `127.0.0.1:3000`).
- **High:**
  1. `_run_task_cycle_inner` looks up approvals by `user_id=task.user_id`, whereas delegated approvals are created with `user_id=dlg.target_user_id` — causing `step_approval` to always resolve to `None` (ignoring rejections and looping duplicate `PENDING` approvals), while `PolicyEngineService` never evaluates the target principal's policies.
  2. Approval metadata (`requires_approval=True`) is not enforced in `execute_specialist_tool()`, while `pg_submit_performer_application` and `pg_submit_civic_permission_case` only check truthiness of an LLM-supplied `approval_id`, and `pg_manage_venue_availability_block` performs zero approval checks.
  3. All 10 `_LEGACY_ORCHESTRATOR_TOOLS` in `pg_agentic_orchestrator.py` execute inline, bypassing `execute_specialist_tool`, ignoring delegated `executing_user`, and omitting `step.principal_authorized` audit logs.
  4. `_task_ctx_provider()` during live ADK `Runner` planning leaves `agent_name=None`, `delegation_id=None`, `approval_reference=None`, and `step_id=None`, bypassing specialist/delegation/approval controls if tools are invoked during planning.
  5. `device_bridge.py` stdio mode hardcodes `user_consent_granted=True` with zero auth, and HTTP mode lacks user authentication, device ownership, token revocation, and consent on `open_maps_navigation` / `share_pass`.
  6. `pg_assess_venue_suitability`, `pg_check_venue_availability`, and `pg_prepare_venue_booking_proposal` lack `is_published` / ownership checks, leaking unpublished venues, `venue_operations_profiles`, and private slot reasons, and allowing `PROVISIONAL_HOLD` creation on unpublished venues.

---

## 2. Audit Scope and Methodology

Every security claim was traced end-to-end from entry point -> authentication -> `TrustedToolContext` -> planner/orchestrator -> `DelegationService` -> `execute_specialist_tool` -> domain service -> repository SQL -> `agentic_audit_logs` -> existing test assertions. No files were modified and no existing development databases were touched.

---

## 3. Workspace and Git Baseline

- **Branch:** `main`
- **Latest Alembic Migration:** `0022_principal_delegations` (`20261208_0022_principal_delegations.py`, `down_revision = "0021_performer_ops"`)
- **Untracked Root File `q`:** Present (`-rw-r--r--@ 1 arun staff 0 Dec 6 17:56 q`), preserved untouched.
- **Task 27.10 Implementation & Report:** Present (`20261208_0022_principal_delegations.py`, `delegations.py`, `pg_delegation_service.py`, `pg_tools_base.py`, `pg_agentic_orchestrator.py`, `v3_agentic.py`, `device_bridge.py`, `test_mcp_integration.py`, `test_postgres_task27_10_multi_principal_delegation.py`, `docs/STAGE_V3_TASK_27_10_MULTI_PRINCIPAL_DELEGATION_ACCEPTANCE_REPORT.md`).
- **Pre-existing Uncommitted Work:** Preserved untouched (`git status --short` recorded at audit start and verified unchanged at completion).

---

## 4. Principal Identity Trust-Boundary Analysis

- **Server-Side Identity:** `get_pg_current_user` resolves `UserRecord` from `user_sessions` bearer tokens. `_parse_adk_plan_json` (`pg_agentic_orchestrator.py`) strips `requesting_user_id`, `executing_user_id`, `current_user`, `actor_role`, `is_admin`, `user_id` from planner `input_payload`.
- **`executing_user_id == current_user.id` (`pg_tools_base.py:123`):** Enforced inside `execute_specialist_tool` for `_SPECIALIST_TOOL_REGISTRY` tools, preventing caller-constructed `TrustedToolContext` mismatches.
- **Gap 1 — Live ADK Planning Context (`pg_agentic_orchestrator.py:550-567`):** `_task_ctx_provider()` constructs `TrustedToolContext(session=self.session, current_user=user_rec, task_id=task.id)` with `agent_name=None`, `delegation_id=None`, `approval_reference=None`, `step_id=None`. If a live ADK `Runner` invokes a tool during planning, `agent_name` and `delegation_id` checks are skipped (`pg_tools_base.py:130, 137`), bypassing `PolicyEngineService` and `agentic_approvals`.
- **Gap 2 — Legacy Inline Tools (`pg_agentic_orchestrator.py:1436-1853`):** All 10 `_LEGACY_ORCHESTRATOR_TOOLS` bypass `execute_specialist_tool` and hardcode `task.user_id`, ignoring delegated `executing_user`.

---

## 5. Delegation Lifecycle Analysis

- **Creation (`pg_delegation_service.py:53-112`):** Validates `target_user` role against `_GRANTING_ROLES_BY_SPECIALIST` and tool ownership in `_DELEGATION_TOOL_REGISTRY`; creates `PENDING` record (never auto-activates). However, deduplication uses a non-locking `list_delegations_for_user(..., limit=100)` read (TOCTOU duplicate race), and `404`/`403` error messages enable user ID and role enumeration.
- **Approval (`pg_delegation_service.py:114-142`):** Enforces `granting_user.id == dlg.granting_user_id` (unless `admin`), `status == "PENDING"`, and `expires_at > now`, storing `consent_evidence_json`.
- **Execution (`pg_delegation_service.py:166-214`, `pg_agentic_orchestrator.py:272-286, 1343-1356`):**
  - `res_id` only checks `event_id` and `venue_id` (missing `workflow_id` and `case_id`) and falls back to `task.context_json`.
  - `objective_scope` is **never** passed by `create_and_plan_task` or `_execute_step_tool`, making `objective_scope`-scoped delegations unusable.
  - `validate_and_resolve_delegation` reads without `FOR UPDATE`, allowing a revocation race between validation and execution.
- **Revocation (`delegations.py:162-186`):** Non-locking read-modify-write on `revocation_history_json` creates a lost-update race under concurrent revocations.
- **Expiry:** Checked against `datetime.now(timezone.utc)` (`pg_delegation_service.py:130, 198`).

---

## 6. API Authorization Analysis (`backend/app/routers/v3_agentic.py:826-909`)

- `POST /delegations`, `GET /delegations`, `POST /delegations/{id}/approve`, `POST /delegations/{id}/revoke` all use `Depends(get_pg_current_user)` (any authenticated role, including `audience`, can call `POST /delegations`).
- `GET /delegations` is properly scoped to `(granting_user_id = :uid OR receiving_user_id = :uid OR target_user_id = :uid)` (`delegations.py:112`), preventing cross-user listing leaks, though it lacks `limit`/`offset` pagination and `DelegationStatus` enum validation.
- **Zero audit logging** occurs on `/delegations*` endpoints or inside `DelegationService`.
- **No rate limiting** is present on `/delegations*`.

---

## 7. Seven-Specialist Authorization Matrix (All 38 PostgreSQL Tools)

| Agent | Tool | Required Role | Ownership Check | Delegation Check | Approval Check | Finding |
|---|---|---|---|---|---|---|
| `stage_match` | `pg_search_venues` | `organiser`, `admin` | `is_published` or `provider_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `stage_match` | `pg_get_venue_details` | `organiser`, `admin` | `_can_view_venue` | `execute_specialist_tool` | None (`read_only`) | OK |
| `stage_match` | `pg_search_performers` | `organiser`, `admin` | Public directory (`verified_only` toggleable) | `execute_specialist_tool` | None (`read_only`) | OK (public) |
| `stage_match` | `pg_get_performer_details` | `organiser`, `admin` | Public directory (returns `user_id`) | `execute_specialist_tool` | None (`read_only`) | OK (public) |
| `stage_match` | `pg_score_venue_match` | `organiser`, `admin` | `_can_view_venue` | `execute_specialist_tool` | None (`read_only`) | OK |
| `stage_match` | `pg_assess_venue_suitability` | `provider`, `organiser`, `admin` | **MISSING** (`_can_view_venue` absent) | `execute_specialist_tool` | None (`read_only`) | **HIGH** (`F-HIGH-06`: leaks unpublished venues & `venue_operations_profiles`) |
| `civic_assist` | `pg_search_civic_guidance` | `organiser`, `admin` | Public RAG corpus | `execute_specialist_tool` | None (`read_only`) | OK |
| `civic_assist` | `pg_list_civic_cases` | `organiser`, `admin` | `user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `civic_assist` | `pg_get_civic_case_status` | `organiser`, `admin` | `case.user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `civic_assist` | `pg_prepare_civic_checklist_and_case` | `organiser`, `admin` | `ev.organiser_id == uid` (if `event_id` set) | `execute_specialist_tool` | None (`proposed_action`) | OK (creates draft case) |
| `civic_assist` | `pg_prepare_civic_application_document` | `organiser`, `admin` | `case.user_id == uid` | `execute_specialist_tool` | None (`proposed_action`) | OK (draft document) |
| `civic_assist` | `pg_submit_civic_permission_case` | `organiser`, `admin` | `case.user_id == uid` | `execute_specialist_tool` | **Truthiness only** (`not approval_id`) | **HIGH** (`F-HIGH-02`: LLM-supplied `approval_id` not verified in DB) |
| `stage_provider_ops` | `pg_get_venue_operations_profile` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | None (`read_only`) | OK |
| `stage_provider_ops` | `pg_check_venue_availability` | `provider`, `organiser`, `admin` | **MISSING** (`is_published`/owner absent) | `execute_specialist_tool` | None (`read_only`) | **HIGH** (`F-HIGH-06`: leaks unpublished slots & `reason`s) |
| `stage_provider_ops` | `pg_prepare_venue_booking_proposal` | `provider`, `organiser`, `admin` | **MISSING** (`is_published`/owner absent) | `execute_specialist_tool` | None (`proposed_action`) | **HIGH** (`F-HIGH-06`: `PROVISIONAL_HOLD` on unpublished venue) |
| `stage_provider_ops` | `pg_manage_venue_availability_block` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | **MISSING** in handler/service | **HIGH** (`F-HIGH-02`: `requires_approval=True` unenforced) |
| `stage_provider_ops` | `pg_prepare_venue_infrastructure_checklist` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | None (`proposed_action`) | OK |
| `stage_provider_ops` | `pg_track_venue_compliance` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | None (`read_only`) | OK |
| `stage_provider_ops` | `pg_create_venue_staff_task` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | None (`proposed_action`) | OK |
| `stage_provider_ops` | `pg_get_venue_settlement_summary` | `provider`, `admin` | `_require_owned_venue` | `execute_specialist_tool` | None (`read_only`) | OK |
| `performer_ops` | `pg_get_performer_operations_profile` | `performer`, `admin` | `user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `performer_ops` | `pg_discover_performer_opportunities` | `performer`, `admin` | `user_id == uid` (public events) | `execute_specialist_tool` | None (`proposed_action`) | OK |
| `performer_ops` | `pg_prepare_performer_application` | `performer`, `admin` | `user_id == uid` | `execute_specialist_tool` | None (`proposed_action`) | OK (draft workflow) |
| `performer_ops` | `pg_submit_performer_application` | `performer`, `admin` | `wf.user_id == uid` | `execute_specialist_tool` | **Truthiness only** (`not approval_id`) | **HIGH** (`F-HIGH-02`: LLM-supplied `approval_id` not verified in DB) |
| `performer_ops` | `pg_schedule_performer_commitment` | `performer`, `admin` | `user_id == uid` | `execute_specialist_tool` | None (`proposed_action`) | OK |
| `performer_ops` | `pg_get_performer_earnings_summary` | `performer`, `admin` | `performer_id == uid OR LOWER(performer_name)` | `execute_specialist_tool` | None (`read_only`) | **MEDIUM** (`F-MED-04`: name-collision leak) |
| `impact_flow` | `pg_search_verified_causes` | `organiser`, `admin` | Public verified causes | `execute_specialist_tool` | None (`read_only`) | OK |
| `impact_flow` | `pg_get_cause_details` | `organiser`, `admin` | Public aggregate cause stats | `execute_specialist_tool` | None (`read_only`) | OK |
| `impact_flow` | `pg_inspect_event_financial_config` | `organiser`, `admin` | `ev.organiser_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `impact_flow` | `pg_calculate_proposed_allocation` | `organiser`, `admin` | Stateless math | `execute_specialist_tool` | None (`read_only`) | OK |
| `impact_flow` | `pg_get_authorized_settlements` | `organiser`, `admin`, `provider` | `organiser_id` or `venue.provider_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `communications` | `pg_discover_verified_contacts` | `organiser`, `admin` | Inserts contacts; reads `users.email` | `execute_specialist_tool` | None (`read_only`) | **MEDIUM** (`F-MED-03`: leaks `users.email` & mutates DB) |
| `communications` | `pg_prepare_message_draft` | `organiser`, `admin` | `user_id == uid` | `execute_specialist_tool` | Draft-only (`AWAITING_APPROVAL`) | OK |
| `communications` | `pg_get_message_draft_status` | `organiser`, `admin` | `msg.user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `local_operator` | `pg_inspect_ucg_devices` | `organiser`, `admin` | `conn.user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `local_operator` | `pg_list_ucg_adapters` | `organiser`, `admin` | `user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |
| `local_operator` | `pg_propose_schedule_or_sync_preview` | `organiser`, `admin` | `user_id == uid` | `execute_specialist_tool` | Preview-only UCG; unapproved DB schedule write | **LOW** (DB schedule/reminders written without `approval_id`) |
| `local_operator` | `pg_get_schedule_operation_status` | `organiser`, `admin` | `sched.user_id == uid` | `execute_specialist_tool` | None (`read_only`) | OK |

---

## 8. Performer and Provider Delegation Findings

- **Performer Ops:** While `DelegationService` and `execute_specialist_tool` enforce performer target identity on direct execution, `_run_task_cycle_inner` cannot consume a delegated performer approval (`step_approval` lookup uses `task.user_id`, not `dlg.target_user_id`), and `pg_submit_performer_application` does not verify `approval_id` against `agentic_approvals` when invoked directly.
- **Stage Provider Ops:** `pg_check_venue_availability` and `pg_prepare_venue_booking_proposal` allow any `organiser` to inspect unpublished venues and place `PROVISIONAL_HOLD` slots on them, and `pg_manage_venue_availability_block` lacks handler/service approval enforcement.

---

## 9. Approval and Replay Analysis

- **Broken Delegated Approval Lookup (`F-HIGH-01`):** `pg_agentic_orchestrator.py:999-1002` queries `user_id=task.user_id`, missing approvals created with `user_id=dlg.target_user_id` (`line 1037`).
- **No Single-Use Consumption (`F-MED-01`):** `agentic_approvals` has no `CONSUMED` status or `consumed_at` column; `step_approval` remains `APPROVED` across retries/crash recovery.
- **Missing `input_payload` Binding (`F-MED-01`):** `_execute_step_tool` (`lines 1373-1383`) checks `_bound_tool`, `_bound_agent`, and `_bound_delegation_id` (only if `bound_dlg is not None`), but never checks `step.input_payload` against `proposed_payload`.
- **Task Lease Race (`F-MED-05`):** `decide_approval` (`pg_agentic_orchestrator.py:2023`) calls `run_task_cycle` without acquiring a lease (`claim_runnable_task`).

---

## 10. MCP / Device Bridge Security Analysis

- **`device_bridge.py`:**
  - `POST /pair` (`lines 97-105`) is completely unauthenticated and returns `BRIDGE_TOKEN` (`F-CRIT-01`).
  - `run_stdio_mcp_bridge()` (`lines 226-276`) hardcodes `user_consent_granted=True` (`line 262`) with zero auth (`F-HIGH-05`).
  - HTTP `/tools/*` enforces `Depends(verify_bridge_token)` (`F-MED-08`: non-constant-time `!=`), but lacks STAGE user auth, device-to-user ownership, delegation, token revocation, consent on `open_maps_navigation`/`share_pass`, `.ics` CRLF sanitization, and `verification_url` scheme validation.
- **`venue_server.py`:** Legacy SQLite `stdio` server (`lines 31-84`), isolated from PostgreSQL orchestration (`F-INFO-01`), with unpublished venue exposure & unbounded queries in `stage_match/tools.py:56-71, 147` (`F-LOW-01`).

---

## 11. Database Isolation and Audit Integrity

- `agentic_audit_logs` has no user-facing `UPDATE`/`DELETE` endpoints, preserving append-only storage.
- However, `_execute_step_tool` logs `step.principal_authorized` (`ALLOW`) *before* `execute_specialist_tool` runs (`pg_agentic_orchestrator.py:1407-1426`) and does not emit denial audit events when `_execute_step_tool` raises `HTTPException`/`PermissionError`/`RuntimeError` (`F-MED-07`).

---

## 12. Migration Consistency

- Continuous chain `0001_enable_pgvector` through `0022_principal_delegations` (`down_revision = "0021_performer_ops"`).
- `principal_delegations` defines `ck_principal_delegations_status` and FKs to `users.id` (`ON DELETE CASCADE`), and `agentic_task_steps.delegation_id` references `principal_delegations.id` (`ON DELETE SET NULL`).
- Missing DB-level invariants: no unique partial index on `agentic_approvals (step_id) WHERE status = 'PENDING'`, and no `consumed_at` column.

---

## 13. Existing Test Coverage and Gaps

- **Missing Coverage:**
  1. Zero HTTP `TestClient`/`AsyncClient` tests for `v3_agentic.py` `/delegations*` endpoints.
  2. No test exercises `run_task_cycle` resuming a **delegated** step after `decide_approval` (which is why `F-HIGH-01` was missed!).
  3. No concurrency tests (`asyncio.gather`) for `grant_delegation`/`revoke_delegation`/`decide_approval`.
  4. No tests for `objective_scope` or `workflow_id`/`case_id` `resource_id` delegation binding through the orchestrator.
  5. `test_device_intelligence.py:40-46` tests unauthenticated `/pair` returning `BRIDGE_TOKEN`; zero tests cover `run_stdio_mcp_bridge()`, `.ics` CRLF injection, or `share_pass` URL validation.
  6. Direct handler approval-bypass tests for `pg_submit_performer_application`, `pg_submit_civic_permission_case`, and `pg_manage_venue_availability_block` are absent.

---

## 14. Findings Grouped by Severity

- **CRITICAL (1):**
  - `F-CRIT-01`: Unauthenticated `BRIDGE_TOKEN` disclosure on `POST /pair` (`backend/app/mcp_server/device_bridge.py:97-105`).
- **HIGH (6):**
  - `F-HIGH-01`: Broken delegated `step_approval` lookup (`task.user_id` vs `dlg.target_user_id`) & missing target-principal policy check (`backend/app/services/pg_agentic_orchestrator.py:262-267, 991-1097`).
  - `F-HIGH-02`: `requires_approval=True` unenforced in `execute_specialist_tool()` (`pg_tools_base.py:111-157`), truthiness-only `approval_id` in `pg_performer_ops_service.py:345-358` & `pg_civic_permission_service.py:727-731`, and zero approval check in `pg_provider_ops_service.py:112-147`.
  - `F-HIGH-03`: 10 `_LEGACY_ORCHESTRATOR_TOOLS` bypass `execute_specialist_tool`, principal delegation, and audit logging (`pg_agentic_orchestrator.py:84-97, 1385-1853`).
  - `F-HIGH-04`: `_task_ctx_provider()` leaves `agent_name=None`, `delegation_id=None`, `approval_reference=None` during live ADK `Runner` planning (`pg_agentic_orchestrator.py:550-567`).
  - `F-HIGH-05`: `device_bridge.py` stdio mode hardcodes `user_consent_granted=True` (`lines 226-276`), HTTP mode lacks user auth/device ownership/revocation and consent on `open_maps_navigation`/`share_pass` (`lines 24, 107-193`).
  - `F-HIGH-06`: Unpublished venue & private profile/slot leaks in `pg_assess_venue_suitability` (`stage_match/pg_tools.py:380-440`), `pg_check_venue_availability` (`pg_provider_ops_service.py:158-185`), and `pg_prepare_venue_booking_proposal` (`pg_provider_ops_service.py:240-302`).
- **MEDIUM (8):**
  - `F-MED-01`: No single-use approval consumption & missing `input_payload` binding (`pg_agentic_orchestrator.py:1051-1056, 1371-1383`).
  - `F-MED-02`: `res_id` misses `workflow_id`/`case_id` & `objective_scope` never passed (`pg_agentic_orchestrator.py:272-286, 1343-1356`).
  - `F-MED-03`: `pg_discover_verified_contacts` leaks `users.email` & mutates `communication_contacts` (`pg_comms_engine.py:840-880`).
  - `F-MED-04`: `pg_get_performer_earnings_summary` name-collision leak (`pg_performer_ops_service.py:513`).
  - `F-MED-05`: Concurrency/locking races in `decide_approval` (`pg_agentic_orchestrator.py:2023`), `revoke_delegation` (`delegations.py:162-186`), `validate_and_resolve_delegation` (`pg_delegation_service.py:190`), and `request_delegation` (`pg_delegation_service.py:97-109`).
  - `F-MED-06`: `/delegations*` allows any role, leaks user/role enumeration (`pg_delegation_service.py:72-81`), and has zero audit logs (`v3_agentic.py:826-909`).
  - `F-MED-07`: Denied/failed attempts in `_execute_step_tool` unlogged; `ALLOW` logged before `execute_specialist_tool` (`pg_agentic_orchestrator.py:1315-1435`).
  - `F-MED-08`: Non-constant-time token compare (`device_bridge.py:42`), `.ics` CRLF injection (`lines 117-130`), unvalidated `verification_url` (`lines 183-193`).
- **LOW (2):**
  - `F-LOW-01`: Unpublished venue exposure & unbounded SQLite query in `venue_server.py` / `stage_match/tools.py:56-71, 147`.
  - `F-LOW-02`: Unbounded `permitted_actions` & missing pagination on `/delegations` (`v3_agentic.py:826-875`).
- **INFO (1):**
  - `F-INFO-01`: `venue_server.py` lacks `TrustedToolContext` and remains isolated from PostgreSQL orchestration.

---

## 15. Recommended Remediation Order

1. **Immediate (`F-HIGH-01`, `F-CRIT-01`, `F-HIGH-05`):** Fix `_run_task_cycle_inner` `step_approval` lookup to query by `step_id` / `dlg.target_user_id` and evaluate target-principal policies; remove unauthenticated token return from `device_bridge.py /pair` and remove hardcoded `user_consent_granted=True` in stdio mode.
2. **Urgent (`F-HIGH-02`, `F-HIGH-03`, `F-HIGH-04`, `F-HIGH-06`):** Enforce real `agentic_approvals` verification at handler/service boundaries for `pg_submit_performer_application`, `pg_submit_civic_permission_case`, and `pg_manage_venue_availability_block`; retire or route `_LEGACY_ORCHESTRATOR_TOOLS` through `execute_specialist_tool`; bind `agent_name`/`delegation_id`/policy checks on `_task_ctx_provider()` or disallow mutating tools during planning; add `_can_view_venue` / `is_published` checks to `pg_assess_venue_suitability`, `pg_check_venue_availability`, and `pg_prepare_venue_booking_proposal`.
3. **Hardening (`F-MED-01`–`F-MED-08`, `F-LOW-01`–`F-LOW-02`):** Add single-use approval consumption & `input_payload` hash binding; fix `res_id`/`objective_scope` propagation; remove `users.email` leak in `pg_discover_verified_contacts` and `LOWER(performer_name)` match in `pg_get_performer_earnings_summary`; add `FOR UPDATE` locking, `/delegations*` audit logging & HTTP tests, denial audit logging, and `secrets.compare_digest` + `.ics`/URL sanitization.

---

## 16. Explicitly Unverified Areas

- Live Gemini `Runner` end-to-end LLM tool-calling turns (no `GEMINI_API_KEY` configured).
- Persistent user `stage_v3` PostgreSQL database state (`0001`–`0022` migration status on the user's live DB).
- Live macOS UCG daemon (`backend/daemon/stage_daemon.py`) runtime behavior under OS permissions.
- Runtime concurrency behavior under `asyncio.gather` (identified statically; not dynamically race-tested).

---

## 17. Overall Security Verdict

**FAIL** — Confirmed **1 Critical** and **6 High** security defects in the audited multi-agent, delegation, approval, specialist-tool, and MCP device-bridge paths must be remediated before production reliance.
