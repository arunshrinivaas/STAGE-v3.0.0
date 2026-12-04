# STAGE v3.0.0 — Milestone 0: Complete Baseline Repository Audit

**Repository:** `https://github.com/arunshrinivaas/STAGE-v2.0.0`  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Git Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Branch:** `main` (up to date with `origin/main`, clean working tree at audit start)  
**Audit Mode:** Strictly read-only inspection (no source modifications, no dependency installations, no service startup, no database/env mutations, no commits)

---

## Classification Legend

Every finding in this report is tagged with one of the following classifications:

- **Verified in source** — Directly observed in repository source, schema, or configuration files during this audit.
- **Verified by executed test** — Directly observed by executing tests in the current workspace without modifying dependencies or databases.
- **Documentation claim** — Stated in repository Markdown reports or docs (`README.md`, `ARCHITECTURE.md`, `FINAL_VERIFICATION_REPORT.md`, etc.) but not independently re-executed in this milestone.
- **Planned or not implemented** — Required by the target v3 architecture (or stubbed) and absent in the current codebase.
- **Unknown / requires further investigation** — Could not be fully verified in read-only mode (e.g., runtime behaviour requiring `backend/.venv` or live external services).

---

## 1. Executive Summary

STAGE v2.0.0 (`3a20f10`) is a substantial full-stack cultural-tech and social-impact platform built with **Next.js 16.4.6 / React 19.3.0 / Tailwind CSS 4.3.3** on the frontend and **FastAPI 0.165.0 / SQLite (`aiosqlite`) / Google ADK 2.15.0** on the backend. It implements five user roles (`performer`, `provider`, `audience`, `organiser`, `admin`), three event models (`model_1_commercial`, `model_2_open_talent`, `model_3_cause_driven`), deterministic `Decimal` financial settlements, HMAC-SHA256 digital passes, a transactional outbox + Kafka consumer pipeline, Redis venue-search caching, a ChromaDB semantic RAG engine over 4 civic guidance documents, and a macOS Unified Context Gateway (UCG) WebSocket daemon.

However, auditing the source against the **STAGE v3.0.0 target architecture** reveals critical gaps and security/architectural risks that must be addressed before or during the v3 rebuild:

1. **Critical Authentication & Authorization Bypasses (`Verified in source`):**
   - `backend/app/services/auth.py` allows any caller to impersonate `performer`, `provider`, `audience`, or `organiser` via the `X-STAGE-Role` HTTP header without a Bearer token or environment check, and uses a hardcoded `ADMIN_DEV_SECRET = "stage_admin_key_2026"` for `admin`.
   - `/api/ai/command`, `/api/ai/command/stream`, and `/api/ai/performance-metrics` in `backend/app/routers/ai.py` have **no authentication dependencies**; `user_id` is trusted directly from the request body (and hardcoded to `"usr-aarav"` in `frontend/src/app/dashboard/command/page.tsx`).
   - `backend/app/services/pass_service.py` signs pass tokens with a hardcoded fallback secret (`"stage-secure-sign-key-2026-kolkata"`) because `settings.secret_key` does not exist in `backend/app/config.py`.
   - OAuth (`google`, `apple`) and phone OTP (`"123456"`) in `backend/app/routers/auth.py` are development stubs.
2. **Database & Vector Store Mismatch (`Verified in source`):**
   - Persistence is 100% **SQLite** (`sqlite3` in `backend/app/database.py` with 27+ tables and custom Python migrations `m001`–`m008`), not PostgreSQL + `pgvector`.
   - Semantic RAG uses **ChromaDB** + local `sentence-transformers/all-MiniLM-L6-v2` over 4 static JSON files (`DOC-CIVIC-001`..`004`).
3. **Agentic Runtime Gaps (`Verified in source`):**
   - Agents are statically wired in `backend/app/agents/orchestrator.py` (`stage_orchestrator` → `stage_match`, `civic_assist`, `impact_flow`, `local_operator`); there is **no manifest-driven Agent Registry** and **no Typed Tool Registry with pre-execution permission enforcement**.
   - Session memory uses ADK's `InMemorySessionService` (ephemeral, lost on restart).
   - `stream_command` in `backend/app/services/agent_service.py` awaits the entire `execute_command` before emitting SSE chunks (pseudo-streaming).
   - No token budgets, cost tracking, or distributed tracing exist; observability is an in-memory 200-item latency circular buffer.
4. **High-Value Reusable Core (`Verified in source`):**
   - Deterministic `Decimal` financial settlement & append-only ledger (`backend/app/services/financial_settlement.py`), HMAC digital pass lifecycle (`pass_service.py`), transactional outbox + DLQ/redrive (`outbox.py`, `outbox_publisher.py`), idempotent Kafka consumer framework (`kafka_consumers.py`), generational Redis cache (`venue_cache.py`), and UCG security/sandbox (`ucg/security.py`, `daemon/security_sandbox.py`) are well-structured and should be preserved and migrated rather than rewritten from scratch.

---

## 2. Repository Inventory

| Area | Path | Purpose / Contents | Classification |
| :--- | :--- | :--- | :--- |
| **Root Docs & Reports** | `README.md`, `ARCHITECTURE.md`, `SECURITY_AUDIT_REPORT.md`, `FINAL_VERIFICATION_REPORT.md`, `DEMO_RUNBOOK.md`, etc. (12 `.md` files) | Architecture overview, rehearsal runbooks, prior milestone/audit reports | `Verified in source` |
| **Detailed Docs** | `docs/` (`ai-agents/`, `api/`, `architecture/`, `database/`, `deployment/`, `event-driven-architecture/`, `event-models/`, `financial-system/`, `security/`, `testing/`) | Subsystem documentation | `Verified in source` |
| **Backend Core** | `backend/app/` (`main.py`, `config.py`, `database.py`, `requirements.txt`, `.env.example`) | FastAPI app, settings, SQLite DDL (27 tables) | `Verified in source` |
| **Backend Migrations** | `backend/app/migrations/` (`runner.py`, `m001`–`m008`) | Custom SQLite migration engine with SHA-256 drift detection | `Verified in source` |
| **Backend Routers** | `backend/app/routers/` (16 routers: `ai`, `auth`, `causes`, `civic_documents`, `events`, `events_stats`, `help`, `notifications`, `passes`, `reminders`, `requests`, `settlements`, `talent`, `ucg`, `users`, `venues`) | REST + WebSocket + SSE HTTP endpoints | `Verified in source` |
| **Backend Services** | `backend/app/services/` (16 modules) | Auth, ADK runner, financial settlements, passes, outbox, Kafka, Redis cache, municipal letters, seed data | `Verified in source` |
| **Backend AI Agents** | `backend/app/agents/` (`orchestrator.py`, `stage_match/`, `civic_assist/`, `impact_flow/`, `local_operator/`) | Google ADK `LlmAgent` hierarchy, tools, ChromaDB RAG | `Verified in source` |
| **MCP & UCG** | `backend/app/mcp_server/` (`venue_server.py`, `device_bridge.py`), `backend/app/ucg/`, `backend/daemon/` | Stdio MCP venue server, loopback companion bridge PoC, UCG WebSocket gateway, macOS daemon + adapters | `Verified in source` |
| **Civic Corpus** | `backend/data/civic_guidelines/` (`DOC-CIVIC-001`..`004.json`) | 4 sample regulatory JSON documents for RAG | `Verified in source` |
| **Backend Tests** | `backend/test_*.py`, `backend/verify_*.py`, `backend/run_all_priority_tests.py` (41+ scripts) | Unit, integration, security, E2E verification scripts | `Verified in source` (not executed; no `.venv`) |
| **Frontend App** | `frontend/src/app/` (`page.tsx`, `login/`, `help/`, `verify-pass/`, `dashboard/{audience,command,demo,organiser,performer,provider}/`) | Next.js App Router pages | `Verified in source` |
| **Frontend Components** | `frontend/src/components/` (`ai/`, `dashboard/`, `discover/`, `help/`, `layout/`, `requests/`, `settings/`, `talent/`, `ui/`) | ~46 React components & modals | `Verified in source` |
| **Frontend State & API** | `frontend/src/context/StageStoreContext.tsx` (1,855 lines), `frontend/src/services/` (`api.ts`, `calendarService.ts`, `deviceIntelligence.ts`), `frontend/src/types/index.ts`, `frontend/src/data/mockData.ts` | Global React Context store, fetch API client, TS types, mock data | `Verified in source` |
| **Frontend Tests** | `frontend/tests/*.test.mjs` (5 files), `frontend/e2e/*.spec.ts` (6 Playwright specs) | Node unit tests & Playwright E2E specs | `Verified by executed test` (32/33 Node tests pass; 1 needs `typescript` pkg); E2E `Verified in source` |

---

## 3. Frontend Architecture and Reuse Matrix

### Architecture Summary
- **Framework:** Next.js `16.4.6` (App Router), React `19.3.0`, TypeScript `^5`, Tailwind CSS `4.3.3` (`@tailwindcss/turbopack`). (`Verified in source`)
- **Routing:**
  - `/` (`page.tsx`): Public discovery landing page (`HeroSection`, `FindYourStage`, `FeaturedPerformances`, `CausesSection`, `EcosystemSection`).
  - `/login`, `/help`, `/verify-pass`: Auth, FAQ/help, and QR/token pass verification.
  - `/dashboard` (`dashboard/page.tsx`): Redirects authenticated users by role to `/dashboard/performer`, `/dashboard/provider`, `/dashboard/audience`, `/dashboard/organiser`, or `/dashboard/command` (for `admin`).
  - `/dashboard/demo`: Multi-role demonstration control hub.
- **Design System:** Custom editorial theme in `frontend/src/app/globals.css` with CSS variables for light/dark modes (`--background: #FAFAF7`, `--terracotta: #C85A32`, `--font-serif` editorial headings, `--font-sans` body). (`Verified in source`)
- **State Management & API Integration:**
  - Single monolithic `StageStoreProvider` (`frontend/src/context/StageStoreContext.tsx`, 1,855 lines) mixes API hydration, local fallback mock data (`MOCK_PERFORMANCES`, `MOCK_VENUES`, `MOCK_CAUSES`, `INITIAL_REQUESTS`), auth state (`localStorage` key `stage_auth_token`), notifications, and domain mutations. (`Verified in source`)
  - `frontend/src/services/api.ts` (618 lines) wraps `fetch` against `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`) injecting `Authorization: Bearer <token>`. (`Verified in source`)
  - **Tech Debt:** `AiCommandCentrePage` (`frontend/src/app/dashboard/command/page.tsx:55`) hardcodes `user_id: "usr-aarav"` instead of reading `currentUser.id`. (`Verified in source`)

### Frontend Reuse Matrix

| Component / Module | Classification | Reuse Decision | Rationale |
| :--- | :--- | :--- | :--- |
| `globals.css`, `ui/Badge.tsx`, `ui/Icons.tsx`, `ui/SharedEventCard.tsx`, `ui/EventModelBadge.tsx`, `ui/QrCodeSvg.tsx` | `Verified in source` | **Reuse** | Clean editorial design tokens and domain UI primitives. |
| `app/verify-pass/page.tsx`, `components/dashboard/DigitalPassModal.tsx`, `lib/bookingAttendees.ts` | `Verified in source` | **Reuse** | Solid multi-attendee pass & QR verification UX. |
| `components/discover/*`, `components/talent/*`, `components/requests/*`, `components/settings/*` | `Verified in source` | **Refactor & Reuse** | Good domain UI; decouple from `StageStoreContext` monolith. |
| `services/api.ts` | `Verified in source` | **Refactor** | Replace `localStorage` bearer token + ad-hoc `fetch` with typed API client, proper session/cookie handling, and SSE streaming consumer. |
| `context/StageStoreContext.tsx` (1,855 lines) | `Verified in source` | **Replace / Split** | Monolithic context with embedded mock data; split into domain stores/React Query hooks without mock fallbacks in prod. |
| `components/ai/UnifiedAiAssistant.tsx`, `app/dashboard/command/page.tsx`, role copilots | `Verified in source` | **Replace / Upgrade** | Upgrade for real-time streaming, structured agent-to-agent traces, human-approval cards, and authenticated `user_id`. |

---

## 4. Backend Architecture and Reuse Matrix

### Architecture Summary
- **Framework:** FastAPI `0.165.0` (`backend/app/main.py`) with 16 routers, Pydantic v2 (`2.14.4`) schemas, and `lifespan` startup initializing SQLite, seed data, ADK `agent_service` (including stdio MCP venue server), and Kafka outbox publisher/consumers. (`Verified in source`)
- **Coupling:** Routers execute raw `sqlite3` SQL queries directly inside endpoint handlers (e.g., `events.py` is 1,762 lines mixing HTTP routing, SQL queries, discriminator resolution, outbox recording, and settlement triggers) rather than using a repository/service layer. (`Verified in source`)

### Backend Reuse Matrix

| Module / Package | Classification | Reuse Decision | Rationale |
| :--- | :--- | :--- | :--- |
| `services/financial_settlement.py`, `routers/settlements.py` | `Verified in source` | **Reuse (port SQL)** | Exact `Decimal` arithmetic, tripartite 70/15/15 net-distributable-revenue rules, append-only `settlement_ledger`, reconciliation. |
| `services/pass_service.py`, `routers/passes.py` | `Verified in source` | **Reuse (fix secret)** | HMAC-SHA256 pass signing, 1-pass-per-attendee, atomic check-in audit (`pass_checkins`). Must wire real `secret_key`. |
| `services/outbox.py`, `services/outbox_publisher.py`, `services/kafka_consumers.py` | `Verified in source` | **Reuse (port SQL)** | Lease-based atomic batch claiming, DLQ + redrive history, idempotent `processed_events` consumer groups. |
| `services/venue_cache.py` | `Verified in source` | **Reuse** | Generational + versioned Redis caching with SHA-256 keys and stale-write prevention. |
| `services/event_metadata.py`, `schemas/event.py` (`CANONICAL_EVENT_MATRIX`) | `Verified in source` | **Reuse (clean up)** | Canonical 3-model discriminator validation; move `<!-- STAGE_MODEL: ... -->` HTML-comment metadata into proper DB columns. |
| `ucg/security.py`, `ucg/gateway.py`, `daemon/*` | `Verified in source` | **Reuse** | Strong pairing, SHA-256 device token hashing, per-adapter permissions, approval tokens, and `~/STAGE_Workspace` sandbox. |
| `database.py`, `migrations/m001`–`m008` | `Verified in source` | **Replace** | SQLite-specific DDL and custom migration runner; replace with PostgreSQL + `pgvector` + Alembic. |
| `services/auth.py`, `routers/auth.py` | `Verified in source` | **Replace / Harden** | Remove `X-STAGE-Role` bypass, hardcoded `ADMIN_DEV_SECRET`, and stubbed OAuth/OTP. |
| `agents/*`, `services/agent_service.py` | `Verified in source` | **Refactor / Evolve** | Keep ADK & specialist domain tools, but replace static wiring, `InMemorySessionService`, and keyword fallback with v3 registries & durable state. |
| `routers/events.py` (1,762 lines) & SQL-heavy routers | `Verified in source` | **Refactor** | Extract domain services and async PostgreSQL repositories out of FastAPI route handlers. |

---

## 5. Existing AI and Agent Implementation Audit

- **Runtime & Provider (`Verified in source`):** Google ADK (`google-adk[mcp]==2.15.0`) + `google-genai==2.34.0` using `LlmAgent`, `Runner`, and `Gemini` (`STAGE_AI_MODEL`, default `gemini-2.5-flash`, 20s HTTP timeout).
- **Agent Hierarchy (`Verified in source`):** Static root `stage_orchestrator` in `backend/app/agents/orchestrator.py` delegating via ADK `sub_agents` to 4 specialists:
  1. `stage_match` (`backend/app/agents/stage_match/agent.py`): Venue search & deterministic match scoring; uses `McpToolset` (`search_stages`, `get_stage_details`) when initialized, falling back to direct Python functions.
  2. `civic_assist` (`backend/app/agents/civic_assist/agent.py`): Venue regulatory classification, ChromaDB RAG, compliance checklists, and draft permission letters.
  3. `impact_flow` (`backend/app/agents/impact_flow/agent.py`): Campaign lookup, ledger inspection, `calculate_contribution_allocation`, and impact reports.
  4. `local_operator` (`backend/app/agents/local_operator/agent.py`): UCG device status, workspace search/read, and booking sync.
- **RAG (`Verified in source`):** `backend/app/agents/civic_assist/rag.py` uses `ChromaDB` (`PersistentClient` at `backend/data/chroma_db`) + `sentence-transformers/all-MiniLM-L6-v2` (offline mode) over 4 local JSON files (`DOC-CIVIC-001` through `DOC-CIVIC-004` in `backend/data/civic_guidelines/`), with a deterministic keyword fallback.
- **Memory & Continuity (`Verified in source`):** `InMemorySessionService()` in `agent_service.py:387`. All conversation state is ephemeral and lost on process restart.
- **Offline Fallback & Safety (`Verified in source`):** When `GEMINI_API_KEY` is absent or retries fail (without executing tools), `agent_service.py` runs `_execute_deterministic_adk` using keyword heuristics (`is_stage_match`, `is_civic_assist`, `is_impact_flow`, `is_local_operator`) and hardcoded demo parameters (e.g., `"Aarav Mehta"`, `ticket_price=500.0`). On live failure *after* a mutating tool (`is_mutating_tool()`), retries and fallback are suppressed (`partial_failure`).
- **Missing v3 Capabilities (`Planned or not implemented`):** No manifest-driven Agent Registry, no Typed Tool Registry with pre-execution RBAC, no structured agent-to-agent task schema, no real-time token streaming (`stream_command` buffers the full response first), no token/cost budgets, and no persistent trace store.

---

## 6. Database and Persistence Audit

- **Engine (`Verified in source`):** Synchronous `sqlite3` (`backend/stage.db` default) with WAL mode and `PRAGMA foreign_keys = ON`. Test mode blocks fallback to `stage.db` via `is_test_execution()`.
- **Schema (`Verified in source`):** 27 tables defined in `backend/app/database.py` (`init_db`):
  - Core identity: `users`, `user_sessions`, `user_settings`, `performer_profiles`.
  - Marketplace & Events: `stage_venues`, `performance_requests`, `causes`, `events`, `bookings`, `contributions`, `user_saved_events`, `performer_talent_applications`, `cause_change_history`, `municipal_intimation_documents`.
  - Passes & Finance: `digital_passes`, `pass_checkins`, `financial_settlements`, `settlement_allocations`, `settlement_ledger`.
  - Messaging & Cache: `platform_cache_metadata`, `event_outbox`, `outbox_redrive_history`, `processed_events`, `event_analytics`, `consumer_dead_letter_events`, `notifications`, `user_notification_reads`, `user_reminders`.
  - UCG: `user_devices`, `device_adapter_permissions`, `ucg_approval_tokens`, `ucg_audit_ledger`.
- **Migrations (`Verified in source`):** `backend/app/migrations/runner.py` discovers `m001`–`m008`, tracks SHA-256 checksums in `schema_migrations`, and raises `MigrationDriftError` on edited migrations. Note: `init_db()` also contains inline `ALTER TABLE` / table-rebuild migration blocks for `users`, `performance_requests`, `digital_passes`, and `user_devices`.
- **Gap vs v3 (`Planned or not implemented`):** No PostgreSQL, no `pgvector`, no `asyncpg`/`SQLAlchemy`, no Alembic, and no tables for agent manifests, tool audit logs, durable agent sessions/checkpoints, or human-approval workflows (outside UCG).

---

## 7. Authentication, Authorization and Security Audit

| Finding | Severity | Location | Classification |
| :--- | :--- | :--- | :--- |
| **`X-STAGE-Role` header auth bypass:** Any request with `X-STAGE-Role: <non-admin-role>` bypasses Bearer token verification in `get_current_user`, `require_role`, and `get_current_user_optional`, synthesizing a `dev-{role}` user with no `STAGE_ENV` guard. | **Critical** | `backend/app/services/auth.py:92-208` | `Verified in source` |
| **Hardcoded `ADMIN_DEV_SECRET`:** `ADMIN_DEV_SECRET = "stage_admin_key_2026"` is hardcoded in source for `X-STAGE-Admin-Secret` header auth. | **Critical** | `backend/app/services/auth.py:10, 141, 192` | `Verified in source` |
| **Unauthenticated AI endpoints:** `/api/ai/command`, `/api/ai/command/stream`, `/api/ai/performance-metrics` lack `get_current_user` / `require_role`; `user_id` is accepted from request body. | **High** | `backend/app/routers/ai.py:11-97` | `Verified in source` |
| **Hardcoded pass signing fallback secret:** `pass_service.py` reads `getattr(settings, "secret_key", "stage-secure-sign-key-2026-kolkata")`, but `Settings` has no `secret_key` field, so the hardcoded default is always used. | **High** | `backend/app/services/pass_service.py:14`, `backend/app/config.py` | `Verified in source` |
| **Companion bridge auth gaps:** `device_bridge.py` exposes `POST /pair` returning `BRIDGE_TOKEN` unauthenticated, and `create_calendar_event` uses `_=Header(...)` without `Depends(verify_bridge_token)`. | **Medium** | `backend/app/mcp_server/device_bridge.py:97-108` | `Verified in source` |
| **Missing `bcrypt` in `requirements.txt`:** `auth.py` imports `bcrypt` (with SHA-256 legacy fallback), but `bcrypt` is not pinned in `backend/requirements.txt`. | **Medium** | `backend/app/services/auth.py:3`, `backend/requirements.txt` | `Verified in source` |
| **OAuth & Phone OTP stubs:** `/oauth/google`, `/oauth/apple` return 503/501; `/phone/verify-otp` accepts hardcoded OTP `"123456"`. | **Medium** | `backend/app/routers/auth.py:190-293` | `Verified in source` |
| **Demo login endpoints active unconditionally:** `/api/auth/demo-login` and `demoRole` in `/api/auth/login` issue valid 14-day session tokens for any role without password or env gating. | **High (for prod)** | `backend/app/routers/auth.py:26-99` | `Verified in source` |
| **Frontend token storage:** `stage_auth_token` stored in `localStorage` (XSS-accessible). | **Medium** | `frontend/src/services/api.ts:43` | `Verified in source` |

---

## 8. MCP, UCG, Redis and Kafka Audit

- **MCP (`Verified in source`):**
  - `backend/app/mcp_server/venue_server.py`: Read-only `MCPServer("stage-venue-server")` over `stdio`, exposing `search_stages` and `get_stage_details` by wrapping `app.agents.stage_match.tools`. Wired into `StageMatch` via `McpToolset` in `StageAgentService.initialize()`.
  - `backend/app/mcp_server/device_bridge.py`: Loopback (`127.0.0.1:8765`) FastAPI PoC for calendar/reminder/maps/pass-share; isolated from main app and not wired to ADK.
- **UCG & Daemon (`Verified in source`):**
  - `backend/app/ucg/gateway.py` + `routers/ucg.py` + `ucg/security.py`: Persistent WebSocket `/api/ucg/ws`, 6-digit single-use pairing codes (5-min TTL), SHA-256 hashed `stg_dev_*` tokens, per-adapter `allow_read`/`allow_mutate` permissions, one-time `ucg_approval_tokens` with action digests, and `ucg_audit_ledger`.
  - `backend/daemon/stage_daemon.py`: macOS/Linux outbound WebSocket client storing tokens in macOS Keychain (`STAGE_UCG`) or `~/.stage/device_token`, enforcing `SecuritySandbox` (`~/STAGE_Workspace` read-only) plus macOS Calendar/Reminders/Notes adapters.
- **Redis (`Verified in source`):**
  - `backend/app/services/venue_cache.py`: Synchronous `redis.Redis` client caching `search_stages` results under `stage:venues:g{generation}:v{version}:{sha256}`. Combines SQLite durable `platform_cache_metadata` generation with Redis `INCR` versioning to prevent stale writes, and degrades silently to SQLite if Redis is down.
- **Kafka & Transactional Outbox (`Verified in source`):**
  - `outbox.py` + `outbox_publisher.py`: Background thread polls `event_outbox` every 0.5s (`KAFKA_OUTBOX_POLL_INTERVAL_SECONDS`), atomically claims batches with 30s leases, publishes via `confluent_kafka.Producer` (`acks=all`, `enable.idempotence=True`, keyed by `aggregate_id`), and transitions poison messages after 10 attempts to `dead_letter` with admin redrive support.
  - `kafka_consumers.py`: Runs `stage-notifications` and `stage-analytics` consumer groups (env-suffixed in `qa`/`staging`/`prod`), committing Kafka offsets only after SQLite `processed_events` + business write commit, with `consumer_dead_letter_events` tracking.

---

## 9. Existing Business Workflow Audit

### Five User Roles (`Verified in source`)
Defined in `users.role` (`CHECK(role IN ('performer', 'provider', 'audience', 'organiser', 'admin'))` in `database.py:79`) and seeded in `seed_data.py:14-20`:
1. **`performer`** (`usr-aarav`): Discovers venues, submits/edits/withdraws/resubmits `performance_requests`, applies to Model 2 open talent opportunities (`performer_talent_applications`), uses StageMatch & LocalOperator.
2. **`provider`** (`usr-heritage`): Creates/publishes/unpublishes `stage_venues`, manages availability, reviews (`approved`/`rejected`/`returned`) incoming `performance_requests`, views settlements.
3. **`audience`** (`usr-rhea`): Discovers events, books tickets (`bookings`), receives 1-per-attendee signed `digital_passes`, cancels bookings, saves favorite events, manages reminders.
4. **`organiser`** (`usr-delta`): Creates/pauses/resumes/withdraws `causes`, creates/edits/cancels `events`, reviews `performer_talent_applications`, executes `financial_settlements`, generates/versions `municipal_intimation_documents`.
5. **`admin`** (`usr-admin`): Full cross-role access (`require_role` grants admin bypass), accesses `/dashboard/command`, outbox/consumer DLQ observability & redrive endpoints (`/api/events-stats/*` or `/api/outbox/*`).

### Three Event Models (`Verified in source`)
Enforced by `CANONICAL_EVENT_MATRIX` in `backend/app/schemas/event.py:8-12`:
1. **`model_1_commercial`** (`paid_pass`): Paid ticketing; tripartite settlement on **net distributable revenue** (default 70% Cause / 15% Performer / 15% Venue Provider / 0% Platform fee via `financial_settlement.py`). Legacy/incomplete allocations are explicitly flagged and blocked from silent default substitution.
2. **`model_2_open_talent`** (`free_rsvp`, `open_walkin`): Free community talent showcases; links to `performer_talent_applications` (`/api/talent/*`) where performers apply and organisers shortlist/accept/reject.
3. **`model_3_cause_driven`** (`free_rsvp`, `open_walkin`, `paid_pass`): 100% direct community cause support with no deductions; tracks `verification_tier` (`verified_ngo_led` vs `individual_under_verification`).

---

## 10. Gaps Against the Intended v3 Architecture

| Target v3 Component | Current v2.0.0 State | Gap Assessment | Classification |
| :--- | :--- | :--- | :--- |
| **Next.js & React frontend** | Next.js 16.4.6 + React 19.3.0 present; monolithic `StageStoreContext` with mock data | Decouple state, remove prod mock fallbacks, add real SSE streaming & approval UI | `Verified in source` |
| **FastAPI backend** | FastAPI 0.165.0 present; SQLite logic embedded in routers | Introduce clean service/repository layers and async DB sessions | `Verified in source` |
| **Google ADK primary runtime** | `google-adk 2.15.0` active in `agent_service.py` & `orchestrator.py` | Keep ADK; remove pseudo-streaming and hardcoded deterministic demo responses | `Verified in source` |
| **Manifest-driven Agent Registry** | Static Python imports in `orchestrator.py` | Build declarative YAML/JSON/DB agent manifest registry & dynamic loader | `Planned or not implemented` |
| **Typed Tool Registry + permissions** | Plain Python functions + `McpToolset`; no pre-execution RBAC | Implement typed tool schemas, role/scope checks, and idempotency keys | `Planned or not implemented` |
| **Supervisor orchestration & bounded delegation** | Single flat `LlmAgent` with 4 `sub_agents`; no hop/depth/time bounds per agent | Add supervisor policy, max delegation depth, and bounded sub-task budgets | `Planned or not implemented` |
| **Structured agent-to-agent communication** | Unstructured ADK `transfer_to_agent` + natural-language text | Define typed Pydantic A2A task/result envelopes | `Planned or not implemented` |
| **PostgreSQL + pgvector** | SQLite (`aiosqlite`) + ChromaDB (`all-MiniLM-L6-v2`) | Migrate 27+ tables to PostgreSQL (Alembic) and civic/event embeddings to `pgvector` | `Planned or not implemented` |
| **Redis caching & coordination** | `venue_cache.py` (sync `redis`) for venue search only | Upgrade to async Redis for distributed locks, rate limits, session/agent coordination | `Verified in source` / `Planned or not implemented` |
| **Kafka async workflows** | Outbox + 2 consumer groups (`notifications`, `analytics`) | Preserve pattern; add async agent task/workflow topics & event-driven triggers | `Verified in source` / `Planned or not implemented` |
| **MCP & UCG integrations** | Stdio `venue_server` + UCG WebSocket daemon + unintegrated `device_bridge` | Unify MCP tool registration under Typed Tool Registry; harden `device_bridge` or fold into UCG | `Verified in source` |
| **Durable agent memory, workflow persistence & human approvals** | `InMemorySessionService`; UCG has `ucg_approval_tokens`, but general AI actions do not | Add Postgres-backed ADK `SessionService`, workflow state machine, and generic HITL approval gates | `Planned or not implemented` |
| **Observability, tracing, token budgets & cost controls** | In-memory 200-sample latency buffer; no token/cost tracking | Add OpenTelemetry tracing, per-user/session token budgets, cost ledger, and model routing | `Planned or not implemented` |

---

## 11. Proposed Target Architecture

```
┌───────────────────────────────────────────────────────────────────────────┐
│                  Next.js 16 / React 19 Frontend                           │
│  Role Workspaces │ Live SSE Agent Stream │ HITL Approval Inbox │ Pass QR  │
└───────────────────────────────┬───────────────────────────────────────────┘
                                │ HTTPS / SSE / WebSocket (HttpOnly/JWT Auth)
┌───────────────────────────────▼───────────────────────────────────────────┐
│                        FastAPI Gateway & API Layer                        │
│  AuthN/AuthZ Middleware │ Domain Routers │ AI Command & Approval APIs     │
├───────────────────────────────────────────────────────────────────────────┤
│                    Agentic Control Plane (Google ADK)                     │
│  Manifest Agent Registry ─► Supervisor Orchestrator (Bounded Delegation)  │
│  Typed Tool Registry (RBAC + Idempotency + HITL Gate) ─► A2A Task Envelopes│
│  Token Budget & Cost Guard │ OpenTelemetry Tracer │ Durable Session Store │
├──────────────────────────┬───────────────────────────┬────────────────────┤
│   MCP Tool Servers       │   UCG WebSocket Gateway   │  Domain Services   │
│  (Venues, Civic, Ledger) │  (Paired Local Daemons)   │ (Decimal Finance,  │
│                          │                           │  HMAC Passes, etc) │
├──────────────────────────┴───────────────────────────┴────────────────────┤
│                      Data & Messaging Backbone                            │
│  PostgreSQL + pgvector (Domain, Outbox, Sessions, RAG)                    │
│  Redis (Cache, Rate Limits, Distributed Coordination)                     │
│  Apache Kafka (Outbox Relay, Async Workflows, Notifications, Analytics)   │
└───────────────────────────────────────────────────────────────────────────┘
```

---

## 12. Migration Strategy Preserving Working Business Logic

1. **Zero-Rewrite Domain Core:** Extract `financial_settlement.py`, `pass_service.py`, `event_metadata.py`, `CANONICAL_EVENT_MATRIX`, and `outbox.py` state-machine logic into pure domain modules decoupled from `sqlite3` connections (injecting async SQLAlchemy/asyncpg sessions).
2. **Security-First Cutover:** Before exposing any v3 endpoint, remove `X-STAGE-Role` header bypasses, hardcoded `ADMIN_DEV_SECRET`, and hardcoded `SIGNING_SECRET` fallback; enforce `STAGE_ENV`-gated dev/demo auth and require authenticated `current_user` on all `/api/ai/*` routes.
3. **Dual-Run / Schema Migration:** Translate the 27 SQLite tables into Alembic migrations for PostgreSQL, adding `pgvector` columns for `civic_guidelines` and new tables for `agent_manifests`, `agent_sessions`, `agent_traces`, and `human_approvals`.
4. **Incremental Agent Refactor:** Wrap existing specialist tools (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`) in the new Typed Tool Registry with Pydantic schemas and RBAC annotations while keeping Google ADK as the execution engine.

---

## 13. Prioritized Milestone Implementation Roadmap

- **Milestone 1 — Security Hardening & PostgreSQL/pgvector Foundation:**
  - Remove `X-STAGE-Role` bypass, hardcoded secrets, and unauthenticated AI endpoints.
  - Provision PostgreSQL + `pgvector` + Alembic; migrate 27 core tables and civic RAG corpus from SQLite/ChromaDB.
  - Refactor `routers/events.py` and core routers into clean service + repository layers.
- **Milestone 2 — Agentic Control Plane (Registries, Bounded Supervisor, Durable Memory):**
  - Implement manifest-driven Agent Registry and Typed Tool Registry with pre-execution RBAC & idempotency.
  - Replace `InMemorySessionService` with PostgreSQL-backed durable sessions and structured A2A task envelopes.
  - Implement real-time ADK event/token SSE streaming and generic HITL approval gates for mutating tools.
- **Milestone 3 — Observability, Cost Controls & Async Kafka Workflows:**
  - Add OpenTelemetry tracing, token usage/cost accounting, and per-tenant/session token budgets.
  - Extend Kafka outbox/consumers for asynchronous multi-step agent workflows and durable retries.
- **Milestone 4 — Frontend Decomposition & v3 UX:**
  - Split `StageStoreContext.tsx` into domain-scoped stores/queries; remove production mock fallbacks.
  - Build live SSE agent-activity timeline, HITL approval modals, and authenticated AI Command Centre.

---

## 14. Risks, Dependencies and Acceptance Criteria

### Key Risks
- **SQLite-to-PostgreSQL Behavioral Drift (`Verified in source`):** Inline SQLite `datetime('now')`, `CURRENT_TIMESTAMP` string comparisons, and `PRAGMA` assumptions in `outbox.py`, `auth.py`, and `database.py` require careful SQL dialect translation.
- **Live Gemini Latency & Quota (`Verified in source`):** Current 20s per-request timeout and 75s workflow budget can still trigger `partial_failure` on multi-agent chains; v3 needs per-hop budgets and idempotent tool replay.
- **Frontend Regression (`Verified in source`):** `StageStoreContext.tsx` couples 46 components to shared state; incremental strangler-pattern extraction is required.

### External Dependencies
- Python 3.12+, PostgreSQL 16+ with `pgvector`, Redis, Apache Kafka, Google Gemini API key (`GEMINI_API_KEY`), Node.js 20+ / Next.js 16.

### Milestone 0 Acceptance Criteria
- [x] Entire repository tree inspected across frontend, backend, agents, MCP/UCG, migrations, tests, and docs.
- [x] Baseline Git commit recorded (`3a20f100ca7db64dd3edca47cf00819b50e14d25`) and working tree confirmed clean prior to report creation.
- [x] All findings classified with evidence tags (`Verified in source`, `Verified by executed test`, `Documentation claim`, `Planned or not implemented`, `Unknown / requires further investigation`).
- [x] Report written to `docs/STAGE_V3_MILESTONE_0_BASELINE_AUDIT.md` with zero modifications to source, config, env, or database files.
