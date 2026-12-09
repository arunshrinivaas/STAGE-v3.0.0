# STAGE v3.0.0 — Task 27.5: Independent Documentation Accuracy Verification Report

**Mode:** Read-Only Verification (no source code, documentation, migrations, tests, configuration, or databases modified).

---

## 1. Verification Methodology

Inspected the 10 authoritative documents produced/updated in Task 27.4 and cross-checked every architectural, API, database, financial, integration, and frontend claim directly against:
- `backend/app/main.py`, `backend/app/config.py`, `backend/.env.example`
- `backend/app/routers/v3_*.py`
- `backend/app/agents/orchestrator.py`, `backend/app/agents/*/agent.py`, `backend/app/agents/*/pg_tools.py`, `backend/app/agents/civic_assist/rag.py`
- `backend/alembic/versions/*.py` (`0001`–`0021_performer_ops`)
- `backend/app/services/financial_settlement.py`, `pg_booking_workflow.py`, `pg_provider_ops_service.py`, `pg_performer_ops_service.py`, `travel_intelligence.py`, `pg_comms_engine.py`, `attachment_validator.py`
- `frontend/src/services/api.ts`, `frontend/src/app/dashboard/*`

---

## 2. Documents Inspected

1. `README.md`
2. `docs/STAGE_V3_MASTER_ARCHITECTURE.md`
3. `docs/STAGE_V3_AGENT_ARCHITECTURE.md`
4. `docs/STAGE_V3_API_REFERENCE.md`
5. `docs/STAGE_V3_DATABASE_REFERENCE.md`
6. `docs/STAGE_V3_OPERATIONS_RUNBOOK.md`
7. `docs/STAGE_V3_SECURITY_AND_AUTONOMY.md`
8. `docs/STAGE_V3_EVENT_MODELS_AND_FINANCIAL_RULES.md`
9. `docs/STAGE_V3_IMPLEMENTATION_STATUS.md`
10. `docs/STAGE_V3_TASK_27_4_DOCUMENTATION_RECONCILIATION_REPORT.md`

---

## 3. Agent Registration Findings

- **Confirmed:** `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`) registers all 7 sub-agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, `stage_provider_ops`, `performer_ops`), and CrewAI is absent (`NO_CREWAI`).
- **HIGH Discrepancy:** In `backend/app/agents/provider_ops/agent.py:47`, `backend/app/agents/performer_ops/agent.py:42`, and `backend/app/agents/communications/agent.py:34`, the ADK `LlmAgent` constructors pass `tools=[]`. While `PROVIDER_OPS_PG_TOOLS`, `PERFORMER_OPS_PG_TOOLS`, and `get_*_adk_tools(ctx_provider=...)` exist and are unit-tested with `TrustedToolContext`, `create_stage_orchestrator()` does not pass a `ctx_provider` to bind those PostgreSQL tools onto the `LlmAgent` instances directly. `STAGE_V3_AGENT_ARCHITECTURE.md` implies live ADK tool delegation without noting this `tools=[]` binding gap.

---

## 4. API Accuracy Findings (`docs/STAGE_V3_API_REFERENCE.md`)

All `/api/v3/provider-ops/*`, `/api/v3/performer-ops/*`, `/api/v3/venues/*`, `/api/v3/events/*`, `/api/v3/causes/*`, `/api/v3/requests/*`, `/api/v3/reminders/*`, `/api/v3/notifications/*`, and `/api/v3/agentic/civic-*` routes match `backend/app/main.py` and router files. However, **6 route mismatches** were found in `STAGE_V3_API_REFERENCE.md`:

| Documented in `STAGE_V3_API_REFERENCE.md` | Actual Route in Code | Source Reference |
|---|---|---|
| `GET/PUT /settings` | `GET /api/v3/users/me/settings`, `PUT /api/v3/users/me/settings` | `backend/app/routers/v3_auth.py:136,235` |
| `GET /performers` (under `v3_discovery.py`) | Not present in `v3_discovery.py` (only `/events`, `/venues`, `/causes`) | `backend/app/routers/v3_discovery.py:37-156` |
| `GET /bookings/my`, `GET /passes/my`, `POST /passes/verify` | `GET /api/v3/bookings`, `GET /api/v3/passes/my-passes`, `GET /api/v3/passes/verify/{token}` | `backend/app/routers/v3_bookings.py:57,123,263` |
| `GET /contributions/ledger`, `GET /settlements/my` | `GET /api/v3/contributions`, `GET /api/v3/settlements` | `backend/app/routers/v3_financial.py:89,132` |
| `POST /`, `POST /{id}/actions/{action_id}/approve\|execute` | `POST /prepare/{booking_id}`, `POST /{journey_id}/approve`, `POST /{journey_id}/retry`, `POST /{journey_id}/revoke`, `POST /{journey_id}/travel/refresh` | `backend/app/routers/v3_journeys.py:146-211` |
| `POST /comms/gmail/oauth/start` | `POST /api/v3/agentic/comms/oauth/gmail/start` | `backend/app/routers/v3_agentic.py:450` |

---

## 5. Database Migration Findings

- **Confirmed:** All 21 migrations (`0001` through `0021_performer_ops`) form a continuous chain in `backend/alembic/versions/` and were verified in Tasks 27.1–27.3 on disposable PostgreSQL 16 databases.
- **Unverifiable on User Live DB:** Whether migrations `0018`–`0021` have been applied to the user's live `stage_v3` database cannot be verified in a read-only audit without querying that database.

---

## 6. Financial Rule Findings

- **Confirmed:** `financial_settlement.py`, `pg_booking_workflow.py`, `pg_provider_ops_service.py`, and `pg_performer_ops_service.py` enforce Model 1 (`70%` cause / `15%` performer / `15%` venue), Model 2 (`0.00` artificial ticket revenue), and Model 3 (`100%` cause-only, separate from performer/venue earnings), with `Decimal` precision and `is_simulated = true`.

---

## 7. Integration Readiness Findings

- **Gmail:** OAuth CSRF state, Fernet preflight (`start_gmail_oauth`), OOXML attachment validation (`attachment_validator.py`), sending locks, and `UNKNOWN_OUTCOME` are implemented; live sending requires OAuth + Fernet credentials (**CONFIGURATION REQUIRED**).
- **UCG & macOS:** `backend/daemon/` and `backend/app/ucg/gateway.py` are implemented; live Calendar/Reminders/Notes require a paired daemon and OS permissions (**CONFIGURATION REQUIRED**).
- **Kafka & Redis:** `backend/app/main.py:72-77` starts `pg_outbox_publisher` and `pg_consumer_manager` when `settings.kafka_enabled` is true; Redis (`REDIS_URL`) is optional caching.
- **Travel:** `travel_intelligence.py` implements coordinate-based OSRM/Google Routes + Apple Maps URLs; Task 26.5 free-text geocoding is **NOT IMPLEMENTED**.
- **CivicAssist RAG:** `DOC-CIVIC-001`–`DOC-CIVIC-004` in Python/ChromaDB (`MiniLM-L6-v2`) with disclosed keyword fallback; 0 Markdown files ingested.

---

## 8. Frontend Consistency Findings

- **Confirmed:** `/dashboard/organiser` mounts `EventCivicPermissionsWorkspace`, `/dashboard/provider` mounts `ProviderOperationsWorkspace`, `/dashboard/performer` mounts `PerformerOperationsWorkspace`, `/dashboard/command` hosts approvals/comms, and `SettingsModal.tsx` persists user IANA timezones.
- **MEDIUM Discrepancy:** `README.md`, `STAGE_V3_MASTER_ARCHITECTURE.md`, and `STAGE_V3_API_REFERENCE.md` state that only `/api/ucg/*`, `/api/help/*`, and `/api/ai/*` remain on legacy `/api/*` paths in the frontend, whereas `frontend/src/services/api.ts` still retains methods calling `/api/events/stats` (line 394), `/api/venues/cache/stats` (line 410), `/api/auth/oauth/providers` (line 448), `/api/auth/phone/*` (lines 450–455), `/api/settlements/audit/formula-impact` (line 540), and `/api/civic/intimation-letters*` (lines 544–587).

---

## 9. Implementation Status Discrepancies (`docs/STAGE_V3_IMPLEMENTATION_STATUS.md`)

- **Google ADK Orchestrator & 7 Specialist Agents:** Listed as `IMPLEMENTED AND TESTED`; more accurately **PARTIALLY IMPLEMENTED** for live ADK `LlmAgent` tool-calling on `stage_provider_ops`, `performer_ops`, and `communications` (`tools=[]` in `agent.py`), while their deterministic `SpecialistToolSpec` handlers and v3 REST endpoints are **IMPLEMENTED AND TESTED**.

---

## 10. Documentation Accuracy Scorecard & Severity-Ranked Findings

| Documentation | Accuracy | Findings | Severity |
|---|---|---|---|
| `docs/STAGE_V3_API_REFERENCE.md` | Partial | 6 route path/method mismatches (`v3_auth`, `v3_discovery`, `v3_bookings`, `v3_financial`, `v3_journeys`, `v3_agentic` Gmail OAuth start) + omitted legacy `api.ts` endpoints | **HIGH** |
| `docs/STAGE_V3_AGENT_ARCHITECTURE.md` | Partial | Omits that `stage_provider_ops`, `performer_ops`, and `communications` `LlmAgent` constructors currently set `tools=[]` in `create_stage_orchestrator()` | **HIGH** |
| `docs/STAGE_V3_IMPLEMENTATION_STATUS.md` | Mostly Accurate | Should distinguish ADK `LlmAgent` `tools=[]` wiring from tested `SpecialistToolSpec` & REST handlers | **MEDIUM** |
| `docs/STAGE_V3_MASTER_ARCHITECTURE.md` | Mostly Accurate | Overstates complete removal of non-UCG/help/AI legacy paths in `api.ts` | **MEDIUM** |
| `README.md` | Accurate | Matches current v3 architecture; minor alignment with `api.ts` legacy stats/intimation methods | **LOW** |
| `docs/STAGE_V3_DATABASE_REFERENCE.md` | Accurate | Matches migrations `0001`–`0021_performer_ops` and constraints | **LOW** |
| `docs/STAGE_V3_OPERATIONS_RUNBOOK.md` | Accurate | Accurate env vars, migrations, test commands, and placeholders | **LOW** |
| `docs/STAGE_V3_SECURITY_AND_AUTONOMY.md` | Accurate | Accurately reflects ownership, Fernet preflight, OOXML validation, and approval gates | **LOW** |
| `docs/STAGE_V3_EVENT_MODELS_AND_FINANCIAL_RULES.md` | Accurate | Accurately reflects Model 1/2/3 splits and simulated ledger | **LOW** |
| `docs/STAGE_V3_TASK_27_4_DOCUMENTATION_RECONCILIATION_REPORT.md` | Accurate | Accurate inventory and RAG/geocoding audit | **LOW** |

---

## 11. Overall Documentation Accuracy Assessment

The Task 27.4 documentation baseline is **substantively accurate** on database migrations (`0001`–`0021_performer_ops`), financial rules (Model 1/2/3), security/autonomy boundaries, RAG sources, and Task 26.5 non-implementation, with **2 HIGH** and **2 MEDIUM** precision gaps in `STAGE_V3_API_REFERENCE.md`, `STAGE_V3_AGENT_ARCHITECTURE.md`, `STAGE_V3_IMPLEMENTATION_STATUS.md`, and `STAGE_V3_MASTER_ARCHITECTURE.md`.

---

## 12. Recommended Corrections (For a Future Documentation Patch)

1. Update the 6 route paths in `docs/STAGE_V3_API_REFERENCE.md` to match `v3_auth.py`, `v3_discovery.py`, `v3_bookings.py`, `v3_financial.py`, `v3_journeys.py`, and `v3_agentic.py` exactly.
2. Document in `docs/STAGE_V3_AGENT_ARCHITECTURE.md` and `docs/STAGE_V3_IMPLEMENTATION_STATUS.md` that `stage_provider_ops`, `performer_ops`, and `communications` `LlmAgent`s currently initialize with `tools=[]` in `create_stage_orchestrator()`, while deterministic execution runs via `SpecialistToolSpec` + v3 REST routes.
3. List the remaining legacy `api.ts` helper paths (`/api/events/stats`, `/api/venues/cache/stats`, `/api/auth/oauth/providers`, `/api/auth/phone/*`, `/api/settlements/audit/formula-impact`, `/api/civic/intimation-letters*`) in `docs/STAGE_V3_MASTER_ARCHITECTURE.md` / `STAGE_V3_API_REFERENCE.md`.

---

## 13. Verification Limitations

- Read-only static inspection only; no live runtime HTTP calls, live Gemini API calls, live Gmail OAuth exchanges, or live queries against the user's `stage_v3` database were executed in this task.
