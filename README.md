# STAGE v3.0.0 — Autonomous Agentic Cultural Platform

**Where talent meets purpose.**

STAGE is a full-stack cultural operations and fundraising platform connecting **audiences**, **performers**, **venue providers (stage hosts)**, **social-impact organisers**, and **administrators** through a PostgreSQL-backed FastAPI backend, a Next.js 16 + React 19 frontend, and a Google ADK multi-agent system.

---

## Main Participants & Roles

| Role | Primary Workspace | Core Capabilities |
|---|---|---|
| **Audience** | `/dashboard/audience`, `/dashboard/audience/events/[id]` | Event discovery, VenueView seat/GA selection, pass booking & cancellation, Autonomous Journey coordination |
| **Organiser** | `/dashboard/organiser` | Campaign & event lifecycle, pitch review, Model 1/2/3 ledger, Civic Permissions Lifecycle (Task 27.1) |
| **Stage Provider** | `/dashboard/provider`, `/dashboard/provider/venueview` | Venue management, VenueView 3D layouts, Autonomous Stage Provider Operations (Task 27.2) |
| **Performer** | `/dashboard/performer` | Pitches, Model 2 applications, Autonomous Performer Operations (Task 27.3) |
| **Admin / Operator** | `/dashboard/command` | Agentic Command Centre, Gmail OAuth & outbox approvals, journey orchestration |

---

## Three Event Models

1. **Model 1 (`model_1_commercial`) — Paid Ticketed Fundraising:** Paid passes (`paid_pass`) with deterministic **70% Cause / 15% Performer / 15% Venue Provider** allocation on net distributable revenue.
2. **Model 2 (`model_2_open_talent`) — Open Talent Showcase:** Organiser/provider-published calls (`free_rsvp` or `open_walkin`) with performer applications and zero artificial ticket revenue.
3. **Model 3 (`model_3_cause_driven`) — Community & Voluntary Cause:** Free admission (`free_rsvp` / `open_walkin`) with voluntary donations allocated **100% to the cause** (separate from performer and venue revenue).

*(Note: All ticket payments, refunds, and financial settlements in the current build use deterministic simulated ledger accounting — no live payment gateway or bank transfers are executed.)*

---

## Core Technical & AI Architecture

- **Frontend:** Next.js 16.4.6, React 19, TypeScript, Three.js (VenueView 3D), routing active business workflows to PostgreSQL `/api/v3/*` endpoints (Tasks 26.1–26.2) while retaining compatibility calls (`/api/ucg/*`, `/api/help/*`, `/api/ai/*`, `/api/civic/intimation-letters*`, `/api/events/stats`, `/api/venues/cache/stats`, `/api/auth/phone/*`, `/api/users/me/calendar.ics`).
- **Backend:** FastAPI async backend with **PostgreSQL 16 + pgvector** (`asyncpg` + SQLAlchemy + Alembic migrations `0001` through `0021_performer_ops`) as the authoritative business data store. Legacy SQLite routers remain mounted for compatibility and UCG/local-daemon workflows.
- **Multi-Agent AI (Google ADK + Gemini):** `stage_orchestrator` coordinates 7 specialist agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, `stage_provider_ops`, `performer_ops`) with deterministic backend service boundaries, Task 27.6 `ctx_provider` PostgreSQL `FunctionTool` wiring on `communications`/`stage_provider_ops`/`performer_ops`, explicit human approvals, and deterministic fallback when Gemini credentials are unavailable. CrewAI is **not** implemented.
- **Autonomous Journeys & UCG:** Cross-application journey coordinator with approval-gated actions, OSRM coordinate-based routing, Apple Maps URLs, user-configured IANA timezones, and a local macOS/Linux UCG daemon (`backend/daemon/`).
- **Event-Driven Infrastructure:** Transactional outbox (`outbox_events`) with optional Apache Kafka publishing/consumption and Redis caching.

---

## Prerequisites & Local Setup

- **Python:** 3.12+ (`backend/.venv`)
- **Node.js:** 20+ (`frontend/`)
- **PostgreSQL:** 16+ with `pgvector` extension
- **Optional Infrastructure:** Redis (caching), Apache Kafka (outbox streaming), Google Gemini API key (live ADK LLM mode), Gmail OAuth + Fernet key (live Gmail dispatch), UCG local daemon (macOS Calendar/Reminders/Notes).

See [Operations Runbook](docs/STAGE_V3_OPERATIONS_RUNBOOK.md) for full environment setup, migrations, startup commands, and test execution.

---

## Authoritative Documentation Index

- [Master Architecture](docs/STAGE_V3_MASTER_ARCHITECTURE.md)
- [Agentic AI Architecture](docs/STAGE_V3_AGENT_ARCHITECTURE.md)
- [API Reference (v3)](docs/STAGE_V3_API_REFERENCE.md)
- [Database Reference](docs/STAGE_V3_DATABASE_REFERENCE.md)
- [Operations Runbook](docs/STAGE_V3_OPERATIONS_RUNBOOK.md)
- [Security & Autonomy](docs/STAGE_V3_SECURITY_AND_AUTONOMY.md)
- [Event Models & Financial Rules](docs/STAGE_V3_EVENT_MODELS_AND_FINANCIAL_RULES.md)
- [Implementation Status Matrix](docs/STAGE_V3_IMPLEMENTATION_STATUS.md)
- [ADK Specialist Tool Wiring Report (Task 27.6)](docs/STAGE_V3_TASK_27_6_ADK_SPECIALIST_TOOL_WIRING_REPORT.md)
- [Documentation Reconciliation Report (Task 27.7)](docs/STAGE_V3_TASK_27_7_DOCUMENTATION_RECONCILIATION_REPORT.md)

---

## Known Limitations

- **Simulated Payments:** Ticket payments, refunds, and financial settlements are simulated ledger records (`is_simulated = true`); no live payment gateway or bank payout integration exists.
- **External Credentials Required:** Live Gemini LLM execution, Gmail OAuth delivery, and macOS UCG Calendar/Reminders/Notes require explicit credentials/device pairing; without them, STAGE fails closed (`MANUAL_ACTION_REQUIRED`) or uses deterministic fallbacks.
- **Travel Geocoding:** Coordinate-based OSRM routing is implemented (no live traffic or transit support); free-text address geocoding (Task 26.5) is **not** implemented.
- **Legacy SQLite Coexistence:** Legacy SQLite routers remain mounted in `backend/app/main.py` alongside `/api/v3/*` during compatibility retention.
