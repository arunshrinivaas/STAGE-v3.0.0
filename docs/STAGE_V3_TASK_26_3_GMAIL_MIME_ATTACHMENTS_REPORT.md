# STAGE v3.0.0 — Task 26.3: Secure Gmail MIME Attachment Support Report

## 1. Initial Architecture & Findings

- **Previous Limitation (Task 25.7.2):** `GmailOAuthProvider.send_email()` and `AutonomousCommsService.dispatch_message()` in `backend/app/services/pg_comms_engine.py` explicitly rejected any message with non-empty `attachments` / `attachments_json` (`attachments_unsupported`). `validate_attachments()` only performed basic path checks on `source_ref` metadata without validating binary bytes, magic headers, aggregate size, or header injection, and `communication_messages.attachments_json` held only metadata with no persistent byte storage.
- **Existing Security Controls Preserved:** Atomic PostgreSQL sending lock (`acquire_sending_lock`), stable `Message-ID` (`<stage-{msg.id}@stage.local>`), dispatch attempt IDs, bounded retry & 401 token-refresh recovery, `UNKNOWN_OUTCOME` reconciliation and duplicate-send blocking, Fernet token encryption, and SHA-256 `content_hash` approval binding.

## 2. Files Changed & Migrations Added

- **Migration:** `backend/alembic/versions/20261208_0017_comms_attachments.py` (`0017_comms_attachments`, chained from `0016_journey_unknown_outcome`) creating `communication_attachments` with `(message_id, user_id)` foreign keys and index.
- **Backend:**
  - `backend/app/config.py`: Added `gmail_max_attachment_bytes` (`GMAIL_MAX_ATTACHMENT_BYTES`, default `10485760` = 10 MB) and `gmail_max_aggregate_attachment_bytes` (`GMAIL_MAX_AGGREGATE_ATTACHMENT_BYTES`, default `20971520` = 20 MB).
  - `backend/app/services/attachment_validator.py`: Centralized attachment validation service.
  - `backend/app/repositories/agentic_comms.py`: Added `CommunicationAttachmentRecord` (with `content_bytes` excluded from serialization) and owner-isolated `create_attachment`, `list_attachments_for_message`, `get_attachment_for_user`, `delete_attachment_for_user`, plus `attachments_json` support on `update_message`.
  - `backend/app/services/pg_comms_engine.py`: Added `build_mime_email()`, normalized attachment digest hashing in `compute_message_content_hash()`, enabled MIME attachment dispatch in `GmailOAuthProvider.send_email()`, and enforced pre-dispatch attachment integrity/ownership verification and `remove_attachment()` approval invalidation in `AutonomousCommsService`.
  - `backend/app/routers/v3_agentic.py`: Extended `POST /api/v3/agentic/comms/messages` with `attachments` (`CommsAttachmentInput`) and added `DELETE /api/v3/agentic/comms/messages/{message_id}/attachments/{attachment_id}`.
- **Frontend:**
  - `frontend/src/types/index.ts`, `frontend/src/services/api.ts`, `frontend/src/app/dashboard/command/page.tsx`.
- **Tests:**
  - `backend/test_postgres_task26_3_gmail_attachments.py`
  - `backend/test_postgres_gmail_hardening.py` (updated Task 25.7.2 `attachments_unsupported` assertions to reflect Task 26.3 MIME attachment support)
  - `frontend/tests/gmailAttachments.test.mjs`

## 3. Attachment Validation & Storage Design

- **Validation (`attachment_validator.py`):**
  - Enforces configurable per-file (default 10 MB) and aggregate (default 20 MB) byte limits and max 10 attachments per message.
  - Rejects path traversal (`..`, `/`, `\`), null bytes, control characters, filenames > 255 chars, and CR/LF/NUL header injection in email headers and MIME types.
  - Rejects dangerous extensions (`.exe`, `.bat`, `.sh`, `.js`, `.html`, `.svg`, `.dmg`, `.jar`, etc.) and executable/script magic bytes (`MZ`, `\x7fELF`, Mach-O, `#!`).
  - Performs content-based magic-byte MIME detection (`application/pdf`, `image/png`, `image/jpeg`, `image/gif`, `image/webp`, UTF-8 `text/plain` / `text/csv`, `.docx`/`.xlsx`/`.pptx`) and rejects MIME spoofing or extension mismatches without trusting client-supplied MIME types.
- **Storage & Ownership:**
  - Raw bytes are stored in PostgreSQL `communication_attachments` (`BYTEA`) scoped by `(message_id, user_id)` with `ON DELETE CASCADE`.
  - `communication_messages.attachments_json` and `agentic_approvals.proposed_payload` store only sanitized metadata (`attachment_id`, `filename`, `mime_type`, `size_bytes`, `sha256_digest`) — raw bytes are never written to logs, audit records, or local filesystem paths.

## 4. MIME Implementation Details

- `build_mime_email()` uses Python's `email.message.EmailMessage`:
  - Empty attachment lists preserve existing single-part `text/plain` (or `multipart/alternative` when `body_html` is provided).
  - Messages with attachments produce `multipart/mixed` containing the text/HTML body plus each attachment with `Content-Transfer-Encoding: base64`, `Content-Disposition: attachment`, and RFC 2231/5987 encoding for non-ASCII filenames.
  - Encoded with `base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")` into the Gmail API `{"raw": ..., "threadId": ...}` payload.

## 5. Approval-Integrity & Security Controls

- `compute_message_content_hash()` binds `recipient_email`, `subject`, `body_text`, and normalized attachment metadata (`attachment_id`, `filename`, `mime_type`, `size_bytes`, `sha256_digest`).
- Before dispatch, `AutonomousCommsService.dispatch_message()` loads `communication_attachments` scoped by `(message_id, user_id)`, verifies exact count/order, recomputes `sha256(content_bytes)` and `len(content_bytes)` against both the DB row and `attachments_json`, and verifies `compute_message_content_hash()` against `approval.proposed_payload["content_hash"]`. Any mismatch or post-approval modification resets the message to `AWAITING_APPROVAL` and raises `409 Conflict`.
- `remove_attachment()` enforces message ownership (`403` for non-owners) and invalidates any existing `APPROVED` status back to `AWAITING_APPROVAL`.

## 6. Tests Executed & Exact Results

- **Backend PostgreSQL & Mocked Gmail Transport Suite (disposable DB `stage_v3_task26_3_test` migrated through `0017_comms_attachments`, dropped after run):**
  `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task26_3_test" .venv/bin/python -m pytest test_postgres_task26_3_gmail_attachments.py test_postgres_gmail_hardening.py test_postgres_autonomous_comms.py test_postgres_journey_gmail_integration.py test_postgres_task24b_security_orchestration.py test_postgres_milestone25_coordination.py -v`
  - **Result:** **20 passed, 0 failed, 0 skipped**.
- **Frontend Unit Tests, TypeScript & Production Build:**
  - `cd frontend && node --test tests/*.test.mjs`: **52 passed, 0 failed**.
  - `cd frontend && npx tsc --noEmit`: **Passed** (0 errors).
  - `cd frontend && npm run build`: **Passed** (exit code 0, all 16 routes compiled).
- **Diff Hygiene:** `git diff --check`: **Passed** (no output).

## 7. Known Limitations & Deferred Work

- `AutonomousJourneyPanel` booking emails are currently generated by `JourneyCoordinator` as text/plain confirmations without file attachments; attachment composition UI is exposed in the AI Command Centre (`frontend/src/app/dashboard/command/page.tsx`) where outbound drafts are composed and approved.
- Adding new attachments to an existing draft after creation (rather than composing with attachments and removing before/after approval) is deferred; users can compose a new draft or remove attachments from an existing draft.

## 8. Final Acceptance Verdict

**ACCEPTED** — Secure Gmail MIME attachment validation, owner-isolated PostgreSQL storage, standards-compliant MIME encoding, approval-hash binding, and dispatch reliability (`SENDING` lock, stable `Message-ID`, retry, `UNKNOWN_OUTCOME`) are implemented and verified across all 20 backend PostgreSQL tests and 52 frontend tests.
