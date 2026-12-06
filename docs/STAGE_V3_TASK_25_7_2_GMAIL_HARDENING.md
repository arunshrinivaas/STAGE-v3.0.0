# STAGE v3.0.0 — Task 25.7.2: Gmail Security, Reliability & Provider Hardening

**Completed:** 2026-12-06  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Status:** Hardening complete & verified with `httpx.MockTransport` + PostgreSQL `stage_v3_mig_test`  
**Live Email Confirmation:** **No real email was sent** during this task, and live Gmail delivery is **not** claimed as operational (OAuth credentials are not configured and `JourneyCoordinator` Gmail integration is deferred to Task 25.7.3).

---

## 1. Audit Findings Addressed

From `docs/STAGE_V3_TASK_25_7_1_GMAIL_INTEGRATION_AUDIT.md`:

- **C-2:** Duplicate-send race & timeout/crash vulnerability in `dispatch_message()` — fixed via atomic `acquire_sending_lock()`, `SENDING`/`UNKNOWN_OUTCOME` guards, stable RFC `Message-ID` generation, and `rfc822msgid:` reconciliation.
- **C-4:** Silent attachment drop in `GmailOAuthProvider.send_email()` — fixed via explicit pre-dispatch rejection of non-empty attachments in both `dispatch_message()` and `GmailOAuthProvider.send_email()`.
- **H-1:** Hardcoded Fernet fallback key (`"stage-v3-dev-comms-key"` / `JWT_SECRET`) — removed; `_get_fernet()` now fails closed (`TokenEncryptionConfigError`) when `STAGE_TOKEN_ENCRYPTION_KEY` is missing, placeholder, or `< 16` chars.
- **H-2:** Unhandled token-refresh exceptions & missing 401 recovery — added `_ensure_valid_access_token()` with 60s expiry skew buffer, explicit `invalid_grant` → `REVOKED` account transition, and single-retry HTTP 401 refresh recovery in `dispatch_message()`.
- **H-4:** Approval & `content_hash` bypass via `auto_approved_by_step=True` or missing `approval_id` — removed bypass; all external-email categories require an `agentic_approvals` row owned by `msg.user_id` with matching `content_hash`.
- **M-1:** Plain `INSERT` in `upsert_account()` & missing uniqueness constraint — added partial unique index `uq_comm_accounts_active_user_provider_email` and `ON CONFLICT DO UPDATE` preserving `encrypted_refresh_token` when Google omits it on re-consent.
- **M-3:** Token leakage risk in `revoke_token()` query string & exception logs — moved token to POST form `data={"token": token}` and redacted exception logging to `type(exc).__name__`.
- **M-4:** `startswith()` redirect URI validation — replaced with `urllib.parse.urlsplit()` exact `(scheme, hostname, port)` origin matching.
- **M-5:** Missing `403`/`429`/`Retry-After`/`5xx` handling — added typed `GmailProviderError` hierarchy with bounded exponential backoff + jitter and `Retry-After` support.
- **L-1 & L-3:** Removed duplicate repository methods in `AgenticCommsRepository` and centralized Gmail OAuth & encryption settings in `Settings`.

*(Note: C-1 Journey stub integration, C-3 audience role access, and H-5 frontend OAuth UI are intentionally scoped to Task 25.7.3.)*

---

## 2. Files Modified / Created

| File | Purpose |
|---|---|
| `backend/app/config.py` | Centralized `google_oauth_client_id`, `google_oauth_client_secret`, `stage_token_encryption_key`, `allowed_oauth_redirect_uris`, `gmail_api_timeout_seconds`, `gmail_max_retries` on `Settings`. |
| `backend/alembic/versions/20261206_0015_gmail_hardening.py` | Safe migration adding `rfc_message_id`, `dispatch_attempt_id`, and partial unique index `uq_comm_accounts_active_user_provider_email`. |
| `backend/app/repositories/agentic_comms.py` | Removed duplicate methods; added `UNKNOWN_OUTCOME` status, `rfc_message_id`/`dispatch_attempt_id`, conflict-safe `upsert_account()`, and atomic `acquire_sending_lock()`. |
| `backend/app/services/pg_comms_engine.py` | Fail-closed Fernet encryption, `urlsplit` redirect validation, POST form revocation, hardened `GmailOAuthProvider` with `MockTransport` support & typed errors, proactive 60s refresh, `SENDING` lock, `UNKNOWN_OUTCOME` reconciliation, mandatory approval + `content_hash`, and attachment rejection. |
| `backend/test_postgres_gmail_hardening.py` | New test suite exercising `GmailOAuthProvider` via `httpx.MockTransport` and PostgreSQL dispatch hardening. |
| `backend/test_postgres_autonomous_comms.py` | Updated to supply `STAGE_TOKEN_ENCRYPTION_KEY` and real `agentic_approvals` records instead of `auto_approved_by_step=True`. |
| `backend/test_postgres_task24b_security_orchestration.py` | Updated to supply `STAGE_TOKEN_ENCRYPTION_KEY`. |

---

## 3. Security Changes

- **Fail-closed OAuth token encryption:** `_get_fernet()` rejects missing, placeholder (`replace_with_high_entropy_random_secret`), or short (`< 16` char) `STAGE_TOKEN_ENCRYPTION_KEY` values and no longer falls back to `JWT_SECRET` or a dev constant. Existing SHA-256-derived and raw 44-char Fernet keys remain compatible.
- **Redirect URI validation:** `_origin_key()` parses with `urlsplit()`, rejects credentials in URLs and non-`http`/`https` schemes, and matches exact `(scheme, hostname, port)` against allowed origins.
- **Revocation & log redaction:** `revoke_token()` sends `data={"token": token}` (`application/x-www-form-urlencoded`); `revoke_account()` logs only `type(exc).__name__`.
- **Mandatory approval & content integrity:** `dispatch_message()` rejects `auto_approved_by_step=True` and missing `approval_id` for external emails, verifies `appr.user_id == msg.user_id` and `appr.status == "APPROVED"`, and requires exact `content_hash` match.
- **Explicit attachment rejection:** Non-empty `attachments` are rejected before HTTP dispatch.

---

## 4. Dispatch State-Machine Changes

`APPROVED` → *(atomic `acquire_sending_lock()`)* → `SENDING` (`dispatch_attempt_id`, `rfc_message_id`):
- **Concurrent call while `SENDING`:** Rejected with HTTP `409`.
- **Gmail `200 OK`:** Transitions to `SENT` with `provider_message_id`, `provider_thread_id`, `sent_at`.
- **Gmail `401`:** Refreshes token once and retries `send_email` once.
- **Gmail `403` / `invalid_grant` / permanent `4xx`:** Transitions to `FAILED` (refresh failure marks account `REVOKED` or `ERROR`).
- **Gmail `429` / `5xx`:** Bounded retries (`gmail_max_retries`) honoring `Retry-After` with exponential backoff + jitter.
- **Network timeout / transport drop (`GmailUncertainOutcomeError`):** Never blindly retries `POST /messages/send`. If `gmail.readonly` scope is present, queries `users/me/messages?q=rfc822msgid:<id>`:
  - Match found → reconciles to `SENT` with recovered `provider_message_id` / `provider_thread_id`.
  - No match or reconciliation unavailable → transitions to `UNKNOWN_OUTCOME` and blocks automatic resend (HTTP `409`).

---

## 5. Database / Migration Changes

- **Revision:** `0015_gmail_hardening` (revises `0014_travel_intelligence`), verified applied to `stage_v3_mig_test`.
- **Columns on `communication_messages`:** `rfc_message_id TEXT`, `dispatch_attempt_id TEXT`.
- **Index on `communication_accounts`:** `CREATE UNIQUE INDEX uq_comm_accounts_active_user_provider_email ON communication_accounts (user_id, provider, LOWER(account_email)) WHERE status != 'REVOKED'` — verified safe against existing `stage_v3_mig_test` data (15 distinct users, zero active duplicates) while preserving historical `REVOKED` rows.

---

## 6. Test Coverage & Exact Results

1. **PostgreSQL Gmail Hardening + Comms + Security + Milestone 25 Suites** (using `httpx.MockTransport` and fake providers against `stage_v3_mig_test`):
   - Command:
     `DATABASE_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_gmail_hardening.py test_postgres_autonomous_comms.py test_postgres_task24b_security_orchestration.py test_postgres_milestone25_coordination.py -v`
   - Result: **11 passed, 38 warnings in 11.23s**
2. **UCG Milestone 2 Regression Suite** (isolated SQLite DB):
   - Command:
     `DATABASE_PATH="/tmp/test_ucg_m2_gmail_hardening.db" .venv/bin/pytest test_ucg_milestone2.py -v`
   - Result: **13 passed, 59 warnings in 3.22s**
3. **Diff Hygiene:**
   - Command: `git diff --check` → **Command exited with code 0**
4. **Frontend Build:** Not re-run because no API contracts or frontend files were modified in Task 25.7.2.

---

## 7. Remaining Limitations

- `JourneyCoordinator._dispatch_external()` still uses the Task 25.7.1 Gmail stub (deferred to Task 25.7.3).
- Audience users are still blocked from `/api/v3/agentic/comms/*` by `_require_agentic_operator` (`["organiser", "admin"]`), and the frontend lacks a "Connect Gmail" OAuth UI (deferred to Task 25.7.3).
- MIME attachment encoding is not implemented (attachments are explicitly rejected).
- Google OAuth credentials (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`) are not configured in `backend/.env`, so no live Gmail API calls have been executed.

---

## 8. Explicit Confirmation

**No real email was sent** during Task 25.7.2. All HTTP provider tests used `httpx.MockTransport`, and all database tests ran against local test databases with full cleanup.
