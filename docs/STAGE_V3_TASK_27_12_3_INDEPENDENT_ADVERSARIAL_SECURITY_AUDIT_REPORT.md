# STAGE v3.0.0 — Task 27.12.3: Independent Adversarial Security Audit Report

**Audit Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Scope:** Strictly read-only adversarial verification of Task 27.12.2 (`docs/STAGE_V3_TASK_27_12_2_RESIDUAL_SECURITY_REMEDIATION_REPORT.md`) against all findings from Tasks 27.11, 27.12, and 27.12.1 (`F-CRIT-01`, `F-HIGH-01` through `F-HIGH-06`), Migration `0023`, cross-cutting security invariants, and test quality.

---

## 1. Executive Verdict

**Overall Verdict: FAIL** *(0 of 7 findings fully remediated; all 7 remain `PARTIALLY REMEDIATED` with verified CRITICAL/HIGH/MEDIUM residual bypasses).*

While Task 27.12.2 introduced genuine improvements—including PostgreSQL-backed pairing challenges and device credentials (`mcp_bridge.py`), server-side consent persistence (`mcp_bridge_consents`), `FOR UPDATE SKIP LOCKED` task claiming, atomic `_consumed` approval updates, and `create_slot_atomic` `FOR UPDATE` venue locking—independent code tracing uncovered **new and residual HIGH/CRITICAL security gaps** across all seven findings:

1. **`AutonomousCommsService.dispatch_message` (`pg_comms_engine.py:1271-1274`)** does **not** check `appr.expires_at` or `_consumed`, and never consumes the approval—allowing expired or previously consumed approvals to dispatch emails.
2. **`GET /api/ucg/tools/status`, `POST /api/ucg/tools/search`, and `POST /api/ucg/tools/read` (`ucg.py:334-367`)** have **no authentication dependency** (`get_pg_current_user` is absent).
3. **`GET /api/v3/venueview/layouts/{layout_id}/capacity` (`v3_venueview.py:483-490`)** lacks `_require_venue_view_access`, allowing any authenticated user to enumerate capacity and section details of **unpublished venues and `DRAFT` layouts**.
4. **Cross-Action Approval Replay (`pg_performer_ops_service.py:361-366`, `pg_civic_permission_service.py:734-739`, `pg_provider_ops_service.py:129-135, 382-387`)**: None of the four direct service methods pass `expected_task_id`, `expected_step_id`, `expected_tool_name`, or `expected_payload` to `verify_persisted_approval`, allowing an `APPROVED` approval from any unrelated action to be replayed across endpoints.
5. **`pg_discover_verified_contacts` in `PLANNING_SAFE_READ_ONLY_TOOLS` (`pg_tools_base.py:145`)**: Despite being allowlisted for `planning_only=True`, its handler invokes `AutonomousCommsService.discover_verified_contacts`, which executes **database writes** (`create_contact` at `pg_comms_engine.py:852, 869`).
6. **`decide_approval` Lease Propagation Bug (`pg_agentic_orchestrator.py:2095-2105`)**: Acquires a task lease for `lease_worker`, then invokes `run_task_cycle` **without** `worker_id=lease_worker`, disabling `renew_lease` and allowing concurrent `PgAgenticWorker` execution if a cycle exceeds 60s.
7. **Arbitrary First-Device Fallback (`get_first_active_device_for_user`)**: Still defined in `ucg/gateway.py:218-221` and actively called in 4 production modules (`ucg/compact_tools.py:31`, `booking_productivity.py:122`, `pg_scheduling_engine.py:334,448`, `pg_journey_coordinator.py:120,173`).

---

## 2. Scope & Read-Only Confirmation

- **Strict Read-Only Compliance:** Zero source files, test files, Alembic migrations, configuration files, or pre-existing documentation files were modified.
- **Database & Services:** No databases were created, migrated, modified, or dropped; no services were started, stopped, or restarted; no live Gemini, Gmail, or MCP device calls were executed.
- **Git & Root `q` Preservation:** `git diff --check` exited `0`, no files were staged/committed/reset, and root file `q` (`0` bytes) remains untouched.

---

## 3. Finding-by-Finding Verdict Table

| Finding | Area | Task 27.12.1 Verdict | Task 27.12.3 Verdict | Highest Residual Severity | Key Residual Gap(s) |
|---|---|---|---|---|---|
| **F-CRIT-01** | MCP Pairing & Bridge Credentials | VERIFIED REMEDIATED *(wiring gap)* | **PARTIALLY REMEDIATED** | **HIGH** *(ucg.py)* / **MEDIUM** *(PK)* | Global `device_id` PK collision (`ON CONFLICT (device_id) DO UPDATE SET user_id = ...`); unauthenticated `/api/ucg/tools/*`; standalone `device_bridge.py` omits `init_postgres_engine()`. |
| **F-HIGH-01** | Approval Authz, Expiry & Task Leasing | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **CRITICAL** *(comms expiry)* / **HIGH** *(lease)* | `dispatch_message` skips `expires_at` & `_consumed`; `decide_approval` omits `worker_id` in `run_task_cycle`; self-delegation & admin self-approval allowed. |
| **F-HIGH-02** | Approval Payload Binding & Atomicity | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **HIGH** | Cross-action approval replay across all 4 service methods (`expected_*` = `None`); `slots` REST route omits `approval_id`; consume-before-mutate without rollback on failure. |
| **F-HIGH-03** | UCG Cross-Tenant Device Isolation | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **HIGH** | `get_first_active_device_for_user` still active in `compact_tools.py`, `booking_productivity.py`, `pg_scheduling_engine.py`, `pg_journey_coordinator.py`; `len(ucg_gateway._devices)` leaks count. |
| **F-HIGH-04** | ADK Planning-Time Isolation | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **HIGH** | `pg_discover_verified_contacts` is in `PLANNING_SAFE_READ_ONLY_TOOLS` (`pg_tools_base.py:145`) but executes DB `create_contact` writes (`pg_comms_engine.py:852, 869`). |
| **F-HIGH-05** | MCP HTTP/stdio Sensitive Ops & Consent | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **HIGH** *(ucg.py)* / **MEDIUM** *(ICS)* | Unauthenticated `/api/ucg/tools/*` in `ucg.py:334-367`; `create_calendar_event` omits `_strip_crlf` on `start_iso`/`end_iso`; `delegation.resource_id` not checked in `device_bridge.py`. |
| **F-HIGH-06** | Venue Discovery, Layout & Slot Isolation | PARTIALLY REMEDIATED | **PARTIALLY REMEDIATED** | **HIGH** | `GET /api/v3/venueview/layouts/{layout_id}/capacity` (`v3_venueview.py:483-490`) has no `_require_venue_view_access`; `events/{event_id}/inventory` has no publication check; `provider_id=None` bypass; `409` vs `404` oracle. |

---

## 4. Detailed Verification & Adversarial Attack Paths

### 4.1 F-CRIT-01 — MCP Pairing & Bridge Credential Security

**Verified Controls:**
- `POST /api/ucg/bridge/pair/challenge` (`backend/app/routers/ucg.py:523-537`), `POST /api/ucg/bridge/pair/confirm` (`ucg.py:540-551`), and `POST /api/ucg/bridge/pair/revoke` (`ucg.py:554-565`) all require `Depends(get_pg_current_user)` and derive `user_id` / `actor_user_id` from `current_user.id`.
- `McpBridgeRepository.create_challenge`, `confirm_challenge`, and `consume_challenge_and_issue_device` (`backend/app/repositories/mcp_bridge.py:41-187`) store SHA-256 hashes (`hash_bridge_secret`), enforce expiry (`ttl` clamped `10..600s`), verify `hmac.compare_digest`, bind `(user_id, device_id)`, and consume atomically via `UPDATE ... WHERE consumed = false AND confirmed_by_user = true AND expires_at > NOW() RETURNING challenge_id` (returning `409` on concurrent races).
- `verify_device_token` (`mcp_bridge.py:189-215`) enforces `revoked = false` and `expires_at > NOW()` on every HTTP `/tools/*` request and stdio `tools/call` (`device_bridge.py:861`).
- No legacy `BRIDGE_TOKEN` references remain anywhere in `backend/app/`.

**Residual Attack Paths:**
1. **Cross-User `device_id` Hijack / Overwrite (MEDIUM):**
   - **Location:** `backend/alembic/versions/20261209_0023_security_pairing_consent_and_approval_ttl.py:43` (`device_id` is the sole `PRIMARY KEY`) and `backend/app/repositories/mcp_bridge.py:163-180` (`ON CONFLICT (device_id) DO UPDATE SET user_id = EXCLUDED.user_id, token_hash = EXCLUDED.token_hash, ...`).
   - **Attack:** User A pairs device `"macbook-pro"`. User B creates and confirms a pairing challenge for `"macbook-pro"` and calls `POST /pair`. The `ON CONFLICT (device_id) DO UPDATE` overwrites `user_id` and `token_hash`, disconnecting/revoking User A's device entry.
2. **Unauthenticated `/api/ucg/tools/*` Proxy Routes (HIGH):**
   - **Location:** `backend/app/routers/ucg.py:334-367` (`get_tool_status`, `execute_tool_search`, `execute_tool_read`).
   - **Attack:** None of these three endpoints declare `Depends(get_pg_current_user)` or `Depends(_resolve_ucg_user)`. Unauthenticated callers reach `local_status`, `local_search`, and `local_read` directly (currently blocked inside `compact_tools.py:22-23` only because `user_id` defaults to `None`, causing `get_tool_status` to raise an unhandled `PermissionError` / 500).
3. **Standalone `device_bridge.py` In-Memory Fallback (MEDIUM):**
   - **Location:** `backend/app/mcp_server/device_bridge.py:920-925` (`__main__`).
   - **Finding:** `init_postgres_engine()` is never called when `device_bridge.py` runs standalone (HTTP or `--stdio`). `get_session_factory()` returns `None`, causing `_verify_token_string_async`, `pair_device`, and `_enforce_tool_consent_and_principal` to use process-local in-memory dicts that cannot see PG challenges/consents from `ucg.py` or persist revocations across restarts (cross-principal delegation properly fails closed with `403` when `factory is None`).

---

### 4.2 F-HIGH-01 — Approval Ownership, Target-Principal Decisions, Expiry & Task Leasing

**Verified Controls:**
- `GET /api/v3/agentic/approvals` (`v3_agentic.py:235-244`) and `POST /api/v3/agentic/approvals/{approval_id}/decision` (`v3_agentic.py:247-263`) use `get_pg_current_user` across all roles; `decide_approval` (`pg_agentic_orchestrator.py:2028`) checks `current_user.role != "admin" and approval.user_id != current_user.id`.
- `agentic.py:822` enforces `(expires_at IS NULL OR expires_at > NOW())` atomically in SQL during decision; `claim_runnable_task` (`agentic.py:388-435`) uses `FOR UPDATE SKIP LOCKED`.
- Linked comms dispatch in `decide_approval` (`pg_agentic_orchestrator.py:2065-2072`) resolves `approval.user_id`'s `UserRecord` rather than the admin's identity.

**Residual Attack Paths:**
1. **`AutonomousCommsService.dispatch_message` Skips Approval Expiry & Consumption (CRITICAL):**
   - **Location:** `backend/app/services/pg_comms_engine.py:1271-1274`.
   - **Code:** `if appr is None or appr.user_id != msg.user_id or appr.status != "APPROVED": ...`
   - **Attack:** `dispatch_message` never checks `appr.expires_at` and never checks or sets `_consumed`. An expired or previously consumed `APPROVED` approval linked to a `CommunicationMessageRecord` can still be dispatched via `POST /api/v3/agentic/comms/messages/{message_id}/send` or `decide_approval`.
2. **Task Lease `worker_id` Not Propagated in `decide_approval` (HIGH):**
   - **Location:** `backend/app/services/pg_agentic_orchestrator.py:2095-2105`.
   - **Attack:** `decide_approval` claims the task with `worker_id=lease_worker`, then calls `self.run_task_cycle(task_id=task.id, actor_id=current_user.id)` **without** `worker_id=lease_worker`. `_run_task_cycle_inner` (`line 864`) skips `renew_lease`, so any execution exceeding 60 seconds allows `PgAgenticWorker` to claim and execute the same task concurrently. Likewise, `create_agentic_task_v3(runAsync=False)` (`v3_agentic.py:130-131`) and `resume_task` (`pg_agentic_orchestrator.py:1989`) call `run_task_cycle` without acquiring a lease.
3. **Self-Delegation, Admin Self-Approval & Task-Detail Metadata Leak (MEDIUM):**
   - `DelegationService.request_delegation` (`pg_delegation_service.py:53-122`) does not forbid `target_user_id == requesting_user.id`.
   - `decide_approval` (`pg_agentic_orchestrator.py:2028`) and `grant_delegation` (`pg_delegation_service.py:134`) allow an `admin` to approve their own delegated request.
   - `GET /api/v3/agentic/tasks/{task_id}` (`v3_agentic.py:171`) calls `list_approvals_for_task`, exposing `dlg.target_user_id`'s approval metadata to `task.user_id`.

---

### 4.3 F-HIGH-02 — Approval Payload Binding & Atomic Consumption (9-Case Challenge)

| Challenge Case | Result | Evidence / Bypass |
|---|---|---|
| 1. Payload A -> B tampering | **PARTIAL** | `execute_specialist_tool` (`pg_tools_base.py:316`) passes `expected_payload=None` when `trusted_ctx.task_id` is `None`; `verify_persisted_approval` (`pg_tools_base.py:217`) and `consume_approval` (`agentic.py:886-888`) skip digest checks if `rec.payload_digest` is `None`. |
| 2. Wrong task / step | **BYPASSABLE** | `verify_persisted_approval` (`pg_tools_base.py:189-203`) defaults `require_task_step_binding=False`; all 4 direct service methods omit `expected_task_id` and `expected_step_id`. |
| 3. Wrong tool | **BYPASSABLE** | `_bound_tool` check (`pg_tools_base.py:210-215`, `agentic.py:882-884`) is skipped when `_bound_tool` is absent (e.g., comms/scheduling approvals at `pg_comms_engine.py:907-929`, `pg_scheduling_engine.py:500`). |
| 4. Wrong principal | **PARTIAL** | `pg_civic_permission_service.py:737` and `pg_provider_ops_service.py:133, 385` pass `[current_user.id, target_owner_id]` as `authorized_user_ids`, letting an admin supply any unrelated `APPROVED` approval belonging to the target user. |
| 5. Expired / revoked | **BYPASSABLE** | Enforced in `verify_persisted_approval` and `consume_approval`, but bypassed in `AutonomousCommsService.dispatch_message` (`pg_comms_engine.py:1271-1274`). |
| 6. Concurrent consumption | **PASS** | `consume_approval` (`agentic.py:866-900`) uses atomic `UPDATE ... WHERE COALESCE(proposed_payload->>'_consumed', 'false') != 'true' RETURNING ...`. |
| 7. Mutation vs consumption atomicity | **PARTIAL** | `execute_specialist_tool` and the 4 service methods consume *before* mutating, and `PgAgenticWorker.process_once` (`pg_agentic_orchestrator.py:2213`) commits on caught tool errors without rollback; legacy `pg_sync_external_schedule` and `pg_dispatch_approved_communications` mutate *before* consuming. |
| 8. Direct service / REST bypass | **BYPASSABLE (HIGH)** | `submit_application_workflow` (`pg_performer_ops_service.py:361-366`), `submit_permission_case` (`pg_civic_permission_service.py:734-739`), `confirm_booking_request` (`pg_provider_ops_service.py:382-387`), and `block_or_reserve_slot` (`pg_provider_ops_service.py:129-135`) pass `expected_task_id=None`, `expected_step_id=None`, `expected_tool_name=None`, `expected_payload=None`. `POST /api/v3/provider-ops/venues/{venue_id}/availability/slots` (`v3_provider_ops.py:207-218`) omits `approval_id` completely; `autonomy_policy_json` flags skip approval in `submit_application_workflow` (`line 348-360`) and `confirm_booking_request` (`line 371`). |
| 9. Retry after uncertain outcome | **PARTIAL** | `dispatch_message` blocks `UNKNOWN_OUTCOME` (`pg_comms_engine.py:1174-1178`); `_run_task_cycle_inner` (`pg_agentic_orchestrator.py:1195-1214`) creates a new `PENDING` approval if consumed, or re-executes if unconsumed. |

---

### 4.4 F-HIGH-03 — UCG Cross-Tenant Device Isolation

- **Residual Gap (HIGH):** Although `_resolve_authorized_device_connection` (`backend/app/ucg/compact_tools.py:16-31`) checks `conn.user_id != user_id` when `device_id` is supplied, `ucg_gateway.get_first_active_device_for_user(user_id)` (`backend/app/ucg/gateway.py:218-221`, returning `conns[0]` from an unordered `set`) is still defined and actively called when `device_id` is omitted in **four production modules**:
  1. `backend/app/ucg/compact_tools.py:31` (`_resolve_authorized_device_connection`)
  2. `backend/app/services/booking_productivity.py:122`
  3. `backend/app/services/pg_scheduling_engine.py:334, 448`
  4. `backend/app/services/pg_journey_coordinator.py:120, 173`
- Additionally, `compact_tools.py:45, 66, 77` reads `len(ucg_gateway._devices)` directly, leaking total connected device count across all tenants.

---

### 4.5 F-HIGH-04 — ADK Planning-Time vs Execution-Time Isolation

- **Verified Controls:** `create_stage_orchestrator(..., planning_only=True)` (`backend/app/agents/orchestrator.py:79-137`) sets `mcp_toolset=None`, filters every specialist's `tools` to `PLANNING_SAFE_READ_ONLY_TOOLS`, and binds `planning_only=True` onto `TrustedToolContext` (enforced at runtime by `execute_specialist_tool` at `pg_tools_base.py:288-300`).
- **Residual Gap (HIGH):** `pg_discover_verified_contacts` is listed in `PLANNING_SAFE_READ_ONLY_TOOLS` (`backend/app/agents/pg_tools_base.py:145`). Its handler `_handle_discover_contacts` (`backend/app/agents/communications/pg_tools.py:75-77`) calls `AutonomousCommsService.discover_verified_contacts`, which executes **database writes** (`await self.comms_repo.create_contact(...)` at `backend/app/services/pg_comms_engine.py:852, 869`).

---

### 4.6 F-HIGH-05 — MCP HTTP & stdio Sensitive Operations & Consent

- **Verified Controls:** All four `/tools/*` HTTP routes and stdio `tools/call` handlers in `device_bridge.py` ignore `user_consent_granted=True` and enforce `_enforce_tool_consent_and_principal` -> `McpBridgeRepository.verify_and_consume_consent` (`mcp_bridge.py:289-343`), checking `(user_id, device_id, tool_name, resource_id)`, `revoked`, `consumed`, `expires_at`, and constant-time `hmac.compare_digest(row["consent_digest"], expected_digest)`. `share_pass` (`device_bridge.py:760-800`) and `open_maps_navigation` (`device_bridge.py:722-757`) enforce URL scheme, host allowlist, userinfo rejection, CRLF stripping, percent-encoding, and field lengths.
- **Residual Gaps:**
  1. **Unauthenticated `/api/ucg/tools/*` in `ucg.py:334-367` (HIGH)** (detailed in F-CRIT-01).
  2. **ICS Injection via `start_iso` / `end_iso` in `create_calendar_event` (MEDIUM):** `device_bridge.py:634-654` calls `_strip_crlf` on title, location, and description, but not on `start_iso` or `end_iso`, allowing `\r\n` injection into `ics_content` if consented.
  3. **Delegation `resource_id` & Tool List Gaps (LOW):** `device_bridge.py:455-462` does not verify `dlg.resource_id` against `resource_id`, and `DEVICE_MCP_TOOLS` (`device_bridge.py:804-836`) omits `device_open_maps_navigation` and `device_share_pass`.

---

### 4.7 F-HIGH-06 — Venue Discovery, Layout & Slot Isolation

- **Verified Controls:** `GET /api/venues` (`venues.py:84-121`), `GET /api/v3/discovery/venues` (`v3_discovery.py:84-125`), `stage_match/pg_tools.py`, and `pg_provider_ops_service.py` `check_availability` / `submit_booking_request` enforce `is_published` / `status == "published"` and redact `slot_id`/`reason` for non-owners; `create_slot_atomic` (`provider_operations.py:436-449`) uses `SELECT ... FOR UPDATE`.
- **Residual Gaps:**
  1. **Unpublished Venue & `DRAFT` Layout Capacity Exposure (HIGH):** `GET /api/v3/venueview/layouts/{layout_id}/capacity` (`backend/app/routers/v3_venueview.py:483-490`) depends only on `get_pg_current_user` and calls `VenueViewService(session).calculate_validated_capacity(layout_id)` (`pg_venueview_service.py:376-488`) **without** calling `_require_venue_view_access`. Any authenticated user can enumerate section codes, capacities, admission types, and layout validation warnings for unpublished venues and `DRAFT` layouts.
  2. **Event Inventory Summary Exposure (MEDIUM):** `GET /api/v3/venueview/events/{event_id}/inventory` (`v3_venueview.py:518-525`) lacks event/venue publication checks.
  3. **Unassigned Legacy Venue Ownership Bypass (MEDIUM):** `_require_venue_owner` (`pg_venueview_service.py:60`) uses `(venue.provider_id and venue.provider_id != current_user.id)`, allowing any `provider` to mutate/publish layouts when `venue.provider_id is None`.
  4. **Concurrency `409` vs `404` Venue-Existence Oracle & Missing `current_user` (MEDIUM):** `submit_booking_request` (`pg_provider_ops_service.py:300-301`) converts `VenueSlotConflictError("Venue is not published.")` to `409 Conflict` instead of `404`; `reschedule_booking_request` (`pg_provider_ops_service.py:450-456`) omits `current_user` when calling `check_availability`.

---

## 5. Migration `0023` Audit

- **File:** `backend/alembic/versions/20261209_0023_security_pairing_consent_and_approval_ttl.py`
- **Reversibility & Data Safety:** `downgrade()` (`lines 89-97`) cleanly drops `agentic_approvals.payload_digest` and `expires_at`, then drops indexes and tables in exact reverse dependency order. New columns on `agentic_approvals` are `nullable=True`, preserving existing rows.
- **Schema Concern:** `mcp_bridge_paired_devices.device_id` is a global `PRIMARY KEY` (`line 43`) rather than `(user_id, device_id)` or immutable per-user binding, enabling the cross-user `ON CONFLICT (device_id) DO UPDATE` overwrite noted in F-CRIT-01.

---

## 6. Test Quality & Coverage Assessment

- **No Test Weakening Observed:** `git diff` across `test_device_intelligence.py`, `test_mcp_integration.py`, and `test_postgres_task24d2_specialist_toolsets.py` shows tests were strengthened (replacing `BRIDGE_TOKEN` / `user_consent_granted=True` with challenge pairing, `stg_dev_` tokens, `issue_device_consent`, and fail-closed approval assertions).
- **HTTP Boundary Gap in `backend/test_postgres_task27_12_2_residual_security.py`:**
  - While `device_bridge.companion_app` and legacy SQLite `/api/venues` are tested via `TestClient` / `httpx.ASGITransport`, **all PostgreSQL main-app router checks call Python router functions directly** with injected `current_user` and `session` (`ucg_router.*` at `lines 281-365`, `v3_agentic_router.decide_agentic_approval_v3` at `lines 391-431`, `v3_venueview_router.list_venue_layouts` at `lines 506-515`), bypassing FastAPI `Depends` auth wiring.
  - `create_slot_atomic` is tested directly at the repository layer (`lines 521-528`) rather than through `submit_booking_request` or `/api/v3/provider-ops/venues/{venue_id}/booking-requests`, which is why the `409` vs `404` mapping bug and the missing auth/access checks on `/api/ucg/tools/*` and `/layouts/{layout_id}/capacity` were missed.

---

## 7. Workspace & Git State Confirmation

- `git diff --check`: exited `0` (no whitespace/conflict markers).
- Root file `q`: preserved (`-rw-r--r--@ 1 arun staff 0 Dec 6 17:56 q`).
- No source, test, migration, configuration, or pre-existing documentation files were modified.

---

## 8. Recommendation

**Do NOT sign off Task 27.12.2 as complete.** Before acceptance, remediate the remaining CRITICAL/HIGH findings in a targeted follow-up:
1. Enforce `appr.expires_at` and `_consumed` check + atomic consumption in `AutonomousCommsService.dispatch_message`.
2. Add `Depends(get_pg_current_user)` to `/api/ucg/tools/*` (`ucg.py:334-367`), and scope `mcp_bridge_paired_devices` / `ON CONFLICT` so User B cannot overwrite User A's `device_id`.
3. Add `_require_venue_view_access` to `GET /api/v3/venueview/layouts/{layout_id}/capacity` (and publication checks to `events/{event_id}/inventory`), fix `provider_id is None` in `_require_venue_owner`, and map unpublished `VenueSlotConflictError` to `404`.
4. Require `expected_task_id` / `expected_step_id` / `expected_tool_name` / `expected_payload` (or dedicated action-scoped bindings) in all four direct service approval consumers and `v3_provider_ops.py` slot reservation.
5. Remove `pg_discover_verified_contacts` from `PLANNING_SAFE_READ_ONLY_TOOLS`.
6. Pass `worker_id=lease_worker` into `run_task_cycle` inside `decide_approval` (and acquire leases for synchronous/resumed task cycles).
7. Remove `get_first_active_device_for_user` fallbacks across the 4 UCG/scheduling/journey modules and require explicit `device_id`.
