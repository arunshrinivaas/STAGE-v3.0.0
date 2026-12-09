# STAGE v3.0.0 — Task 27.12.6: Critical and High Security Closure Report

**Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Baseline:** `docs/STAGE_V3_TASK_27_12_5_INDEPENDENT_SECURITY_VERIFICATION_REPORT.md`

---

## 1. Executive Summary & Verdict

**Verdict: PASS**

All five remaining partially remediated findings from Task 27.12.5 (`F-HIGH-01`, `F-HIGH-02`, `F-HIGH-03`, `F-HIGH-05`, `F-HIGH-06`) have been remediated across their actual production HTTP routes, PostgreSQL services/repositories, SQLite UCG productivity execution path, and MCP device bridge handlers. Previously closed findings (`F-CRIT-01` and `F-HIGH-04`) were verified to remain closed with zero regressions.

---

## 2. Git State & Root `q` Preservation

- **Branch:** `main` (no commits, pushes, stashes, resets, or checkouts performed).
- **Initial & Final Root `q`:** Preserved byte-for-byte (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).
- **`git diff --check`:** Exited `0` after final edits.
- **Persistent `stage_v3` Database:** Never modified or dropped.

---

## 3. Exact Files Modified / Created

### Production Code
- `backend/app/repositories/agentic.py` — Added `LeaseLostError`; enforced `(lease_expires_at IS NULL OR lease_expires_at > NOW())` in `renew_lease`; added `expected_worker_id` / `_fenced_worker_id` lease-owner fencing to `transition_task` and `update_step`.
- `backend/app/services/pg_agentic_orchestrator.py` — Set `_fenced_worker_id` across `run_task_cycle`, committed `renew_lease` via dedicated heartbeat session in `_run_task_cycle_inner`, appended unique suffixes to `resume` worker IDs, and handled `LeaseLostError` in `PgAgenticWorker.process_once`.
- `backend/app/routers/v3_agentic.py` — Appended unique suffix to synchronous `sync:{user_id}:{task_id}:{uuid}` lease worker IDs.
- `backend/app/services/pg_comms_engine.py` — Wrapped `acquire_sending_lock` + `consume_approval` in `session.begin_nested()` and added `expected_specialist_agent="communications"` + `expected_resource_keys={"message_id": msg.id}` in `dispatch_message`.
- `backend/app/agents/pg_tools_base.py` — Updated `verify_persisted_approval` so missing `expected_resource_keys` in `proposed_payload` fail closed (`403`).
- `backend/app/services/pg_civic_permission_service.py` — Enforced `verify_persisted_approval` inside `session.begin_nested()` for `transition_case(..., new_status="SUBMITTED")` and `submit_permission_case`.
- `backend/app/services/pg_provider_ops_service.py` — Aligned `block_or_reserve_slot` `expected_tool_name` to `"pg_manage_venue_availability_block"`, added `approval_id` enforcement to `reschedule_booking_request`, and wrapped `block_or_reserve_slot`, `confirm_booking_request`, and `reschedule_booking_request` in `session.begin_nested()`.
- `backend/app/routers/v3_provider_ops.py` — Added `approval_id: Optional[str] = None` to `BookingReschedulePayload` and passed it to `reschedule_booking_request`.
- `backend/app/services/pg_performer_ops_service.py` — Wrapped `submit_application_workflow` approval consumption + submission in `session.begin_nested()`, fixed `wf.user_id` profile lookup, and scoped `expected_resource_keys={"workflow_id": wf.id}`.
- `backend/app/services/booking_productivity.py` — Required explicit `device_id`, verified `user_devices` ownership & `is_active = 1`, enforced `ucg_gateway.resolve_explicit_device_for_user`, and bound `verify_and_consume_approval_token(..., device_id=conn_entry.device_id)` in `execute_booking_productivity_sync`.
- `backend/app/mcp_server/device_bridge.py` — Validated `start_iso`/`end_iso` (control chars, ISO-8601, UTC normalization before `end_utc <= start_utc`) and `target_datetime_iso` (control chars, ISO-8601, UTC normalization) **before** `_enforce_tool_consent_and_principal` so invalid input never consumes single-use consent.
- `backend/app/services/pg_venueview_holds.py` — Added `_require_event_viewer_access` enforcing event status (`scheduled`, `published`, `approved`, `upcoming`, `active`) and `stage_venues` publication/ownership across `get_event_viewer_data`, `create_hold`, and `list_user_holds`.

### Tests
- `backend/test_postgres_task27_12_6_security_closure.py` — New HTTP-level (`httpx.ASGITransport`) and service-level acceptance suite covering `F-HIGH-01`, `F-HIGH-02`, `F-HIGH-03`, `F-HIGH-05`, and `F-HIGH-06`.
- `backend/test_postgres_task27_1_civic_lifecycle.py`, `backend/test_postgres_task27_2_provider_ops.py`, `backend/test_postgres_task27_3_performer_ops.py` — Updated approval test fixtures (`proposed_payload` resource keys and `reschedule_booking_request` `approval_id`) to supply realistic resource-bound approvals without weakening assertions.

---

## 4. Finding-by-Finding Remediation Summary

| Finding | Key Closure | Regression Status |
|---|---|---|
| **F-HIGH-01** | Durable heartbeat `renew_lease` commit + SQL `locked_by` & unexpired lease fencing on `transition_task` / `update_step`; `LeaseLostError` handling in `PgAgenticWorker.process_once`; atomic `begin_nested()` around comms lock + `consume_approval`. | **Closed & Tested** |
| **F-HIGH-02** | Missing `expected_resource_keys` fail closed (`403`); `transition_case -> SUBMITTED` & `reschedule_booking_request` require persisted approval; `block_or_reserve_slot` aligned to `pg_manage_venue_availability_block`; `begin_nested()` savepoints wrap direct service mutations. | **Closed & Tested** |
| **F-HIGH-03** | `execute_booking_productivity_sync` (`POST /api/ucg/productivity/execute`) requires explicit `device_id`, verifies SQLite `user_devices` ownership/active state, checks `ucg_gateway.resolve_explicit_device_for_user`, and binds `verify_and_consume_approval_token` to `device_id`. | **Closed & Tested** |
| **F-HIGH-05** | `create_calendar_event` normalizes tz-aware/naive datetimes to UTC before `end_utc <= start_utc` and validates before consent consumption; `create_local_reminder` validates ISO-8601 and rejects control chars before consent consumption. | **Closed & Tested** |
| **F-HIGH-06** | `VenueViewHoldService._require_event_viewer_access` enforces event and venue visibility (`404` masking) across `get_event_viewer_data` (`GET /api/v3/venueview/events/{event_id}/viewer`), `create_hold`, and `list_user_holds`. | **Closed & Tested** |
| **F-CRIT-01 & F-HIGH-04** | Verified unchanged and passing in regression suites (`test_postgres_task27_12_4_complete_remediation.py`, `test_postgres_task27_12_2_residual_security.py`, `test_postgres_task27_12_security_remediation.py`). | **Remains Closed** |

---

## 5. New & Modified Test Names

- `test_postgres_task27_12_6_security_closure.py`:
  - `test_f_high_01_worker_lease_fencing_and_reclaim_isolation`
  - `test_f_high_02_resource_key_strict_binding_and_missing_route_gates`
  - `test_f_high_03_http_productivity_execute_enforces_device_ownership`
  - `test_f_high_05_calendar_and_reminder_validation_preserves_consent_on_invalid_input`
  - `test_f_high_06_http_event_viewer_blocks_private_and_unpublished_events`
- Updated realistic approval fixtures (no weakened assertions):
  - `test_postgres_task27_1_civic_lifecycle.py::test_task27_1_authority_registry_assessment_docs_and_channels`
  - `test_postgres_task27_2_provider_ops.py::test_task27_2_provider_ops_end_to_end`
  - `test_postgres_task27_3_performer_ops.py::test_task27_3_performer_ops_end_to_end`

---

## 6. Commands Executed & Complete Test Results

1. **Disposable DB Migration:**
   ```bash
   psql -h 127.0.0.1 -d postgres -c "CREATE DATABASE stage_v3_test_27_12_6;"
   cd backend && STAGE_DATABASE_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_test_27_12_6" DATABASE_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_test_27_12_6" .venv/bin/alembic upgrade head
   ```
   - Migrated cleanly through `20261209_0023_security_pairing_consent_and_approval_ttl.py`.

2. **Full 10-Suite Security & Feature Regression Run (`LIVE_POSTGRES_TEST_URL` enabled):**
   ```bash
   cd backend && STAGE_DATABASE_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_test_27_12_6" DATABASE_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_test_27_12_6" LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_test_27_12_6" .venv/bin/pytest -q \
     test_postgres_task27_12_6_security_closure.py \
     test_postgres_task27_12_4_complete_remediation.py \
     test_postgres_task27_12_2_residual_security.py \
     test_postgres_task27_12_security_remediation.py \
     test_device_intelligence.py \
     test_mcp_integration.py \
     test_postgres_task24d2_specialist_toolsets.py \
     test_postgres_task27_2_provider_ops.py \
     test_postgres_task27_3_performer_ops.py \
     test_postgres_task27_1_civic_lifecycle.py
   ```
   - **Unique Test Totals (single combined run, no double-counting):** **`45 passed, 0 failed, 0 skipped`** in `24.96s` (exit code `0`).

3. **Disposable DB Cleanup:**
   ```bash
   psql -h 127.0.0.1 -d postgres -c "DROP DATABASE IF EXISTS stage_v3_test_27_12_6;"
   ```
   - Output: `DROP DATABASE`.

---

## 7. Remaining Limitations

- Live Gemini ADK model turns, live Gmail OAuth dispatches, live government portal submissions, and live macOS daemon WebSocket sessions were not executed (mocked/local transports only, per task constraints).
