# STAGE v3.0.0 — Task 26.4: User-Configurable Timezone Support Report

## 1. Architecture Audit Findings

Occurrences of `Asia/Kolkata`, `+05:30`, and `ZoneInfo` across `backend/app/` and `frontend/src/` were audited and classified:
- **User-Specific (Migrated to User IANA Timezone):**
  - `user_settings` (`UserSettingsRepository`, `UserSettingsModel`, `UserSettingsUpdateRequest`, `/api/v3/users/me/settings`): lacked a persistent `timezone` column.
  - `backend/app/routers/v3_reminders.py`: previously hardcoded `"timezone": "Asia/Kolkata"` and `f"{target_date}T{time_val}+05:30"`.
  - `backend/app/repositories/user_reminders.py` (`reschedule_reminder`): previously fell back to `+05:30`.
  - `backend/app/services/pg_comms_engine.py` (`_finalize_sent_message`): previously hardcoded `validate_timezone("Asia/Kolkata")` when scheduling follow-ups.
  - `backend/app/services/pg_journey_coordinator.py` (reschedule reminder preview): previously formatted `rem_due` without converting to the user's configured IANA timezone.
  - `frontend/src/components/settings/SettingsModal.tsx`: previously displayed static `"Asia/Kolkata (UTC+5:30)"` with no timezone selector.
- **System / Default / Legacy (Retained as Default or Legacy Out-of-Scope):**
  - `DEFAULT_TIMEZONE = "Asia/Kolkata"` for existing users without a configured preference.
  - Legacy SQLite `reminder_service.py` and `users.py` `.ics` export (deprecated / legacy routes).

## 2. Files Changed & Migration Added

- **Migration:** `backend/alembic/versions/20261208_0018_user_timezone.py` (`0018_user_timezone`, chained from `0017_comms_attachments`):
  `ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata'`.
- **Backend:**
  - `backend/app/services/timezone_service.py`: Centralized IANA validation (`zoneinfo`), UTC normalization (`ensure_utc`), `utc_to_local`, `local_to_utc`, `parse_local_date_time_to_utc`, and `get_user_timezone`.
  - `backend/app/schemas/settings.py`, `backend/app/repositories/user_settings.py`, `backend/app/routers/v3_auth.py`: Added validated `timezone` preference on `UserSettingsModel`, `UserSettingsUpdateRequest`, `UserSettingsRecord`, and `UserSettingsUpdate`.
  - `backend/app/routers/v3_reminders.py`, `backend/app/repositories/user_reminders.py`, `backend/app/services/pg_comms_engine.py`, `backend/app/services/pg_journey_coordinator.py`.
- **Frontend:**
  - `frontend/src/types/index.ts`, `frontend/src/components/settings/SettingsModal.tsx`.
- **Tests:**
  - `backend/test_postgres_task26_4_timezone.py`
  - `frontend/tests/timezoneSupport.test.mjs`

## 3. Timezone Conversion & DST Handling Policy

- **UTC Persistence:** All scheduled instants (`user_reminders.target_timestamp`, `communication_followups.due_at`) are persisted as timezone-aware UTC (`+00:00`). Changing a user's display timezone never alters underlying stored UTC instants.
- **Validation:** `validate_iana_timezone()` validates against Python's `zoneinfo.available_timezones()` and `ZoneInfo`, rejecting empty strings, arbitrary strings (`Mars/Olympus`), and non-IANA abbreviations (`IST`) with HTTP `400`.
- **DST Transition Policy (`local_to_utc`):**
  - **Nonexistent Local Times (Spring-Forward Gap):** Detected by round-tripping `fold=0` through UTC. Under `dst_policy="reject"` (used for user reminder creation and rescheduling), raises HTTP `400`; under `"earliest"` / `"latest"`, deterministically advances to the first valid post-transition instant.
  - **Ambiguous Local Times (Fall-Back Overlap):** Detected when `fold=0` and `fold=1` map to distinct UTC instants. Under `dst_policy="reject"`, raises HTTP `409`; under `"earliest"`, selects `fold=0`; under `"latest"`, selects `fold=1`.

## 4. Verification Results

- **Backend PostgreSQL & Unit Suites (disposable DB `stage_v3_mig_test_task26_4`, migrated `0001`..`0018`, dropped afterward):**
  `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test_task26_4" .venv/bin/python -m pytest test_postgres_task26_4_timezone.py test_postgres_user_settings_repository.py test_postgres_user_reminders_repository.py test_postgres_auth_service.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py -v`
  - **Result:** **22 passed, 0 failed, 0 skipped** (in 14.95s).
- **Frontend Unit Tests, TypeScript & Production Build:**
  - `cd frontend && node --test tests/*.test.mjs`: **54 passed, 0 failed**.
  - `cd frontend && npx tsc --noEmit`: **Passed** (0 errors).
  - `cd frontend && npm run build`: **Passed** (exit code 0, all 16 routes compiled).
- **Diff Hygiene:** `git diff --check`: **Passed** (no output).

## 5. Limitations & Acceptance Verdict

- **Limitations:** Legacy deprecated SQLite `reminder_service.py` and `/api/users/me/calendar.ics` continue to use `Asia/Kolkata` until retired.
- **Acceptance Verdict:** **ACCEPTED** — Persistent IANA timezone settings, deterministic DST handling, UTC storage with timezone-aware conversions across reminders, follow-ups, and journey previews, and frontend settings integration are implemented and verified.
