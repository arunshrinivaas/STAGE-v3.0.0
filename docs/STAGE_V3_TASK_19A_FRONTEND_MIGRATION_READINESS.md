# STAGE v3.0.0 — Task 19A: Frontend-to-PostgreSQL API Migration Readiness Audit

**Status:** Read-Only Audit Complete (No source, config, or database changes made)  
**Scope:** Next.js frontend (`frontend/src/services/api.ts`, `frontend/src/context/StageStoreContext.tsx`) vs. PostgreSQL `/api/v3/*` runtime (`v3_auth`, `v3_bookings`, `v3_financial`)

---

## 1. Frontend Architecture (Verified)

- **Centralized API Client:** `frontend/src/services/api.ts` (618 lines) is the **sole** HTTP boundary; a repo-wide search confirmed **0** `/api/` references outside `api.ts`.
- **Auth Token Handling:** `request<T>()` reads `localStorage.getItem("stage_auth_token")` and sends `Authorization: Bearer <token>`, parsing `errorJson.detail` into `ApiError(message, status)`.
- **State Store:** `frontend/src/context/StageStoreContext.tsx` orchestrates all role dashboards (`audience`, `performer`, `provider`, `organiser`, `admin`) via `api.*` and retains initial mock fallbacks (`MOCK_PERFORMANCES`, `MOCK_VENUES`, `MOCK_CAUSES`, `INITIAL_REQUESTS`).

---

## 2. Legacy `/api/*` Endpoint Inventory (Used by `api.ts`)

- **Auth (8 endpoints):** `POST /api/auth/login`, `POST /api/auth/demo-login`, `POST /api/auth/register`, `GET /api/auth/me`, `POST /api/auth/logout`, `GET /api/auth/oauth/providers`, `POST /api/auth/phone/send-otp`, `POST /api/auth/phone/verify-otp`.
- **Venues (7):** `GET/POST /api/venues`, `GET/PUT /api/venues/{id}`, `PATCH /api/venues/{id}/availability`, `POST /api/venues/{id}/publish|unpublish`, `GET /api/venues/cache/stats`.
- **Requests (6):** `GET/POST /api/requests`, `GET/PUT /api/requests/{id}`, `POST /api/requests/{id}/withdraw|resubmit`, `PATCH /api/requests/{id}/status`.
- **Talent (8):** `GET /api/talent/opportunities`, `GET /api/talent/opportunities/my`, `GET /api/talent/applications/incoming`, `GET /api/talent/opportunities/{id}/applications`, `POST /api/talent/opportunities/{id}/apply`, `GET /api/talent/applications/my`, `GET /api/talent/applications/{id}`, `POST /api/talent/applications/{id}/withdraw`, `PATCH /api/talent/applications/{id}/status`.
- **Events (6):** `GET/POST /api/events`, `PUT /api/events/{id}`, `POST /api/events/{id}/apply-standard-allocation`, `GET /api/events/{id}/history`, `POST /api/events/{id}/cancel`.
- **Bookings (3):** `GET/POST /api/bookings`, `POST /api/bookings/{id}/cancel`.
- **Passes (5):** `GET /api/passes/booking/{id}`, `GET /api/passes/my-passes`, `GET /api/passes/verify/{token}`, `POST /api/passes/check-in`, `GET /api/passes/audit/check-ins`.
- **Causes & Contributions (10):** `GET/POST /api/causes`, `GET/PUT /api/causes/{id}`, `POST /api/causes/{id}/pause|resume|withdraw`, `GET /api/causes/{id}/history`, `GET /api/contributions`, `POST /api/causes/{id}/contribute`.
- **Settlements (6):** `POST /api/settlements/calculate-preview`, `GET /api/settlements`, `GET /api/settlements/{id}`, `POST /api/settlements/{id}/execute`, `GET /api/settlements/{id}/reconciliation`, `GET /api/settlements/audit/formula-impact`.
- **Notifications, Settings, Profile, Reminders, Municipal Docs, AI/Help/UCG/Diagnostics:** `/api/notifications*`, `/api/users/me/*`, `/api/reminders*`, `/api/civic/intimation-letters*`, `/api/ai/*`, `/api/help/*`, `/api/ucg/*`, `/api/events/stats`, `/api/events/outbox/*`.

---

## 3. Registered `/api/v3/*` Inventory (Verified)

| Router | Endpoints | Auth & Role Enforcement |
|---|---|---|
| `v3_auth.py` | `POST /api/v3/auth/register` (`201`), `POST /api/v3/auth/login`, `GET /api/v3/auth/me`, `POST /api/v3/auth/logout`, `PUT /api/v3/users/me/profile`, `POST /api/v3/users/me/change-password` | Public (`register`/`login`/`logout`); `get_pg_current_user` (`me`, `profile`, `change-password`). Fails closed `503` if PG unavailable. |
| `v3_bookings.py` | `GET /api/v3/events`, `GET /api/v3/events/{id}`, `POST /api/v3/bookings` (`201`), `GET /api/v3/bookings`, `GET /api/v3/bookings/{id}`, `POST /api/v3/bookings/{id}/cancel`, `GET /api/v3/bookings/{id}/passes`, `GET /api/v3/passes/my-passes`, `POST /api/v3/passes/check-in`, `GET /api/v3/events/{id}/attendance` | `get_pg_current_user` (all); `require_pg_role(["audience"])` (`POST /bookings`); `require_pg_role(["provider", "organiser"])` (`check-in`, `attendance`). |
| `v3_financial.py` | `POST /api/v3/causes/{id}/contribute` (`201`), `GET /api/v3/contributions`, `GET /api/v3/causes/{id}/contributions/summary`, `POST /api/v3/settlements/calculate-preview`, `GET /api/v3/events/{id}/settlements`, `GET /api/v3/settlements/{id}`, `GET /api/v3/settlements/{id}/allocations`, `GET /api/v3/settlements/{id}/ledger`, `POST /api/v3/settlements/{id}/execute`, `POST /api/v3/settlements/{id}/transition` | `get_pg_current_user` (`contributions`, `summary`, `preview`); `require_pg_role(["audience", "performer", "organiser"])` (`contribute`); `require_pg_role(["organiser", "provider"])` (reads); `require_pg_role(["organiser"])` (`execute`, `transition`). |

---

## 4. Endpoint Compatibility Matrix

| Workflow | Status | Findings & Exact Differences |
|---|---|---|
| Core Auth (`login`, `register`, `me`, `logout`, `profile`, `change-password`) | **READY** (with `demoLogin` gap) | Exact `AuthResponse` / `UserResponse` parity. `demoLogin` is SQLite-only and must be removed or disabled in v3 mode. |
| OAuth & Phone OTP (`oauth/providers`, `phone/*`) | **BACKEND MISSING** | Not implemented under `/api/v3`. |
| Event Discovery (`getEvents`) | **ADAPTER REQUIRED / BACKEND GAP** | `GET /api/v3/events` requires auth (`get_pg_current_user`) whereas legacy `GET /api/events` is public; `GET /api/v3/events` returns snake_case `EventRecord` instead of camelCase `PerformanceEvent`. |
| Event Mutations (`createEvent`, `updateEvent`, `cancelEvent`, `applyStandardAllocation`, `getEventHistory`) | **BACKEND MISSING** | Repositories exist (`EventsRepository`), no `/api/v3/events` write routes yet. |
| Bookings (`getBookings`, `createBooking`, `cancelBooking`) | **ADAPTER REQUIRED** | `POST /api/v3/bookings` returns `{ booking, passes }` instead of flat `AudienceBooking`. `getBookings` / `cancelBooking` shapes match `BookingResponse`. |
| Digital Passes & Check-in (`getMyPasses`, `getPassForBooking`, `checkInPass`) | **ADAPTER REQUIRED** | `GET /api/v3/passes/my-passes` & `GET /api/v3/bookings/{id}/passes` return snake_case `DigitalPassRecord[]` instead of joined camelCase `DigitalPassItem[]` (missing joined event/booking display fields). `GET /api/v3/passes/verify/{token}` is **BACKEND MISSING**. |
| Voluntary Contributions (`makeVoluntaryContribution`, `getContributions`) | **ADAPTER REQUIRED** | `POST /api/v3/causes/{id}/contribute` returns `{ contribution, settlement }` instead of flat `LedgerEntry` (`ContributionResponse`). |
| Financial Settlements (`previewAllocation`, `getSettlement`, `executeSettlement`, `listSettlements`) | **ADAPTER REQUIRED / PARTIAL** | `v3_financial` exposes `calculate-preview`, `events/{id}/settlements`, `settlements/{id}` (`{ settlement, allocation, ledger }`), and `execute` (`SettlementRecord`). Global `GET /api/v3/settlements` and `audit/formula-impact` are **BACKEND MISSING**. |
| Venues, Requests, Talent, Causes CRUD, Notifications, Settings, Reminders, Municipal Docs | **BACKEND MISSING** | PostgreSQL repositories exist (Waves 0–2), but `/api/v3` routers are not yet exposed. |
| AI Command, Help/FAQ, UCG Native Sync | **LEGACY ONLY** | Still backed by SQLite / local services. |

---

## 5. Authentication Migration Requirements

1. **No Mixed-Mode Tokens:** Legacy `/api/auth/*` tokens (`user_sessions` in SQLite) are invalid on `/api/v3/*` (PostgreSQL `user_sessions`) and vice versa. Frontend must switch auth endpoints atomically with any `/api/v3/*` domain migration.
2. **Disable `demoLogin` in v3 Mode:** `POST /api/auth/demo-login` and `X-STAGE-Role` are intentionally unsupported by `v3_auth` (`pg_auth.py`).
3. **401/503 Handling:** `api.ts` should clear `stage_auth_token` on `401` and surface clear `503` unavailability messages without silently falling back to SQLite or mock data.

---

## 6. Missing Backend Functionality (Prerequisites for Full Cutover)

1. `/api/v3` routers for **Waves 1 & 2**: `venues`, `requests`, `talent`, `causes` CRUD/lifecycle, `events` CRUD/cancel/allocation + public camelCase `EventResponse` serialization, `notifications`, `users/me/settings`, `reminders`, and `civic/intimation-letters`.
2. `GET /api/v3/passes/verify/{token}` and joined `DigitalPassItem` projection for `/api/v3/passes/my-passes`.
3. `GET /api/v3/settlements` (organiser-scoped global list) and `GET /api/v3/settlements/{id}/reconciliation`.
4. **SQLite-to-PostgreSQL ETL/backfill** so PostgreSQL is populated with initial venues, causes, events, and users before frontend cutover.

---

## 7. Recommended Incremental Migration Sequence

1. **Step 1 (Backend):** Add `/api/v3` Wave 1 & 2 endpoints + camelCase response parity for events & passes + `GET /api/v3/passes/verify/{token}` + `GET /api/v3/settlements`.
2. **Step 2 (Data):** Run verified SQLite-to-PostgreSQL ETL/backfill into target PostgreSQL instance.
3. **Step 3 (Frontend Client Adapter):** Introduce a feature-flagged or `/api/v3`-aware adapter layer inside `frontend/src/services/api.ts` (unwrapping `{ booking, passes }`, `{ contribution, settlement }`, `{ settlement, allocation, ledger }`, and handling `401`/`503` cleanly without SQLite fallback).
4. **Step 4 (Slice-by-Slice Cutover):** Migrate Auth -> Events/Venues/Causes -> Bookings/Passes/Check-in -> Contributions/Settlements -> Notifications/Settings/Reminders/Docs.

---

## 8. Risks & Regression Requirements

- **Mixed-DB Split-Brain Risk:** Never call `/api/v3/bookings` with a `/api/auth/login` token or point some mutations to `/api/v3` and reads to `/api`.
- **Shape Mismatch Risk:** Unadapted callers expecting flat `AudienceBooking` or `LedgerEntry` will break on `{ booking, passes }` / `{ contribution, settlement }` unless adapted in `api.ts`.
- **Regression Requirements:** Verify auth (`register`/`login`/`me`/`logout`), event listing, booking + multi-pass display, cancellation, QR check-in, voluntary donation, and settlement execution via Playwright/API smoke tests against a PostgreSQL-backed backend.

---

## 9. Exact Files Likely to Require Modification in Subsequent Tasks

- **Backend (Step 1):** New `/api/v3` routers (`v3_venues.py`, `v3_causes.py`, `v3_requests.py`, `v3_talent.py`, `v3_notifications.py`, `v3_users.py`, `v3_documents.py`), updates to `v3_bookings.py`, `v3_financial.py`, and `main.py`.
- **Frontend (Steps 3–4):** `frontend/src/services/api.ts`, `frontend/src/context/StageStoreContext.tsx`, `frontend/src/types/index.ts` (if any field alignment needed), and login/demo-login UI components.
