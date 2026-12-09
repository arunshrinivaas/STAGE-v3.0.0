# STAGE v3.0.0 — Task 27.12.7: Independent Security Closure Audit Report

**Audit Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Mode:** Strictly Read-Only Independent Adversarial Closure Audit of Task 27.12.6 (`docs/STAGE_V3_TASK_27_12_6_CRITICAL_HIGH_SECURITY_CLOSURE_REPORT.md`)

---

## 1. Overall Verdict

**Verdict: FAIL** *(2 of 7 findings `VERIFIED REMEDIATED`; 5 of 7 findings `PARTIALLY REMEDIATED`, with remaining HIGH/MEDIUM bypasses in `F-HIGH-03`, `F-HIGH-06`, and `F-HIGH-01`).*

Task 27.12.6 made substantial progress—`F-CRIT-01` and `F-HIGH-04` remain `VERIFIED REMEDIATED`, `verify_persisted_approval` now fails closed on missing resource keys, worker lease fencing (`locked_by` + `LeaseLostError`) is enforced on `transition_task`/`update_step`, `execute_booking_productivity_sync` checks explicit `device_id` ownership, `create_calendar_event` / `create_local_reminder` validate datetimes before consent consumption, and `_require_event_viewer_access` protects `GET /api/v3/venueview/events/{event_id}/viewer`.

However, independent source tracing across all production paths and alternate routes uncovered remaining **HIGH** and **MEDIUM** defects that prevent closing Task 27.12.6:

1. **HIGH (F-HIGH-03) — Pre-Authz Cross-User Idempotency Key Disclosure (`backend/app/services/booking_productivity.py:292-312`, `backend/app/ucg/security.py:364-401`):** `execute_booking_productivity_sync` calls `check_idempotency_key(idempotency_key)` *before* checking `device_id`, `user_devices` ownership, or `approval_token`, and `check_idempotency_key` queries `ucg_audit_ledger WHERE idempotency_key = ?` **without `user_id`**, returning another user's cached `BookingProductivityExecuteResponse`. Additionally, SQLite vs PostgreSQL `user_devices` split-brain causes revocation/pairing disagreement when PostgreSQL is enabled, and `verify_and_consume_approval_token` (`ucg/security.py:340-345`) lacks `AND is_used = 0` in SQL.
2. **HIGH (F-HIGH-06) — NULL `organiser_id` Bypass in `associate_layout_and_initialize_inventory` (`backend/app/services/pg_venueview_service.py:529-530`):** `if current_user.role != "admin" and ev.organiser_id and ev.organiser_id != current_user.id:` allows any authenticated user to associate a layout and read `get_event_inventory_summary` when `ev.organiser_id` is `None`. Additionally, `_require_event_viewer_access` (`pg_venueview_holds.py:190-193`) checks `events.status` without checking `opportunity_status in ("draft", "unpublished")` metadata in `event.description`.
3. **MEDIUM/HIGH (F-HIGH-01) — `NOW()` (`transaction_timestamp()`) & `self.repo.renew_lease` Fallback (`backend/app/services/pg_agentic_orchestrator.py:868-886`, `backend/app/repositories/agentic.py:457, 533, 674`):** When `hb_session` detects an expired lease (`renewed = False`), `_run_task_cycle_inner` falls through to `self.repo.renew_lease` on `exec_session` where PostgreSQL `NOW()` is frozen at transaction start, allowing an expired lease to be renewed until another worker overwrites `locked_by`.

**Acceptance Decision:** **Do NOT accept Task 27.12.6 as final closure.** Require one targeted follow-up pass to close the remaining HIGH/MEDIUM items above.

---

## 2. Git State & Root `q` Preservation

- **Branch:** `main` (unmodified during this audit).
- **Migration Head:** `20261209_0023_security_pairing_consent_and_approval_ttl.py` (no new or modified migrations in Task 27.12.6).
- **Root `q` Before & After:** `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (byte-for-byte intact).
- **`git diff --check`:** Exited `0`.
- **Read-Only Confirmation:** Zero source, test, migration, configuration, or pre-existing documentation files were modified; no databases were created, migrated, or modified.

---

## 3. Finding-by-Finding Results

| Finding | Area | Status | Highest Residual Severity | Key Evidence & Residual Gap |
|---|---|---|---|---|
| **F-CRIT-01** | UCG Auth & Device Ownership | **VERIFIED REMEDIATED** | **LOW** | `/api/ucg/tools/*` gated by `get_pg_current_user`; owner-preserving `ON CONFLICT ... WHERE user_id = EXCLUDED.user_id`; `__main__` fails closed without PG. |
| **F-HIGH-01** | Worker Lease Fencing | **PARTIALLY REMEDIATED** | **MEDIUM/HIGH** | `transition_task`/`update_step` fenced with `locked_by` + `LeaseLostError`, `dispatch_message` uses `begin_nested()`; **but** `self.repo.renew_lease` fallback uses `exec_session` `NOW()` (`transaction_timestamp()`). |
| **F-HIGH-02** | Approval Enforcement & Binding | **PARTIALLY REMEDIATED** | **MEDIUM** | `verify_persisted_approval` fails closed on missing `expected_resource_keys`; `transition_case` & `reschedule_booking_request` gated; **but** `submit_permission_case` burns approval on `MANUAL_ACTION_REQUIRED`, and `submit_booking_request(hold_provisional=True)` creates `PROVISIONAL_HOLD` without `approval_id`. |
| **F-HIGH-03** | Productivity Device Ownership | **PARTIALLY REMEDIATED** | **HIGH** | `execute_booking_productivity_sync` checks explicit `device_id` & `user_devices`; **but** `check_idempotency_key` runs pre-authz without `user_id` filter, SQLite/PG `user_devices` split-brain exists, and `verify_and_consume_approval_token` lacks `AND is_used = 0`. |
| **F-HIGH-04** | Planning-Safe Tool Restrictions | **VERIFIED REMEDIATED** | **NONE** | Triple-layer `planning_only=True` enforcement (`orchestrator.py`, `build_adk_function_tools`, `execute_specialist_tool`); zero regressions. |
| **F-HIGH-05** | Consent & Datetime Validation | **PARTIALLY REMEDIATED** | **LOW/MEDIUM** | Datetime UTC normalization, `end_utc <= start_utc`, ISO-8601 reminder validation, and pre-consent datetime/URL checks enforced; **but** text fields are `_strip_crlf`-sanitized post-consent and `\x00`/`\u2028`/`\u2029` remain unstripped in `_strip_crlf`. |
| **F-HIGH-06** | Private Event Visibility | **PARTIALLY REMEDIATED** | **HIGH** | `_require_event_viewer_access` protects `/viewer` and `/holds`; **but** `associate_layout_and_initialize_inventory` (`pg_venueview_service.py:529`) bypasses ownership when `ev.organiser_id is None`, and `_require_event_viewer_access` omits `opportunity_status` (`draft`/`unpublished`) metadata check. |

---

## 4. Detailed Evidence & Attack Paths

### 4.1 F-CRIT-01 — `VERIFIED REMEDIATED`
- `backend/app/routers/ucg.py:334-387`: `GET /tools/status`, `POST /tools/search`, `POST /tools/read` enforce `Depends(get_pg_current_user)` and pass `user_id=current_user.id`.
- `backend/app/repositories/mcp_bridge.py:41-253`: `create_challenge` rejects cross-user `device_id` (`409`); `consume_challenge_and_issue_device` enforces `ON CONFLICT (device_id) DO UPDATE ... WHERE mcp_bridge_paired_devices.user_id = EXCLUDED.user_id RETURNING`.
- `backend/app/mcp_server/device_bridge.py:972-980`: `__main__` fails closed if PG is unavailable or `STAGE_ALLOW_IN_MEMORY_BRIDGE != "1"`.

### 4.2 F-HIGH-01 — `PARTIALLY REMEDIATED`
- **Verified:** `agentic.py:392-470, 512-580, 660-718`, `pg_agentic_orchestrator.py:768-791, 2248-2277`, `pg_comms_engine.py:1337-1360`.
- **Statically Verified Attack Scenario (Expired Lease Renewal Fallback):**
  1. `PgAgenticWorker.process_once` starts `exec_session` at `t=0` and runs a step that stalls past `lease_expires_at` (`t=45s`).
  2. At `t=50s`, `hb_session` (`pg_agentic_orchestrator.py:871-879`) sees `lease_expires_at <= NOW()` and returns `renewed = False`.
  3. Execution falls through to `self.repo.renew_lease` (`lines 880-883`) on `exec_session`, where PostgreSQL `NOW()` (`transaction_timestamp()`) is still `t=0 < lease_expires_at`, renewing the expired lease until another worker reclaims `locked_by`.

### 4.3 F-HIGH-02 — `PARTIALLY REMEDIATED`
- **Verified:** `pg_tools_base.py:230-241` fails closed (`403`) on missing `expected_resource_keys`; `pg_civic_permission_service.py:436-466` gates `transition_case -> SUBMITTED`; `pg_provider_ops_service.py:113-166, 384-489` gates `block_or_reserve_slot` (aligned to `"pg_manage_venue_availability_block"`) and `reschedule_booking_request`.
- **Statically Verified Residual Gaps:**
  1. `submit_permission_case` (`pg_civic_permission_service.py:753-795`) consumes the approval inside `begin_nested()` and then calls `provider.submit(req)`, which catches exceptions (`civic_submission_channels.py:161-174, 285-292`) and returns `MANUAL_ACTION_REQUIRED` without raising—committing approval consumption when no submission occurred.
  2. `submit_booking_request(hold_provisional=True)` (`pg_provider_ops_service.py:295-307`, reachable via `POST /api/v3/provider-ops/venues/{venue_id}/booking-requests` and `pg_prepare_venue_booking_proposal`) creates `PROVISIONAL_HOLD` slots without `approval_id`.
  3. `autonomy_policy_json` flags (`auto_confirm_routine_bookings`, `auto_submit_predefined_model2`) skip `verify_persisted_approval` when enabled by the owner.

### 4.4 F-HIGH-03 — `PARTIALLY REMEDIATED`
- **Verified:** `booking_productivity.py:315-357` requires explicit `device_id`, verifies SQLite `user_devices`, calls `ucg_gateway.resolve_explicit_device_for_user`, and binds `verify_and_consume_approval_token` to `conn_entry.device_id`.
- **Statically Verified Residual Gaps:**
  1. **Pre-Authz Cross-User Idempotency Key Disclosure (HIGH):** `booking_productivity.py:292-312` runs `check_idempotency_key` before any ownership/token check, and `ucg/security.py:364-401` queries `ucg_audit_ledger WHERE idempotency_key = ?` without `user_id`, returning another user's cached `BookingProductivityExecuteResponse`.
  2. **Split-Brain SQLite vs PostgreSQL `user_devices` (HIGH/MEDIUM):** `ucg.py` WebSocket and pairing use PG `user_devices` when PG is configured, while `execute_booking_productivity_sync` and `verify_device_permission` hardcode SQLite `get_db()`, causing revocation/pairing disagreement.
  3. **TOCTOU Token Race (MEDIUM):** `verify_and_consume_approval_token` (`ucg/security.py:340-345`) lacks `AND is_used = 0` in SQL `UPDATE`.

### 4.5 F-HIGH-04 — `VERIFIED REMEDIATED`
- `pg_tools_base.py:127-147, 319-331, 466-470` and `orchestrator.py:74, 91-130` enforce triple-layer `planning_only=True` isolation with zero regressions.

### 4.6 F-HIGH-05 — `PARTIALLY REMEDIATED`
- **Verified:** `device_bridge.py:630-666, 732-751, 822-831` normalize datetimes deterministically to UTC, reject `end_utc <= start_utc` (`422`), validate reminder ISO-8601 (`422`), and validate datetimes and `share_pass` URLs before consent consumption.
- **Residual Gaps (LOW/MEDIUM):** Text fields (`title`, `location`, `description`, `note`, `venue_name`, `address`, `city`) are sanitized via `_strip_crlf` after consent consumption rather than rejected pre-consent, and `_strip_crlf` (`device_bridge.py:80-81`) does not strip `\x00`, `\u2028`, or `\u2029`.

### 4.7 F-HIGH-06 — `PARTIALLY REMEDIATED`
- **Verified:** `pg_venueview_holds.py:178-213, 224, 402, 567` (`_require_event_viewer_access` on `/viewer`, `/holds`, `/holds/my`), `v3_venueview.py:241-300, 502`, and `pg_venueview_service.py:55-62` (`provider_id is None` fixed).
- **Statically Verified Residual Gaps:**
  1. **NULL `organiser_id` Bypass (HIGH):** `associate_layout_and_initialize_inventory` (`pg_venueview_service.py:529-530`) checks `if current_user.role != "admin" and ev.organiser_id and ev.organiser_id != current_user.id:`, allowing any authenticated user to associate a layout and view `get_event_inventory_summary` when `ev.organiser_id is None`.
  2. **Unchecked `opportunity_status` Metadata (MEDIUM):** `_require_event_viewer_access` (`pg_venueview_holds.py:190-193`) treats `events.status == "scheduled"` as public without checking `opportunity_status in ("draft", "unpublished")` in `event.description` (unlike `pg_discovery.py:242-243, 260-261`).

---

## 5. Test Integrity Findings

| Test File | Classification | Assessment |
|---|---|---|
| `test_postgres_task27_12_6_security_closure.py` (5 tests) | **Newly added** | Exercises real HTTP (`httpx.ASGITransport`) and PostgreSQL/SQLite boundaries; `ucg_gateway.dispatch` mocked only to avoid live WebSocket daemon; no weakened assertions. *(Note: `test_f_high_06` tests `cancelled` + `unpublished` venue combined, not `scheduled` + `opportunity_status="draft"` or `/associate-layout`.)* |
| `test_postgres_task27_1_civic_lifecycle.py` | **Not independently verifiable** *(untracked in git)* | Current code uses realistic `proposed_payload={"case_id": case.id}` and asserts 403/409/400 rejections; no weakened assertions observed. |
| `test_postgres_task27_2_provider_ops.py` | **Not independently verifiable** *(untracked in git)* | Current code uses realistic `proposed_payload={"booking_request_id": breq.id}` and asserts 403/409 rejections; no weakened assertions observed. |
| `test_postgres_task27_3_performer_ops.py` | **Not independently verifiable** *(untracked in git)* | Current code uses realistic `proposed_payload={"workflow_id": wf.id}` and asserts 403/409 rejections; no weakened assertions observed. |

---

## 6. Runtime Limitations

- No tests were executed during this read-only audit; runtime pass counts (`45 passed, 0 failed, 0 skipped` reported in Task 27.12.6) are cited from Task 27.12.6 logs rather than re-executed against a new database.
- Live Gemini ADK, live Gmail OAuth, live civic portals, and live macOS daemon WebSocket sessions remain unverified at runtime.
