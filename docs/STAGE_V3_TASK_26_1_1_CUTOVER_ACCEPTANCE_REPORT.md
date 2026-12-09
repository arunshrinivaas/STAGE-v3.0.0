# STAGE v3.0.0 — Task 26.1.1: PostgreSQL Cutover Regression & Integration Verification Report

## 1. Remaining Legacy API Usage Inventory

A full scan of `frontend/src/` (`grep -rn "/api/" frontend/src/`) confirmed that zero `/api/*` calls exist outside `frontend/src/services/api.ts`.

### A. Migrated to PostgreSQL v3 (`/api/v3/*`)
- **Authentication & Identity:** `login`, `v3Login`, `demoLogin`, `register`, `getMe`, `logout` -> `/api/v3/auth/*`.
- **User Settings, Profile & Reminders:** `getUserSettings`, `updateUserSettings`, `updateUserProfile`, `changePassword`, `getReminders` -> `/api/v3/users/me/*`.
- **Venues & VenueView Digital Twin:** `getVenues`, `getV3Venues`, `getVenue`, `createVenue`, `updateVenue`, `updateVenueAvailability`, `publishVenue`, `unpublishVenue`, `listMyVenuesV3`, and all `/api/v3/venueview/*` endpoints.
- **Events & Outbox Diagnostics:** `getEvents`, `getV3Events`, `createEvent`, `updateEvent`, `applyStandardAllocation`, `getEventHistory`, `cancelEvent`, `getAdminOutboxStats`, `getDeadLetterEvents`, `redriveOutboxEvent` -> `/api/v3/events*`.
- **Performance Requests & Talent:** `getRequests`, `getRequest`, `createRequest`, `updateRequest`, `withdrawRequest`, `resubmitRequest`, `updateRequestStatus`, `getTalentOpportunities`, `getMyTalentOpportunities`, `getIncomingTalentApplications`, `getOpportunityApplications`, `applyToTalentOpportunity`, `getMyTalentApplications`, `getTalentApplication`, `withdrawTalentApplication`, `updateTalentApplicationStatus` -> `/api/v3/requests*` and `/api/v3/talent/*`.
- **Bookings & Digital Passes:** `getBookings`, `createBooking`, `createV3Booking`, `cancelBooking`, `getPassForBooking`, `getMyPasses`, `verifyPassToken`, `checkInPass`, `getCheckinAudits` -> `/api/v3/bookings*` and `/api/v3/passes/*`.
- **Causes, Contributions & Settlements:** `getCauses`, `getV3Causes`, `getCause`, `createCause`, `updateCause`, `pauseCause`, `resumeCause`, `withdrawCause`, `getCauseHistory`, `getContributions`, `makeVoluntaryContribution`, `previewAllocation`, `listSettlements`, `getSettlement`, `executeSettlement`, `auditSettlement` -> `/api/v3/causes*`, `/api/v3/contributions`, `/api/v3/settlements*`.
- **Notifications & Reminders:** `getNotifications`, `markNotificationRead`, `markAllNotificationsRead`, `getUserReminders`, `createReminder`, `rescheduleReminder`, `updateReminderStatus`, `deleteReminder` -> `/api/v3/notifications*` and `/api/v3/reminders*`.
- **Autonomous Journeys & Agentic:** `listMyJourneys`, `getJourneyDetail`, `listTravelOrigins`, `saveTravelOrigin`, `deleteTravelOrigin`, `refreshJourneyTravel`, `prepareJourney`, `approveJourney`, `retryJourney`, `revokeJourneyConsent`, `getJourneyPolicy`, `updateJourneyPolicy`, and `/api/v3/agentic/*`.

### B. Legitimate Legacy Integrations Remaining Intentionally Supported
- `/api/civic/intimation-letters*` (`civic_documents.py`) — structured municipal intimation document lifecycle (no `v3_civic_documents.py` router exists).
- `/api/ucg/*` (`ucg.py`) — native device pairing & productivity adapters (already authenticated via `pg_security` on the backend).
- `/api/help/faqs`, `/api/help/ask` (`help.py`) — FAQ and grounded help queries.
- `/api/ai/command`, `/api/ai/performance-metrics` (`ai.py`) — AI command centre and streaming metrics.
- `/api/auth/oauth/providers`, `/api/auth/phone/send-otp`, `/api/auth/phone/verify-otp` (`auth.py`) — social/phone auth helpers.
- `/api/users/me/calendar.ics` (`users.py`) — `.ics` calendar export link.
- `/api/events/stats`, `/api/venues/cache/stats`, `/api/settlements/audit/formula-impact` — read-only diagnostics/formula audit endpoints.

### C. Business Operations Still Bypassing PostgreSQL
- None among core StageStoreContext workflows (venues, events, requests, talent, bookings, passes, causes, contributions, settlements, notifications, reminders, journeys).
- **Fixed in Task 26.1.1:** `StageStoreContext.tsx` previously caught errors in `makeVoluntaryContribution` and `bookEvent` and silently fabricated local verified `LedgerEntry` / `AudienceBooking` records. Both catch blocks were removed so errors propagate instead of creating phantom local financial/booking mutations.

## 2. Authentication Regression Audit Findings

- **Token Precedence & Sync:** `api.ts` sends `stage_v3_auth_token || stage_auth_token` for `/api/v3/*` endpoints.
- **Issues Found & Fixed:**
  1. `StageStoreContext.tsx` initial mount `useEffect` previously read only `stage_auth_token` and never validated non-mock tokens against `/api/v3/auth/me`. Updated to read `stage_v3_auth_token || stage_auth_token` and validate non-mock sessions via `api.getMe()`, clearing stale tokens and user state on `401`.
  2. `StageStoreContext.tsx` offline fallbacks in `login`, `demoLogin`, and `register` previously left stale `stage_auth_token` / `stage_v3_auth_token` values in `localStorage`. Updated to explicitly clear both keys before setting `mock-tok-*` local state.
  3. `frontend/src/app/dashboard/command/page.tsx` (`handleV3Reauth`) previously updated only `stage_v3_auth_token`. Updated to synchronize `stage_auth_token`, `stage_v3_auth_token`, and `stage_current_user`.
- **Note:** `frontend/src/app/login/page.tsx` phone OTP login (`verifyPhoneOtp`) still targets legacy `/api/auth/phone/verify-otp` and writes `stage_auth_token` (intentionally out of Task 26.1 scope).

## 3. PostgreSQL Integration & Booking/Journey Verification

An isolated disposable database (`stage_v3_task26_1_1_test`) was created, migrated from `0001_enable_pgvector` through `0016_journey_unknown_outcome` (`alembic upgrade head`), tested, and dropped afterward without touching `stage_v3`, `stage_v3_mig_test`, or `stage_v3_test`.

- **Bug Fixed During Live Verification:** `V3ReminderCreateRequest` in `backend/app/routers/v3_reminders.py` defaulted `category` to `"event"`, which failed Pydantic `ReminderCategory` validation (`422`) because `UserRemindersRepository` expects `'booking' | 'schedule' | 'request_deadline' | 'civic_deadline' | 'campaign_milestone' | 'settlement' | 'custom'`. Updated default to `"custom"` with a `field_validator` normalizing `None | "" | "event"` to `"custom"`.
- **Verified Live on PostgreSQL (`stage_v3_task26_1_1_test`):**
  - `POST /api/v3/auth/demo-login`: succeeds when `is_synthetic_seeding_allowed()` is true; fails closed with `403` when disabled.
  - `POST/GET/PATCH/DELETE /api/v3/reminders` and `GET /api/v3/users/me/reminders`: full CRUD + cross-user ownership isolation (`404` for non-owner mutations, isolated listings).
  - `GET /api/v3/passes/my-passes/details`: returns enriched `DigitalPassItem` camelCase records and enforces cross-user ownership isolation.
  - **Model 1 / Model 2 / Model 3 & Booking/Journey Lifecycle:** Model 1 paid pass booking, Model 2 free RSVP (`totalPaid == 0`), Model 3 free RSVP + 100%-to-cause voluntary contribution (`impactAmount == 250`, `pledgedPercentage == 100`), journey preparation (`POST /api/v3/journeys/prepare/{booking_id}`), journey revocation (`POST /api/v3/journeys/{journey_id}/revoke`), booking cancellation (`POST /api/v3/bookings/{booking_id}/cancel`), and `event_outbox` persistence (`>= 2` outbox events for creation & cancellation).

## 4. Frontend Regression Investigation

- **Root Cause of `navbarAndLoginNav.test.mjs` Failure:** `Navbar.tsx` updated responsive spacing on `<nav>` (`gap-1.5 xl:gap-5`, `px-2.5 xl:px-3.5`) and removed inline `display: "flex"` from `<nav>` so Tailwind `hidden lg:flex` works on mobile viewports, while `frontend/tests/navbarAndLoginNav.test.mjs` still asserted obsolete literal strings (`gap-6`, `px-3.5`, and inline `style={{ display: "flex" ... }}` on `<nav>`).
- **Fix:** Updated the two regex assertions in `frontend/tests/navbarAndLoginNav.test.mjs` to match the responsive Tailwind classes while preserving single-row `flex-row flex-nowrap` checks.

## 5. Verification Results (All Executed After Final Edits)

- `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_task26_1_1_test" .venv/bin/python -m pytest test_postgres_task26_1_v3_cutover.py test_postgres_booking_workflow.py test_postgres_financial_workflow.py -v`: **8 passed, 0 failed, 0 skipped**.
- `cd frontend && node --test tests/*.test.mjs`: **49 passed, 0 failed**.
- `cd frontend && npx tsc --noEmit`: **Passed** (0 errors).
- `cd frontend && npm run build`: **Passed** (exit code 0, all 16 routes compiled).
- `git diff --check`: **Passed** (no whitespace errors).

## 6. Outstanding Blockers

- None for Task 26.1 / 26.1.1 cutover acceptance. Note that pre-existing local databases (`stage_v3`, `stage_v3_test`, `stage_v3_mig_test`) were not modified and would require `alembic upgrade head` before running the live backend against them.
