# STAGE v3.0.0 — Task 27.1: Autonomous Civic Permission Lifecycle Report

**Status:** Completed and Verified  
**Scope:** Organiser Agent Autonomous Civic Permission Lifecycle (`0019_civic_lifecycle`)

---

## 1. Architecture & Reuse Summary

Task 27.1 extends the existing PostgreSQL + CivicAssist architecture rather than introducing parallel approval, communication, or reminder systems:

- **Authority & Jurisdiction Registry:** Added `civic_authorities` table (`backend/alembic/versions/20261208_0019_civic_lifecycle_and_authorities.py`) and `CivicAuthoritiesRepository` (`backend/app/repositories/civic_authorities.py`) with verification status (`VERIFIED`, `PARTIALLY_VERIFIED`, `UNVERIFIED`, `STALE`). STAGE never invents authority emails, portal URLs, or departments.
- **Permission Lifecycle & State Machine:** Extended `civic_permission_cases` (`0019_civic_lifecycle`) and `CivicCasesRepository` (`backend/app/repositories/civic_cases.py`) with 9 new lifecycle columns (`authority_id`, `submission_channel`, `submission_reference`, `application_data_json`, `deadlines_json`, `correspondence_refs_json`, `document_ids_json`, `assessment_inputs_json`, `last_status_note`) and Task 27.1 statuses (`NEEDS_INFORMATION`, `NEEDS_VERIFICATION`, `AWAITING_ORGANISER_APPROVAL`, `APPROVED_FOR_SUBMISSION`, `SUBMISSION_PENDING`, `ACKNOWLEDGED`, `ADDITIONAL_INFORMATION_REQUIRED`, `EXPIRED`, `CANCELLED`, `MANUAL_ACTION_REQUIRED`) while preserving all Task 21D statuses.
- **Grounded Permission Discovery:** Extended `CivicPermissionService.assess_event_permissions` and `create_case_from_assessment` (`backend/app/services/pg_civic_permission_service.py`) to accept full event inputs (`event_type`, `event_model`, `indoor_outdoor`, `performance_category`, `event_time`, `duration_hours`, `uses_amplified_sound`, `has_temporary_structures`, `has_food_or_fundraising`), cross-check `CivicAuthoritiesRepository`, attach `source_date_or_version` and `confidence`, and mark unverified/unsupported jurisdictions `NEEDS_VERIFICATION` / `unknown`.
- **Application Document Preparation:** Added `CivicPermissionService.prepare_application_document` and `list_case_documents` reusing `MunicipalDocumentsRepository` (`municipal_intimation_documents`), generating deterministic drafts with explicit missing-field placeholders and never fabricating signatures or licence numbers.
- **Submission Channel Abstractions:** Created `backend/app/services/civic_submission_channels.py` implementing:
  - `ManualSubmissionChannel` -> `MANUAL_ACTION_REQUIRED` with filing instructions.
  - `OfficialEmailSubmissionChannel` -> delegates to `AutonomousCommsService` / Gmail OAuth; stops at `MANUAL_ACTION_REQUIRED` if authority email is missing/unverified or Gmail dispatch fails, and `SUBMISSION_PENDING` on `UNKNOWN_OUTCOME`.
  - `VerifiedPortalSubmissionChannel` -> stops at `MANUAL_ACTION_REQUIRED` whenever CAPTCHA, OTP, payment, signature, or unverified portal URL is encountered.
  - `OfficialApiSubmissionChannel` -> fails closed (`MANUAL_ACTION_REQUIRED`) unless configured; maps `UNKNOWN_OUTCOME` to `SUBMISSION_PENDING` and verified receipts to `SUBMITTED`.
- **Organiser Approval & Ownership Safeguards:** `submit_permission_case` enforces `PolicyEngineService.evaluate_action(..., "application_submission")` and blocks with HTTP 409 when `approval_id` is absent. Non-owners receive HTTP 403 across all case, document, submission, and reminder operations. `APPROVED` continues to require verifiable `approval_evidence.reference_id`.
- **Timezone-Aware Deadline & Follow-Up Reminders:** Added `CivicPermissionService.schedule_case_followup_reminder` using Task 26.4 `timezone_service` (`get_user_timezone`, `parse_local_date_time_to_utc`, `utc_to_local`) and `UserRemindersRepository` (`category="civic_deadline"`).

---

## 2. ADK Tools & v3 API Endpoints

- **CivicAssist ADK Tools (`backend/app/agents/civic_assist/pg_tools.py`):**
  - `pg_prepare_civic_application_document`
  - `pg_submit_civic_permission_case` (`requires_approval=True`)
- **v3 Agentic Router (`backend/app/routers/v3_agentic.py`):**
  - `GET /api/v3/agentic/civic-authorities`
  - `POST /api/v3/agentic/civic-cases/assess` (extended inputs)
  - `POST /api/v3/agentic/civic-cases` (extended inputs)
  - `POST /api/v3/agentic/civic-cases/{case_id}/documents`
  - `GET /api/v3/agentic/civic-cases/{case_id}/documents`
  - `POST /api/v3/agentic/civic-cases/{case_id}/submit`
  - `POST /api/v3/agentic/civic-cases/{case_id}/reminders`

---

## 3. Frontend Organiser Workspace

- Added `CivicStatusMeta` helper in `frontend/src/lib/civicStatus.ts` distinguishing AI recommendations, drafts prepared, awaiting approval, submitted/pending, acknowledged, verified approved, and manual action required.
- Updated `frontend/src/types/index.ts` and `frontend/src/services/api.ts` for authorities, cases, documents, submissions, and reminders.
- Created `frontend/src/components/civic/EventCivicPermissionsWorkspace.tsx` and mounted it under the **Civic Permissions** tab in `frontend/src/app/dashboard/organiser/page.tsx`.

---

## 4. Verification Results

- **PostgreSQL Migration & Pytest Suite (Disposable DB `stage_v3_task27_1_test`, dropped after run):**
  - `alembic -c alembic.ini upgrade head`: `0001_enable_pgvector` through `0019_civic_lifecycle` applied cleanly.
  - `pytest test_postgres_task27_1_civic_lifecycle.py test_postgres_civic_permission_management.py test_postgres_task24d2_specialist_toolsets.py -v`: **6 passed, 0 failed** (11.02s).
- **Frontend Unit Tests:**
  - `node --test tests/*.test.mjs`: **55 passed, 0 failed** (including `tests/civicLifecycle.test.mjs`).
- **Frontend TypeScript & Production Build:**
  - `npx tsc --noEmit && npm run build`: **Passed** (0 errors, 16 static pages / routes built).
- **Diff Hygiene:**
  - `git diff --check`: **Passed** (exit code 0, no whitespace issues).
