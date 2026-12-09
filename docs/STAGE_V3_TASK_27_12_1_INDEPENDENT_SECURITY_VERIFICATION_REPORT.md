# STAGE v3.0.0 — Task 27.12.1: Independent Verification of Critical & High Security Remediation

## 1. Executive Summary & Overall Verdict

**Overall Verdict: PARTIAL PASS**

An independent, read-only adversarial audit of the Task 27.12 security remediations against `docs/STAGE_V3_TASK_27_11_INDEPENDENT_ADVERSARIAL_SECURITY_AUDIT_REPORT.md` and `docs/STAGE_V3_TASK_27_12_CRITICAL_HIGH_SECURITY_REMEDIATION_REPORT.md` found:

- **1 finding `VERIFIED REMEDIATED`**: `F-CRIT-01`
- **6 findings `PARTIALLY REMEDIATED`**: `F-HIGH-01`, `F-HIGH-02`, `F-HIGH-03`, `F-HIGH-04`, `F-HIGH-05`, `F-HIGH-06`
- **0 findings `NOT REMEDIATED` or `UNVERIFIABLE`**
- **Test quality**: Task 27.12 added substantive fail-closed rejection tests and **did not** weaken, delete, skip, or modify earlier tests to accept fabricated approval identifiers.

Because Task 27.12.1 is a read-only audit, no source, test, migration, configuration, or existing documentation files were modified. All findings below are established by static source inspection; the 40/40 test run reported in `STAGE_V3_TASK_27_12_CRITICAL_HIGH_SECURITY_REMEDIATION_REPORT.md` is treated as historical evidence, not independently re-executed in this task.

---

## 2. Finding-by-Finding Verdict Summary

| Finding | Task 27.11 Severity | Task 27.12.1 Verdict | Key Evidence & Residual Gaps |
| --- | --- | --- | --- |
| **F-CRIT-01** | CRITICAL | **VERIFIED REMEDIATED** | Unauthenticated `/pair` static token disclosure eliminated; challenge-based pairing, SHA-256 hashing, `hmac.compare_digest`, single-use consumption, and revocation enforced. Operational note: `issue_pairing_challenge`/`confirm_pairing_challenge` are internal Python functions (not yet mounted on an HTTP router) and state is in-memory only. |
| **F-HIGH-01** | HIGH | **PARTIALLY REMEDIATED** | `get_step_approval`, target-principal policy evaluation, requester self-approval block (`403`), atomic DB decision, and `_consumed` flag implemented. Residual gaps: no approval `expires_at`/TTL; `POST /api/v3/agentic/approvals/{id}/decision` still gates on `_require_agentic_operator` (`organiser`/`admin`), blocking `performer`/`provider` target principals over HTTP; `decide_approval` invokes `run_task_cycle` without `worker_id` lease locking. |
| **F-HIGH-02** | HIGH | **PARTIALLY REMEDIATED** | `execute_specialist_tool` and service boundaries enforce `verify_persisted_approval` and reject model-supplied `approval_id` mismatches. Residual gaps: no `proposed_payload` hash/argument binding; direct service calls omit `expected_task_id`/`expected_step_id`/`expected_tool_name`; `execute_specialist_tool` uses `consume=False` and `pg_prepare_message_draft`/`pg_propose_schedule_or_sync_preview` do not consume inside their handlers; no approval expiry. |
| **F-HIGH-03** | HIGH | **PARTIALLY REMEDIATED** | All 10 `_LEGACY_ORCHESTRATOR_TOOLS` pass through `_execute_step_tool` delegation, role, approval, and `step.principal_authorized` audit gates; 9/10 use `executing_user`. Residual gap: `ucg_inspect_workspace` (`inspect_local_device()` -> `local_status`) omits `user_id=executing_user.id` and falls back to `next(iter(ucg_gateway._devices.values()))` across tenants. |
| **F-HIGH-04** | HIGH | **PARTIALLY REMEDIATED** | `_bind_agent_ctx` binds `agent_name` per specialist and `_plan_with_adk_orchestrator` sets `delegation_id=None`, `approval_reference=None`, blocking `requires_approval=True` tools during planning. Residual gap: live `FunctionTool`s remain attached to the ADK `Runner` during `PLANNING`, allowing `requires_approval=False` state-mutating tools (e.g., `pg_prepare_venue_booking_proposal(hold_provisional=True)`, `pg_prepare_performer_application`) to execute before `PolicyEngineService` or execution authorization. |
| **F-HIGH-05** | HIGH | **PARTIALLY REMEDIATED** | Removed hardcoded `user_consent_granted=True` in stdio bridge; both HTTP and stdio require valid `bridge_token` + `user_consent_granted=True`; `.ics` strips CRLF; `share_pass` validates `http`/`https`. Residual gaps: `user_consent_granted` remains a client-asserted boolean without a server-side verifiable consent record/digest; `_enforce_tool_consent_and_principal` does not query `PrincipalDelegationRepository`; `share_pass` lacks domain allowlist and CRLF/length checks. |
| **F-HIGH-06** | HIGH | **PARTIALLY REMEDIATED** | PostgreSQL `stage_match/pg_tools.py`, `pg_provider_ops_service.py`, `v3_provider_ops.py`, and `v3_discovery.py` enforce `is_published`/ownership checks and redact `slot_id`/`reason` for non-owners. Residual gaps: legacy SQLite `GET /api/venues` and `GET /api/venues/{venue_id}` (`venues.py`) lack `is_published` filters; `v3_venueview.py` `/layouts` and `/published-layout` lack publication/ownership checks; TOCTOU window between `latest_venue` check and `create_slot_atomic` lock. |

---

## 3. Exact Files, Functions, and Call Paths Inspected

- **MCP & Device Bridge (`F-CRIT-01`, `F-HIGH-05`)**:
  - `backend/app/mcp_server/device_bridge.py`: `BRIDGE_TOKEN` (L35), `_hash_secret` (L52-53), `_strip_crlf` (L56-57), `_validate_http_url` (L60-64), `_BRIDGE_LOCK` / `_PAIRING_CHALLENGES` / `_PAIRED_DEVICES` (L96-98), `issue_pairing_challenge` (L108-135), `confirm_pairing_challenge` (L138-150), `revoke_device_credential` (L153-161), `_verify_token_string` (L164-196), `verify_bridge_token` (L199-209), `_enforce_tool_consent_and_principal` (L260-276), `pair_device` (L298-345), `revoke_pairing` (L348-352), `create_calendar_event` (L355-407), `create_local_reminder` (L410-433), `open_maps_navigation` (L436-457), `share_pass` (L460-481), `handle_stdio_jsonrpc_request` (L519-561).
  - `backend/app/routers/ucg.py` (L150-226): confirmed `device_bridge` pairing helpers are not wired into any HTTP router (`ucg.py` uses a separate DB-backed pairing flow).
- **Approvals, Orchestrator & ADK (`F-HIGH-01` through `F-HIGH-04`)**:
  - `backend/app/repositories/agentic.py`: `AgenticApprovalRecord` (L155-173), `decide_approval` (L783-812), `get_step_approval` (L814-834), `consume_approval` (L836-871).
  - `backend/app/agents/pg_tools_base.py`: `verify_persisted_approval` (L112-177), `execute_specialist_tool` (L199-250).
  - `backend/app/agents/orchestrator.py`: `_bind_agent_ctx` (L59-74), `create_stage_orchestrator` (L86-114).
  - `backend/app/services/pg_agentic_orchestrator.py`: `_LEGACY_ORCHESTRATOR_TOOLS` (L84-97), `_plan_with_adk_orchestrator` (L550-608), `_parse_adk_plan_json` (L729-737), `_run_task_cycle_inner` (L995-1080), `_execute_step_tool` (L1348-1895), `decide_approval` (L1995-2064).
  - `backend/app/routers/v3_agentic.py`: `_require_agentic_operator` (L52), `decide_agentic_approval_v3` (L247-251).
  - `backend/app/services/pg_performer_ops_service.py` (`submit_application_workflow`, L348-366), `backend/app/services/pg_civic_permission_service.py` (`submit_permission_case`, L734-739), `backend/app/services/pg_provider_ops_service.py` (`block_or_reserve_slot` L129-135, `confirm_booking_request` L376-381).
  - `backend/app/agents/performer_ops/pg_tools.py`, `civic_assist/pg_tools.py`, `provider_ops/pg_tools.py`, `communications/pg_tools.py`, `local_operator/pg_tools.py`, `local_operator/tools.py`, `backend/app/ucg/compact_tools.py` (L34-37).
- **Venue Isolation (`F-HIGH-06`)**:
  - `backend/app/agents/stage_match/pg_tools.py` (`_can_view_venue` L207-212, `_handle_search_venues` L215-265, `_handle_get_venue_details` L268-274, `_handle_score_venue_match` L339-345, `_handle_assess_venue_suitability` L372-391).
  - `backend/app/services/pg_provider_ops_service.py` (`check_availability` L158-237, `submit_booking_request` L240-325), `backend/app/repositories/provider_operations.py` (`create_slot_atomic` L435-438).
  - `backend/app/routers/v3_provider_ops.py`, `backend/app/routers/v3_discovery.py`, `backend/app/services/pg_discovery.py`, `backend/app/routers/venues.py` (L84-100), `backend/app/routers/v3_venueview.py` (L240-260).

---

## 4. Ten Adversarial Questions — Outcomes

1. **Can an unauthenticated caller obtain or use a bridge credential?**
   **No.** `pair_device` (`device_bridge.py:298-345`) rejects missing/unconfirmed/invalid/expired/consumed challenges (`401`/`403`/`409`). All `/tools/*` and `/pair/revoke` require `verify_bridge_token` (`L199-209`), and stdio `tools/call` requires `_verify_token_string` (`L541`). Static `BRIDGE_TOKEN` (`L35`) is unused.
2. **Can a caller forge `X-STAGE-User-Id` or `X-STAGE-Device-Id` to impersonate another principal?**
   **No.** `_verify_token_string` (`L164-196`) resolves `matched` by token hash first and raises `403` on any header mismatch (`L188-191`), always building `PairedDeviceContext` from `matched`. Omitting both headers falls back to the token's own `matched.device_id` and `matched.user_id`.
3. **Can an approval ID supplied by planner/model JSON authorize a consequential action?**
   **Not through ADK tools**, because `execute_specialist_tool` (`pg_tools_base.py:240`), `_handle_submit_application`, `_handle_submit_civic_case`, and `_handle_manage_block` use `ctx.approval_reference`, never `raw_input["approval_id"]`. **Partial gap**: direct service calls (`submit_application_workflow`, `submit_permission_case`, `confirm_booking_request`, `block_or_reserve_slot`) omit `expected_task_id`/`expected_step_id`/`expected_tool_name`, and `verify_persisted_approval` lacks `proposed_payload` hash binding.
4. **Can a valid approval be reused concurrently for different mutations?**
   **Partially prevented.** `AgenticRepository.consume_approval` (`agentic.py:836-871`) is atomic (`UPDATE ... WHERE status = 'APPROVED' AND _consumed != 'true'`), and service-layer `submit_*` / `confirm_booking_request` / `block_or_reserve_slot` call it with `consume=True`. **However**, `execute_specialist_tool` calls `verify_persisted_approval(..., consume=False)`, and `pg_prepare_message_draft` / `pg_propose_schedule_or_sync_preview` do not consume inside their handlers, leaving a concurrent reuse window before `_execute_step_tool` consumes at L1471 (and no `proposed_payload` hash binding).
5. **Can a delegated requester approve their own request?**
   **No (unless `admin`).** `AgenticOrchestratorService.decide_approval` (`pg_agentic_orchestrator.py:1995-1996`) enforces `approval.user_id == current_user.id` where `approval.user_id` is `dlg.target_user_id`. Note: `v3_agentic.py:52` restricts the HTTP approval endpoint to `organiser`/`admin`, blocking `performer`/`provider` target principals over HTTP.
6. **Can a legacy inline tool execute without passing through equivalent authorization?**
   **Role/delegation/approval gates are enforced** for all 10 `_LEGACY_ORCHESTRATOR_TOOLS` at `pg_agentic_orchestrator.py:1348-1440`. **However**, `ucg_inspect_workspace` (`L1890-1894` -> `inspect_local_device()` -> `local_status` in `compact_tools.py:34-37`) fails to pass `user_id=executing_user.id`, allowing cross-tenant device inspection.
7. **Can ADK planning invoke a state-changing tool before execution authorization?**
   **Yes, for `requires_approval=False` mutating tools.** `_plan_with_adk_orchestrator` (`pg_agentic_orchestrator.py:550-608`) runs the ADK `Runner` with live tools before `PolicyEngineService` runs. Tools with `requires_approval=True` fail closed (`approval_reference=None`), but 8 `requires_approval=False` mutating tools (including `pg_prepare_venue_booking_proposal(hold_provisional=True)`, `pg_prepare_performer_application`, `pg_schedule_performer_commitment`, `pg_prepare_civic_checklist_and_case`) can mutate state during planning.
8. **Can stdio or HTTP MCP operations assert consent without a verifiable user consent record?**
   **Yes.** Both HTTP `/tools/*` and stdio `tools/call` check only the client-supplied boolean `user_consent_granted` (`device_bridge.py:269-270`), with no server-side consent record or action digest verification.
9. **Can a revoked device continue invoking sensitive tools?**
   **No.** `revoke_device_credential` (`device_bridge.py:153-161`) sets `dev.revoked = True` under `_BRIDGE_LOCK`, and `_verify_token_string` (`L183-187`) rejects revoked credentials (`401` HTTP / `-32001` stdio). (`revoke_pairing` ignores any mismatched `body.device_id` and revokes `device_ctx.device_id`.)
10. **Can an unpublished venue be exposed or receive a hold through an alternate API/service path?**
    **Exposure: Yes, via alternate paths; Hold: TOCTOU race only.** Legacy SQLite `GET /api/venues` and `GET /api/venues/{venue_id}` (`venues.py:84-100`) and PostgreSQL `GET /api/v3/venueview/venues/{venue_id}/layouts` & `/published-layout` (`v3_venueview.py:240-260`) lack publication/ownership checks. On `submit_booking_request` (`pg_provider_ops_service.py:276-280`), `latest_venue` is checked before `create_slot_atomic` acquires `FOR UPDATE` (`provider_operations.py:435-438`).

---

## 5. Test Quality Assessment

- **Task 27.12 acceptance suite (`backend/test_postgres_task27_12_security_remediation.py`)**: Exercises explicit fail-closed rejections (`401`/`403`/`409`/`400`/`-32001`/`PermissionError`/`success is False`) across all 7 findings, plus positive owner/target-principal flows.
- **Modified test files (`git diff`)**: Inspected `test_device_intelligence.py`, `test_mcp_integration.py`, `test_postgres_task24d2_specialist_toolsets.py`, `test_postgres_task24d1_execution_context.py`, `test_postgres_gmail_hardening.py`, and untracked `test_postgres_task27_{1,2,3,6}_*.py`. **Zero tests were weakened, deleted, skipped, or modified to accept fabricated approval IDs**; modified tests replaced static tokens/dummy approval strings with challenge-based pairing and persisted `APPROVED` `AgenticRepository` records.
- **Historical test evidence**: Task 27.12 reported 40 passed, 0 failed against disposable DB `stage_v3_task27_12_test` (not re-executed in this read-only audit).

---

## 6. Remaining Risks & Unverified Runtime Dependencies

1. **Missing approval expiry (`expires_at`) and `proposed_payload` hash binding** in `agentic_approvals` / `verify_persisted_approval`.
2. **ADK planning-phase `requires_approval=False` state mutations** before `PolicyEngineService` runs.
3. **Unverified client-asserted `user_consent_granted` boolean** and in-memory-only pairing/revocation state in `device_bridge.py` (and no HTTP router wiring for `issue_pairing_challenge`/`confirm_pairing_challenge`).
4. **Legacy SQLite `venues.py` and `v3_venueview.py` layout endpoints** lacking venue publication/ownership filters, plus the `create_slot_atomic` post-lock `is_published` TOCTOU check.
5. **Cross-tenant `ucg_inspect_workspace`** fallback when `user_id` is omitted, and `v3_agentic.py` role gate blocking `performer`/`provider` delegated approval decisions over HTTP.
6. **External integrations** (live Gemini Runner, live Gmail OAuth, live macOS UCG daemon) remain unverified in runtime and require external configuration/credentials.

---

## 7. Workspace & Git Verification

- **Read-only compliance**: No application source, tests, migrations, configuration, or existing documentation files were modified. Only `docs/STAGE_V3_TASK_27_12_1_INDEPENDENT_SECURITY_VERIFICATION_REPORT.md` was created.
- **Root file `q`**: Preserved (`0` bytes, untracked).
- **`git diff --check`**: Exited `0` (no whitespace or patch issues).
- **`git status --short`**: Matches the pre-audit workspace state with only the new Task 27.12.1 report added.
