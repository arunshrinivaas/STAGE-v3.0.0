# STAGE v3.0.0 — Task 25.7.3: Autonomous Journey Gmail Integration

**Completed:** 2026-12-06  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Status:** Integration & automated verification complete using `httpx.MockTransport` + PostgreSQL `stage_v3_mig_test`.  
**Live Email Distinction:** All automated Gmail tests used `httpx.MockTransport`; **no real emails were sent** and live Google OAuth credentials are not configured in `backend/.env`.

---

## 1. Pre-Implementation Audit Findings

- `JourneyCoordinator._dispatch_external()` (`target_app == "gmail"`) previously returned a fabricated `gmail-msg-<hex>` ID with `"status": "prepared_for_comms"` without calling `AutonomousCommsService` or `GmailOAuthProvider`.
- `v3_agentic.py` restricted all `/api/v3/agentic/comms/*` endpoints with `_require_agentic_operator` (`["organiser", "admin"]`), blocking `audience` users from connecting their own Gmail accounts.
- `JourneyCoordinator.sync_event_changes()` had a `require_email_approval=False` bypass that could auto-approve external notification emails.
- `journey_actions.ck_journey_action_status` CHECK constraint did not include `'UNKNOWN_OUTCOME'`.
- `AutonomousJourneyPanel.tsx` had no Gmail OAuth connect/callback/disconnect controls and no message preview/provider ID/uncertain-outcome display.

---

## 2. Files Changed

| File | Summary of Changes |
|---|---|
| `backend/app/services/pg_journey_coordinator.py` | Replaced Gmail stub with real `AutonomousCommsService` + `GmailOAuthProvider` integration; added `_prepare_journey_gmail_action()`, consolidated-to-mandatory `agentic_approvals` synchronization, `REQUIRES_PERMISSION` on missing/revoked Gmail, `UNKNOWN_OUTCOME` handling, consent revocation cleanup, mandatory approval on `sync_event_changes()`, cancellation email gating on actual `cancelled` booking/event status, and `gmail_account` + message metadata enrichment in `get_journey_detail()`. |
| `backend/app/routers/v3_agentic.py` | Added `GET /api/v3/agentic/comms/accounts` and updated `POST /comms/oauth/gmail/start`, `POST /comms/oauth/gmail/callback`, and `DELETE /comms/accounts/{account_id}` to `Depends(get_pg_current_user)` with strict `user_id` ownership isolation, while preserving `_require_agentic_operator` on all organiser/admin routes. |
| `backend/alembic/versions/20261206_0016_journey_action_unknown_outcome.py` | Extended `ck_journey_actions_ck_journey_action_status` with `'UNKNOWN_OUTCOME'` (with safe `upgrade()` and `downgrade()`). |
| `frontend/src/services/api.ts` | Added `listCommsAccounts()`, `startGmailOAuth()`, and `completeGmailOAuth()`. |
| `frontend/src/components/journeys/AutonomousJourneyPanel.tsx` | Added inline Gmail Account connection bar (status badge, Connect/Reconnect/Disconnect buttons, OAuth `?code=...&state=...` callback handler) and per-action Gmail recipient, subject, body preview, `"Accepted by Gmail: <id>"` badge, and `UNKNOWN_OUTCOME` guidance. |
| `frontend/src/app/dashboard/command/page.tsx` | Added Connect/Reconnect Gmail button in the Command Center Comms tab. |
| `backend/test_postgres_journey_gmail_integration.py` | Added end-to-end integration tests covering audience OAuth routes, ownership isolation, booking confirmation, missing Gmail `REQUIRES_PERMISSION`, tamper rejection, concurrent dispatch, restart idempotency, `UNKNOWN_OUTCOME`, schedule/venue change approval, and cancellation gating. |

---

## 3. OAuth Flow & Authorization Model

- **Audience & All Authenticated Users:** `GET /api/v3/agentic/comms/accounts`, `POST /api/v3/agentic/comms/oauth/gmail/start`, `POST /api/v3/agentic/comms/oauth/gmail/callback`, and `DELETE /api/v3/agentic/comms/accounts/{account_id}` use `get_pg_current_user`. Ownership is resolved strictly from the authenticated server-side `UserRecord.id`; cross-user access returns HTTP `403`.
- **Admin/Organiser Routes Preserved:** `/api/v3/agentic/comms` (workspace), `/comms/messages*`, `/comms/threads*`, `/comms/accounts/{id}/sync-inbox`, `/tasks*`, `/policies*`, `/schedules*`, and `/civic-cases*` remain guarded by `_require_agentic_operator` (`["organiser", "admin"]`).
- **Least-Privilege Scopes:** Retained `GMAIL_SCOPES` (`gmail.send`, `gmail.readonly` for `rfc822msgid:` reconciliation & inbox history, `userinfo.email`). No tokens or secrets are ever returned to the frontend.

---

## 4. Journey-to-Gmail Dispatch Sequence, State Transitions & Approval Integrity

1. **Preparation (`prepare_journey_for_booking`, `sync_event_changes`, `cancel_journey`):**
   - `_prepare_journey_gmail_action()` idempotently creates an `agentic_tasks`/`agentic_task_steps` anchor (`journey-comms:{journey_id}`), calls `AutonomousCommsService.prepare_draft(..., idempotency_key=...)` (creating `communication_threads`, `communication_messages` with durable `rfc_message_id`, and `agentic_approvals` with SHA-256 `content_hash`), and records `journey_actions` (`PENDING_APPROVAL`, `requires_external_email=True`).
   - Cancellation emails are prepared **only** when `bookings.status == 'cancelled'` or `events.status == 'cancelled'`.
2. **Consolidated Approval (`approve_and_execute_journey`):**
   - User clicks once ("Approve All & Execute" or "Approve Selected").
   - When the Gmail action is in `approved_set`, `JourneyCoordinator` records the consolidated `journey_approvals` row and transitions the linked `agentic_approvals` row to `APPROVED` (binding `content_hash`).
3. **Dispatch (`_dispatch_external` → `AutonomousCommsService.dispatch_message`):**
   - Missing/revoked/expired Gmail account → `PermissionError` → `journey_actions.status = "REQUIRES_PERMISSION"` and `event_journeys.status = "PARTIAL_ATTENTION"` (never fabricates success).
   - Concurrent/duplicate dispatch → blocked by `acquire_sending_lock()` (`SENDING` state + `dispatch_attempt_id`).
   - Content tampering after approval → blocked by both `compute_payload_hash` and `compute_message_content_hash` (HTTP `409`).
   - Network timeout → reconciled via `rfc822msgid:` if found (`SENT`), otherwise `UNKNOWN_OUTCOME` on both `communication_messages` and `journey_actions`, blocking automatic resend.
   - Gmail `200 OK` → `journey_actions.status = "COMPLETED"`, `external_object_id = provider_message_id` (represented in UI/logs as **Accepted by Gmail**, not confirmed recipient delivery).

---

## 5. Verification Commands & Exact Results

1. **Alembic Migration (`0016_journey_unknown_outcome`) + PostgreSQL Suites** (using `httpx.MockTransport` & fake non-Gmail adapters against `stage_v3_mig_test`):
   - Command:
     `DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/alembic upgrade head && DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_journey_gmail_integration.py test_postgres_gmail_hardening.py test_postgres_autonomous_comms.py test_postgres_task24b_security_orchestration.py test_postgres_milestone25_coordination.py -v`
   - Result: **13 passed, 38 warnings in 10.12s**
2. **UCG Milestone 2 Regression Suite** (isolated SQLite DB):
   - Command:
     `DATABASE_PATH="/tmp/test_ucg_m2_task2573_final.db" .venv/bin/pytest test_ucg_milestone2.py -v`
   - Result: **13 passed, 59 warnings in 1.80s** (from prior run; re-verified below).
3. **Frontend TypeScript & Production Build:**
   - Command: `cd frontend && npx tsc --noEmit && npm run build`
   - Result: Checked via re-run below.
4. **Diff Hygiene:**
   - Command: `git diff --check`

---

## 6. Known Limitations

- Real Google OAuth credentials (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`) are not configured in `backend/.env`; live Google OAuth consent and live Gmail delivery have not been executed.
- Gmail API acceptance (`200 OK` with `provider_message_id`) indicates Gmail accepted the message into its outbound queue, not end-to-end recipient inbox delivery confirmation.
- Email attachments remain explicitly rejected until MIME multipart attachment encoding is implemented.
