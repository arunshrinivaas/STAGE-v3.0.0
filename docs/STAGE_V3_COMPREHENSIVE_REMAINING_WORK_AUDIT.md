# STAGE v3.0.0 — Comprehensive Remaining-Work Audit

**Audit Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Audit Method:** Strictly read-only inspection of `docs/`, `backend/` (Alembic `0001`–`0016`, routers, services, repositories, agents, daemon, tests), `frontend/` (pages, components, `StageStoreContext.tsx`, `api.ts`, unit/E2E tests), `.env`/`.env.example`, and local runtime infrastructure state (`pg_isready`, `redis-cli`, `nc`).

---

## 1. Executive Summary & Reality Check

STAGE v3.0.0 has a complete PostgreSQL + Alembic schema (`0001`–`0016`), 15 `/api/v3/*` routers, a hardened Autonomous Journey & Gmail integration (tested via `httpx.MockTransport`), a macOS UCG daemon, and a Next.js 16 frontend. However, direct code and environment inspection reveals **five major categories of incomplete, disconnected, or unverified work**:

1. **Dual-Database Split in Frontend (`StageStoreContext.tsx` & `api.ts`):** While `/api/v3/*` PostgreSQL endpoints exist, `StageStoreContext.tsx` still routes most writes and several reads (`createVenue`, `createEvent`, `createCause`, `cancelBooking`, `cancelEvent`, `createRequest`, `makeVoluntaryContribution`, `getBookings`, `getNotifications`, `getUserSettings`, `getReminders`, `getMyPasses`, `demoLogin`, `register`) to **legacy SQLite `/api/*` endpoints**, bypassing PostgreSQL `JourneyCoordinator` triggers and v3 outbox events.
2. **Missing `backend/.env` & Offline Local Infrastructure:** `backend/.env` does not exist; `DATABASE_URL`, `GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, `REDIS_URL`, and `KAFKA_BOOTSTRAP_SERVERS` are unset. Local PostgreSQL (`5432`), Redis (`6379`), and Kafka (`9092`) are currently offline after server restart.
3. **External Integrations Not Live-Verified / Partially Stubbed:**
   - **Gmail Live Delivery:** Hardened & unit-tested with `httpx.MockTransport`, but never tested against real Google OAuth / Gmail API; email attachments are explicitly rejected (`attachments_unsupported`).
   - **Travel Intelligence:** Uses zero-cost public OSRM demo server (`router.project-osrm.org`, no production SLA); **no free-text origin geocoding** (requires explicit lat/lng or saved coordinates); `transit` mode is unsupported.
   - **AI / ADK Multi-Agent Execution:** Runs in deterministic offline fallback (`deterministic_adk_tools` / `offline_deterministic`) because `GEMINI_API_KEY` is missing; `CrewAI` from the Master Blueprint is not installed or implemented.
   - **Payments & Login OAuth:** All ticket payments, donations, refunds, and settlements are explicitly simulated (`is_simulated=True`); `/api/auth/oauth/google` and `/api/auth/oauth/apple` login endpoints are unconfigured stubs.
4. **Security & Consolidation Gaps:**
   - `backend/app/ucg/security.py` (SQLite) still exists alongside `backend/app/ucg/pg_security.py` (PostgreSQL), and `ucg_router` is mounted at legacy `/api/ucg/*`.
   - `pg_comms_engine.py` follow-up scheduling hardcodes `"Asia/Kolkata"` instead of reading user timezone settings.
   - `frontend/e2e/` Playwright suites have not been re-run end-to-end against a single unified PostgreSQL + Next.js stack after all Milestone 25.7.x changes.
5. **Untracked Scratch Artifact:** Empty file `q` exists at the repository root.

---

## 2. Subsystem-by-Subsystem Audit Matrix

| Subsystem | Verified Status | Evidence & Exact Gaps |
|---|---|---|
| **PostgreSQL Schema & Migrations (`0001`–`0016`)** | **Completed & Verified** | 16 Alembic migrations present in `backend/alembic/versions/` through `0016_journey_unknown_outcome.py`. |
| **PostgreSQL Backend v3 Routers (`v3_*.py`)** | **Implemented (Partially Disconnected from Frontend)** | 15 v3 routers mounted in `backend/app/main.py:121-135`, but `StageStoreContext.tsx` still calls legacy SQLite `/api/*` for most mutations. |
| **Legacy SQLite Routers (`auth`, `events`, `venues`, `causes`, etc.)** | **Active Dual-Write / Split-Brain Risk** | 16 SQLite routers (`app.database.get_db`) still mounted in `main.py:105-120` and actively called by `StageStoreContext.tsx`. |
| **Gmail OAuth & Comms Engine (`pg_comms_engine.py`)** | **Hardened & Mock-Tested; Not Live-Verified** | Fernet fail-closed preflight, `urlsplit` redirect check, `acquire_sending_lock()`, `UNKNOWN_OUTCOME` reconciliation verified via `MockTransport`. **Gaps:** No live Google OAuth run, attachments rejected (`pg_comms_engine.py:424`), hardcoded `"Asia/Kolkata"` follow-up timezone (`pg_comms_engine.py:1234`), missing `GOOGLE_OAUTH_CLIENT_ID`/`SECRET`/`STAGE_TOKEN_ENCRYPTION_KEY`. |
| **Autonomous Journey Gmail Bridge (`pg_journey_coordinator.py`)** | **Implemented & Mock-Tested** | Real `AutonomousCommsService` bridge, consolidated approval, `REQUIRES_PERMISSION`, `UNKNOWN_OUTCOME`, `sync_event_changes()`, and `cancel_journey()` verified via `MockTransport`. **Gap:** Only triggered when bookings/events use `/api/v3/*` (legacy `/api/bookings` & `/api/events` bypass it). |
| **Canonical Frontend Gmail Callback (`/auth/gmail/callback`)** | **Completed & Mock-Tested** | `frontend/src/lib/gmailOAuth.ts` + `app/auth/gmail/callback/page.tsx` verified with 3 Node unit tests + 4 Playwright E2E tests (mocked endpoints) + `npm run build`. |
| **Travel Intelligence (`travel_intelligence.py`)** | **Implemented (OSRM Live-Verified); Partial Feature Gaps** | `OSRMProvider` verified on 1 live Kolkata route (`3.22 km`, `6 min`). **Gaps:** Public OSRM demo server has no SLA; free-text origin addresses without coordinates are not geocoded; `transit` mode unsupported; traffic unsupported. |
| **UCG Daemon & macOS Adapters (`backend/daemon/`)** | **Implemented (macOS Live-Verified in M25.1–25.5)** | `Calendar`, `Reminders`, `Notes`, `Maps` adapters real via AppleScript/`open`; `unsupported.py` handles Linux/Windows. **Gaps:** Local daemon currently stopped; `ucg.py` still mounted at `/api/ucg` (not `/api/v3/ucg`), legacy `app/ucg/security.py` (SQLite) still present in repo. |
| **AI / ADK Multi-Agent Core (`pg_agentic_orchestrator.py`)** | **Deterministic Mode Only** | `GEMINI_API_KEY` is missing in env, so orchestrator runs `deterministic_adk_tools` / `offline_deterministic` fallback; `CrewAI` from Master Blueprint is not present. |
| **VenueView Digital Twin (`v3_venueview.py`, `pg_venueview_*.py`)** | **Implemented & Tested** | Foundation, editor, seat holds, 2D/3D digital twin verified in Tasks 22A–24H. |
| **Financial / Payments / Passes (`pg_financial_workflow.py`, `pg_booking_workflow.py`)** | **Simulated Only** | `is_simulated=True`, `simulated_direct`, `qr_code_placeholder` by design; no live payment gateway (Razorpay/Stripe) integrated. |
| **Social Login OAuth (`/api/auth/oauth/google`, `/apple`)** | **Stubbed / Unconfigured** | `backend/app/routers/auth.py:216-235` returns not-configured errors; no v3 social login endpoints exist. |
| **Kafka & Redis (`pg_outbox_publisher.py`, `venue_cache.py`)** | **Implemented with Optional Degraded Fallback** | Currently `REDIS_OFFLINE` and `KAFKA_OFFLINE`; app degrades gracefully (`redis_required=False`, `kafka_required=False`). |

---

## 3. Classification of All Tasks

### A. Agent-Executable (No New Credentials or External Services Required)

1. **Frontend Cutover from Legacy SQLite `/api/*` to PostgreSQL `/api/v3/*` (`StageStoreContext.tsx` & `api.ts`):**
   - Migrate remaining reads/writes (`createVenue`, `createEvent`, `createCause`, `updateCause`, `cancelBooking`, `cancelEvent`, `createRequest`, `makeVoluntaryContribution`, `getBookings`, `getNotifications`, `getUserSettings`, `getReminders`, `getMyPasses`, `register`, `logout`) to `/api/v3/*` so all UI actions persist to PostgreSQL and trigger `JourneyCoordinator` + `outbox`.
2. **Legacy SQLite Cleanup & UCG Consolidation:**
   - Deprecate or remove unused legacy SQLite routers (`auth.py`, `events.py`, `venues.py`, `causes.py`, `ucg/security.py`) once frontend cutover is complete, eliminating split-brain writes.
3. **MIME Multipart Attachment Support in `GmailOAuthProvider.send_email()`:**
   - Replace explicit attachment rejection (`pg_comms_engine.py:424`) with validated `EmailMessage.add_attachment()` support for approved workspace/artifact files (PDF digital passes, municipal letters), with unit + `MockTransport` tests.
4. **User Timezone Preference for Comms Follow-Ups:**
   - Replace hardcoded `validate_timezone("Asia/Kolkata")` in `pg_comms_engine.py:1234` with the user's configured timezone from `UserSettingsRepository`.
5. **Free-Text Origin Geocoding (Zero-Cost Nominatim / OpenStreetMap) for Travel Intelligence:**
   - Add an optional, rate-limited, explicitly consented geocoder (or structured coordinate picker) so free-text starting addresses entered in `AutonomousJourneyPanel.tsx` resolve to coordinates for OSRM routing instead of falling back to `UNAVAILABLE`.
6. **Frontend Unit & E2E Test Hygiene:**
   - Expand `frontend/e2e/gmail_oauth_canonical_25_7_3_1.spec.ts` to also test `AutonomousJourneyPanel` OAuth initiation from `/dashboard/audience`, `/dashboard/audience/events/[id]`, and `ReservationModal`, plus clean up unused untracked `q` file if user approves.

### B. Requires Local Infrastructure

1. **Create `backend/.env` & Start PostgreSQL 16 + `stage_v3_mig_test`:**
   - PostgreSQL is currently offline (`localhost:5432 - no response`) and `backend/.env` is missing. Starting PostgreSQL and configuring `DATABASE_URL` is required to run the backend API and PostgreSQL test suites.
2. **Start Redis & Apache Kafka (Optional for Degraded Mode, Required for Full Event-Driven Verification):**
   - `REDIS_OFFLINE` and `KAFKA_OFFLINE`. Required for live verification of `venue_cache` hit/miss ratios and `pg_outbox_publisher` → `pg_kafka_consumers` async event delivery.
3. **Start Backend (`uvicorn`), Frontend (`next start`), and macOS UCG Daemon (`stage_daemon.py`):**
   - All background daemons stopped after server restart; needed for full-stack Playwright E2E and live macOS Calendar/Reminders/Notes verification.
4. **(Optional Production Hardening) Self-Hosted OSRM Instance:**
   - Replace `https://router.project-osrm.org` public demo server with a local/private OSRM container for SLA-backed routing.

### C. Requires User Credentials, Permissions, or Consent

1. **Google Cloud OAuth2 Credentials & Fernet Key (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`):**
   - Required before **Task 25.7.4.3 (Live Gmail OAuth Connection & Controlled Test Send)**. Must be supplied/authorized by the user in `backend/.env` and registered in Google Cloud Console (`http://localhost:3000/auth/gmail/callback`).
2. **Live Google Gemini API Key (`GEMINI_API_KEY`):**
   - Required to run `pg_agentic_orchestrator` and `agent_service` in live `adk_gemini_live` mode instead of `deterministic_adk_tools` fallback.
3. **macOS Automation / TCC Permissions & Location Consent:**
   - Live UCG daemon execution requires macOS Automation permissions for Calendar, Reminders, and Notes; Travel Intelligence requires explicit user origin consent (`consent_granted=True`).
4. **Live Payment Gateway & Social Login Credentials (Future Production Scope):**
   - Stripe/Razorpay API keys (to replace `is_simulated=True` payments) and Google/Apple Sign-In client IDs (for `/api/auth/oauth/google` & `/apple`).

### D. Completed and Verified (Evidence-Backed)

- **PostgreSQL Schema & Migrations (`0001`–`0016`):** Applied to `stage_v3_mig_test` (`0016_journey_unknown_outcome` at head).
- **Gmail Security, Reliability & Provider Hardening (Task 25.7.2):** `14 passed` in `test_postgres_gmail_hardening.py` + regression suites (`MockTransport` + PostgreSQL).
- **Autonomous Journey Gmail Bridge (Task 25.7.3):** `test_postgres_journey_gmail_integration.py` (`2 passed` covering audience OAuth isolation, missing Gmail `REQUIRES_PERMISSION`, tamper rejection, concurrent lock, restart idempotency, `UNKNOWN_OUTCOME`, event change, and cancellation gating).
- **Canonical Frontend Gmail Callback & OAuth Flow (Task 25.7.3.1):** `3/3` unit tests (`gmailOAuthFlow.test.mjs`), `4/4` Playwright tests (`gmail_oauth_canonical_25_7_3_1.spec.ts`, mocked endpoints), `npx tsc --noEmit`, and `npm run build` (`16/16` routes).
- **Gmail OAuth Preflight Security Hardening (Task 25.7.4.2):** `test_oauth_start_encryption_preflight_and_state_security` passed (Tests A–E).
- **Zero-Cost OSRM Travel Intelligence (Task 25.6.2):** Verified with 1 live OSRM request + `test_postgres_travel_intelligence.py`.
- **UCG Milestone 2 Regression Suite:** `13/13` passed in `test_ucg_milestone2.py`.

---

## 4. Dependency Graph & Prioritized Remaining Task Order

```
[B1: PostgreSQL + backend/.env] ──┬──▶ [A1: Frontend StageStoreContext /api/v3/* Cutover] ──▶ [A2: Legacy SQLite Removal]
                                  ├──▶ [A3: Gmail MIME Attachments]
                                  ├──▶ [A4: User Timezone for Comms Follow-ups]
                                  └──▶ [C1: User OAuth Credentials + STAGE_TOKEN_ENCRYPTION_KEY] ──▶ [Live Gmail OAuth & Send Acceptance]

[B1 + B2 (Redis/Kafka) + B3 (Servers/Daemon)] ──▶ [Full-Stack Live E2E Acceptance]
```

**Priority Order:**
1. **P0 (Agent-Executable — Immediate):** Complete **Frontend `/api/v3/*` Cutover in `StageStoreContext.tsx`** (Task A1) so all booking, event, venue, cause, notification, and cancellation workflows run against PostgreSQL and trigger `JourneyCoordinator` consistently instead of splitting writes to SQLite.
2. **P1 (Requires User Credentials + Local Infra):** Configure `backend/.env` with PostgreSQL + OAuth credentials + `STAGE_TOKEN_ENCRYPTION_KEY`, start services, and run **Live Gmail OAuth & Controlled Send Acceptance** (Task C1 / 25.7.4.3).
3. **P2 (Agent-Executable):** Implement **MIME Attachment Support** in `GmailOAuthProvider.send_email()` (Task A3) and **User Timezone Follow-Up Clamping** (Task A4).
4. **P3 (Agent-Executable):** Add **Free-Text Origin Geocoding** (Nominatim/OSM) for `TravelIntelligenceService` (Task A5) and expand **Playwright coverage** across all 3 `AutonomousJourneyPanel` host pages (Task A6).
5. **P4 (Agent-Executable after P0):** Deprecate/remove legacy SQLite routers and `app/ucg/security.py` (Task A2).

---

## 5. Recommended Exact Next Implementation Task

**Recommended Next Task (Agent-Executable):**  
**`STAGE — Task 26.1: Frontend StageStoreContext & API Cutover to PostgreSQL v3 (/api/v3/*)`**

**Why this is the highest-leverage next step:**
- It requires **zero** external credentials or paid APIs.
- Right now, `StageStoreContext.tsx` still sends `createEvent`, `cancelEvent`, `cancelBooking`, `createVenue`, `createCause`, `getBookings`, `getNotifications`, `getUserSettings`, and `getReminders` to legacy SQLite `/api/*` endpoints.
- Cutting `StageStoreContext.tsx` over to `/api/v3/*` unifies the running application onto PostgreSQL, ensures every booking/event/cancellation in the UI triggers `JourneyCoordinator` and `outbox`, and eliminates the SQLite/PostgreSQL split-brain state before live Gmail acceptance testing.
