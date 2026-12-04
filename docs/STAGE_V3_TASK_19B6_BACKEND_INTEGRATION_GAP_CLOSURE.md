# STAGE v3.0.0 — Task 19B6: Backend Integration Gap Closure

## 1. Frontend-to-v3 API Compatibility Matrix

| Frontend Operation (`api.ts`) | Legacy Path | PostgreSQL v3 Path | Classification | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `login`, `register`, `getMe`, `logout` | `/api/auth/*` | `/api/v3/auth/*` | **Supported & Compatible** | `demo-login` intentionally omitted in v3 (password auth required) |
| `updateProfile`, `changePassword` | `/api/users/me/profile`, `/change-password` | `/api/v3/users/me/profile`, `/change-password` | **Supported & Compatible** | Verified in `v3_auth.py` |
| `getUserSettings`, `updateUserSettings` | `/api/users/me/settings` | `/api/v3/users/me/settings` | **Closed in 19B6 (Compatible)** | Added via `UserSettingsRepository` |
| `getVenues`, `getVenue`, `createVenue`, `updateVenue`, `updateVenueAvailability`, `publishVenue`, `unpublishVenue` | `/api/venues*` | `/api/v3/venues*` | **Supported & Compatible** | Note: frontend `updateVenue` type differs from `VenueCreate`; v3 `VenueUpdate` accepts partial/full `VenueCreate` fields |
| `getRequests`, `getRequest`, `createRequest`, `updateRequest`, `withdrawRequest`, `resubmitRequest`, `updateRequestStatus` | `/api/requests*` | `/api/v3/requests*` | **Closed in 19B6 (Compatible)** | Added via `PerformanceRequestsRepository` + `PostgresRequestsService` |
| `getTalentOpportunities`, `getMyTalentOpportunities`, `getIncomingTalentApplications`, `getOpportunityApplications`, `applyToTalentOpportunity`, `getMyTalentApplications`, `getTalentApplication`, `withdrawTalentApplication`, `updateTalentApplicationStatus` | `/api/talent/*` | `/api/v3/talent/*` (and `/api/v3/opportunities*`, `/api/v3/applications*`) | **Supported & Compatible** | Implemented in Task 19B5 |
| `getEvents`, `createEvent`, `updateEvent`, `applyStandardAllocation`, `getEventHistory`, `cancelEvent` | `/api/events*` | `/api/v3/events*` | **Supported & Compatible** | Implemented in Tasks 19B1 & 19B4 |
| `getBookings`, `createBooking`, `cancelBooking` | `/api/bookings*` | `/api/v3/bookings*` | **Supported (Response Adapter)** | `POST /api/v3/bookings` returns `{ booking, passes }` instead of flat `BookingResponse`; frontend adapter needed during cutover |
| `getBookingPass`, `getMyPasses`, `verifyPass`, `checkInPass`, `getCheckInAudits` | `/api/passes/*` | `/api/v3/passes/*` | **Closed in 19B6 (Compatible)** | Added `/passes/booking/{booking_id}`, `/passes/verify/{token}`, `/passes/audit/check-ins` |
| `getCauses`, `getCause`, `createCause`, `updateCause`, `pauseCause`, `resumeCause`, `withdrawCause`, `getCauseHistory` | `/api/causes*` | `/api/v3/causes*` | **Supported & Compatible** | Implemented in Tasks 19B1 & 19B3 |
| `getContributions`, `contributeToCause` | `/api/contributions`, `/api/causes/{id}/contribute` | `/api/v3/contributions`, `/api/v3/causes/{id}/contribute` | **Supported (Response Adapter)** | `POST /api/v3/causes/{id}/contribute` returns `{ contribution, settlement }` |
| `previewSettlementAllocation`, `getSettlements`, `getSettlementDetails`, `executeSettlement` | `/api/settlements*` | `/api/v3/settlements*` | **Closed in 19B6 / Adapter** | Added `GET /api/v3/settlements`; `execute` returns `SettlementRecord` directly |
| `getNotifications`, `markNotificationRead`, `markAllNotificationsRead` | `/api/notifications*` | `/api/v3/notifications*` | **Closed in 19B6 (Compatible)** | Added via `NotificationRepository` (supports both `POST` and `PATCH` on `/{id}/read`) |
| `getAdminOutboxStats`, `getDeadLetterEvents`, `redriveOutboxEvent` | `/api/events/outbox/*` | `/api/v3/events/outbox/*` | **Closed in 19B6 (Compatible)** | Added via `OutboxRepository` (admin-only) |
| Reminders / Calendar ICS / Municipal Letters / AI / UCG / Help / OAuth / Phone OTP | `/api/reminders*`, `/api/civic/*`, `/api/ai/*`, `/api/ucg/*`, `/api/help/*`, `/api/auth/oauth/*`, `/api/auth/phone/*` | — | **Deferred** | Secondary/optional or AI/UCG modules outside core v3 transactional workflows |

## 2. Missing Essential Endpoints Identified

1. `GET /api/v3/notifications`, `POST|PATCH /api/v3/notifications/{id}/read`, `POST /api/v3/notifications/mark-all-read`
2. `GET|PUT /api/v3/users/me/settings`
3. `GET|POST /api/v3/requests`, `GET|PUT /api/v3/requests/{id}`, `POST /withdraw`, `POST /resubmit`, `PATCH /status`
4. `GET /api/v3/passes/booking/{booking_id}`, `GET /api/v3/passes/verify/{token}`, `GET /api/v3/passes/audit/check-ins`
5. `GET /api/v3/settlements`
6. `GET /api/v3/events/outbox/stats`, `GET /api/v3/events/outbox/dead-letter`, `POST /api/v3/events/outbox/{event_id}/redrive`

## 3. Implemented Fixes

- Created `v3_notifications.py` with per-user read-state tracking (`NotificationRepository`) supporting both `POST` and `PATCH` on `/{notification_id}/read`.
- Created `pg_requests.py` and `v3_requests.py` for performer venue pitch workflows (`PerformanceRequestsRepository`), including venue validation, notifications, and outbox events.
- Added `GET /api/v3/users/me/settings` and `PUT /api/v3/users/me/settings` to `v3_auth.py` (`UserSettingsRepository`).
- Added `GET /api/v3/passes/booking/{booking_id}`, `GET /api/v3/passes/verify/{token}`, and `GET /api/v3/passes/audit/check-ins` to `v3_bookings.py`.
- Added `GET /api/v3/settlements` to `v3_financial.py` using `LEFT JOIN causes` so Model 1 settlements without a linked cause are also returned to the owning organiser.
- Added admin-only `/api/v3/events/outbox/stats`, `/dead-letter`, and `/{event_id}/redrive` to `v3_events.py`.
- Registered `v3_notifications_router` and `v3_requests_router` in `main.py`.

## 4. Exact Files Changed

| File | Action | Purpose |
| :--- | :--- | :--- |
| `backend/app/routers/v3_notifications.py` | Created | Notifications list, mark-read, mark-all-read endpoints |
| `backend/app/services/pg_requests.py` | Created | Performance request workflow service |
| `backend/app/routers/v3_requests.py` | Created | Performance request CRUD, withdraw, resubmit, status endpoints |
| `backend/app/routers/v3_auth.py` | Modified | Added `/users/me/settings` GET & PUT |
| `backend/app/routers/v3_bookings.py` | Modified | Added `/passes/booking/{booking_id}`, `/passes/verify/{token}`, `/passes/audit/check-ins` |
| `backend/app/routers/v3_financial.py` | Modified | Added `GET /api/v3/settlements` |
| `backend/app/routers/v3_events.py` | Modified | Added admin outbox stats/dead-letter/redrive endpoints |
| `backend/app/main.py` | Modified | Registered `v3_notifications_router` and `v3_requests_router` |
| `backend/test_postgres_integration_gap_closure.py` | Created | Live integration & fail-closed tests for all newly closed endpoints |
| `docs/STAGE_V3_TASK_19B6_BACKEND_INTEGRATION_GAP_CLOSURE.md` | Created | Task 19B6 compatibility matrix and readiness report |

## 5. Remaining Blockers & Deferred Capabilities

- **Response Adapters for Frontend Cutover:** `POST /api/v3/bookings` returns `{ booking, passes }` and `POST /api/v3/causes/{id}/contribute` returns `{ contribution, settlement }`; the frontend `api.ts` cutover will unwrap `.booking` / `.contribution` when migrating from `/api/*` to `/api/v3/*`.
- **Deferred Secondary Endpoints:** Reminders (`/api/reminders`, `/api/users/me/reminders`, `/calendar.ics`), Municipal Intimation Letters (`/api/civic/intimation-letters*`), AI/UCG/Help endpoints, and OAuth/Phone OTP remain on legacy routers until their dedicated migration slices.

## 6. Exact Test Commands & Results

Executed against isolated PostgreSQL database `stage_v3_mig_test` (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`):

1. `pytest backend/test_postgres_integration_gap_closure.py -v -W ignore --tb=short`
   - **Result:** `2 passed in 3.36s`
2. Full v3 API regression suite (`test_postgres_integration_gap_closure.py`, `test_postgres_talent_runtime_api.py`, `test_postgres_event_management_api.py`, `test_postgres_cause_management_api.py`, `test_postgres_venue_management_api.py`, `test_postgres_discovery_api.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`, `test_postgres_auth_service.py`):
   - **Result:** `20 passed in 23.67s`

## 7. Frontend Integration Readiness Verdict

**READY FOR CORE FRONTEND INTEGRATION (PASS)** — All core user journeys (Auth, Settings, Notifications, Discovery, Venues, Causes, Events, Open Talent Opportunities & Applications, Performance Requests, Bookings, Digital Passes & Check-in, Contributions, Settlements, and Admin Outbox) are live on `/api/v3/*`, PostgreSQL-native, fail-closed (`503`), and verified against `stage_v3_mig_test`.
