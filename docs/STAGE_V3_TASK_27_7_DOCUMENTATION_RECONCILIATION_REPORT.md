# STAGE v3.0.0 — Task 27.7: Documentation Reconciliation & Accuracy Correction Report

**Date:** 2026-12-08  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Mode:** Documentation-only reconciliation (no application source, test, migration, configuration, or database modifications; no git commit/push/stage).

---

## 1. Executive Summary

Task 27.7 reinspected the STAGE v3.0.0 backend, frontend, Alembic migrations (`0001`–`0021_performer_ops`), agent wiring (including Task 27.6 changes), and configuration files, and reconciled the authoritative documentation suite against directly observed code evidence.

Key outcomes:
- Corrected all 6 route discrepancy groups and added missing mounted v3 endpoints in [docs/STAGE_V3_API_REFERENCE.md](STAGE_V3_API_REFERENCE.md).
- Documented the complete frontend non-v3/legacy API inventory from `frontend/src/services/api.ts` (noting `frontend/src/lib/api.ts` does not exist) and confirmed 0 non-existent `/api/...` routes are called by `frontend/src/`.
- Updated [docs/STAGE_V3_AGENT_ARCHITECTURE.md](STAGE_V3_AGENT_ARCHITECTURE.md) and [docs/STAGE_V3_MASTER_ARCHITECTURE.md](STAGE_V3_MASTER_ARCHITECTURE.md) to reflect Task 27.6 `ctx_provider` wiring on `communications`, `stage_provider_ops`, and `performer_ops`, while distinguishing ADK tool registration from deterministic execution and unexecuted live Gemini `Runner` turns.
- Standardised [docs/STAGE_V3_IMPLEMENTATION_STATUS.md](STAGE_V3_IMPLEMENTATION_STATUS.md) using the 6 required honest status classifications without overstating operational readiness.
- Fixed environment variable mismatches in [docs/STAGE_V3_OPERATIONS_RUNBOOK.md](STAGE_V3_OPERATIONS_RUNBOOK.md) (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`) and marked superseded Milestone 1 blueprints as historical without altering their historical claims.

---

## 2. Documents Inspected and Modified

### Authoritative Documents Inspected
- `README.md` (**Modified**)
- `docs/STAGE_V3_MASTER_ARCHITECTURE.md` (**Modified**)
- `docs/STAGE_V3_AGENT_ARCHITECTURE.md` (**Modified**)
- `docs/STAGE_V3_API_REFERENCE.md` (**Modified**)
- `docs/STAGE_V3_DATABASE_REFERENCE.md` (Inspected — accurate against `0001`–`0021_performer_ops`, unchanged)
- `docs/STAGE_V3_OPERATIONS_RUNBOOK.md` (**Modified**)
- `docs/STAGE_V3_SECURITY_AND_AUTONOMY.md` (Inspected — accurate, unchanged)
- `docs/STAGE_V3_EVENT_MODELS_AND_FINANCIAL_RULES.md` (Inspected — accurate, unchanged)
- `docs/STAGE_V3_IMPLEMENTATION_STATUS.md` (**Modified**)

### Historical / Superseded Documents Marked
- `docs/ARCHITECTURE.md` (Inspected — already marked historical)
- `docs/STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md` (**Modified** — added historical notice banner only)
- `docs/STAGE_V3_MILESTONE_1_ARCHITECTURE_BLUEPRINT.md` (**Modified** — added historical notice banner only)

### New Report Created
- `docs/STAGE_V3_TASK_27_7_DOCUMENTATION_RECONCILIATION_REPORT.md` (**Created**)

---

## 3. API Discrepancies Found and Corrections Made

Inspected `backend/app/main.py` and all `backend/app/routers/v3_*.py` files against `docs/STAGE_V3_API_REFERENCE.md`:

| Group | Previous Doc Claim | Verified Code Reality | Correction Applied |
|---|---|---|---|
| **1. Auth / Settings (`v3_auth.py`)** | `GET/PUT /settings` | `GET /api/v3/users/me/settings`, `PUT /api/v3/users/me/settings`; also `PUT /users/me/profile`, `POST /users/me/change-password`, `GET /users/me/reminders` | Updated exact paths and auth boundaries |
| **2. Discovery (`v3_discovery.py`)** | Listed `GET /performers` | Only `/events`, `/events/{event_id}`, `/venues`, `/venues/{venue_id}`, `/causes`, `/causes/{cause_id}` exist | Removed `/performers` and explicitly noted its absence; added detail `GET` routes |
| **3. Bookings & Passes (`v3_bookings.py`)** | `GET /bookings/my`, `GET /passes/my`, `POST /passes/verify` | `GET /api/v3/bookings`, `GET /api/v3/passes/my-passes`, `GET /api/v3/passes/my-passes/details`, `GET /api/v3/passes/verify/{token}` (**public, no auth**) | Corrected paths, methods, and public verify boundary; added `check-in`, `attendance`, `booking/{id}`, `audit/check-ins` |
| **4. Financial (`v3_financial.py`)** | `POST /contributions`, `GET /contributions/ledger`, `GET /settlements/my` | `POST /api/v3/causes/{cause_id}/contribute`, `GET /api/v3/contributions`, `GET /api/v3/causes/{cause_id}/contributions/summary`, `GET /api/v3/settlements` (`organiser`, `admin`), plus `calculate-preview`, `events/{id}/settlements`, `settlements/{id}/*` | Replaced non-existent paths with exact routes and role/ownership boundaries |
| **5. Journeys (`v3_journeys.py`)** | `POST /`, `POST /{id}/actions/{action_id}/approve\|execute` | `POST /prepare/{booking_id}`, `POST /{journey_id}/approve`, `POST /{journey_id}/retry`, `POST /{journey_id}/revoke`, `POST /{journey_id}/travel/refresh`, plus `GET ""`, `GET/PUT /policies/me`, `GET/PUT /origins/me`, `DELETE /origins/me/{origin_id}`, `GET /{journey_or_booking_id}` | Replaced non-existent routes with exact 12 lifecycle routes |
| **6. Gmail OAuth (`v3_agentic.py`)** | `POST /comms/gmail/oauth/start`, `/callback`; claimed all roles in `_require_agentic_operator` | `POST /api/v3/agentic/comms/oauth/gmail/start` and `/callback` (`get_pg_current_user`), while `_require_agentic_operator` is `organiser`/`admin` only | Corrected Gmail OAuth paths, role boundaries, and added missing `/schedules*` and `/comms*` routes |
| **Additional Routes** | Missing several detail/outbox/unpublish routes | `v3_events.py` `/outbox/*`, `unpublish`, `apply-standard-allocation`, `history`; `v3_causes.py` `history`; `v3_venues.py` `unpublish`; `v3_requests.py` `GET /{id}`; `v3_talent.py` detail/status routes; `v3_venueview.py` had no "outdoor explore" | Added missing routes and removed "outdoor explore" |

---

## 4. Frontend Legacy & Non-v3 API Inventory (`frontend/src/services/api.ts`)

`frontend/src/lib/api.ts` does not exist; the frontend API client is `frontend/src/services/api.ts`. Cross-checking all 167 `/api/` path patterns in `frontend/src/` against all 295 routes across `backend/app/routers/*.py` found **0 non-existent routes**.

| Endpoint Group | Called by Frontend? | Serving Router | Backing Mechanism | Classification & v3 Status |
|---|---|---|---|---|
| `/api/events/stats` | Yes (`SettingsModal.tsx`) | `events_stats.py` | SQLite (`get_db()`) + Kafka broker status | Retained legacy observability route; `v3_events.py` has `/outbox/stats` (no consumer stats equivalent) |
| `/api/venues/cache/stats` | Yes (`SettingsModal.tsx`) | `venues.py` (`deprecated=True`) | Redis (`venue_cache`) + in-memory fallback | Retained legacy route (`deprecated=True`); no v3 replacement |
| `/api/auth/oauth/providers` | No (defined in `api.ts` only) | `auth.py` | Env var check (`GOOGLE_CLIENT_ID`, `APPLE_SERVICE_ID`, `SMS_API_KEY`) | Retained compatibility endpoint; no v3 replacement |
| `/api/auth/phone/*` | Yes (`login/page.tsx`) | `auth.py` | Mock OTP (`123456`) + SQLite (`users`, `create_user_session`) | Retained legacy/compatibility auth endpoint; `v3_auth.py` handles email/password/demo-login |
| `/api/settlements/audit/formula-impact` | No (defined in `api.ts` only) | `settlements.py` (`deprecated=True`) | SQLite (`get_db()`) | Retained legacy route (`deprecated=True`); no v3 replacement |
| `/api/civic/intimation-letters*` | Yes (`OrganiserImpactFlowCopilot.tsx`; `GET /{id}` unused outside `api.ts`) | `civic_documents.py` | SQLite (`municipal_intimation_documents`) + CivicAssist RAG + optional Gemini | Current supported endpoint (SQLite-backed); newer PG workflow is `/api/v3/agentic/civic-cases*` |
| `/api/ucg/*` | Yes (`SettingsModal.tsx`; `/devices/{id}/capabilities` unused outside `api.ts`) | `ucg.py` | Hybrid: PG (SQLite fallback) for pairing/devices; WebSocket daemon for tools; SQLite for `/productivity/*` & `/audit` | Current supported endpoint; no v3 replacement |
| `/api/help/*` | Yes (`HelpFaqSection.tsx`) | `help.py` | Static in-memory curated FAQs (no LLM) | Current supported endpoint; no v3 replacement |
| `/api/ai/*` | Yes (`PerformerAiCopilot.tsx`, `UnifiedAiAssistant.tsx`; `performance-metrics` unused outside `api.ts`) | `ai.py` | Google ADK `Runner` (`InMemorySessionService`), Gemini, MCP + fallbacks | Current supported conversational AI endpoint (`/api/v3/agentic/*` is separate PG task orchestration) |
| `/api/users/me/calendar.ics` *(additional)* | Yes (`SettingsModal.tsx`, `AudienceAiConcierge.tsx`) | `users.py` | SQLite (`get_db()`) generating RFC 5545 `.ics` | Retained legacy/compatibility endpoint; no v3 replacement |

---

## 5. Task 27.6 Agent-Wiring Verification Findings

Verified directly in source (`backend/app/agents/`) and `backend/test_postgres_task27_6_adk_tool_wiring.py`:
- **Three Task 27.6 specialists wired:**
  - `communications` (`communications/agent.py`): 3 PostgreSQL `FunctionTool`s (`get_communications_adk_tools(ctx_provider=...)`).
  - `stage_provider_ops` (`provider_ops/agent.py`): 8 PostgreSQL `FunctionTool`s (`get_provider_ops_adk_tools(ctx_provider=...)`).
  - `performer_ops` (`performer_ops/agent.py`): 6 PostgreSQL `FunctionTool`s (`get_performer_ops_adk_tools(ctx_provider=...)`).
- **Context propagation & fail-closed default:** `create_stage_orchestrator(..., ctx_provider=...)` propagates `ctx_provider` to all three; `PostgresAgenticOrchestrator._plan_with_adk_orchestrator(...)` passes `ctx_provider=_task_ctx_provider`. Omitting `ctx_provider` defaults to `_unauthenticated_ctx_provider()`, raising `PermissionError` on tool invocation.
- **Security boundaries preserved:** `TrustedToolContext` is never exposed to LLM arguments; `pg_tools_base.py` enforces `required_permissions` and `require_confirmation=spec.metadata.requires_approval`, and Task 27.6 tests verified cross-user `403`/rejection, role enforcement, and approval-gated draft/submission behaviour on disposable PostgreSQL 16.
- **Nuances documented:**
  1. `stage_match`, `civic_assist`, `impact_flow`, and `local_operator` remain wired to their original `tools.py` / `mcp_toolset` / `rag.py` tools rather than their `pg_tools.py` `SpecialistToolSpec`s.
  2. `pg_agentic_orchestrator.py:75` `_ALLOWED_AGENTS` lists `stage_orchestrator`, `stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, omitting `stage_provider_ops` and `performer_ops` even though the planner prompt includes them.
  3. Live Gemini `Runner` LLM turns were not executed in Task 27.6.

---

## 6. Implementation-Status Corrections

Reclassified all subsystems in `docs/STAGE_V3_IMPLEMENTATION_STATUS.md` using the 6 required categories (`Implemented and locally tested`, `Implemented, external configuration required`, `Simulated`, `Partially implemented`, `Not implemented`, `Not independently verified`). Notably:
- Separated **Google ADK Tool Wiring & Deterministic Specialist Execution** (**Implemented and locally tested**) from **Gemini / ADK Live LLM Execution** (**Implemented, external configuration required**).
- Classified **Payment Gateways, Refunds, Payouts & Donations** as **Simulated** (`is_simulated = true`).
- Classified **Gmail OAuth & Delivery** and **Apple Calendar/Reminders/Notes & UCG** as **Implemented, external configuration required**, and corrected the documented env var names in `STAGE_V3_OPERATIONS_RUNBOOK.md` (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`).
- Classified **Free-Text Address Geocoding (Task 26.5)** and **CrewAI** as **Not implemented**.
- Explicitly marked persistent user DB (`stage_v3`) migration state (`0018`–`0021`) as **Not independently verified** in a docs-only audit.

---

## 7. Historical / Superseded Documentation Treatment

- Preserved `docs/ARCHITECTURE.md` (already marked historical) and added non-destructive `Historical / Superseded Notice` banners to `docs/STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md` and `docs/STAGE_V3_MILESTONE_1_ARCHITECTURE_BLUEPRINT.md` pointing readers to the current authoritative v3 architecture docs.
- Preserved all historical milestone/task reports (`STAGE_V3_TASK_10*`–`STAGE_V3_TASK_27_6*`) unmodified.

---

## 8. Link & Consistency Verification Results

- Verified all relative Markdown links across `README.md`, all 8 authoritative `STAGE_V3_*.md` docs in `docs/`, the 2 updated Milestone 1 blueprints, and this report (`docs/STAGE_V3_TASK_27_7_DOCUMENTATION_RECONCILIATION_REPORT.md`) — **0 broken links**.
- Verified cross-document consistency on Alembic head (`0021_performer_ops`), 7 specialists + `stage_orchestrator`, absence of CrewAI, simulated financial ledger, absence of Task 26.5 free-text geocoding, and exact env var names (`STAGE_TOKEN_ENCRYPTION_KEY`, `GOOGLE_OAUTH_CLIENT_*`, `GEMINI_API_KEY`).

---

## 9. Exact Verification Commands and Outputs

1. **Link Verification & Diff Hygiene (after final report write):**
   - Command: Python relative link checker across `README.md` + authoritative/historical docs + `git diff --check`
   - Output: `Checked 25 relative links across 12 files; broken=0` and `git diff --check` exited `0`.

---

## 10. Files Changed & Documentation-Only Confirmation

Only Markdown documentation files were modified or created in Task 27.7:
- `README.md` (modified)
- `docs/STAGE_V3_API_REFERENCE.md` (modified)
- `docs/STAGE_V3_AGENT_ARCHITECTURE.md` (modified)
- `docs/STAGE_V3_IMPLEMENTATION_STATUS.md` (modified)
- `docs/STAGE_V3_MASTER_ARCHITECTURE.md` (modified)
- `docs/STAGE_V3_OPERATIONS_RUNBOOK.md` (modified)
- `docs/STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md` (modified — historical banner only)
- `docs/STAGE_V3_MILESTONE_1_ARCHITECTURE_BLUEPRINT.md` (modified — historical banner only)
- `docs/STAGE_V3_TASK_27_7_DOCUMENTATION_RECONCILIATION_REPORT.md` (created)

All pre-existing uncommitted changes in Python, TypeScript, Alembic migrations, and tests were preserved untouched.

---

## 11. Remaining Unresolved Discrepancies and Implementation Gaps

| Gap / Discrepancy | Status | Evidence |
|---|---|---|
| Live Gemini `Runner` LLM execution | **Implemented, external configuration required** | `GEMINI_API_KEY` / `GOOGLE_API_KEY` absent in `backend/.env.example` (no `.env`); Task 27.6 did not run live Gemini turns (`pg_agentic_orchestrator.py`). |
| `_ALLOWED_AGENTS` planner allowlist vs prompt | **Partially implemented** | `pg_agentic_orchestrator.py:75` `_ALLOWED_AGENTS` omits `stage_provider_ops` and `performer_ops` even though the planner prompt includes them. |
| `pg_tools.py` specs on 4 earlier specialists | **Partially implemented** | `stage_match`, `civic_assist`, `impact_flow`, `local_operator` `LlmAgent`s use `tools.py`/`mcp_toolset`/`rag.py`; their `pg_tools.py` specs are not wired on `create_stage_orchestrator()`. |
| Gmail OAuth & live email delivery | **Implemented, external configuration required** | Requires `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `STAGE_TOKEN_ENCRYPTION_KEY` (`backend/app/config.py`). |
| Apple Calendar, Reminders, Notes (UCG) | **Implemented, external configuration required** | Requires paired local daemon (`backend/daemon/stage_daemon.py`) and macOS OS permissions. |
| Free-text address geocoding (Task 26.5) | **Not implemented** | `travel_intelligence.py` only validates numeric coordinates (`_is_valid_lat_lng`); no Nominatim/Google Geocoding client. |
| OSRM live traffic & transit routing | **Not implemented** | `travel_intelligence.py` uses coordinate-only OSRM (`https://router.project-osrm.org`) or optional Google Routes without transit/live traffic. |
| Live payment gateway, refunds, payouts | **Simulated** | `pg_booking_workflow.py`, `pg_provider_ops_service.py`, `pg_performer_ops_service.py` emit simulated ledger records (`is_simulated = true`). |
| External civic portal & government API submissions | **Implemented, external configuration required / Partially implemented** | `civic_submission_channels.py` halts at `MANUAL_ACTION_REQUIRED` / `official_api_not_configured` for CAPTCHA/OTP/payment/login or unconfigured APIs. |
| CivicAssist RAG corpus scope | **Implemented and locally tested** | 4 sample JSON files (`DOC-CIVIC-001`–`DOC-CIVIC-004`) in `backend/data/civic_guidelines/`, not live municipal databases. |
| Legacy SQLite & compatibility endpoints | **Partially implemented** | `init_db()` and legacy routers (`/api/events/stats`, `/api/venues/cache/stats`, `/api/auth/phone/*`, `/api/users/me/calendar.ics`, `/api/civic/intimation-letters*`, `/api/ucg/*`, `/api/help/*`, `/api/ai/*`) remain mounted alongside `/api/v3/*`. |
| Redis & Apache Kafka runtime infra | **Partially implemented** | Optional (`redis_required=False`, `kafka_required=False`); core workflows degrade gracefully without them. |
| Persistent user `stage_v3` DB migration state (`0018`–`0021`) | **Not independently verified** | Verified on disposable PostgreSQL 16 DBs in Tasks 27.1–27.6; persistent user DB was not queried in this docs-only task. |
| CrewAI integration | **Not implemented** | Absent from `backend/app/` and `backend/requirements.txt`. |

---

## 12. Final Acceptance Verdict

**ACCEPTED (Documentation-Only Reconciliation Complete).** All authoritative STAGE v3.0.0 documentation, API routes, frontend non-v3 inventory, Task 27.6 ADK specialist tool wiring, implementation status classifications, historical banners, and relative links are aligned with the verified codebase without modifying any non-documentation files or staging/committing changes.
