# STAGE v3.0.0 — Task 27.12.2: Residual Security Remediation & Authorization Hardening Report

## 1. Executive Summary & Overall Verdict

**Overall Verdict: PASS**

Task 27.12.2 closed every residual security gap identified in `docs/STAGE_V3_TASK_27_12_1_INDEPENDENT_SECURITY_VERIFICATION_REPORT.md` across `F-CRIT-01` and `F-HIGH-01` through `F-HIGH-06`, with **45/45 automated tests passing** against a disposable PostgreSQL database (`stage_v3_task27_12_2_test`, dropped after verification) and isolated SQLite/unit fixtures.

---

## 2. Residual Issues & Remediations

| Area / Finding | Residual Issue (Task 27.12.1) | Remediation Implemented | Primary Files Changed |
| --- | --- | --- | --- |
| **A (`F-CRIT-01`)** | Pairing helpers were internal Python only and state was in-memory. | Added durable PostgreSQL tables (`mcp_bridge_pairing_challenges`, `mcp_bridge_paired_devices`) and authenticated control-plane endpoints (`POST /api/ucg/bridge/pair/challenge`, `/pair/confirm`, `/pair/revoke`) using `Depends(get_pg_current_user)`, SHA-256 secret hashing, `hmac.compare_digest`, atomic challenge consumption, and persistent revocation. | `backend/alembic/versions/20261209_0023_security_pairing_consent_and_approval_ttl.py`, `backend/app/repositories/mcp_bridge.py`, `backend/app/routers/ucg.py`, `backend/app/mcp_server/device_bridge.py` |
| **B (`F-HIGH-01`)** | Missing approval TTL/expiry; HTTP approval endpoint blocked `performer`/`provider` target principals; `decide_approval` lacked worker lease locking. | Added `expires_at` (`ttl_minutes=1440` default) enforced at `decide_approval`, `_run_task_cycle_inner`, `_execute_step_tool`, `consume_approval`, and `verify_persisted_approval`; updated `GET /api/v3/agentic/approvals` and `POST /api/v3/agentic/approvals/{id}/decision` to `Depends(get_pg_current_user)` (owner-scoped to `approval.user_id`); added `claim_runnable_task`/`release_lease` around post-decision cycle execution; rejected non-`PENDING` replays with `409`; fixed linked message dispatch to use `approval.user_id`. | `backend/app/repositories/agentic.py`, `backend/app/routers/v3_agentic.py`, `backend/app/services/pg_agentic_orchestrator.py` |
| **C (`F-HIGH-02`)** | Missing `payload_digest` binding; `execute_specialist_tool` used `consume=False` leaving a reuse window for `pg_prepare_message_draft` / `pg_propose_schedule_or_sync_preview`. | Added canonical `payload_digest` (`compute_approval_payload_digest`) stored on `agentic_approvals` and verified via `hmac.compare_digest` in `verify_persisted_approval` and `_execute_step_tool`; `execute_specialist_tool` now atomically consumes (`consume=True`) all `requires_approval=True` tools not in `_SERVICE_CONSUMING_APPROVAL_TOOLS`, while service-consuming tools consume atomically inside their service transaction; checked `consume_approval` return value in legacy approval-gated tools. | `backend/app/repositories/agentic.py`, `backend/app/agents/pg_tools_base.py`, `backend/app/services/pg_agentic_orchestrator.py` |
| **D (`F-HIGH-03`)** | `ucg_inspect_workspace` (`inspect_local_device()` -> `local_status`) omitted `user_id` and fell back to `next(iter(ucg_gateway._devices.values()))`. | Removed all arbitrary first-device fallbacks across `local_status`, `local_search`, `local_read`, and `local_sync_booking`; added `_resolve_authorized_device_connection` requiring explicit `user_id` and verifying `conn.user_id == user_id` when `device_id` is supplied; forwarded `user_id=executing_user.id` from `ucg_inspect_workspace` through `inspect_local_device`. | `backend/app/ucg/compact_tools.py`, `backend/app/agents/local_operator/tools.py`, `backend/app/services/pg_agentic_orchestrator.py` |
| **E (`F-HIGH-04`)** | `_plan_with_adk_orchestrator` attached live mutating `FunctionTool`s (`requires_approval=False`) during `PLANNING`. | Added explicit fail-closed `PLANNING_SAFE_READ_ONLY_TOOLS` allowlist, `planning_only: bool` on `TrustedToolContext`, `build_adk_function_tools`, and `create_stage_orchestrator`; `planning_only=True` strips all mutating/unclassified tools and `McpToolset` from planning sub-agents and enforces the read-only allowlist inside `execute_specialist_tool()`. | `backend/app/agents/pg_tools_base.py`, `backend/app/agents/orchestrator.py`, `backend/app/services/pg_agentic_orchestrator.py` |
| **F (`F-HIGH-05`)** | HTTP and stdio used client-asserted `user_consent_granted` boolean; `_enforce_tool_consent_and_principal` did not query `PrincipalDelegationRepository`; `share_pass` lacked domain allowlist/CRLF/length checks. | Replaced client boolean authority with server-verifiable `consent_id` (`mcp_bridge_consents` + `POST /api/ucg/bridge/consents` + `/consents/{id}/revoke`) bound to `(user_id, device_id, tool_name, resource_id, consent_digest, expiry, revocation, single_use)` across both HTTP and stdio; integrated `PrincipalDelegationRepository` for cross-principal device calls; enforced strict HTTPS/domain allowlist (no userinfo, no non-loopback `http://`), max lengths, and CRLF stripping on `share_pass` and `open_maps_navigation`. | `backend/app/repositories/mcp_bridge.py`, `backend/app/routers/ucg.py`, `backend/app/mcp_server/device_bridge.py` |
| **G (`F-HIGH-06`)** | Legacy SQLite `GET /api/venues` and `GET /api/venues/{venue_id}` lacked `is_published` filters; `v3_venueview.py` layout routes lacked publication/ownership checks; `submit_booking_request` had a TOCTOU window before `create_slot_atomic` locked. | Filtered SQLite `GET /api/venues` and `GET /api/venues/{venue_id}` to published venues (or owner/admin); added `_require_venue_view_access` to `v3_venueview.py` (`/venues/{id}/layouts`, `/published-layout`, `/layouts/{id}`); enforced `is_published AND status == 'published'` after `SELECT ... FOR UPDATE` inside `ProviderOperationsRepository.create_slot_atomic` and consistently across `pg_provider_ops_service.py` and `stage_match/pg_tools.py`. | `backend/app/routers/venues.py`, `backend/app/routers/v3_venueview.py`, `backend/app/repositories/provider_operations.py`, `backend/app/services/pg_provider_ops_service.py`, `backend/app/agents/stage_match/pg_tools.py` |

---

## 3. Migration & Database Verification

- **New Migration:** `backend/alembic/versions/20261209_0023_security_pairing_consent_and_approval_ttl.py`
- **Final Migration Head:** `0023_sec_pairing_consent_ttl` (revises `0022_principal_delegations`)
- **Disposable DB:** `stage_v3_task27_12_2_test` upgraded from empty through `0023_sec_pairing_consent_ttl`, verified by all tests, and dropped (`dropdb --if-exists stage_v3_task27_12_2_test`). Persistent `stage_v3` was not modified.

---

## 4. Test Execution & Results

- **Command:**
  `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_12_2_test" DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task27_12_2_test" .venv/bin/python -m pytest test_postgres_task27_12_2_residual_security.py test_postgres_task27_12_security_remediation.py test_postgres_task27_10_multi_principal_delegation.py test_postgres_task27_9_agentic_e2e_acceptance.py test_postgres_task27_8_orchestrator_delegation.py test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py test_postgres_task24d1_execution_context.py test_mcp_integration.py test_device_intelligence.py -v`
- **Exit Code:** `0`
- **Counts:** **45 passed, 0 failed, 0 skipped** (in `25.24s`).
- **Updated Test Fixtures:** `test_device_intelligence.py`, `test_mcp_integration.py`, `test_postgres_task27_12_security_remediation.py`, `test_postgres_task27_6_adk_tool_wiring.py`, and `test_postgres_task24d2_specialist_toolsets.py` were updated to assert the hardened contracts (verifiable `consent_id` instead of client boolean, and matching `proposed_payload` for approval digest verification).
- **New Acceptance Suite:** `backend/test_postgres_task27_12_2_residual_security.py` (5 test functions covering A–G).

---

## 5. Limitations & External Runtime Boundaries

- No live Gemini API calls, live Gmail OAuth/email sends, live macOS UCG daemon dispatches, or external government/payment calls were performed; ADK and external providers remain mocked/isolated.
- No Git commit or push was performed, and root file `q` remains preserved.
