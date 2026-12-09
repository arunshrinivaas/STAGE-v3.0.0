# STAGE v3.0.0 — Master Architecture Reference

This is the authoritative architecture reference for STAGE v3.0.0, verified against the codebase through **Alembic migration `0021_performer_ops`** (Tasks 25, 26, 27.1, 27.2, 27.3).

---

## 1. System Context

```mermaid
flowchart TB
    Browser["Next.js 16 + React 19 Frontend"] -->|"/api/v3/* (Authoritative)"| FastAPI["FastAPI Async Backend"]
    Browser -->|"/api/ucg/*, /api/help/*, /api/ai/*, /api/civic/intimation-letters* (Compat)"| FastAPI
    FastAPI -->|"asyncpg + SQLAlchemy"| PG[("PostgreSQL 16 + pgvector")]
    FastAPI -->|"Optional Cache"| Redis[("Redis")]
    FastAPI -->|"Transactional Outbox"| Kafka["Apache Kafka (Optional)"]
    FastAPI -->|"Google ADK"| Orch["stage_orchestrator (7 Specialists)"]
    Orch -->|"CivicAssist RAG"| Chroma[("ChromaDB + MiniLM-L6-v2")]
    FastAPI -->|"Gmail OAuth + Fernet"| Gmail["Gmail API (Credential-Gated)"]
    FastAPI -->|"Coordinate Routing"| OSRM["OSRM / Google Routes"]
    FastAPI -->|"Device Pairing / MCP"| UCG["Local UCG Daemon (backend/daemon)"]
```

---

## 2. Frontend & Backend Architecture

- **Frontend (`frontend/`):** Next.js 16.4.6 + React 19 + TypeScript. Role workspaces:
  - Audience: `/dashboard/audience`, `/dashboard/audience/events/[id]` (includes `AutonomousJourneyPanel` and VenueView seat/GA selection).
  - Organiser: `/dashboard/organiser` (campaigns, events, pitches, ledger, **Civic Permissions** workspace from Task 27.1).
  - Stage Provider: `/dashboard/provider`, `/dashboard/provider/venueview` (venues, pitches, talent, bookings, **Autonomous Operations** workspace from Task 27.2, VenueView 3D editor).
  - Performer: `/dashboard/performer` (pitches, opportunities, applications, gigs, **Autonomous Operations** workspace from Task 27.3).
  - Command Centre: `/dashboard/command` (agentic tasks, approvals, Gmail OAuth & MIME attachments).
  - Settings: `SettingsModal.tsx` persists user IANA timezone preferences (Task 26.4).
  - Frontend cutover (Tasks 26.1–26.2) routes active business workflows through `/api/v3/*` using `stage_v3_auth_token`, while `frontend/src/services/api.ts` retains specific compatibility/legacy helper calls (`/api/events/stats`, `/api/venues/cache/stats`, `/api/auth/phone/*`, `/api/users/me/calendar.ics`, `/api/civic/intimation-letters*`, `/api/ucg/*`, `/api/help/*`, `/api/ai/*`, plus unused `getOAuthProviders` and `getSettlementFormulaAudit`).
- **Backend (`backend/app/`):** FastAPI application (`backend/app/main.py`) organized into:
  - **Routers (`routers/v3_*.py`):** PostgreSQL-backed v3 REST endpoints.
  - **Services (`services/pg_*.py`):** Domain orchestration, policy checks, timezone conversion (`timezone_service.py`), attachment validation (`attachment_validator.py`), travel routing (`travel_intelligence.py`), and submission channels (`civic_submission_channels.py`).
  - **Repositories (`repositories/*.py`):** Async SQLAlchemy Core / `text()` queries against PostgreSQL; repositories never commit/rollback on behalf of callers.
  - **Legacy SQLite Coexistence:** Legacy SQLite routers (`auth`, `users`, `venues`, `requests`, `events`, `causes`, `notifications`, `ai`, `events_stats`, `passes`, `reminders`, `settlements`, `ucg`, `help`, `talent`, `civic_documents`) remain mounted in `backend/app/main.py` for compatibility and non-v3 integrations (`ucg`, `help`, `ai`).

---

## 3. Data Persistence & Event-Driven Infrastructure

- **Authoritative Store:** PostgreSQL 16 with `pgvector` (`0001` through `0021_performer_ops`). See [Database Reference](STAGE_V3_DATABASE_REFERENCE.md).
- **Transactional Outbox (`outbox_events`):** Domain services persist outbox events inside the same PostgreSQL transaction as business mutations.
- **Kafka (`pg_outbox_publisher.py`, `pg_kafka_consumers.py`):** Optional (`KAFKA_ENABLED` in config); polls `outbox_events` and publishes to `stage.events` with consumer-group idempotency (`kafka_processed_events`, `dead_letters`).
- **Redis (`REDIS_URL`):** Optional caching layer; core workflows degrade cleanly when Redis or Kafka is disabled/unavailable.

---

## 4. Agentic AI, Journeys, UCG & External Integrations

- **Google ADK (`backend/app/agents/`):** `stage_orchestrator` delegates to 7 specialist agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, `stage_provider_ops`, `performer_ops`). Task 27.6 wired `communications`, `stage_provider_ops`, and `performer_ops` with PostgreSQL `FunctionTool`s via `ctx_provider` (failing closed without an authenticated `TrustedToolContext`). CrewAI is **not** implemented. See [Agent Architecture](STAGE_V3_AGENT_ARCHITECTURE.md).
- **Autonomous Journeys (`pg_journey_coordinator.py`):** Coordinates multi-step attendee/organiser workflows with approval hashes, replay protection, and `UNKNOWN_OUTCOME` handling (`0016`).
- **UCG & Local Daemon (`backend/app/ucg/`, `backend/daemon/`):** Supports paired macOS/Linux device actions (Apple Calendar, Reminders, Notes) via MCP/UCG gateway. External calendar writes depend on an active paired daemon and OS permissions.
- **Communications & Gmail (`pg_comms_engine.py`):** OAuth state CSRF protection (`communication_oauth_states`), Fernet token encryption, preflight validation (Task 25.7.2/25.7.4.2), owner-isolated MIME attachments (`0017`, OOXML/ZIP/PDF/image validation), sending locks, and `UNKNOWN_OUTCOME` recovery.
- **Travel & Timezone (`travel_intelligence.py`, `timezone_service.py`):** Coordinate-based OSRM / optional Google Routes calculation + Apple Maps URLs; user-configured IANA timezone with DST handling and UTC persistence. Free-text geocoding (Task 26.5) is **not** implemented.

---

## 5. Current Limitations

1. Payments, refunds, and financial settlements are simulated (`is_simulated = true`); no live payment gateway or bank payout is integrated.
2. Live Gmail dispatch requires OAuth client credentials and Fernet encryption key; otherwise operations fail closed (`MANUAL_ACTION_REQUIRED`).
3. CivicAssist RAG indexes 4 demonstration documents (`DOC-CIVIC-001` through `DOC-CIVIC-004`) in Python (`civic_assist/rag.py`), not external municipal databases.
4. Free-text address geocoding (Task 26.5) is not implemented, and OSRM public routing has no live traffic or transit support.
5. Live Gemini LLM orchestration requires `GEMINI_API_KEY` / `GOOGLE_API_KEY` (unconfigured by default); Task 27.6 verified deterministic ADK tool wiring rather than live Gemini `Runner` turns.
