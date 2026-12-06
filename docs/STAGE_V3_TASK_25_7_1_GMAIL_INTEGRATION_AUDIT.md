# STAGE v3.0.0 — Task 25.7.1: Gmail Integration Architecture Audit

**Audit Date:** 2026-12-06  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Mode:** Read-only architecture, security, and reliability audit (no code, credential, or database changes)  
**Overall Gmail Delivery Status:** **PARTIALLY IMPLEMENTED (Not Operational for Live Delivery; Completely Simulated in Autonomous Journeys)**

---

## Executive Verdict

Real Gmail delivery is **not currently operational**:

1. **In Autonomous Event Journeys (Milestone 25):** Gmail dispatch is **completely simulated/stubbed**. `JourneyCoordinator._dispatch_external()` (`backend/app/services/pg_journey_coordinator.py:119-126`) returns a fabricated `gmail-msg-<hex>` ID with `"status": "prepared_for_comms"` without calling `AutonomousCommsService`, `GmailOAuthProvider`, or checking for a connected Gmail account.
2. **In the PostgreSQL Communications Engine (Task 21C):** An `httpx`-based `GmailOAuthProvider` and `AutonomousCommsService` exist in `backend/app/services/pg_comms_engine.py`, including Fernet token encryption, OAuth CSRF state handling, policy gating, and content-hash validation. However:
   - **No OAuth credentials or encryption key are configured** in `backend/.env` (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, and `JWT_SECRET` are all unset).
   - **Zero live Gmail API tests exist** — all tests in `backend/test_postgres_autonomous_comms.py` use `_MockGmailProvider`.
   - **Audience users cannot connect Gmail or send emails** via `/api/v3/agentic/comms/*` because `v3_agentic.py` restricts all comms endpoints to `["organiser", "admin"]`.
   - **Frontend has no Gmail OAuth connect/callback flow** (`frontend/src/services/api.ts` and `frontend/src/app/dashboard/command/page.tsx` only support listing, syncing, disconnecting, and sending).
   - **Critical reliability and feature gaps** exist in `pg_comms_engine.py` (ignored attachments in `send_email`, duplicate-send race/timeout risks, unhandled token-refresh exceptions, hardcoded dev Fernet fallback key).

---

## 1. Existing Architecture & Actual Implementation Status

| Subsystem | Status | Actual State |
|---|---|---|
| **Google OAuth2 Config (`backend/.env`, `config.py`)** | **Not Configured** | `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, `JWT_SECRET` are unset in `backend/.env`. |
| **Gmail OAuth2 + API v1 Client (`GmailOAuthProvider`)** | **Partially Implemented (Untested Live)** | Uses `httpx.AsyncClient` for OAuth code exchange, token refresh, `users/me/profile`, `users/me/messages/send`, `users/me/history`, `users/me/messages/{id}`, and `oauth2/revoke`. **Attachments are ignored** in `send_email()`. |
| **PostgreSQL Comms Repository (`AgenticCommsRepository`)** | **Implemented (Has Duplicate Methods & Missing Upsert Constraint)** | Tables `communication_accounts`, `communication_contacts`, `communication_threads`, `communication_messages`, `communication_followups`, `communication_oauth_states` exist via Alembic `0008` & `0009`. `upsert_account()` performs a plain `INSERT` (not an upsert), and 3 methods are defined twice. |
| **Autonomous Comms Service (`AutonomousCommsService`)** | **Partially Implemented** | Implements OAuth start/callback/revoke, draft preparation with `agentic_approvals` + SHA-256 `content_hash`, policy gating, token refresh before send, and History API reply sync. Has concurrency/timeout duplicate-send gaps and unhandled refresh exceptions. |
| **Communications Specialist Agent (`communications`)** | **Implemented (Draft-Only)** | `create_communications_agent()` and `COMMUNICATIONS_PG_TOOLS` (`pg_discover_verified_contacts`, `pg_prepare_message_draft`, `pg_get_message_draft_status`) strictly prepare drafts and never send directly. |
| **Autonomous Event Journey (`JourneyCoordinator`)** | **Simulated / Stubbed** | `prepare_journey_for_booking()` and `handle_event_change()` enqueue `target_app="gmail"` actions, but `_dispatch_external()` fabricates `gmail-msg-<hex>` instead of calling `AutonomousCommsService` or `GmailOAuthProvider`. |
| **Frontend Comms & OAuth UI** | **Incomplete** | `command/page.tsx` displays connected accounts, Sync Inbox, Disconnect, and message list, but has **no "Connect Gmail" button or OAuth callback handler**. `AutonomousJourneyPanel.tsx` displays `gmail: "Gmail"` actions only. |

---

## 2. Exact File & Function Inventory

| File | Symbol / Endpoint | Role |
|---|---|---|
| `backend/.env.example` | Lines 25–36 | Documents `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, `ALLOWED_OAUTH_REDIRECT_URIS`. |
| `backend/app/config.py` | `Settings` | Loads `backend/.env` via `load_dotenv()`. Does **not** expose `google_oauth_client_id`, `google_oauth_client_secret`, or `stage_token_encryption_key` fields (read via `os.getenv` in `pg_comms_engine.py`). |
| `backend/alembic/versions/20261203_0008_autonomous_communications.py` | `upgrade()` | Creates `communication_accounts`, `communication_contacts`, `communication_threads`, `communication_messages`, `communication_followups`. |
| `backend/alembic/versions/20261204_0009_gmail_history_sync.py` | `upgrade()` | Adds `history_cursor`, `last_history_sync_at` to `communication_accounts` and `communication_oauth_states` table. |
| `backend/app/repositories/agentic_comms.py` | `AgenticCommsRepository` | `upsert_account`, `list_accounts_for_user`, `get_account_internal`, `get_active_account_for_user`, `update_account_tokens`, `update_history_cursor` (x2), `create_oauth_state` (x2), `consume_oauth_state` (x2), `revoke_account`, `create_contact`, `list_contacts_for_user`, `create_thread`, `get_thread`, `get_thread_by_provider_id`, `update_thread`, `get_message_by_idempotency`, `create_message`, `get_message`, `list_messages_for_user`, `update_message`, `create_followup`, `list_followups_for_user`, `cancel_followups_for_thread`, `update_followup`. |
| `backend/app/services/pg_comms_engine.py` | Encryption & Validation | `_get_fernet()`, `encrypt_secret()`, `decrypt_secret()`, `compute_message_content_hash()`, `validate_oauth_redirect_uri()`, `classify_incoming_reply()`. |
| `backend/app/services/pg_comms_engine.py` | `GmailOAuthProvider` | `is_configured()`, `build_authorization_url()`, `exchange_code()`, `refresh_access_token()`, `get_profile()`, `send_email()`, `revoke_token()`, `list_history()`, `get_message()`. |
| `backend/app/services/pg_comms_engine.py` | `AutonomousCommsService` | `start_gmail_oauth()`, `complete_gmail_oauth()`, `revoke_account()`, `discover_verified_contacts()`, `validate_attachments()`, `prepare_draft()`, `dispatch_message()`, `process_incoming_reply()`, `sync_incoming_gmail()`. |
| `backend/app/services/pg_agentic_policy.py` | `PolicyEngineService` | Enforces `_MANDATORY_APPROVAL_CATEGORIES = {"external_email_send", "civic_authority_correspondence"}`. |
| `backend/app/routers/v3_agentic.py` | `/api/v3/agentic/comms*` | `GET /comms`, `POST /comms/oauth/gmail/start`, `POST /comms/oauth/gmail/callback`, `POST /comms/accounts/{account_id}/sync-inbox`, `DELETE /comms/accounts/{account_id}`, `POST /comms/messages`, `POST /comms/messages/{message_id}/send`, `POST /comms/threads/{thread_id}/reply-inbound`. Guarded by `_require_agentic_operator` (`["organiser", "admin"]`). |
| `backend/app/agents/communications/agent.py` | `create_communications_agent()` | Google ADK `LlmAgent` definition for `communications` specialist. |
| `backend/app/agents/communications/pg_tools.py` | `COMMUNICATIONS_PG_TOOLS` | `pg_discover_verified_contacts`, `pg_prepare_message_draft`, `pg_get_message_draft_status`. |
| `backend/app/services/pg_journey_coordinator.py` | `JourneyCoordinator` | `_dispatch_external()` (stubbed for `gmail`), `prepare_journey_for_booking()`, `approve_and_execute_journey()`, `_execute_approved_actions()`, `handle_event_change()`, `cancel_journey()`. |
| `backend/app/repositories/journeys.py` | `JourneyRepository` | Persists `event_journeys`, `journey_actions`, `journey_approvals`, `journey_policies` (`require_email_approval`), `journey_audit_logs`, `email_message_ids_json`. |
| `backend/app/routers/v3_journeys.py` | `/api/v3/journeys*` | User-facing endpoints (`get_pg_current_user`) for journey prepare, approve, retry, revoke, policy update. |
| `backend/app/routers/auth.py` | `/oauth/providers`, `/oauth/google` | Separate login-only Google OAuth stub (not connected to Gmail comms). |
| `frontend/src/services/api.ts` | Lines 782–798 | `listAgenticComms`, `sendAgenticMessage`, `revokeCommsAccount`, `syncCommsInbox`. |
| `frontend/src/app/dashboard/command/page.tsx` | Lines 766–860 | Comms workspace tab; lacks OAuth connect button/callback handling. |
| `frontend/src/components/journeys/AutonomousJourneyPanel.tsx` | Line 30 | Renders `gmail` journey action status and preview. |

---

## 3. OAuth Lifecycle & Token-Storage Flow

1. **Start (`POST /api/v3/agentic/comms/oauth/gmail/start`):**
   - `AutonomousCommsService.start_gmail_oauth()` validates `redirect_uri` against `localhost:3000/8000`, `127.0.0.1:3000/8000`, or `ALLOWED_OAUTH_REDIRECT_URIS` prefix match.
   - Generates a 32-byte URL-safe `state` token and persists it in `communication_oauth_states` with a 600s TTL bound to `(state, user_id, "gmail", redirect_uri)`.
   - `GmailOAuthProvider.build_authorization_url()` requests `access_type=offline`, `prompt=consent`, and scopes `gmail.send`, `gmail.readonly`, `userinfo.email`.
2. **Callback (`POST /api/v3/agentic/comms/oauth/gmail/callback`):**
   - Atomically consumes single-use `state` via `consume_oauth_state()` (`UPDATE ... WHERE consumed_at IS NULL AND expires_at > NOW()`).
   - Exchanges authorization `code` at `https://oauth2.googleapis.com/token`.
   - Fetches `emailAddress` and `historyId` from `https://gmail.googleapis.com/gmail/v1/users/me/profile`.
   - Encrypts `access_token` and `refresh_token` with Fernet (`SHA-256` of `STAGE_TOKEN_ENCRYPTION_KEY` or `JWT_SECRET` or hardcoded dev key) and inserts a row into `communication_accounts` with `status='CONNECTED'`.
3. **Token Refresh (`dispatch_message` / `sync_incoming_gmail`):**
   - Checks `if acct.token_expires_at and acct.token_expires_at <= datetime.now(timezone.utc)`.
   - Decrypts `encrypted_refresh_token`, calls `https://oauth2.googleapis.com/token` (`grant_type=refresh_token`), re-encrypts new `access_token`, and updates `communication_accounts`.
4. **Revocation (`DELETE /api/v3/agentic/comms/accounts/{account_id}`):**
   - Attempts `POST https://oauth2.googleapis.com/revoke?token=<access_token>` (best-effort), then sets `status='REVOKED'` and nulls `encrypted_access_token` and `encrypted_refresh_token`.

---

## 4. Gmail Send Lifecycle (Preparation vs API Invocation vs Acceptance vs Delivery)

The codebase must clearly distinguish four distinct stages:

1. **Email Payload Preparation (`prepare_draft` / `prepare_journey_for_booking`):**
   - **Comms Engine:** Creates a `communication_threads` row and `communication_messages` row (`DRAFTED` or `AWAITING_APPROVAL`), validates attachment paths/size, computes `content_hash` (`SHA-256` of `recipient_email`, `subject`, `body_text`, `attachments`), and creates an `agentic_approvals` row when `task_id` and `step_id` are present.
   - **Journey Coordinator:** Creates a `journey_actions` row (`target_app="gmail"`, `operation_type="send_email"`, `requires_external_email=True`, `payload_hash`).
2. **Email API Invocation (`GmailOAuthProvider.send_email`):**
   - Constructs a `text/plain` `email.message.EmailMessage` (`To`, `Subject`, body), base64url-encodes it into `{"raw": ..., "threadId": ...}`, and sends `POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send` with `httpx.AsyncClient(timeout=15.0)`.
   - **Gap:** Does not attach `attachments`, does not set `From` header, and is **never called** by `JourneyCoordinator`.
3. **Gmail API Acceptance (`200 OK` response):**
   - Gmail returns `{"id": "<gmail_message_id>", "threadId": "<gmail_thread_id>"}`.
   - `AutonomousCommsService.dispatch_message()` persists `status="SENT"`, `provider_message_id`, `provider_thread_id`, `sent_at`, schedules a 48h follow-up, and emits `agentic_comms.message_sent` to `outbox`.
   - This proves **Gmail accepted the message into its outbound queue**, not that the recipient's mail server delivered it.
4. **Actual Delivery Confirmation:**
   - **Not implemented.** There is no bounce/DSN detection, no Sent-folder verification after timeout, and no delivery receipt tracking.

---

## 5. Communications Agent Integration

- `communications` (`backend/app/agents/communications/agent.py`) is a draft-only ADK specialist with three tools in `backend/app/agents/communications/pg_tools.py`:
  - `pg_discover_verified_contacts`: Reads verified performers/venues from PostgreSQL registries.
  - `pg_prepare_message_draft`: Calls `AutonomousCommsService.prepare_draft()`, returning `message_id`, `approval_id`, `content_hash`, and `dispatched=False`.
  - `pg_get_message_draft_status`: Reads message + approval status with ownership check.
- **Security strength:** Specialist tools cannot approve or send emails and never access OAuth tokens.

---

## 6. Autonomous Journey Integration

Current end-to-end flow:

`booking.created` (`pg_booking_workflow.py:561`) → `JourneyCoordinator.prepare_journey_for_booking()` → `event_journeys` + 5 `journey_actions` (`calendar`, `reminders`, `notes`, `maps`, `gmail`) → `POST /api/v3/journeys/{id}/approve` → `_execute_approved_actions()` → `_dispatch_external()`.

**Critical Disconnect:**
- For `calendar`, `reminders`, `notes`, and `maps`, `_dispatch_external()` dispatches to real macOS UCG adapters (`ucg_gateway.dispatch`) or `AppleMapsAdapter`.
- For `gmail`, `_dispatch_external()` (`pg_journey_coordinator.py:119-126`) **returns a synthetic dict** (`{"status": "prepared_for_comms", "external_id": "gmail-msg-...", ...}`) and marks the `journey_action` as `COMPLETED`.
- Consequently:
  1. No `communication_threads` or `communication_messages` record is created.
  2. No Gmail OAuth account is checked or used.
  3. No real email is ever sent on booking confirmation or event modification (`handle_event_change`).
  4. Cancellation (`cancel_journey`) cleans up Calendar, Reminders, and Notes, but creates no cancellation notification email action.

---

## 7. Existing Tests & Coverage

| Test File | Tests | Provider Used | Real Gmail Covered? |
|---|---|---|---|
| `backend/test_postgres_autonomous_comms.py` | `test_incoming_reply_classification_safety`, `test_e2e_comms_oauth_approval_dispatch_reply_and_followup_cancel`, `test_comms_security_attachments_policy_revocation_failure_and_isolation`, `test_oauth_csrf_state_redirect_validation_and_incremental_history_sync` | `_MockGmailProvider` (in-memory fake) | **No** — zero live or `httpx`-mocked `GmailOAuthProvider` tests. |
| `backend/test_postgres_milestone25_coordination.py` | `test_m25_full_lifecycle_approval_partial_retry_change_and_cancel`, `test_m25_failed_booking_blocked_and_tamper_rejected` | Custom fake dispatcher (`_fake_dispatcher`) | **No** — bypasses `_dispatch_external()` completely. |

`GmailOAuthProvider` HTTP methods (`exchange_code`, `refresh_access_token`, `get_profile`, `send_email`, `list_history`, `get_message`, `revoke_token`) have **0% test coverage** in the test suite.

---

## 8. Audit Findings (Critical, High, Medium, Low)

### CRITICAL Findings

#### C-1: Autonomous Journey Gmail Dispatch Is Completely Simulated
- **Severity:** Critical
- **File & Function:** `backend/app/services/pg_journey_coordinator.py` → `JourneyCoordinator._dispatch_external()` (lines 118–126)
- **Current Behaviour:** Returns a fabricated `external_id` (`gmail-msg-{uuid.uuid4().hex[:10]}`) and `"status": "prepared_for_comms"`, causing `_execute_approved_actions()` to mark the action `COMPLETED` without sending any email or creating a `communication_messages` row.
- **Required Behaviour:** Bridge journey Gmail actions through `AutonomousCommsService` (`prepare_draft` + `dispatch_message`) using the user's connected Gmail OAuth account, persisting the real Gmail `provider_message_id` and `provider_thread_id`, and returning `REQUIRES_PERMISSION` / `FAILED` when no Gmail account is connected or dispatch fails.
- **Evidence:** `pg_journey_coordinator.py:119-126`.

#### C-2: Duplicate-Send Race & Timeout/Crash Vulnerability in `dispatch_message`
- **Severity:** Critical
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `AutonomousCommsService.dispatch_message()` (lines 590–747)
- **Current Behaviour:** Only checks `if msg.status == "SENT" and msg.provider_message_id`. It does **not** lock the row (`SELECT ... FOR UPDATE`) or reject `msg.status == "SENDING"`. Concurrent calls can both pass line 591 and send the same email twice. Additionally, if `provider.send_email()` succeeds on Gmail's side but times out (`httpx.ReadTimeout` at 15s) or the process crashes before `update_message(..., status="SENT")` commits, `provider_message_id` stays `None` and any retry will send a duplicate email.
- **Required Behaviour:** Use an atomic PostgreSQL state transition (`UPDATE communication_messages SET status='SENDING', dispatch_attempts=dispatch_attempts+1 WHERE id=:id AND status IN ('APPROVED', 'AWAITING_APPROVAL', 'FAILED') RETURNING ...` with approval verified), block concurrent `SENDING` dispatches, and implement uncertain-outcome reconciliation (e.g., searching Gmail Sent/History by an `X-Stage-Message-Id` / `Message-ID` header before retrying after a timeout).
- **Evidence:** `pg_comms_engine.py:591, 677-703`.

#### C-3: Audience Users Blocked from Connecting Gmail or Sending Comms Emails
- **Severity:** Critical
- **File & Function:** `backend/app/routers/v3_agentic.py` → `_require_agentic_operator` (line 52) and `/comms/*` routes (lines 419–643)
- **Current Behaviour:** `_require_agentic_operator = require_pg_role(["organiser", "admin"])` blocks `audience`, `performer`, and `venue_provider` users with HTTP 403. Audience users are the primary users of Milestone 25 Autonomous Event Journeys.
- **Required Behaviour:** Allow authenticated users (`get_pg_current_user`) to manage their own OAuth-connected Gmail accounts and journey-scoped correspondence, while keeping organiser-only specialist agent orchestration restricted to `["organiser", "admin"]`.
- **Evidence:** `v3_agentic.py:52, 434-457, 589-625` vs `v3_journeys.py:64`.

#### C-4: Attachments Silently Dropped by `GmailOAuthProvider.send_email`
- **Severity:** Critical
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `GmailOAuthProvider.send_email()` (lines 212–238)
- **Current Behaviour:** `attachments` parameter is accepted in the signature, validated in `prepare_draft()`, included in `compute_message_content_hash()`, and gated by `external_attachment_send` policy — yet `send_email()` builds a plain `EmailMessage` and completely ignores `attachments`.
- **Required Behaviour:** Either construct proper `MIMEMultipart` attachments from validated workspace/artifact sources or explicitly reject/fail messages with non-empty `attachments` until MIME attachment encoding is implemented.
- **Evidence:** `pg_comms_engine.py:212-238`.

---

### HIGH Findings

#### H-1: Hardcoded Fallback Fernet Key for OAuth Token Encryption
- **Severity:** High
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `_get_fernet()` (lines 53–56)
- **Current Behaviour:** Falls back to `"stage-v3-dev-comms-key"` when `STAGE_TOKEN_ENCRYPTION_KEY` and `JWT_SECRET` are unset (both are currently unset in `backend/.env`).
- **Required Behaviour:** Fail closed in non-dev environments (or whenever live Gmail OAuth is enabled) if `STAGE_TOKEN_ENCRYPTION_KEY` is missing/weak; never encrypt real user OAuth tokens with a public repository constant.
- **Evidence:** `pg_comms_engine.py:53-56`; `backend/.env` check (`STAGE_TOKEN_ENCRYPTION_KEY_SET: False`).

#### H-2: Unhandled Exceptions & Missing 401/Revocation Recovery in Token Refresh
- **Severity:** High
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `AutonomousCommsService.dispatch_message()` (lines 655–675) and `sync_incoming_gmail()` (lines 866–879)
- **Current Behaviour:** `refresh_access_token()` runs **outside** the `try...except` block. If Google returns `400 invalid_grant` (revoked/expired refresh token), `httpx` raises an unhandled `HTTPStatusError` (HTTP 500) instead of transitioning the account to `REVOKED`/`EXPIRED` and the message to `FAILED`. Additionally, there is no clock-skew buffer (e.g., 60s) on `token_expires_at`, and no retry-after-refresh if `send_email()` returns HTTP 401 for an externally revoked access token.
- **Required Behaviour:** Refresh proactively with a 60s skew buffer, catch `httpx.HTTPStatusError` (`invalid_grant` / `401` / `403` / `429`), transition account status to `REVOKED`/`EXPIRED` when refresh fails, and handle HTTP 401 on `send_email()` by refreshing once before failing cleanly.
- **Evidence:** `pg_comms_engine.py:655-685, 866-879`.

#### H-3: Journey `require_email_approval=False` Can Bypass Mandatory Email Approval Policy
- **Severity:** High
- **File & Function:** `backend/app/services/pg_journey_coordinator.py` → `handle_event_change()` (lines 953–981)
- **Current Behaviour:** Sets `approved_by_user = not bool(policy.get("require_email_approval", True))` and `status = "APPROVED" if email_auto else "PENDING_APPROVAL"`, bypassing `PolicyEngineService._MANDATORY_APPROVAL_CATEGORIES` (`external_email_send` always requires approval).
- **Required Behaviour:** External emails must always require explicit user approval bound to exact recipient, subject, body, and attachments before dispatch, regardless of convenience flags.
- **Evidence:** `pg_journey_coordinator.py:953-973` vs `pg_agentic_policy.py:138-143`.

#### H-4: Approval & Content-Hash Bypass Paths in `dispatch_message`
- **Severity:** High
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `prepare_draft()` (line 539) and `dispatch_message()` (lines 606–632)
- **Current Behaviour:** `prepare_draft()` only creates an `agentic_approvals` row when `task_id` AND `step_id` are provided. When `msg.approval_id` is `None`, `dispatch_message()` allows `msg.status == "APPROVED"` or `auto_approved_by_step=True` without any `content_hash` verification.
- **Required Behaviour:** Always bind approval to `content_hash` (even for standalone/journey-triggered messages without `agentic_tasks` steps) and remove or strictly guard `auto_approved_by_step` for `external_email_send`.
- **Evidence:** `pg_comms_engine.py:539, 606-632`.

#### H-5: Frontend Lacks Gmail OAuth Connect & Callback Flow
- **Severity:** High
- **File & Function:** `frontend/src/services/api.ts` (lines 782–798) and `frontend/src/app/dashboard/command/page.tsx` (lines 766–812)
- **Current Behaviour:** UI displays `"No Gmail OAuth account connected"` with no button to call `POST /api/v3/agentic/comms/oauth/gmail/start` and no callback handler for `code`/`state` → `POST /api/v3/agentic/comms/oauth/gmail/callback`.
- **Required Behaviour:** Add `startGmailOAuth` and `completeGmailOAuth` to `api.ts` and a connect/callback UI flow (accessible to audience users from Journey/Settings as well as Command Center).
- **Evidence:** `command/page.tsx:766-812`; `api.ts:782-798`.

---

### MEDIUM Findings

#### M-1: Plain `INSERT` in `upsert_account` & Missing Uniqueness Constraint
- **Severity:** Medium
- **File & Function:** `backend/app/repositories/agentic_comms.py` → `upsert_account()` (lines 213–254); `backend/alembic/versions/20261203_0008_autonomous_communications.py` (lines 20–37)
- **Current Behaviour:** `upsert_account` always inserts a new row instead of updating on `(user_id, provider, account_email)`. Reconnecting Gmail leaves multiple `CONNECTED` rows, and `get_active_account_for_user` picks `ORDER BY updated_at DESC LIMIT 1`.
- **Required Behaviour:** Add a unique constraint/index on `(user_id, provider, account_email)` (or revoke prior active rows) and use `ON CONFLICT DO UPDATE` (preserving existing `encrypted_refresh_token` if Google omits `refresh_token` on re-consent).
- **Evidence:** `agentic_comms.py:226-254`; `0008_autonomous_communications.py:20-37`.

#### M-2: Over-Broad OAuth Scope (`gmail.readonly`) Requested by Default
- **Severity:** Medium
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `GMAIL_SCOPES` (lines 43–47)
- **Current Behaviour:** Requests `gmail.readonly` in addition to `gmail.send` and `userinfo.email`, granting full read access to the user's entire mailbox.
- **Required Behaviour:** Separate send-only (`gmail.send` + `userinfo.email`) from optional reply-sync (`gmail.readonly` or incremental opt-in), especially for audience booking confirmation emails that do not need inbox reading.
- **Evidence:** `pg_comms_engine.py:43-47`.

#### M-3: Potential Token Leakage in `revoke_token` Exception Logging
- **Severity:** Medium
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `GmailOAuthProvider.revoke_token()` (lines 240–242) and `revoke_account()` (lines 405–408)
- **Current Behaviour:** `revoke_token` passes `params={"token": token}` in the URL query string, and `revoke_account` logs `logger.warning("... %s", exc)`. `httpx` exception strings include the full request URL with query parameters.
- **Required Behaviour:** Send `token` in POST form `data={"token": token}` (as recommended by Google) and log only exception type/status code, never raw `httpx` exception strings containing request URLs.
- **Evidence:** `pg_comms_engine.py:240-242, 405-408`.

#### M-4: `validate_oauth_redirect_uri` Uses `startswith` Prefix Matching
- **Severity:** Medium
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `validate_oauth_redirect_uri()` (lines 92–111)
- **Current Behaviour:** `clean.startswith(prefix)` allows `http://localhost:3000.evil.com/...` if a prefix lacks a trailing slash or port boundary check.
- **Required Behaviour:** Parse with `urllib.parse.urlsplit()` and validate exact `(scheme, netloc)` against an allowlist.
- **Evidence:** `pg_comms_engine.py:106`.

#### M-5: No Gmail Quota / Rate-Limit (`429`) or Transient `5xx` Retry Handling
- **Severity:** Medium
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `GmailOAuthProvider` (lines 170–266)
- **Current Behaviour:** Single `httpx` call with `raise_for_status()` and no differentiation between `429` rate limit, `403` insufficient scope/quota, `401` invalid token, and `5xx` transient errors.
- **Required Behaviour:** Map Gmail API error codes cleanly (`401` → refresh/revoke, `403` → insufficient scope/quota error, `429` → bounded retry/backoff honoring `Retry-After`).
- **Evidence:** `pg_comms_engine.py:231-238`.

---

### LOW Findings

#### L-1: Duplicate Method Definitions in `AgenticCommsRepository`
- **Severity:** Low
- **File & Function:** `backend/app/repositories/agentic_comms.py` (lines 322–395 and 415–489)
- **Current Behaviour:** `update_history_cursor`, `create_oauth_state`, and `consume_oauth_state` are each defined twice identically.
- **Required Behaviour:** Remove duplicate definitions.
- **Evidence:** `agentic_comms.py:322-489`.

#### L-2: Hardcoded `"Asia/Kolkata"` Timezone in Follow-Up Scheduling
- **Severity:** Low
- **File & Function:** `backend/app/services/pg_comms_engine.py` → `dispatch_message()` (line 709)
- **Current Behaviour:** Hardcodes `validate_timezone("Asia/Kolkata")` when clamping follow-up due time.
- **Required Behaviour:** Use the user's configured timezone from `user_settings` with `"Asia/Kolkata"` or `"UTC"` as fallback.
- **Evidence:** `pg_comms_engine.py:709`.

#### L-3: `GmailOAuthProvider` Credentials Not Surfaced in `Settings`
- **Severity:** Low
- **File & Function:** `backend/app/config.py` → `Settings`
- **Current Behaviour:** `pg_comms_engine.py` reads `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, and `ALLOWED_OAUTH_REDIRECT_URIS` via raw `os.getenv()`, bypassing `app.config.settings`.
- **Required Behaviour:** Centralize all Gmail OAuth & encryption settings in `Settings` for consistent startup/readiness checks.
- **Evidence:** `config.py:14-80` vs `pg_comms_engine.py:54, 102, 145-146`.

---

## 9. Missing Components Required for Real Gmail Delivery

1. **Google Cloud OAuth2 Client Credentials & High-Entropy Encryption Key** (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`) in local/deployment environment.
2. **Real Journey → Comms Bridge** in `JourneyCoordinator._dispatch_external()` replacing the `gmail-msg-<hex>` stub with `AutonomousCommsService` (`prepare_draft` + `dispatch_message`) and `REQUIRES_PERMISSION` handling when no Gmail account is connected.
3. **Atomic `SENDING` Lock & Uncertain-Outcome Reconciliation** (custom `Message-ID` / `X-Stage-Message-Id` header + Sent-folder/History check before retrying after timeout/crash).
4. **Role & UI Access for Audience Users** (`v3_agentic.py` / `v3_journeys.py` user-scoped Gmail connect/disconnect endpoints + frontend OAuth start/callback UI).
5. **MIME Attachment Support** (or explicit rejection) in `GmailOAuthProvider.send_email()`.
6. **Hardened OAuth Error Recovery & Fail-Closed Encryption** (no hardcoded dev Fernet key for live tokens; structured `401`/`403`/`429`/`invalid_grant` handling).
7. **HTTP-Level Tests for `GmailOAuthProvider`** (mocked `httpx.MockTransport` covering OAuth exchange, refresh, `401`/`403`/`429`, `send_email` payload & attachments, and `revoke_token` form body).

---

## 10. Recommended Implementation Sequence (Task 25.7.2 Onward)

1. **Task 25.7.2 — Hardening & Auth/Reliability Fixes in `pg_comms_engine.py` & `agentic_comms.py`:**
   - Remove duplicate methods in `AgenticCommsRepository`; add unique constraint / `ON CONFLICT DO UPDATE` for `communication_accounts` (preserving refresh token if omitted on re-auth).
   - Fail closed if `STAGE_TOKEN_ENCRYPTION_KEY` is missing when OAuth is active; fix `validate_oauth_redirect_uri` with `urlsplit`; move `revoke_token` param to form `data`; redact error logs.
   - Add atomic `SENDING` state transition, 60s expiry skew buffer, `invalid_grant`/`401`/`403`/`429` error handling, `Message-ID` header + timeout reconciliation, and MIME attachment support.
   - Add `httpx.MockTransport` unit/integration tests for `GmailOAuthProvider`.
2. **Task 25.7.3 — Wire `JourneyCoordinator` & Audience OAuth Flow:**
   - Replace the `_dispatch_external()` Gmail stub in `pg_journey_coordinator.py` with `AutonomousCommsService`.
   - Enforce mandatory approval + `content_hash` on all external journey emails (remove `require_email_approval=False` bypass).
   - Expose user-scoped Gmail OAuth start/callback/status/disconnect endpoints for all authenticated users and add the frontend "Connect Gmail" + callback UI.
3. **Task 25.7.4 — Controlled Live Gmail Acceptance Verification:**
   - Configure test Google OAuth credentials in local `.env` (never committed), connect an explicitly authorized test Gmail account, execute one controlled approved send via STAGE, verify real `provider_message_id` / `provider_thread_id` in PostgreSQL, and verify duplicate-send protection and token revocation.
