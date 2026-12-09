# STAGE v3.0.0 — Active v3 API Reference

All active STAGE business workflows execute through PostgreSQL-backed `/api/v3/*` routers (`backend/app/routers/v3_*.py`). Authentication uses hashed opaque bearer tokens (`stage_v3_auth_token`) resolved via `get_pg_current_user` / `require_pg_role` (where `require_pg_role` also permits `admin`).

*(Note: `backend/app/main.py` also mounts root/health endpoints directly on `app`: `GET /`, `GET /health`, `GET /health/live`, `GET /health/ready`.)*

---

## 1. Identity, Settings & Discovery

| Prefix | Router | Exact Endpoints | Auth / Role / Boundary |
|---|---|---|---|
| `/api/v3` | `v3_auth.py` | `POST /auth/register`, `POST /auth/login`, `POST /auth/demo-login` (dev/test gated), `POST /auth/logout`, `GET /auth/me`, `PUT /users/me/profile`, `POST /users/me/change-password`, `GET /users/me/settings`, `PUT /users/me/settings` (incl. IANA `timezone`), `GET /users/me/reminders` | Public (`register`, `login`, `demo-login` when synthetic seeding allowed); optional bearer (`logout`); `get_pg_current_user` self-scoped (`auth/me`, `users/me/*`) |
| `/api/v3` | `v3_discovery.py` | `GET /events`, `GET /events/{event_id}`, `GET /venues`, `GET /venues/{venue_id}`, `GET /causes`, `GET /causes/{cause_id}` | `get_pg_optional_user` (visibility filtered in service). *Note: `GET /api/v3/performers` does not exist in `v3_discovery.py`.* |

---

## 2. Events, Bookings, Passes, Causes & Financial

| Prefix | Router | Exact Endpoints | Auth / Role / Boundary |
|---|---|---|---|
| `/api/v3/events` | `v3_events.py` | `GET /my`, `POST ""`, `PUT /{event_id}`, `POST /{event_id}/publish`, `POST /{event_id}/unpublish`, `POST /{event_id}/apply-standard-allocation`, `POST /{event_id}/cancel`, `GET /{event_id}/history`, `GET /outbox/stats`, `GET /outbox/dead-letter`, `POST /outbox/{event_id}/redrive` | `organiser`, `provider` (create/my also allow `performer`; `apply-standard-allocation` requires `organiser`) + `admin`, owner-scoped; `history` is `get_pg_optional_user`; `/outbox/*` requires `admin` |
| `/api/v3` | `v3_bookings.py` | `POST /bookings`, `GET /bookings`, `GET /bookings/{booking_id}`, `POST /bookings/{booking_id}/cancel`, `GET /bookings/{booking_id}/passes`, `GET /passes/my-passes`, `GET /passes/my-passes/details`, `POST /passes/check-in`, `GET /events/{event_id}/attendance`, `GET /passes/booking/{booking_id}`, `GET /passes/verify/{token}`, `GET /passes/audit/check-ins` | `POST /bookings` (`audience`, `admin`); `GET /bookings*`, `passes/my-passes*`, `passes/booking/{id}` (`get_pg_current_user`, owner-scoped); `check-in`, `attendance`, `audit/check-ins` (`provider`, `organiser`, `admin`); `GET /passes/verify/{token}` is **public (no auth)** |
| `/api/v3/causes` | `v3_causes.py` | `GET /my`, `POST ""`, `PUT /{cause_id}`, `POST /{cause_id}/pause`, `POST /{cause_id}/resume`, `POST /{cause_id}/withdraw`, `GET /{cause_id}/history` | `organiser`, `admin` (owner-scoped); `history` is `get_pg_optional_user` |
| `/api/v3` | `v3_financial.py` | `POST /causes/{cause_id}/contribute`, `GET /contributions`, `GET /causes/{cause_id}/contributions/summary`, `GET /settlements`, `POST /settlements/calculate-preview`, `GET /events/{event_id}/settlements`, `GET /settlements/{settlement_id}`, `GET /settlements/{settlement_id}/allocations`, `GET /settlements/{settlement_id}/ledger`, `POST /settlements/{settlement_id}/execute`, `POST /settlements/{settlement_id}/transition` | `contribute` (`audience`, `performer`, `organiser`, `admin`); `contributions*` & `calculate-preview` (`get_pg_current_user`, service-scoped); `GET /settlements`, `execute`, `transition` (`organiser`, `admin`); event/settlement detail views (`organiser`, `provider`, `admin`) |

---

## 3. Venues, VenueView & Provider Operations (Task 27.2)

| Prefix | Router | Exact Endpoints | Auth / Role / Boundary |
|---|---|---|---|
| `/api/v3/venues` | `v3_venues.py` | `GET /my`, `POST ""`, `PUT /{venue_id}`, `PATCH /{venue_id}/availability`, `POST /{venue_id}/publish`, `POST /{venue_id}/unpublish` | `provider`, `admin` (owner-scoped) |
| `/api/v3/venueview` | `v3_venueview.py` | `POST /layouts`, `GET /venues/{venue_id}/layouts`, `GET /venues/{venue_id}/published-layout`, `GET /layouts/{layout_id}`, `PATCH /layouts/{layout_id}`, `POST /layouts/{layout_id}/levels\|sections\|zones\|rows\|seats\|assets\|features\|sightlines`, `PATCH/DELETE /layouts/{layout_id}/levels\|sections\|zones\|rows\|seats\|features/{item_id}`, `POST /layouts/{layout_id}/rows/generate-seats`, `POST /layouts/{layout_id}/clone-draft`, `GET /layouts/{layout_id}/capacity`, `POST /layouts/{layout_id}/publish`, `POST /events/{event_id}/associate-layout/{layout_id}`, `GET /events/{event_id}/inventory`, `GET /events/{event_id}/viewer`, `POST /events/{event_id}/holds`, `GET /events/{event_id}/holds/my`, `DELETE /holds/{hold_id}` | `get_pg_current_user` (provider/editor owner checks in `VenueViewService`); `viewer` is `get_pg_optional_user`; holds are owner-scoped |
| `/api/v3/provider-ops` | `v3_provider_ops.py` | `GET/PUT /venues/{venue_id}/profile`, `GET /venues/{venue_id}/availability`, `POST /venues/{venue_id}/availability/recurring`, `POST /venues/{venue_id}/availability/slots`, `POST /venues/{venue_id}/availability/check`, `GET /booking-requests`, `POST /venues/{venue_id}/booking-requests`, `POST /booking-requests/{booking_request_id}/confirm`, `POST /booking-requests/{booking_request_id}/cancel`, `POST /booking-requests/{booking_request_id}/reschedule`, `GET/POST /venues/{venue_id}/compliance`, `POST /compliance/{doc_id}/reminder`, `GET/POST /venues/{venue_id}/checklists`, `GET/POST /venues/{venue_id}/staff-tasks`, `PATCH /staff-tasks/{task_id}/status`, `GET /venues/{venue_id}/settlements` | `provider`, `admin` (owner-scoped; `confirm` enforces `approval_id`); `availability/check`, `booking-requests` create & `cancel` also allow `organiser` |

---

## 4. Talent, Performer Operations (Task 27.3) & Pitches

| Prefix | Router | Exact Endpoints | Auth / Role / Boundary |
|---|---|---|---|
| `/api/v3/requests` | `v3_requests.py` | `GET ""`, `GET /{request_id}`, `POST ""`, `PUT /{request_id}`, `POST /{request_id}/withdraw`, `POST /{request_id}/resubmit`, `PATCH /{request_id}/status` | `GET` (`get_pg_current_user`, role/owner-scoped); create/edit/withdraw/resubmit (`performer`, `admin`); `status` (`provider`, `organiser`, `admin`) |
| `/api/v3/talent`, `/api/v3/opportunities`, `/api/v3/applications` | `v3_talent.py` | `GET /opportunities`, `GET /opportunities/my`, `POST /opportunities`, `GET /opportunities/{event_id}`, `PUT /opportunities/{event_id}`, `POST /opportunities/{event_id}/publish\|unpublish\|close`, `POST /opportunities/{event_id}/apply`, `GET /opportunities/{event_id}/applications`, `GET /applications/my`, `GET /applications/incoming`, `GET /applications/{application_id}`, `POST /applications/{application_id}/withdraw`, `PATCH /applications/{application_id}/status` *(also mounted under `/api/v3/talent/...`)* | `GET /opportunities`, `GET /opportunities/{id}` (`get_pg_optional_user`); `apply`, `applications/my`, `withdraw` (`performer`, `admin`); opportunity CRUD & review (`organiser`, `provider`, `admin`); `GET /applications/{id}` (`get_pg_current_user`, party-scoped) |
| `/api/v3/performer-ops` | `v3_performer_ops.py` | `GET/PUT /profile`, `GET/POST /portfolio`, `GET /portfolio/{asset_id}`, `POST /opportunities/discover`, `GET /applications`, `POST /applications/prepare`, `POST /applications/{workflow_id}/submit`, `POST /applications/{workflow_id}/followup`, `GET/POST /calendar`, `POST /calendar/{commitment_id}/cancel`, `GET /earnings` | `performer`, `admin` (owner-isolated; `/submit` requires `approval_id` unless autonomy policy permits) |

---

## 5. Agentic Core, Civic Lifecycle (Task 27.1), Comms & Journeys

| Prefix | Router | Exact Endpoints | Auth / Role / Boundary |
|---|---|---|---|
| `/api/v3/agentic` | `v3_agentic.py` | `POST/GET /tasks`, `GET /tasks/{task_id}`, `GET /tasks/{task_id}/steps`, `GET /tasks/{task_id}/activity`, `POST /tasks/{task_id}/pause\|resume\|cancel`, `GET /approvals`, `POST /approvals/{approval_id}/decision`, `GET/POST /policies`, `PATCH /policies/{policy_id}`, `POST/GET /delegations`, `POST /delegations/{delegation_id}/approve\|revoke`, `GET /schedules`, `POST /schedules/{schedule_id}/recalculate`, `POST /schedule-items/{item_id}/sync\|cancel`, `GET /comms`, `GET /comms/accounts`, `POST /comms/oauth/gmail/start`, `POST /comms/oauth/gmail/callback`, `POST /comms/accounts/{account_id}/sync-inbox`, `DELETE /comms/accounts/{account_id}`, `POST /comms/messages`, `DELETE /comms/messages/{message_id}/attachments/{attachment_id}`, `POST /comms/messages/{message_id}/send`, `POST /comms/threads/{thread_id}/reply-inbound`, `GET /civic-authorities`, `POST /civic-cases/assess`, `GET/POST /civic-cases`, `GET /civic-cases/{case_id}`, `POST /civic-cases/{case_id}/transition\|correspondence\|submit\|reminders`, `GET/POST /civic-cases/{case_id}/documents` | `organiser`, `admin` (`_require_agentic_operator`, owner-scoped); exception: `/delegations*`, `GET /comms/accounts`, `POST /comms/oauth/gmail/start`, `POST /comms/oauth/gmail/callback`, `DELETE /comms/accounts/{account_id}` allow any `get_pg_current_user` (principal/owner-scoped) |
| `/api/v3/journeys` | `v3_journeys.py` | `GET ""`, `GET /policies/me`, `PUT /policies/me`, `GET /origins/me`, `PUT /origins/me`, `DELETE /origins/me/{origin_id}`, `GET /{journey_or_booking_id}`, `POST /prepare/{booking_id}`, `POST /{journey_id}/approve`, `POST /{journey_id}/retry`, `POST /{journey_id}/revoke`, `POST /{journey_id}/travel/refresh` | `get_pg_current_user` (owner-scoped; `PUT /origins/me` requires `consent_granted=true`; `prepare` checks `journey.user_id == current_user.id` or `admin`) |
| `/api/v3/notifications` | `v3_notifications.py` | `GET ""`, `POST /mark-all-read`, `POST /{notification_id}/read`, `PATCH /{notification_id}/read` | `get_pg_current_user` (scoped to `current_user.id` & role) |
| `/api/v3/reminders` | `v3_reminders.py` | `GET ""`, `POST ""`, `PATCH /{reminder_id}/reschedule`, `PATCH /{reminder_id}/status`, `DELETE /{reminder_id}` | `get_pg_current_user` (owner-scoped) |

---

## 6. Retained Legacy & Non-v3 Endpoints (`frontend/src/services/api.ts` & `backend/app/routers/`)

While active STAGE business workflows use `/api/v3/*`, `backend/app/main.py` still mounts legacy routers (`/api/auth`, `/api/users`, `/api/venues`, `/api/requests`, `/api/events`, `/api/causes`, `/api/notifications`, `/api/ai`, `/api/events` stats, `/api/passes`, `/api/reminders`, `/api/settlements`, `/api/ucg`, `/api/help`, `/api/talent`, `/api/civic/intimation-letters`).

The table below documents every non-v3 endpoint group referenced in `frontend/src/services/api.ts` (note: `frontend/src/lib/api.ts` does not exist):

| Endpoint Group | Router & File | Storage / Mechanism | Frontend Call Site(s) | Classification & v3 Status |
|---|---|---|---|---|
| `GET /api/events/stats` | `events_stats.py` (`/api/events`) | SQLite (`get_db()`) + Kafka broker status | `api.ts` (`getEventStats`) -> `SettingsModal.tsx` | Retained legacy observability route; `v3_events.py` has `/outbox/stats`, `/outbox/dead-letter`, `/outbox/{id}/redrive` (no consumer stats equivalent) |
| `GET /api/venues/cache/stats` | `venues.py` (`/api/venues`, `deprecated=True`) | Redis (`venue_cache`) with in-memory fallback | `api.ts` (`getVenueCacheStats`) -> `SettingsModal.tsx` | Retained legacy route (`deprecated=True`); no v3 replacement |
| `GET /api/auth/oauth/providers` | `auth.py` (`/api/auth`) | Env var presence check (`GOOGLE_CLIENT_ID`, `APPLE_SERVICE_ID`, `SMS_API_KEY`) | `api.ts` (`getOAuthProviders`) — not called outside `api.ts` | Retained compatibility endpoint; no v3 replacement |
| `POST /api/auth/phone/send-otp`, `verify-otp` | `auth.py` (`/api/auth`) | Mock OTP (`123456`) + SQLite (`users`, `create_user_session`) | `api.ts` (`sendPhoneOtp`, `verifyPhoneOtp`) -> `login/page.tsx` | Retained legacy/compatibility auth endpoint; `v3_auth.py` handles email/password/demo-login only |
| `GET /api/settlements/audit/formula-impact` | `settlements.py` (`/api/settlements`, `deprecated=True`) | SQLite (`get_db()`) `financial_settlements` & `events` | `api.ts` (`getSettlementFormulaAudit`) — not called outside `api.ts` | Retained legacy route (`deprecated=True`); no v3 replacement |
| `/api/civic/intimation-letters*` (`GET ""`, `GET /{id}`, `POST /generate`, `PUT /{id}`, `POST /{id}/status`) | `civic_documents.py` (`/api/civic/intimation-letters`) | SQLite (`municipal_intimation_documents`) + CivicAssist RAG + optional Gemini | `api.ts` -> `OrganiserImpactFlowCopilot.tsx` (except `GET /{id}` unused outside `api.ts`) | Current supported endpoint (SQLite-backed); newer PostgreSQL workflow is `/api/v3/agentic/civic-cases*` |
| `/api/ucg/*` (`/ws`, `/pair/*`, `/devices*`, `/tools/*`, `/productivity/*`, `/audit`) | `ucg.py` (`/api/ucg`) | Hybrid: PostgreSQL (with SQLite fallback) for pairing/devices; WebSocket daemon for live tools; SQLite for `/productivity/*` & `/audit` | `api.ts` -> `SettingsModal.tsx` (except `/devices/{id}/capabilities` unused outside `api.ts`) | Current supported endpoint; no v3 replacement |
| `/api/help/faqs`, `/api/help/ask` | `help.py` (`/api/help`) | Static in-memory curated FAQs (`VERIFIED_FAQS`, no LLM) | `api.ts` -> `HelpFaqSection.tsx` | Current supported endpoint; no v3 replacement |
| `/api/ai/command`, `/api/ai/command/stream`, `/api/ai/performance-metrics` | `ai.py` (`/api/ai`) | Google ADK `Runner` (`InMemorySessionService`), Gemini, MCP + fallbacks; in-memory metrics | `api.ts` -> `PerformerAiCopilot.tsx`, `UnifiedAiAssistant.tsx` (`performance-metrics` unused outside `api.ts`) | Current supported conversational AI endpoint; `/api/v3/agentic/*` is separate PostgreSQL task orchestration |
| `GET /api/users/me/calendar.ics` | `users.py` (`/api/users`) | SQLite (`get_db()`) generating RFC 5545 `.ics` | `api.ts` (`getCalendarExportUrl`) -> `SettingsModal.tsx`, `AudienceAiConcierge.tsx` | Retained legacy/compatibility endpoint; no v3 replacement |
