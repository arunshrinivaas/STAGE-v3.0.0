# STAGE v3.0.0 — Task 26.1: Complete Frontend Cutover to PostgreSQL v3

## Objective

Migrate all active frontend business workflows in `frontend/src/services/api.ts` and `frontend/src/context/StageStoreContext.tsx` from legacy SQLite `/api/*` endpoints to PostgreSQL `/api/v3/*` endpoints while preserving Models 1/2/3, ownership isolation, transactional outbox, and Autonomous Journey orchestration.

## 1. Backend `/api/v3/*` Additions

1. **`backend/app/routers/v3_auth.py`**
   - `POST /api/v3/auth/demo-login`: PostgreSQL-backed demo login gated by `is_synthetic_seeding_allowed()` (returns `403` when disabled), issuing opaque PostgreSQL `user_sessions` bearer tokens.
   - `GET /api/v3/users/me/reminders`: Returns `{ reminders, total }` from PostgreSQL `UserRemindersRepository`.
2. **`backend/app/routers/v3_reminders.py`** (mounted in `backend/app/main.py`)
   - `GET /api/v3/reminders`
   - `POST /api/v3/reminders`
   - `PATCH /api/v3/reminders/{reminder_id}/reschedule`
   - `PATCH /api/v3/reminders/{reminder_id}/status`
   - `DELETE /api/v3/reminders/{reminder_id}`
3. **`backend/app/routers/v3_bookings.py`**
   - `GET /api/v3/passes/my-passes/details`: Returns enriched `DigitalPassItem` camelCase records (`digital_passes JOIN bookings JOIN events`) scoped to the authenticated user (or all for admin).

## 2. Frontend Cutover (`frontend/src/services/api.ts` & `StageStoreContext.tsx`)

- **Authentication & Profile/Settings:** `login`, `demoLogin`, `register`, `getMe`, `logout`, `getUserSettings`, `updateUserSettings`, `updateUserProfile`, `changePassword`, and `getReminders` now target `/api/v3/auth/*` and `/api/v3/users/me/*`. `StageStoreContext` persists both `stage_auth_token` and `stage_v3_auth_token` on login, demo login, and registration.
- **Venues, Events, Requests & Talent:** `getVenues`, `getVenue`, `createVenue`, `updateVenue`, `updateVenueAvailability`, `publishVenue`, `unpublishVenue`, `getEvents`, `createEvent`, `updateEvent`, `applyStandardAllocation`, `getEventHistory`, `cancelEvent`, `getRequests`, `getRequest`, `createRequest`, `updateRequest`, `withdrawRequest`, `resubmitRequest`, `updateRequestStatus`, and all talent opportunity/application methods now target `/api/v3/venues*`, `/api/v3/events*`, `/api/v3/requests*`, and `/api/v3/talent/*`.
- **Bookings, Passes, Causes, Contributions, Settlements & Outbox:** `getBookings`, `createBooking`, `createV3Booking`, `cancelBooking`, `getMyPasses`, `getPassForBooking`, `verifyPassToken`, `checkInPass`, `getCheckinAudits`, `getCauses`, `getCause`, `createCause`, `updateCause`, `pauseCause`, `resumeCause`, `withdrawCause`, `getCauseHistory`, `getContributions`, `makeVoluntaryContribution`, `previewAllocation`, `listSettlements`, `getSettlement`, `executeSettlement`, `auditSettlement`, `getAdminOutboxStats`, `getDeadLetterEvents`, and `redriveOutboxEvent` now target `/api/v3/*`.
- **Notifications & Reminders:** `getNotifications`, `markNotificationRead`, `markAllNotificationsRead`, `getUserReminders`, `createReminder`, `rescheduleReminder`, `updateReminderStatus`, and `deleteReminder` now target `/api/v3/notifications*` and `/api/v3/reminders*`.
- **Silent Fallbacks Removed:** Removed `.catch(() => api.getVenues())`, `.catch(() => api.getEvents())`, and `.catch(() => api.getCauses())` in `StageStoreContext.tsx`, and routed `bookEvent` unconditionally through `api.createV3Booking`.

## 3. Non-Migrated Legacy Endpoints (Out of Core v3 Cutover Scope)

- `/api/civic/intimation-letters*` (`civic_documents.py` — no `v3_civic_documents.py` router)
- `/api/help/faqs`, `/api/help/ask` (`help.py`)
- `/api/ai/command`, `/api/ai/performance-metrics` (`ai.py`)
- `/api/auth/oauth/providers`, `/api/auth/phone/send-otp`, `/api/auth/phone/verify-otp` (`auth.py`)
- `/api/users/me/calendar.ics` (`users.py`)
- `/api/events/stats`, `/api/venues/cache/stats`, `/api/settlements/audit/formula-impact` (diagnostics)
- `/api/ucg/*` (`ucg.py`, already backed by `pg_security`)

## 4. Verification Results

- `cd frontend && npx tsc --noEmit`: Passed (0 errors).
- `cd frontend && npm run build`: Passed (exit code 0, all 16 routes compiled).
- `cd frontend && node --test tests/v3Cutover.test.mjs`: 2 passed, 0 failed.
- `cd frontend && node --test tests/*.test.mjs`: 48 passed, 1 pre-existing failure in `navbarAndLoginNav.test.mjs` (`Desktop Navigation Layout` regex expects `gap-6` while `Navbar.tsx` uses `gap-1.5 xl:gap-5`).
- `cd backend && .venv/bin/python -m pytest test_postgres_task26_1_v3_cutover.py -v`: 2 passed (route registration + fail-closed 503 + synthetic seeding guard 403), 1 skipped (`test_v3_cutover_reminders_passes_and_models_live_postgres`, skipped when `LIVE_POSTGRES_TEST_URL` is unset; local `stage_v3` / `stage_v3_test` databases lacked migrated `user_reminders` / `social_causes` tables and were left untouched per non-destructive constraints).
- `git diff --check`: Passed (no whitespace errors).
