# STAGE v3.0.0 — Task 27.12.5: Independent Security Verification Report

**Audit Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Mode:** Strictly Read-Only Independent Adversarial Verification of Task 27.12.4 (`docs/STAGE_V3_TASK_27_12_4_RESIDUAL_SECURITY_REMEDIATION_REPORT.md`)

---

## 1. Executive Verdict

**Overall Verdict: FAIL** *(2 of 7 findings `VERIFIED REMEDIATED`; 5 of 7 findings `PARTIALLY REMEDIATED`, with 1 CRITICAL and 3 HIGH exploitable bypasses remaining).*

Task 27.12.4 closed several major gaps—including `/api/ucg/tools/*` authentication, owner-preserving `mcp_bridge_paired_devices` conflict handling, removal of `get_first_active_device_for_user`, removal of `pg_discover_verified_contacts` from `PLANNING_SAFE_READ_ONLY_TOOLS`, and `v3_venueview.py` `/layouts/{layout_id}/capacity` & `provider_id=None` fixes. However, independent adversarial tracing of all production execution paths identified **remaining CRITICAL and HIGH vulnerabilities**:

1. **CRITICAL (F-HIGH-03) — Cross-Tenant Device Dispatch Bypass in `execute_booking_productivity_sync` (`backend/app/services/booking_productivity.py:315-388`, `backend/app/routers/ucg.py:416-429`):** `POST /api/ucg/productivity/execute` passes caller-supplied `payload.device_id` directly to `execute_booking_productivity_sync`, which consumes `approval_token` without `device_id` binding (`verify_and_consume_approval_token(approval_token, user_id=user_id)`), sets `target_device_id = device_id or token_record.get("device_id")`, and **never checks that `target_device_id` belongs to `user_id`** before dispatching `calendar`/`reminders`/`notes` mutations via `ucg_gateway.dispatch`.
2. **HIGH (F-HIGH-02) — Cross-Resource Approval Replay (`backend/app/agents/pg_tools_base.py:230-236`):** `verify_persisted_approval` only checks `expected_resource_keys` when `res_key in payload`. An `APPROVED` approval created with `proposed_payload=None` or omitting `booking_request_id`/`case_id`/`workflow_id`/`venue_id` can be replayed across any resource of that type. Additionally, `transition_case` -> `SUBMITTED` (`pg_civic_permission_service.py:436-446`) and `reschedule_booking_request` (`pg_provider_ops_service.py:449-498`) mutate consequential state without `verify_persisted_approval`, and `block_or_reserve_slot` (`pg_provider_ops_service.py:139`) checks `"pg_block_or_reserve_venue_slot"` instead of the actual tool name `"pg_manage_venue_availability_block"`.
3. **HIGH (F-HIGH-06) — Unauthenticated Unpublished Venue & Draft Event Exposure (`backend/app/routers/v3_venueview.py:792-828`, `backend/app/services/pg_venueview_holds.py:178-522`):** `GET /api/v3/venueview/events/{event_id}/viewer` uses `Depends(get_pg_optional_user)` and returns venue metadata (`name`, `city`, `address`) and layout/seat data without checking `event.status` or `stage_venues.is_published` / `status == 'published'`.
4. **HIGH (F-HIGH-01) — Worker Lease Fencing & Uncommitted Renewals (`backend/app/services/pg_agentic_orchestrator.py:2212-2231`, `backend/app/repositories/agentic.py:507-562, 642-687`):** `renew_lease` inside `PgAgenticWorker.process_once` is not committed until the end of the cycle, and `update_step`/`transition_task` do not predicate on `locked_by = :worker_id`, allowing concurrent step execution if a step exceeds `lease_seconds`.

---

## 2. Scope & Read-Only Confirmation

- **Strict Read-Only:** Zero source files, tests, migrations, configuration files, or pre-existing documentation files were modified.
- **No Database or Service Side Effects:** No migrations were run, no persistent or disposable databases were modified, no services were started/stopped/restarted, and no live Gemini, Gmail, or MCP calls were executed.
- **Only Created File:** `docs/STAGE_V3_TASK_27_12_5_INDEPENDENT_SECURITY_VERIFICATION_REPORT.md`.

---

## 3. Test Integrity Analysis

- **Modified/New Test Files Inspected:**
  - `backend/test_postgres_task27_12_2_residual_security.py` (untracked `??`): In `test_f_high_03_ucg_cross_tenant_device_isolation` (`lines 67-98`), Task 27.12.4 **strengthened** the assertion at line 91 so omitting `device_id` (`inspect_local_device(user_id="usr-a")`) must raise `PermissionError` instead of returning `connected=False`, and explicitly verified `active_connections_count == 0` when querying an offline device. No assertions were weakened or removed.
  - `backend/test_postgres_task27_12_4_complete_remediation.py` (untracked `??`, 8 tests at `lines 110-578`): Exercises real FastAPI HTTP routes via `httpx.ASGITransport(app=main_app)` and `httpx.ASGITransport(app=device_bridge.companion_app)` plus PostgreSQL services/repositories. `main_app.dependency_overrides` is used strictly for `get_pg_current_user` and `get_pg_db_required` (cleared in `finally:`), while unauthenticated `401` tests run without overrides. `monkeypatch` is used only for in-memory `ucg_gateway._devices` and capturing `worker_id` in `orch.run_task_cycle`.
- **Reported Test Counts Overlap:** The Task 27.12.4 report cites `34 passed, 6 skipped` (9-suite run) and `16 passed` (3-security-suite run with `LIVE_POSTGRES_TEST_URL`). These are **not** 50 unique tests: the 16 tests in the second run include the 14 non-skipped tests from the first run's 3 security suites plus the 2 `LIVE_POSTGRES_TEST_URL` tests that were skipped in the first run.
- **Coverage Blind Spot:** `test_postgres_task27_12_4_complete_remediation.py` did not test `POST /api/ucg/productivity/execute` (`execute_booking_productivity_sync`), `GET /api/v3/venueview/events/{event_id}/viewer`, or cross-resource replay with `proposed_payload=None`.

---

## 4. Six Skipped Tests Analysis

*(Note: Task 27.12.4 report line 90 inaccurately attributed skips to `test_mcp_integration.py`. `test_mcp_integration.py` has **0** skipped tests.)*

All 6 skipped tests in the 9-suite run are pre-existing opt-in `LIVE_POSTGRES_TEST_URL` skips:

| # | File & Line | Test Name | Skip Reason | Pre-existing? | Needed for 7 Findings? |
|---|---|---|---|---|---|
| 1 | `test_postgres_task27_12_2_residual_security.py:251` | `test_task27_12_2_postgres_residual_security_hardening` | `"LIVE_POSTGRES_TEST_URL not set"` | Yes | Yes (executed in 2nd run: `16 passed`) |
| 2 | `test_postgres_task27_12_security_remediation.py:269` | `test_f_high_01_02_03_04_06_postgres_security_remediation` | `"LIVE_POSTGRES_TEST_URL not set"` | Yes | Yes (executed in 2nd run: `16 passed`) |
| 3 | `test_postgres_task24d2_specialist_toolsets.py:74` | `test_all_five_postgres_specialist_toolsets_and_security_boundaries` | `"Set LIVE_POSTGRES_TEST_URL..."` | Yes | Indirect (specialist toolset baseline) |
| 4 | `test_postgres_task27_2_provider_ops.py:64` | `test_task27_2_provider_ops_end_to_end` | `"Set LIVE_POSTGRES_TEST_URL..."` | Yes | Indirect (Task 27.2 feature regression) |
| 5 | `test_postgres_task27_3_performer_ops.py:75` | `test_task27_3_performer_ops_end_to_end` | `"Set LIVE_POSTGRES_TEST_URL..."` | Yes | Indirect (Task 27.3 feature regression) |
| 6 | `test_postgres_task27_1_civic_lifecycle.py:69` | `test_task27_1_authority_registry_assessment_docs_and_channels` | `"Set LIVE_POSTGRES_TEST_URL..."` | Yes | Indirect (Task 27.1 feature regression) |

---

## 5. Findings Table

| Finding | Area | Independent Result | Highest Residual Severity | Summary |
|---|---|---|---|---|
| **F-CRIT-01** | UCG Auth & Device Ownership | **VERIFIED REMEDIATED** | **LOW** *(ASGI launch note)* | `/api/ucg/tools/*` authenticated via `get_pg_current_user`; owner-preserving `ON CONFLICT ... WHERE user_id = EXCLUDED.user_id RETURNING` prevents takeover; `__main__` fails closed without PG. |
| **F-HIGH-01** | Comms Approvals & Worker Leases | **PARTIALLY REMEDIATED** | **HIGH** *(lease fencing)* | `dispatch_message` enforces `verify_persisted_approval` + `consume_approval`; however, `renew_lease` is uncommitted during `process_once` and `update_step`/`transition_task` lack `locked_by` fencing. |
| **F-HIGH-02** | Approval Binding Across Services | **PARTIALLY REMEDIATED** | **CRITICAL / HIGH** | `expected_resource_keys` bypassed when `proposed_payload` omits key; `transition_case` & `reschedule_booking_request` un-gated; `AUTO_ALLOW` / `autonomy_policy_json` bypasses; `block_or_reserve_slot` tool-name mismatch. |
| **F-HIGH-03** | Explicit Device Resolution | **PARTIALLY REMEDIATED** | **CRITICAL** | `get_first_active_device_for_user` removed, **but** `execute_booking_productivity_sync` (`booking_productivity.py:315-388`) dispatches to arbitrary `device_id` without checking `user_id` ownership. |
| **F-HIGH-04** | Planning-Time Read-Only Guarantee | **VERIFIED REMEDIATED** | **LOW** *(ChromaDB disk init)* | `pg_discover_verified_contacts` removed from `PLANNING_SAFE_READ_ONLY_TOOLS` and blocked in `create_stage_orchestrator(..., planning_only=True)` + `execute_specialist_tool`. |
| **F-HIGH-05** | MCP Consent, Delegation & Calendar | **PARTIALLY REMEDIATED** | **MEDIUM** | Consent & `delegation.resource_id` enforced; however, `create_calendar_event` compares naive/aware datetimes before UTC normalization (500 `TypeError`) and consumes consent before date validation; `create_local_reminder` skips ISO-8601 validation. |
| **F-HIGH-06** | Venue Visibility & Booking Integrity | **PARTIALLY REMEDIATED** | **HIGH** | `/layouts/{id}/capacity`, `/inventory`, `_require_venue_owner`, and `submit_booking_request` `404` masking are closed; **however**, `GET /api/v3/venueview/events/{event_id}/viewer` (`v3_venueview.py:792-799`) leaks unpublished venue & draft event data unauthenticated. |

---

## 6. Detailed Attack-Path Analysis

### 6.1 F-CRIT-01 — `VERIFIED REMEDIATED`
1. **Paths & Lines:** `backend/app/routers/ucg.py:334-387` (`get_tool_status`, `execute_tool_search`, `execute_tool_read`), `backend/app/repositories/mcp_bridge.py:41-83, 124-253`, `backend/app/mcp_server/device_bridge.py:538-604, 949-962`.
2. **Execution Path:** `/api/ucg/tools/*` -> `Depends(get_pg_current_user)` -> `local_status/search/read(user_id=current_user.id)`. Bridge pairing -> `McpBridgeRepository.create_challenge` (409 if `device_id` owned by another user) -> `confirm_challenge` -> `consume_challenge_and_issue_device` (`ON CONFLICT (device_id) DO UPDATE ... WHERE mcp_bridge_paired_devices.user_id = EXCLUDED.user_id RETURNING`).
3. **Attack Scenario (Blocked):** Concurrent User B registration of User A's `device_id` fails `WHERE mcp_bridge_paired_devices.user_id = EXCLUDED.user_id`, returning `None` and raising HTTP `409`.
4. **Tests:** `test_f_crit_01_http_ucg_tools_require_auth_and_device_ownership`, `test_f_crit_01_cross_user_device_id_conflict_rejected` (`test_postgres_task27_12_4_complete_remediation.py`).
5. **Residual Limitation:** Direct ASGI launch (`uvicorn app.mcp_server.device_bridge:companion_app`) bypasses `__main__`'s `SystemExit` PG guard, though `/pair` and `/tools/*` still fail closed (`401`).

### 6.2 F-HIGH-01 — `PARTIALLY REMEDIATED`
1. **Paths & Lines:** `backend/app/services/pg_comms_engine.py:1181-1362` (`dispatch_message`), `backend/app/services/pg_agentic_orchestrator.py:772-870, 1989-2002, 2108-2119, 2212-2231`, `backend/app/repositories/agentic.py:388-483, 507-562, 642-687`, `backend/app/services/pg_delegation_service.py:53-162`.
2. **Attack Scenarios:**
   - **Lease Fencing Gap (HIGH):** In `PgAgenticWorker.process_once`, `renew_lease` runs in `exec_session` and is not committed until line `2231`; `update_step` and `transition_task` do not predicate on `locked_by = :worker_id`. If a step exceeds `lease_seconds` (45s), a second worker can reclaim the lease and execute concurrently.
   - **Lock-Before-Consume & Policy Downgrade (MEDIUM):** `acquire_sending_lock` (`pg_comms_engine.py:1335`) mutates `status='SENDING'` and `dispatch_attempts` before `consume_approval` (`1349`). Also, a draft created with an unrestricted `CommsDraftRequest.actionCategory` (e.g. `external_communication`) while `REQUIRE_APPROVAL` is active can be dispatched without approval if the user later changes their policy to `AUTO_ALLOW`.
3. **Tests:** `test_f_high_01_comms_dispatch_rejects_expired_and_consumed_approval`, `test_f_high_01_delegation_self_approval_and_lease_propagation`.

### 6.3 F-HIGH-02 — `PARTIALLY REMEDIATED`
1. **Paths & Lines:** `backend/app/agents/pg_tools_base.py:151-254, 383-443`, `backend/app/services/pg_performer_ops_service.py:330-407`, `backend/app/services/pg_civic_permission_service.py:436-446, 702-800`, `backend/app/services/pg_provider_ops_service.py:113-165, 345-498`.
2. **Attack Scenarios:**
   - **Cross-Resource Replay (CRITICAL/HIGH):** `verify_persisted_approval` (`pg_tools_base.py:230-236`) checks `if res_key in payload`. An `APPROVED` approval with `proposed_payload=None` or omitting `booking_request_id`/`case_id`/`workflow_id`/`venue_id` passes and can authorize any resource owned by that user.
   - **Alternate Un-gated Mutation Routes (HIGH):** `POST /api/v3/agentic/civic-cases/{case_id}/transition` (`transition_case` at `pg_civic_permission_service.py:436-446`) only checks `bool(approval_evidence.get("approval_id"))`; `POST /api/v3/provider-ops/booking-requests/{id}/reschedule` (`pg_provider_ops_service.py:449-498`) creates `CONFIRMED_BOOKING` slots without approval; `submit_permission_case` can be bypassed if `application_submission` policy is set to `AUTO_ALLOW`.
   - **Tool-Name Mismatch (MEDIUM):** `block_or_reserve_slot` (`pg_provider_ops_service.py:139`) passes `expected_tool_name="pg_block_or_reserve_venue_slot"`, whereas the specialist tool is `"pg_manage_venue_availability_block"` (`provider_ops/pg_tools.py:323`).
   - **Savepoint Gap on Direct Services:** `execute_specialist_tool` uses `session.begin_nested()`, but direct service calls do not; `submit_permission_case` consumes approval before `OfficialEmailSubmissionChannel.submit()` catches exceptions and returns `MANUAL_ACTION_REQUIRED`.
3. **Tests:** `test_f_high_02_cross_action_approval_replay_and_savepoint_rollback`.

### 6.4 F-HIGH-03 — `PARTIALLY REMEDIATED`
1. **Paths & Lines:** `backend/app/ucg/gateway.py:213-236`, `backend/app/ucg/compact_tools.py:16-77`, `backend/app/services/booking_productivity.py:118-145, 315-388`, `backend/app/routers/ucg.py:416-429`, `backend/app/services/pg_scheduling_engine.py:313-349`, `backend/app/services/pg_journey_coordinator.py:119-206`.
2. **Attack Scenario (CRITICAL):**
   - Attacker previews a booking productivity sync for their own booking/device via `/api/ucg/productivity/preview` to obtain an `approval_token`.
   - Attacker calls `POST /api/ucg/productivity/execute` (`ucg.py:416-429`) supplying a victim's connected `device_id`.
   - `execute_booking_productivity_sync` (`booking_productivity.py:315`) calls `verify_and_consume_approval_token(approval_token, user_id=user_id)` without `device_id`, sets `target_device_id = device_id or token_record.get("device_id")` (`line 322`), and **never verifies that `target_device_id` belongs to `user_id`**, dispatching `calendar`/`reminders`/`notes` mutations to the victim's device (`line 359` only checks `device_adapter_permissions` by `device_id`).
3. **Tests:** `test_f_high_03_ucg_cross_tenant_device_isolation`, `test_f_high_03_04_no_first_device_fallback_and_planning_read_only` (neither tests `execute_booking_productivity_sync`).

### 6.5 F-HIGH-04 — `VERIFIED REMEDIATED`
1. **Paths & Lines:** `backend/app/agents/pg_tools_base.py:127-147, 314-326`, `backend/app/agents/orchestrator.py:68-137`.
2. **Execution Path:** `create_stage_orchestrator(..., planning_only=True)` disables `mcp_toolset`, binds `planning_only=True` into `TrustedToolContext`, and restricts all sub-agents to `PLANNING_SAFE_READ_ONLY_TOOLS` (which no longer includes `pg_discover_verified_contacts`).
3. **Notes:** 13 active tools are pure DB `SELECT` / pure math; `pg_search_civic_guidance` may lazily initialize local `backend/data/chroma_db` on disk if empty (no PostgreSQL writes); 3 names in the allowlist are non-existent phantom names (fail-closed).

### 6.6 F-HIGH-05 — `PARTIALLY REMEDIATED`
1. **Paths & Lines:** `backend/app/mcp_server/device_bridge.py:474-478, 623-748, 804-813, 833-925`.
2. **Findings:** Both HTTP and stdio dispatch through `_enforce_tool_consent_and_principal` and server-persisted `mcp_bridge_consents`. However:
   - `create_calendar_event` (`658`) compares `end_dt < start_dt` before UTC normalization (`664-665`), raising `TypeError` (500) on mixed tz-aware/naive inputs, and consumes single-use consent (`640-647`) before validating date/range (`649-659`).
   - `create_local_reminder` (`713-748`) does not validate `target_datetime_iso` format or reject `\x00`.
   - `create_calendar_event`, `create_local_reminder`, and `open_maps_navigation` pass `resource_id=None`, so any `delegation.resource_id` fails closed (`403`) while consent records skip the explicit `resource_id` check (still digest-bound).

### 6.7 F-HIGH-06 — `PARTIALLY REMEDIATED`
1. **Paths & Lines:** `backend/app/routers/v3_venueview.py:241-300, 492-540, 792-828`, `backend/app/services/pg_venueview_service.py:55-76, 623-653`, `backend/app/services/pg_venueview_holds.py:178-522`, `backend/app/services/pg_provider_ops_service.py:113-498`, `backend/app/repositories/provider_operations.py:401-511`.
2. **Attack Scenario (HIGH):** An unauthenticated caller invokes `GET /api/v3/venueview/events/{event_id}/viewer` (`v3_venueview.py:792-799`, `Depends(get_pg_optional_user)`). `VenueViewHoldService.get_event_viewer_data` (`pg_venueview_holds.py:178-348`) never checks `event.status` or `stage_venues.is_published` / `status == 'published'`, exposing private venue metadata (`name`, `city`, `address`) and full layout/seat inventory for draft/cancelled events and unpublished venues. (`create_event_seat_hold` and `list_my_event_holds` at `v3_venueview.py:802-828` also omit venue publication checks.)
3. **Verified Closed:** `list_venue_layouts`, `get_published_layout`, `get_layout_detail`, `get_layout_capacity`, `get_event_inventory_summary`, `_require_venue_owner` (`provider_id=None`), `submit_booking_request` (`404` masking), and `create_slot_atomic` (`FOR UPDATE`).

---

## 7. Cross-Cutting Issues

- **SQLite Legacy Coexistence:** `booking_productivity.py` operates against SQLite (`user_devices`, `bookings`) while `/api/ucg/*` mixes PostgreSQL (`get_pg_current_user`) and SQLite device records, creating an authorization gap when `execute_booking_productivity_sync` trusts `device_id` without checking ownership in either store.
- **Unrestricted `actionCategory` & Policy Downgrades:** User-editable `AUTO_ALLOW` policies and `autonomy_policy_json` flags allow callers to downgrade consequential actions unless enforced as mandatory at the service boundary.

---

## 8. Test Evidence & Limitations

- No tests were executed during this read-only verification; test conclusions are based on direct inspection of `backend/test_postgres_task27_12_4_complete_remediation.py`, `backend/test_postgres_task27_12_2_residual_security.py`, `backend/test_mcp_integration.py`, and Task 27.12.4 test logs.
- Live Gemini ADK, live Gmail OAuth, live civic portal submissions, and live macOS WebSocket daemon sessions remain unverified in runtime.

---

## 9. Git & Workspace Preservation Confirmation

- Read-only audit: no source, test, migration, configuration, or pre-existing documentation files were modified.
- Root file `q` (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`) remains intact.

---

## 10. Explicit Recommendation

**Do NOT close Task 27.12 security remediation.** Require a targeted **Task 27.12.6** remediation pass to close the remaining CRITICAL/HIGH bypasses:
1. Enforce `device_id` ownership (`ucg_gateway.resolve_explicit_device_for_user` + `user_devices` check + `verify_and_consume_approval_token(..., device_id=target_device_id)`) in `execute_booking_productivity_sync` (`booking_productivity.py:315-388`).
2. Require `expected_resource_keys` to be **present** in `proposed_payload` (fail closed when omitted) in `verify_persisted_approval` (`pg_tools_base.py:230-236`), gate `transition_case` -> `SUBMITTED` and `reschedule_booking_request` with `verify_persisted_approval`, and align `block_or_reserve_slot`'s `expected_tool_name` with `"pg_manage_venue_availability_block"`.
3. Enforce `event.status` and `stage_venues.is_published` / `status == 'published'` visibility checks in `VenueViewHoldService.get_event_viewer_data`, `create_hold`, and `list_user_holds` (`pg_venueview_holds.py:178-522`).
4. Add `locked_by = :worker_id` fencing to `update_step` / `transition_task` (`agentic.py`) and commit `renew_lease` in `PgAgenticWorker.process_once`.
5. Fix `create_calendar_event` UTC normalization before `end_dt < start_dt` (and validate before consuming consent) plus `create_local_reminder` ISO-8601 validation (`device_bridge.py`).
