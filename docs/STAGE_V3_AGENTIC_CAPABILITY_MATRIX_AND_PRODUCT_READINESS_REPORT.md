# STAGE v3.0.0 — Agentic Capability Matrix and Product Readiness Assessment

**Assessment Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Assessment Scope:** Strictly read-only audit of agents, tools, orchestration paths, frontend-to-backend access, infrastructure integrations, 14 end-to-end user journeys, credential/consent gates, and carried-forward security findings from [STAGE_V3_TASK_27_12_7_INDEPENDENT_SECURITY_CLOSURE_AUDIT_REPORT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_27_12_7_INDEPENDENT_SECURITY_CLOSURE_AUDIT_REPORT.md).

---

## 1. Executive Summary

STAGE v3.0.0 implements a substantial multi-agent architecture backed by **8 Google ADK `LlmAgent` definitions** (`stage_orchestrator` + 7 specialist sub-agents), **38 PostgreSQL `SpecialistToolSpec` tools**, **10 legacy/orchestrator inline tools** (`_LEGACY_ORCHESTRATOR_TOOLS`), **2 MCP servers** (`venue_server.py` and `device_bridge.py`), and a **PostgreSQL-backed persistent orchestrator** (`AgenticOrchestratorService` + `PgAgenticWorker`) with policy gating, single-step approvals, and transactional outbox publishing.

However, **runtime readiness diverges sharply from code completeness**:

1. **Dual Orchestration Split:**
   - **Conversational Assistant (`POST /api/ai/command`)** uses `StageAgentService` (`backend/app/services/agent_service.py`), which instantiates `create_stage_orchestrator(..., ctx_provider=None)`. In deterministic fallback mode (`GEMINI_API_KEY` absent), it only routes to **4 legacy specialists** (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`) using SQLite/UCG tools. In live ADK mode, any `pg_*` tool call on a specialist other than MCP-backed `stage_match` hits `_unauthenticated_ctx_provider()` and raises `PermissionError`.
   - **Persistent Task Orchestrator (`POST /api/v3/agentic/tasks`)** uses `AgenticOrchestratorService` (`backend/app/services/pg_agentic_orchestrator.py`), which enforces role allowlists, policy checks, and `TrustedToolContext` across all 7 specialists. However, its deterministic fallback planner (`_decompose_objective`) never emits `stage_provider_ops` or `performer_ops` steps (those require live Gemini ADK planning or explicit step creation), and `PLANNING_SAFE_READ_ONLY_TOOLS` contains **3 phantom tool names** (`pg_classify_venue_type`, `pg_get_event_impact_summary`, `pg_list_local_productivity_adapters`) not present in any `*_PG_TOOLS` registry.
2. **External Credentials & Runtime Gaps:**
   - `.env` is absent in `backend/` (`.env.example` holds placeholders for `GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, and `STAGE_TOKEN_ENCRYPTION_KEY`).
   - Live Gemini ADK turns, live Gmail OAuth sends/syncs, live municipal civic portals, and live macOS UCG daemon sessions are **not verified at runtime**.
   - All Model 1/2/3 financial settlements and donations are **simulated** (`is_simulated=True`, `SIM-TXN-*`, `SIM-DON-*`), and free-text address geocoding is **not implemented**.
3. **Carried-Forward Security Blockers (Task 27.12.7 Verdict: FAIL):**
   - While `F-CRIT-01` and `F-HIGH-04` are **VERIFIED REMEDIATED**, **5 findings remain PARTIALLY REMEDIATED** (`F-HIGH-01`, `F-HIGH-02`, `F-HIGH-03`, `F-HIGH-05`, `F-HIGH-06`), blocking production readiness for worker lease fencing, approval enforcement on provisional holds/civic manual-action paths/autonomy flags, UCG idempotency/token consumption, device bridge text sanitization, and VenueView NULL-organiser/draft-opportunity isolation.

---

## 2. Complete Agent Inventory

STAGE contains **8 Google ADK `LlmAgent`s**, **2 MCP servers**, and **2 deterministic non-ADK coordinators/helpers** (`JourneyCoordinator`, `HelpFaqService`).

| # | Agent / Component | Type & Source Entry Point | Purpose | Registered ADK Tools / Capabilities | Independent Invocation | Reachable via Main Orchestrator | Can Execute Mutations | Approval & Auth Requirements |
|---|---|---|---|---|---|---|---|---|
| 1 | **`stage_orchestrator`** | ADK `LlmAgent` (`backend/app/agents/orchestrator.py`: `create_stage_orchestrator`) | Root coordinator routing tasks to 7 specialist `sub_agents` | No direct ADK `tools`; `sub_agents=[stage_match, civic_assist, impact_flow, local_operator, communications, provider_ops, performer_ops]`. In `pg_agentic_orchestrator.py`, owns legacy `pg_schedule_reminders`, `pg_discover_performers_and_venues` | Yes (`StageAgentService`, `AgenticOrchestratorService`) | Root | No direct ADK mutations; in PG orchestrator `pg_schedule_reminders` writes `UserRemindersRepository` | `_SPECIALIST_ALLOWED_ROLES`: all roles; `reminder_scheduling` policy-gated |
| 2 | **`stage_match`** | ADK `LlmAgent` (`backend/app/agents/stage_match/agent.py`: `create_stage_match_agent`) | Searches venues/performers, scores compatibility, assesses suitability | Branch A (`mcp_toolset` + `ctx_provider is None`): `[mcp_toolset, calculate_match_score, get_performer_requests]`. Branch B: `STAGE_MATCH_PG_TOOLS` (6 read-only PG tools) | Yes (`create_stage_match_agent`, `StageAgentService` deterministic) | Yes (`_ALLOWED_AGENTS`, `sub_agents`) | **No** (all 6 PG tools & MCP tools are `read_only`) | `organiser`, `admin` (`pg_assess_venue_suitability` also `provider`); `requires_approval=False` |
| 3 | **`civic_assist`** | ADK `LlmAgent` (`backend/app/agents/civic_assist/agent.py`: `create_civic_assist_agent`) | Classifies venues, queries civic RAG (`DOC-CIVIC-001`–`004`), prepares checklists/docs, submits cases | `CIVIC_ASSIST_PG_TOOLS` (6 PG tools) + legacy `tools.py` / `rag.py` in `StageAgentService` deterministic mode | Yes (`create_civic_assist_agent`, `StageAgentService` deterministic) | Yes (`_ALLOWED_AGENTS`, `sub_agents`) | **Yes** (`pg_prepare_civic_checklist_and_case`, `pg_prepare_civic_application_document`, `pg_submit_civic_permission_case`) | `organiser`, `admin`; `pg_submit_civic_permission_case` has `requires_approval=True` (consumes `approval_id` in service) |
| 4 | **`impact_flow`** | ADK `LlmAgent` (`backend/app/agents/impact_flow/agent.py`: `create_impact_flow_agent`) | Searches verified causes, inspects financial configs, computes deterministic Model 1/2/3 splits, reads settlements | `IMPACT_FLOW_PG_TOOLS` (5 read-only PG tools) + legacy `tools.py` in `StageAgentService` deterministic mode | Yes (`create_impact_flow_agent`, `StageAgentService` deterministic) | Yes (`_ALLOWED_AGENTS`, `sub_agents`) | **No** (all 5 PG tools are `read_only`) | `organiser`, `admin` (`pg_get_authorized_settlements` also `provider`); ownership checked in service |
| 5 | **`local_operator`** | ADK `LlmAgent` (`backend/app/agents/local_operator/agent.py`: `create_local_operator_agent`) | Inspects UCG devices/adapters, proposes schedule plans / sync previews, checks schedule status | `LOCAL_OPERATOR_PG_TOOLS` (4 PG tools) + legacy `compact_tools` (`local_status`, `local_search`, `local_read`) in `StageAgentService` deterministic mode | Yes (`create_local_operator_agent`, `StageAgentService` deterministic) | Yes (`_ALLOWED_AGENTS`, `sub_agents`) | **Yes** (`pg_propose_schedule_or_sync_preview`; legacy `pg_sync_external_schedule` in `pg_agentic_orchestrator.py`) | `organiser`, `admin`; `pg_propose_schedule_or_sync_preview` has `requires_approval=True`; external sync requires paired UCG daemon + approval |
| 6 | **`communications`** | ADK `LlmAgent` (`backend/app/agents/communications/agent.py`: `create_communications_agent`) | Discovers verified contacts, prepares SHA-256-hashed email/civic drafts, checks draft status | `COMMUNICATIONS_PG_TOOLS` (3 PG tools); outbound send only via `pg_dispatch_approved_communications` in `pg_agentic_orchestrator.py` | Yes (`create_communications_agent`; **not** in `StageAgentService` deterministic mode) | Yes (`_ALLOWED_AGENTS`, `sub_agents`) | **Yes** (draft persistence + outbound Gmail send via PG orchestrator) | `organiser`, `admin`; `pg_prepare_message_draft` has `requires_approval=True`; dispatch requires `APPROVED` record + `content_hash` + Gmail OAuth |
| 7 | **`stage_provider_ops`** | ADK `LlmAgent` (`backend/app/agents/provider_ops/agent.py`: `create_provider_ops_agent`) | Venue operational profiles, availability/conflict checks, booking proposals, slot blocks, infra checklists, compliance, staff tasks, settlements | `PROVIDER_OPS_PG_TOOLS` (8 PG tools) | Yes (`create_provider_ops_agent`; **not** in `StageAgentService` deterministic mode) | Yes (`_ALLOWED_AGENTS`, `sub_agents`; **not** emitted by `_decompose_objective()` fallback) | **Yes** (booking proposals, slot blocks, checklists, staff tasks) | `provider`, `admin` (`pg_check_venue_availability` & `pg_prepare_venue_booking_proposal` also `organiser`); `pg_manage_venue_availability_block` has `requires_approval=True` |
| 8 | **`performer_ops`** | ADK `LlmAgent` (`backend/app/agents/performer_ops/agent.py`: `create_performer_ops_agent`) | Performer career profiles, deterministic opportunity discovery, Model 2 application prep/submission, calendar commitments, earnings | `PERFORMER_OPS_PG_TOOLS` (6 PG tools) | Yes (`create_performer_ops_agent`; **not** in `StageAgentService` deterministic mode) | Yes (`_ALLOWED_AGENTS`, `sub_agents`; **not** emitted by `_decompose_objective()` fallback) | **Yes** (match records, application drafts/submissions, calendar commitments) | `performer`, `admin` (cross-actor access requires `principal_delegations`); `pg_submit_performer_application` has `requires_approval=True` |
| 9 | **`stage-venue-server` (MCP)** | MCP Server (`backend/app/mcp_server/venue_server.py`) | Read-only stdio MCP server wrapping SQLite `stage_match/tools.py` | `search_stages`, `get_stage_details` | Yes (stdio subprocess) | Via `StageAgentService.initialize()` -> `stage_match` (`mcp_toolset`) | **No** | Read-only SQLite access; unused by `AgenticOrchestratorService` |
| 10 | **`device_bridge` (MCP)** | MCP Bridge (`backend/app/mcp_server/device_bridge.py`) | Loopback HTTP (`127.0.0.1:8765`) + stdio JSON-RPC bridge for local calendar/reminders/maps/pass sharing | `device_create_calendar_event`, `device_create_local_reminder`, `device_open_maps_navigation`, `device_share_pass` | Yes (standalone HTTP or `--stdio`) | No (standalone optional bridge) | **Yes** (local `.ics`, reminders, Apple Maps open, pass share) | `X-STAGE-Bridge-Token`, `X-STAGE-Device-Id`, `X-STAGE-User-Id`, single-use SHA-256 `consent_id`, `PrincipalDelegationRepository` |
| 11 | **`JourneyCoordinator`** *(non-ADK)* | Deterministic Service (`backend/app/services/pg_journey_coordinator.py`) | Post-booking autonomous journey prep (`calendar_agent`, `reminder_agent`, `notes_agent`, `maps_agent`, `comms_agent` action previews) | Deterministic 5-step journey synthesis, OSRM/Google Routes travel check, consolidated approval execution | Yes (`v3_journeys.py`, `PostgresBookingWorkflowService`) | No | **Yes** (journey records, UCG dispatch, Gmail confirmation) | Authenticated owner + consolidated approval (`POST /api/v3/journeys/{id}/approve`) |
| 12 | **`HelpFaqService`** *(non-ADK)* | Deterministic Service (`backend/app/services/help_faq_service.py`) | Grounded FAQ search & Q&A | Keyword/grounded FAQ lookup | Yes (`help.py`) | No | **No** | Public / All authenticated roles |

---

## 3. Agent Access and Navigation Matrix

| Role | Frontend Page / Component | Navigation Path | API Endpoint(s) Called | Backend Router & Service | Invokes Orchestrator vs Deterministic | Missing UI Integrations (Backend Exists, No UI) |
|---|---|---|---|---|---|---|
| **All Authenticated** | `UnifiedAiAssistant.tsx` (`DashboardShell.tsx`) | Any `/dashboard/*` route (floating assistant) | `POST /api/ai/command` | `ai.py` -> `StageAgentService` (`agent_service.py`) | **Google ADK Orchestrator** (`orchestrator.py`, live or deterministic fallback) | `POST /api/ai/command/stream`, `GET /api/ai/performance-metrics` (`api.ts` helper unused) |
| **Admin / Multi-Role / Demo** | `dashboard/command/page.tsx` (Tasks, Approvals, Policies) | `/dashboard/command` | `POST/GET /api/v3/agentic/tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/{pause,resume,cancel}`, `GET /approvals`, `POST /approvals/{id}/decision`, `GET /policies`, `PATCH /policies/{id}` | `v3_agentic.py` -> `AgenticOrchestratorService`, `PolicyEngineService` | **PG Agentic Orchestrator** (`pg_agentic_orchestrator.py` + `orchestrator.py`) for tasks/approvals; **Deterministic** for policies | `GET /tasks/{id}/steps`, `GET /tasks/{id}/activity`, `POST /policies`, **entire `/api/v3/agentic/delegations*` UI** (`POST/GET /delegations`, `/approve`, `/revoke`) |
| **Admin / Multi-Role / Demo** | `dashboard/command/page.tsx` (Schedules & Comms/Gmail) & `auth/gmail/callback/page.tsx` | `/dashboard/command`, `/auth/gmail/callback` | `GET /schedules`, `POST /schedule-items/{id}/sync`, `GET /comms`, `GET/DELETE /comms/accounts/{id}`, `POST /comms/oauth/gmail/{start,callback}`, `POST /comms/accounts/{id}/sync-inbox`, `POST /comms/messages`, `DELETE /comms/messages/{id}/attachments/{att_id}`, `POST /comms/messages/{id}/send` | `v3_agentic.py` -> `AutonomousSchedulingService`, `AutonomousCommsService` | **Deterministic Services** | `POST /schedules/{id}/recalculate`, `POST /schedule-items/{id}/cancel`, `GET /comms/accounts`, `POST /comms/threads/{id}/reply-inbound` |
| **Organiser / Admin** | `EventCivicPermissionsWorkspace.tsx` & `dashboard/command/page.tsx` | `/dashboard/organiser` (Civic tab), `/dashboard/command` | `GET /civic-authorities`, `GET/POST /civic-cases`, `POST /civic-cases/{id}/{documents,submit,reminders,correspondence}`, `GET /civic-cases/{id}/documents` | `v3_agentic.py` -> `CivicPermissionService`, `civic_authorities.py` | **Deterministic Service** (`CivicPermissionService`) | `POST /civic-cases/assess`, `GET /civic-cases/{id}`, `POST /civic-cases/{id}/transition` |
| **Organiser** | `OrganiserImpactFlowCopilot.tsx`, `dashboard/organiser/page.tsx`, `LedgerDetailsModal.tsx` | `/dashboard/organiser` | `POST /api/v3/settlements/calculate-preview`, `POST /api/v3/events/{id}/apply-standard-allocation`, `GET /api/v3/contributions`, `GET/POST /api/civic/intimation-letters{,/generate}`, `PUT/POST /api/civic/intimation-letters/{id}{,/status}` | `v3_financial.py`, `v3_events.py`, `civic_documents.py` (`municipal_letter_service.py`) | **Deterministic Services** (`generate` optionally calls `google.genai` directly if `useGemini=true`, not ADK) | `GET /api/v3/settlements*`, `GET /api/v3/events/{id}/settlements`, `POST /api/v3/settlements/{id}/{execute,transition}`, `GET /api/civic/intimation-letters/{id}` |
| **Performer** | `PerformerAiCopilot.tsx` | `/dashboard/performer` | `POST /api/ai/command` | `ai.py` -> `StageAgentService` | **Google ADK Orchestrator** | `POST /api/ai/command/stream` |
| **Performer** | `PerformerOperationsWorkspace.tsx` | `/dashboard/performer` | `GET/PUT /api/v3/performer-ops/profile`, `GET/POST /portfolio`, `POST /opportunities/discover`, `GET /applications`, `POST /applications/prepare`, `POST /applications/{id}/submit`, `GET /calendar`, `GET /earnings` | `v3_performer_ops.py` -> `PerformerOperationsService` | **Deterministic Service** | `GET /portfolio/{asset_id}`, `POST /applications/{id}/followup`, `POST /calendar`, `POST /calendar/{id}/cancel` |
| **Provider** | `ProviderAiDecisionSupport.tsx` | `/dashboard/provider` | *None (pure client-side heuristics over props)* | N/A | N/A (Client-side) | Not wired to `/api/ai/command` or `/api/v3/agentic/*` |
| **Provider** | `ProviderOperationsWorkspace.tsx` | `/dashboard/provider` | `GET/PUT /api/v3/provider-ops/venues/{id}/profile`, `GET /venues/{id}/availability`, `GET /booking-requests`, `POST /booking-requests/{id}/{confirm,cancel}`, `GET/POST /venues/{id}/compliance`, `GET/POST /venues/{id}/checklists`, `GET/POST /venues/{id}/staff-tasks`, `PATCH /staff-tasks/{id}/status`, `GET /venues/{id}/settlements` | `v3_provider_ops.py` -> `ProviderOperationsService` | **Deterministic Service** | `POST /venues/{id}/availability/recurring`, `POST /venues/{id}/availability/slots`, `POST /venues/{id}/availability/check`, `POST /venues/{id}/booking-requests`, `POST /booking-requests/{id}/reschedule`, `POST /compliance/{doc_id}/reminder` |
| **Audience** | `AudienceAiConcierge.tsx` | `/dashboard/audience` | `GET /api/users/me/calendar.ics` (export link only; recommendations are client-side) | `users.py` | **Deterministic** (Client-side + ICS) | Not wired to `/api/ai/command` |
| **Audience** | `AutonomousJourneyPanel.tsx`, `dashboard/audience/page.tsx`, `dashboard/audience/events/[id]/page.tsx`, `ReservationModal.tsx` | `/dashboard/audience`, `/dashboard/audience/events/[id]` | `GET /api/v3/journeys`, `GET/PUT /policies/me`, `GET/PUT /origins/me`, `GET /{id}`, `POST /prepare/{booking_id}`, `POST /{id}/{approve,retry,revoke,travel/refresh}` | `v3_journeys.py` -> `JourneyCoordinator` | **Deterministic Service** | `DELETE /api/v3/journeys/origins/me/{origin_id}` (`api.ts` helper unused) |
| **All Authenticated** | `SettingsModal.tsx` (UCG section) | Header Settings Modal | `GET/DELETE /api/ucg/devices{,/{id}}`, `POST /pair/request`, `POST /productivity/{preview,execute}`, `GET /audit` | `ucg.py` -> `ucg_gateway`, `booking_productivity.py` | **Deterministic Service** | `WS /api/ucg/ws`, `POST /pair/confirm`, `GET /devices/{id}/capabilities`, `GET/POST /tools/{status,search,read}`, `POST /bridge/pair/*`, `POST /bridge/consents*` |
| **Public / All** | `StageStoreContext.tsx` (`/` & dashboards) | `/`, `/dashboard/*` | `GET /api/v3/events`, `GET /api/v3/venues`, `GET /api/v3/causes` | `v3_discovery.py` -> `PostgresDiscoveryService` | **Deterministic Service** | `GET /api/v3/events/{id}`, `GET /api/v3/venues/{id}`, `GET /api/v3/causes/{id}` |
| **Public / All** | `HelpFaqSection.tsx`, `HelpCenterModal.tsx` | `/help`, Header Help Modal | `GET /api/help/faqs`, `POST /api/help/ask` | `help.py` -> `HelpFaqService` | **Deterministic Service** | None |

---

## 4. Agent Tool Inventory

### 4.1 PostgreSQL `SpecialistToolSpec` Tools (38 Tools Across 7 Specialists)

All 38 tools are registered in `_SPECIALIST_TOOL_REGISTRY` (`backend/app/services/pg_agentic_orchestrator.py`) and wrapped as ADK `FunctionTool`s by `build_adk_function_tools()` (`backend/app/agents/pg_tools_base.py`).

| Specialist | Tool Name | Kind | `requires_approval` | Allowed Roles (`required_permissions`) | In `PLANNING_SAFE_READ_ONLY_TOOLS` | Implementation Location |
|---|---|---|---|---|---|---|
| `stage_match` | `pg_search_venues` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/stage_match/pg_tools.py` |
| `stage_match` | `pg_get_venue_details` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/stage_match/pg_tools.py` |
| `stage_match` | `pg_search_performers` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/stage_match/pg_tools.py` |
| `stage_match` | `pg_get_performer_details` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/stage_match/pg_tools.py` |
| `stage_match` | `pg_score_venue_match` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/stage_match/pg_tools.py` |
| `stage_match` | `pg_assess_venue_suitability` | `read_only` | No | `provider`, `organiser`, `admin` | Yes | `backend/app/agents/stage_match/pg_tools.py` |
| `civic_assist` | `pg_search_civic_guidance` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/civic_assist/pg_tools.py` |
| `civic_assist` | `pg_list_civic_cases` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/civic_assist/pg_tools.py` |
| `civic_assist` | `pg_get_civic_case_status` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/civic_assist/pg_tools.py` |
| `civic_assist` | `pg_prepare_civic_checklist_and_case` | `proposed_action` | No | `organiser`, `admin` | No | `backend/app/agents/civic_assist/pg_tools.py` |
| `civic_assist` | `pg_prepare_civic_application_document` | `proposed_action` | No | `organiser`, `admin` | No | `backend/app/agents/civic_assist/pg_tools.py` |
| `civic_assist` | `pg_submit_civic_permission_case` | `proposed_action` | **Yes** (service-consumed) | `organiser`, `admin` | No | `backend/app/agents/civic_assist/pg_tools.py` |
| `impact_flow` | `pg_search_verified_causes` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/impact_flow/pg_tools.py` |
| `impact_flow` | `pg_get_cause_details` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/impact_flow/pg_tools.py` |
| `impact_flow` | `pg_inspect_event_financial_config` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/impact_flow/pg_tools.py` |
| `impact_flow` | `pg_calculate_proposed_allocation` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/impact_flow/pg_tools.py` |
| `impact_flow` | `pg_get_authorized_settlements` | `read_only` | No | `organiser`, `admin`, `provider` | **No** | `backend/app/agents/impact_flow/pg_tools.py` |
| `local_operator` | `pg_inspect_ucg_devices` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/local_operator/pg_tools.py` |
| `local_operator` | `pg_list_ucg_adapters` | `read_only` | No | `organiser`, `admin` | **No** *(phantom `pg_list_local_productivity_adapters` listed instead)* | `backend/app/agents/local_operator/pg_tools.py` |
| `local_operator` | `pg_propose_schedule_or_sync_preview` | `proposed_action` | **Yes** | `organiser`, `admin` | No | `backend/app/agents/local_operator/pg_tools.py` |
| `local_operator` | `pg_get_schedule_operation_status` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/local_operator/pg_tools.py` |
| `communications` | `pg_discover_verified_contacts` | `read_only` | No | `organiser`, `admin` | **No** | `backend/app/agents/communications/pg_tools.py` |
| `communications` | `pg_prepare_message_draft` | `proposed_action` | **Yes** | `organiser`, `admin` | No | `backend/app/agents/communications/pg_tools.py` |
| `communications` | `pg_get_message_draft_status` | `read_only` | No | `organiser`, `admin` | Yes | `backend/app/agents/communications/pg_tools.py` |
| `stage_provider_ops` | `pg_get_venue_operations_profile` | `read_only` | No | `provider`, `admin` | Yes | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_check_venue_availability` | `read_only` | No | `provider`, `organiser`, `admin` | Yes | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_prepare_venue_booking_proposal` | `proposed_action` | No | `provider`, `organiser`, `admin` | No | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_manage_venue_availability_block` | `proposed_action` | **Yes** (service-consumed) | `provider`, `admin` | No | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_prepare_venue_infrastructure_checklist` | `proposed_action` | No | `provider`, `admin` | No | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_track_venue_compliance` | `read_only` | No | `provider`, `admin` | **No** | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_create_venue_staff_task` | `proposed_action` | No | `provider`, `admin` | No | `backend/app/agents/provider_ops/pg_tools.py` |
| `stage_provider_ops` | `pg_get_venue_settlement_summary` | `read_only` | No | `provider`, `admin` | **No** | `backend/app/agents/provider_ops/pg_tools.py` |
| `performer_ops` | `pg_get_performer_operations_profile` | `read_only` | No | `performer`, `admin` | Yes | `backend/app/agents/performer_ops/pg_tools.py` |
| `performer_ops` | `pg_discover_performer_opportunities` | `proposed_action` | No | `performer`, `admin` | No | `backend/app/agents/performer_ops/pg_tools.py` |
| `performer_ops` | `pg_prepare_performer_application` | `proposed_action` | No | `performer`, `admin` | No | `backend/app/agents/performer_ops/pg_tools.py` |
| `performer_ops` | `pg_submit_performer_application` | `proposed_action` | **Yes** (service-consumed) | `performer`, `admin` | No | `backend/app/agents/performer_ops/pg_tools.py` |
| `performer_ops` | `pg_schedule_performer_commitment` | `proposed_action` | No | `performer`, `admin` | No | `backend/app/agents/performer_ops/pg_tools.py` |
| `performer_ops` | `pg_get_performer_earnings_summary` | `read_only` | No | `performer`, `admin` | Yes | `backend/app/agents/performer_ops/pg_tools.py` |

> **Registry Anomaly:** `PLANNING_SAFE_READ_ONLY_TOOLS` (`backend/app/agents/pg_tools_base.py:127-147`) includes 17 names, 3 of which do not exist in any `*_PG_TOOLS` registry: `pg_classify_venue_type`, `pg_get_event_impact_summary`, and `pg_list_local_productivity_adapters`.

### 4.2 Legacy Orchestrator Inline Tools (10 Tools in `pg_agentic_orchestrator.py`)

Used by `_decompose_objective()` deterministic fallback and `_execute_step_tool()` legacy branches:
1. `pg_discover_performers_and_venues` (`stage_match`)
2. `civic_research_and_checklist` (`civic_assist`)
3. `draft_outreach_and_submissions` (`civic_assist`)
4. `pg_evaluate_causes_and_allocation` (`impact_flow`)
5. `ucg_inspect_workspace` (`local_operator`)
6. `pg_build_and_sync_schedule` (`local_operator`)
7. `pg_sync_external_schedule` (`local_operator`, `external_calendar_write`)
8. `pg_prepare_communications_drafts` (`communications`)
9. `pg_dispatch_approved_communications` (`communications`, `external_email_send`)
10. `pg_schedule_reminders` (`stage_orchestrator`, `reminder_scheduling`)

### 4.3 MCP Server Tools

- **`venue_server.py` (`stage-venue-server`, stdio):** `search_stages`, `get_stage_details` (read-only SQLite).
- **`device_bridge.py` (`127.0.0.1:8765` HTTP & `--stdio`):** `device_create_calendar_event`, `device_create_local_reminder`, `device_open_maps_navigation`, `device_share_pass`.

---

## 5. Autonomous Operation Catalogue

| Operation | User Trigger | System / Agent Action | Tools & Integrations | Result Returned | Approval Required | Mode |
|---|---|---|---|---|---|---|
| **Objective Creation & Planning** | Submit objective in `/dashboard/command` (`POST /api/v3/agentic/tasks`) | Persists `AgenticObjective`/`AgenticTask`; plans via live ADK `planning_only=True` (if `GEMINI_API_KEY` set) or deterministic `_decompose_objective()` | `AgenticOrchestratorService`, `stage_orchestrator`, `PLANNING_SAFE_READ_ONLY_TOOLS` | Persisted task + ordered `AgenticStep` DAG | No (planning is read-only) | Autonomous (deterministic fallback without Gemini key) |
| **Specialist Delegation** | Automatic during task execution or cross-actor delegation (`POST /api/v3/agentic/delegations`) | Validates `_SPECIALIST_ALLOWED_ROLES` and `PrincipalDelegationRepository` scope before dispatching `execute_specialist_tool()` | `pg_agentic_orchestrator.py`, `pg_tools_base.py`, `pg_delegation_service.py` | Step output bound to `TrustedToolContext` | Yes for delegation grant & consequential tools | Autonomous with policy/delegation gates |
| **Worker Leases & Recovery** | Background `PgAgenticWorker` loop (`main.py:70`) + `pause`/`resume` endpoints | Claims tasks via `FOR UPDATE SKIP LOCKED`, renews leases, resumes interrupted tasks from last incomplete step | `PgAgenticWorker`, PostgreSQL `agentic_tasks` | Resumed/completed task state + `agentic_audit_logs` | No | Autonomous (**F-HIGH-01** lease renewal defect) |
| **Approval Creation & Decisions** | Automatic when `PolicyEngineService` or `requires_approval=True` triggers; user decides in `/dashboard/command` | Creates `AgenticApprovalRecord` (`AWAITING_APPROVAL`) bound to `payload_digest`; `decide_approval` validates ownership & resumes task | `PolicyEngineService`, `verify_persisted_approval` | Step transitions from `AWAITING_APPROVAL` to `APPROVED`/`REJECTED` | Yes (Human-in-the-loop) | Assisted (**F-HIGH-02** residual gaps) |
| **Autonomy Policies** | `PATCH /api/v3/agentic/policies/{id}` or `PUT /api/v3/journeys/policies/me` | Controls auto-execution vs approval thresholds per `action_category` or journey step | `PolicyEngineService`, `JourneyCoordinator` | Updated policy rules | Policy change itself is user-initiated | Configurable |
| **Communications (Gmail)** | Task step or `/dashboard/command` Comms tab | Discovers contacts, persists SHA-256-hashed draft in `AWAITING_APPROVAL`, dispatches via `GmailOAuthProvider` with `UNKNOWN_OUTCOME` reconciliation | `communications`, `AutonomousCommsService`, Gmail API v1 | Drafts, approval records, sent message IDs | **Yes** (`content_hash` + attachment digest bound) | Assisted / Credential-gated |
| **Civic Permissions** | `/dashboard/organiser` Civic tab or `civic_assist` step | Queries ChromaDB RAG (`DOC-CIVIC-001`–`004`), creates `civic_permission_cases`, drafts `municipal_intimation_documents`, submits via portal/email/API channel | `civic_assist`, `CivicPermissionService`, ChromaDB | Checklist, draft doc, case status (`MANUAL_ACTION_REQUIRED` if portal unconfigured) | **Yes** for `SUBMITTED` | Assisted (**F-HIGH-02** approval burn on manual fallback) |
| **Venue Operations** | `/dashboard/provider` or `stage_provider_ops` tool | Checks slot/buffer conflicts, creates booking proposals, blocks slots, tracks compliance/checklists/staff tasks, reads settlements | `stage_provider_ops`, `ProviderOperationsService` | Availability, proposals, checklists, tasks, settlement summaries | **Yes** for `pg_manage_venue_availability_block` (provisional holds bypass — **F-HIGH-02**) | Assisted |
| **Performer Operations** | `/dashboard/performer` or `performer_ops` tool | Scores Model 2 opportunities against commitments, prepares application workflows, submits `performer_talent_applications`, reads earnings | `performer_ops`, `PerformerOperationsService` | Match scores, draft workflows, submitted applications, earnings | **Yes** for `pg_submit_performer_application` (unless `auto_submit_predefined_model2=True`) | Assisted |
| **Scheduling & Reminders** | Task step or `/dashboard/command` Schedules tab | Synthesizes timezone-aware (`ZoneInfo`) schedules, persists internal reminders, optionally syncs Apple Calendar/Reminders via UCG | `local_operator`, `AutonomousSchedulingService`, `UserRemindersRepository` | Schedule items, internal reminders, external sync status | **Yes** for external calendar/reminders writes | Autonomous (internal) / Assisted (external UCG) |
| **Booking Productivity & Journeys** | Audience books an event (`PostgresBookingWorkflowService`) | Automatically creates 5-step `JourneyCoordinator` preview (`calendar`, `reminders`, `notes`, `maps`, `comms`) + OSRM travel check | `JourneyCoordinator`, `TravelIntelligenceService`, `ucg_gateway`, `AutonomousCommsService` | Journey status `AWAITING_APPROVAL` -> `COMPLETED` on user approval | **Yes** (consolidated journey approval; **F-HIGH-03** on `/api/ucg/productivity/execute`) | Autonomous prep / Approval-gated execution |

---

## 6. Infrastructure-to-Agent Mapping

| Infrastructure Component | Concrete Code Paths | Agents / Workflows Using It | Runtime Status | Dependencies / Notes |
|---|---|---|---|---|
| **Google ADK** | `backend/app/agents/orchestrator.py`, `agent_service.py`, `pg_agentic_orchestrator.py`, 7 specialist `agent.py` files | `stage_orchestrator` + all 7 specialists | **Active runtime** with deterministic fallback | `GEMINI_API_KEY` / `GOOGLE_API_KEY` absent in workspace; deterministic fallback active |
| **PostgreSQL 16 + `pgvector`** | `backend/app/postgres.py`, `config.py`, `pgvector_foundation.py`, `repositories/*`, `v3_*` routers | All v3 workflows, `PgAgenticWorker`, all 38 `pg_tools` | **Dual-mode optional** (`DATABASE_URL`); **`pgvector` unused at runtime** | SQLite (`database.py`) always initializes first; RAG uses ChromaDB rather than `pgvector` |
| **Redis** | `backend/app/services/venue_cache.py`, `readiness.py`, `routers/venues.py` | Legacy SQLite `StageMatch` (`search_stages`) & `venue_server.py` | **Optional / Fallback** (`REDIS_REQUIRED=false`) | Silently falls back to SQLite + in-memory counters if unreachable |
| **Apache Kafka** | `kafka_producer.py`, `kafka_consumers.py`, `pg_kafka_consumers.py`, `main.py` | Async domain event fan-out (`booking.*`, `event.*`, `agentic_*`, `settlement.*`) | **Active when `KAFKA_ENABLED=true`** / Degraded retry if broker offline | `KAFKA_REQUIRED=false`; no SASL/TLS configured |
| **Transactional Outbox** | `backend/app/repositories/outbox.py`, `pg_outbox_publisher.py`, `services/outbox.py` | `AgenticOrchestratorService`, `AutonomousCommsService`, `AutonomousSchedulingService`, domain services | **Active runtime** | Polled by `pg_outbox_publisher` (PG) and `outbox_publisher` (SQLite) |
| **ChromaDB / RAG** | `backend/app/agents/civic_assist/rag.py`, `backend/data/civic_guidelines/DOC-CIVIC-001..004` | `civic_assist` | **Active runtime** with keyword fallback | Offline `all-MiniLM-L6-v2` (`HF_HUB_OFFLINE=1`); requires pre-cached local model |
| **MCP** | `backend/app/mcp_server/venue_server.py`, `device_bridge.py`, `stage_match/agent.py` | `venue_server` -> `StageAgentService` (`stage_match`); `device_bridge` standalone | `venue_server` **active subprocess**; `device_bridge` **standalone optional** | `device_bridge` requires PG (or `STAGE_ALLOW_IN_MEMORY_BRIDGE=1`) + pairing + consent |
| **UCG** | `backend/app/ucg/gateway.py`, `security.py`, `pg_security.py`, `compact_tools.py`, `routers/ucg.py` | `local_operator`, `AutonomousSchedulingService`, `JourneyCoordinator`, `booking_productivity` | **Active runtime** | Requires paired & connected local daemon for device execution |
| **Local Device Daemon** | `backend/daemon/stage_daemon.py`, `security_sandbox.py`, `adapters/macos_*.py` | Outbound WebSocket to `/api/ucg/ws` | **Standalone client process** | macOS `osascript` + TCC Automation permissions required for Calendar/Reminders/Notes |
| **Gmail Integration** | `backend/app/services/pg_comms_engine.py`, `attachment_validator.py`, `routers/v3_agentic.py` | `communications`, `JourneyCoordinator` | **Credential-gated active service** | Requires `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, `ALLOWED_OAUTH_REDIRECT_URIS` |
| **Travel / OSRM / Geocoding** | `backend/app/services/travel_intelligence.py`, `daemon/adapters/macos_maps.py` | `JourneyCoordinator` | OSRM **active default**; Google Routes **optional**; Geocoding **NOT IMPLEMENTED** | Numeric `origin_lat`/`lng` & `dest_lat`/`lng` required (no address-to-coord geocoder) |

---

## 7. End-to-End User Journey Matrix

| # | User Journey | Primary UI & API Path | Backend / Agent Execution | Status Classification | Key Gaps & Security Notes |
|---|---|---|---|---|---|
| 1 | **Organiser creates and publishes an event** | `/dashboard/organiser` -> `POST /api/v3/events`, `/publish`, `POST /api/v3/venueview/events/{id}/associate-layout/{layout_id}` | `PostgresEventManagementService`, `pg_venueview_service.py` (Deterministic) | **IMPLEMENTED AND END-TO-END VERIFIED** *(with security caveat)* | **F-HIGH-06:** `associate_layout_and_initialize_inventory` allows any authenticated user when `ev.organiser_id is None`; `_require_event_viewer_access` omits `opportunity_status` draft/unpublished check. |
| 2 | **Organiser delegates event preparation to STAGE** | `/dashboard/command` -> `POST /api/v3/agentic/tasks` | `AgenticOrchestratorService` + `PgAgenticWorker` + `stage_orchestrator` | **PARTIALLY IMPLEMENTED** | Live Gemini ADK planning blocked by missing `GEMINI_API_KEY` (uses deterministic `_decompose_objective`); **F-HIGH-01** `exec_session` `NOW()` lease renewal fallback. |
| 3 | **Organiser coordinates civic permissions** | `/dashboard/organiser` & `/dashboard/command` -> `/api/v3/agentic/civic-cases/*` | `civic_assist`, `CivicPermissionService`, ChromaDB (`DOC-CIVIC-001`–`004`) | **PARTIALLY IMPLEMENTED** | Local assessment/drafting works; external portals fail closed (`MANUAL_ACTION_REQUIRED`); Gmail `official_email` unconfigured; **F-HIGH-02** approval consumed before `MANUAL_ACTION_REQUIRED` return. |
| 4 | **Organiser discovers and coordinates performers** | `/dashboard/organiser` -> `GET /api/v3/talent/*`, `POST /api/v3/opportunities/*`, `GET /api/v3/requests/*` | `PostgresTalentService`, `stage_match`, `communications` | **IMPLEMENTED AND END-TO-END VERIFIED** *(discovery/review)* / **BLOCKED BY CREDENTIALS OR CONSENT** *(Gmail outreach)* | Discovery, opportunity publishing, and application review work in PG; external email outreach requires Gmail OAuth. |
| 5 | **Performer discovers and applies for opportunities** | `/dashboard/performer` -> `/api/v3/performer-ops/*`, `POST /api/v3/opportunities/{id}/apply` | `performer_ops`, `PerformerOperationsService`, `PostgresTalentService` | **IMPLEMENTED AND END-TO-END VERIFIED** | **F-HIGH-02 note:** `auto_submit_predefined_model2` policy flag skips `verify_persisted_approval` when enabled. |
| 6 | **Venue provider manages availability and applications** | `/dashboard/provider` & `/dashboard/provider/venueview` -> `/api/v3/provider-ops/*`, `/api/v3/venueview/*` | `stage_provider_ops`, `ProviderOperationsService`, `pg_venueview_service.py` | **IMPLEMENTED AND END-TO-END VERIFIED** *(with security caveats)* | **F-HIGH-02:** `submit_booking_request(hold_provisional=True)` creates `PROVISIONAL_HOLD` without `approval_id`; `auto_confirm_routine_bookings` bypass. **F-HIGH-06:** NULL `organiser_id` layout association. |
| 7 | **Audience discovers and books events** | `/dashboard/audience` -> `GET /api/v3/events`, `POST /api/v3/venueview/events/{id}/holds`, `POST /api/v3/bookings` | `PostgresDiscoveryService`, `pg_venueview_holds.py`, `PostgresBookingWorkflowService` | **SIMULATED** *(payments)* / **IMPLEMENTED AND END-TO-END VERIFIED** *(pass issuance)* | Payments simulated (`SIM-TXN-*`). **F-HIGH-06:** `_require_event_viewer_access` does not check `opportunity_status` (`draft`/`unpublished`). |
| 8 | **Model 1 paid-pass workflow** | `/dashboard/organiser` (`model_1_commercial` 70/15/15) + `/dashboard/audience` checkout | `PostgresEventManagementService`, `PostgresBookingWorkflowService`, `PostgresFinancialWorkflowService`, `impact_flow` | **SIMULATED** | Deterministic `Decimal` 70/15/15 ledger, settlement & pass issuance work end-to-end in PG; payment/payout is simulated (`is_simulated=True`). |
| 9 | **Model 2 open-talent workflow** | `/dashboard/provider` / `/organiser` -> `/performer` -> `/audience` | `PostgresTalentService`, `PerformerOperationsService`, `PostgresBookingWorkflowService` | **IMPLEMENTED AND END-TO-END VERIFIED** | Full Model 2 lifecycle (opportunity -> application -> acceptance -> `₹0.00` free RSVP/pass) verified in PG. |
| 10 | **Model 3 voluntary-donation workflow** | `/dashboard/organiser` (`model_3_cause_driven`) + `/dashboard/audience` (`POST /api/v3/causes/{id}/contribute`) | `PostgresFinancialWorkflowService.make_voluntary_contribution`, `impact_flow` | **SIMULATED** | 100% cause-endowment ledger & `SIM-DON-*` settlement work in PG; real payment/payout is simulated. |
| 11 | **Booking confirmation triggers productivity coordination** | `/dashboard/audience` (`AutonomousJourneyPanel.tsx`) -> `/api/v3/journeys/*`, `/api/ucg/productivity/*` | `JourneyCoordinator`, `TravelIntelligenceService`, `ucg_gateway`, `AutonomousCommsService` | **PARTIALLY IMPLEMENTED** | Journey prep & OSRM travel work (numeric coords only; geocoding **NOT IMPLEMENTED**); live Calendar/Reminders/Notes & Gmail require daemon + OAuth. **F-HIGH-03** & **F-HIGH-05** apply. |
| 12 | **Agent prepares and sends approved communications** | `/dashboard/command` & `/auth/gmail/callback` -> `/api/v3/agentic/comms/*` | `communications`, `AutonomousCommsService`, `GmailOAuthProvider` | **BLOCKED BY CREDENTIALS OR CONSENT** *(live send)* / **IMPLEMENTED — RUNTIME NOT VERIFIED** *(drafts/approvals)* | Draft prep & SHA-256 `content_hash` approval work locally; live send/inbox sync blocked by missing Gmail OAuth env vars & user OAuth consent. |
| 13 | **Agent schedules and resumes autonomous work** | `/dashboard/command` -> `/api/v3/agentic/schedules*`, `/tasks/{id}/{pause,resume}` | `local_operator`, `AutonomousSchedulingService`, `PgAgenticWorker` | **PARTIALLY IMPLEMENTED** | Timezone-aware schedules, internal reminders & crash recovery work locally; external Calendar/Reminders sync needs UCG daemon; **F-HIGH-01** lease renewal defect. |
| 14 | **User reviews and approves consequential actions** | `/dashboard/command`, `/dashboard/audience`, `/provider`, `/performer` -> `/api/v3/agentic/approvals/*`, `/journeys/{id}/approve` | `AgenticOrchestratorService.decide_approval`, `PolicyEngineService`, `verify_persisted_approval` | **IMPLEMENTED AND END-TO-END VERIFIED** *(with security caveats)* | Single-step isolation & payload digest binding work; **F-HIGH-02** (provisional holds, civic manual-action burn, autonomy flags) & **F-HIGH-03** (`AND is_used = 0` missing). |

---

## 8. Credential and Consent Dependencies

| Integration | Required Env / Config | User Consent / OS Permission | Behavior When Missing |
|---|---|---|---|
| **Google Gemini / ADK** | `GEMINI_API_KEY` or `GOOGLE_API_KEY`, `STAGE_AI_MODEL` (default `gemini-2.5-flash`) | None | Falls back to deterministic `_decompose_objective()` / `_execute_deterministic_adk()` |
| **Gmail OAuth2 & Send** | `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY` (>=16 chars), `ALLOWED_OAUTH_REDIRECT_URIS` | Explicit user OAuth2 consent (`gmail.send`, `gmail.readonly`, `userinfo.email`) + per-message `AgenticApprovalRecord` (`content_hash`) | Fails closed (`HTTP 503` on OAuth start; `FAILED` / `PermissionError` on dispatch) |
| **PostgreSQL 16** | `DATABASE_URL` | None | App falls back to legacy SQLite; all `v3_*` PG routers & `PgAgenticWorker` disabled |
| **UCG Local Daemon** | Paired device token (`STAGE_DEVICE_TOKEN` / Keychain / `~/.stage/device_token`) | 6-digit pairing code + per-adapter permissions + **macOS TCC Automation permissions** (`osascript` for Calendar, Reminders, Notes) | `REQUIRES_PERMISSION` / `PermissionError`; non-macOS uses `UnsupportedProductivityAdapter` unless `--mock` |
| **MCP `device_bridge`** | `DATABASE_URL` (unless `STAGE_ALLOW_IN_MEMORY_BRIDGE=1`) | Pairing challenge + `X-STAGE-Bridge-Token` + single-use SHA-256 `consent_id` + `PrincipalDelegationRepository` for cross-principal | Fails closed (`401`/`403`) |
| **Travel / Google Routes** | `TRAVEL_ROUTING_PROVIDER=google_maps_routes` + `GOOGLE_MAPS_ROUTES_API_KEY` (optional; OSRM default needs no key) | `origin_lat`/`origin_lng` consent in `JourneyCoordinator` | OSRM default (`router.project-osrm.org`); returns `AWAITING_ORIGIN` / `UNAVAILABLE` if coords missing |
| **Kafka / Redis** | `KAFKA_BOOTSTRAP_SERVERS`, `REDIS_URL` | None | Optional (`KAFKA_REQUIRED=false`, `REDIS_REQUIRED=false`); degrades gracefully |
| **ChromaDB RAG** | Pre-cached `sentence-transformers/all-MiniLM-L6-v2` (`HF_HUB_OFFLINE=1`) | None | Falls back to `_retrieve_keyword_fallback` |

---

## 9. Security Limitations (Carried Forward from Task 27.12.7)

Per [STAGE_V3_TASK_27_12_7_INDEPENDENT_SECURITY_CLOSURE_AUDIT_REPORT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_27_12_7_INDEPENDENT_SECURITY_CLOSURE_AUDIT_REPORT.md), **Overall Verdict: FAIL** (`F-CRIT-01` and `F-HIGH-04` are **VERIFIED REMEDIATED**; the following 5 findings remain **PARTIALLY REMEDIATED** and block production sign-off):

1. **`F-HIGH-01` — Worker Lease Fencing (`pg_agentic_orchestrator.py:868-886`):**
   - If `hb_session` detects an expired lease (`renewed=False`), `_run_task_cycle_inner` falls back to `self.repo.renew_lease` on `exec_session`, where PostgreSQL `NOW()` (`transaction_timestamp()`) is frozen at transaction start, allowing an expired lease to be renewed.
   - *Affected Capabilities:* Autonomous task execution, worker crash recovery, multi-worker concurrency (Journeys 2, 13).
2. **`F-HIGH-02` — Approval Enforcement & Consumption (`pg_civic_permission_service.py`, `pg_provider_ops_service.py`, `pg_performer_ops_service.py`):**
   - `submit_permission_case` (`pg_civic_permission_service.py:753-795`) consumes `approval_id` inside `begin_nested()` *before* calling `provider.submit(req)`; if the channel returns `MANUAL_ACTION_REQUIRED`, the approval is burned despite no submission occurring.
   - `submit_booking_request(hold_provisional=True)` (`pg_provider_ops_service.py:295-307`) creates `PROVISIONAL_HOLD` slots without requiring `approval_id`.
   - `autonomy_policy_json` flags (`auto_confirm_routine_bookings`, `auto_submit_predefined_model2`) bypass `verify_persisted_approval` when enabled.
   - *Affected Capabilities:* Civic submission, venue provisional holds, performer/provider approval gates (Journeys 3, 5, 6, 14).
3. **`F-HIGH-03` — UCG Productivity Device Ownership & Token Consumption (`booking_productivity.py:292-312`, `ucg/security.py:340-401`):**
   - `execute_booking_productivity_sync` runs `check_idempotency_key` *before* verifying `device_id` ownership or `approval_token`, and `check_idempotency_key` queries `ucg_audit_ledger` without `user_id` (cross-user idempotency response disclosure).
   - SQLite vs PostgreSQL `user_devices` split-brain persists, and `verify_and_consume_approval_token` lacks `AND is_used = 0` in SQL `UPDATE`.
   - *Affected Capabilities:* UCG booking productivity execution (Journeys 11, 14).
4. **`F-HIGH-05` — Device Bridge Input Sanitization (`device_bridge.py`):**
   - Text fields are `_strip_crlf`-sanitized *after* consent digest verification, and `\x00`, `\u2028`, `\u2029` remain unstripped.
   - *Affected Capabilities:* `device_bridge` MCP tool calls (Journey 11).
5. **`F-HIGH-06` — VenueView NULL-Organiser & Draft-Opportunity Isolation (`pg_venueview_service.py:529-530`, `pg_venueview_holds.py:190-193`):**
   - `associate_layout_and_initialize_inventory` uses `ev.organiser_id and ev.organiser_id != current_user.id`, allowing any authenticated user to associate layouts/view inventory on legacy events where `organiser_id is None`.
   - `_require_event_viewer_access` checks `events.status` without checking `opportunity_status in ("draft", "unpublished")` in `event.description`.
   - *Affected Capabilities:* Event layout association and VenueView 3D seat/GA viewing (Journeys 1, 6, 7).

---

## 10. Missing UI Integrations

The following backend-implemented capabilities have **no frontend UI** (or only unused stubs in `api.ts`):

1. **Multi-Principal Delegation Management (`/api/v3/agentic/delegations*`):** No UI to create, list, approve, or revoke cross-user `PrincipalDelegation` records.
2. **ADK Wiring for `ProviderAiDecisionSupport.tsx` & `AudienceAiConcierge.tsx`:** Both components currently run pure client-side heuristics with zero calls to `/api/ai/command` or `/api/v3/agentic/*`.
3. **Agentic Task Step/Activity Inspection & Policy Creation:** `GET /tasks/{id}/steps`, `GET /tasks/{id}/activity`, and `POST /api/v3/agentic/policies` (create) have no UI.
4. **Streaming AI & Performance Metrics:** `POST /api/ai/command/stream` (SSE) and `GET /api/ai/performance-metrics` are not wired into the UI.
5. **Settlement Execution & Ledger Views:** `GET/POST /api/v3/settlements*` (list, detail, allocations, ledger, execute, transition) are largely unwired (`OrganiserImpactFlowCopilot.tsx` only uses `calculate-preview` and `apply-standard-allocation`).
6. **Civic Assessment & Transition Controls:** `POST /api/v3/agentic/civic-cases/assess`, `GET /civic-cases/{id}`, and `POST /civic-cases/{id}/transition` have no UI triggers.
7. **Performer & Provider Secondary Actions:**
   - Performer: `POST /applications/{id}/followup`, `POST /calendar`, `POST /calendar/{id}/cancel`, `GET /portfolio/{asset_id}`.
   - Provider: `POST /venues/{id}/availability/{recurring,slots,check}`, `POST /venues/{id}/booking-requests`, `POST /booking-requests/{id}/reschedule`, `POST /compliance/{doc_id}/reminder`.
8. **Schedule Recalculation & Cancellation:** `POST /schedules/{id}/recalculate`, `POST /schedule-items/{id}/cancel`.
9. **UCG Advanced & MCP Bridge Endpoints:** `POST /api/ucg/bridge/*`, `GET/POST /api/ucg/tools/*`, `GET /api/ucg/devices/{id}/capabilities`, `DELETE /api/v3/journeys/origins/me/{origin_id}`.

---

## 11. Prioritised Final Implementation Backlog

| Priority | Item | Category | Details |
|---|---|---|---|
| **P0** | Close `F-HIGH-01` through `F-HIGH-06` | Security | Fix `exec_session` `NOW()` lease renewal; fix `submit_permission_case` approval burn, `hold_provisional` approval gate, and autonomy flag bypasses; add `user_id` + `AND is_used = 0` + PG/SQLite device unification in UCG; sanitize `\x00`/`\u2028`/`\u2029` pre-consent in `device_bridge`; fix `organiser_id is None` and `opportunity_status` in VenueView. |
| **P0** | Fix `StageAgentService` `ctx_provider` & `PLANNING_SAFE_READ_ONLY_TOOLS` | Agent Wiring | Pass authenticated `ctx_provider` from `ai.py` into `StageAgentService` (or route `POST /api/ai/command` through `pg_agentic_orchestrator.py`), wire `communications`/`stage_provider_ops`/`performer_ops` into deterministic fallback, and replace the 3 phantom tool names in `PLANNING_SAFE_READ_ONLY_TOOLS`. |
| **P1** | Build Multi-Principal Delegation & Missing Ops UI | Frontend UI | Add `/dashboard/command` UI for `delegations*`, task steps/activity, policy creation, schedule recalculate/cancel, and settlement execution/ledger views. |
| **P1** | Wire `ProviderAiDecisionSupport` & `AudienceAiConcierge` to Backend AI | Frontend UI | Replace client-side heuristic stubs with `/api/ai/command` or `/api/v3/agentic/tasks` calls. |
| **P2** | Address Geocoding & Civic Portal Adapters | Integrations | Add a geocoding service (Nominatim/Google) for free-text venue/origin addresses and expand civic RAG beyond `DOC-CIVIC-001`–`004`. |
| **P2** | Live Runtime Verification Suite | QA / Ops | Execute non-mocked integration verification in staging with real `GEMINI_API_KEY`, Gmail OAuth test account, and macOS UCG daemon. |

---

## Concluding Product Readiness Summary

### 1. READY TO DEMONSTRATE (Locally with PostgreSQL)
- **Event Management & Discovery:** Organiser event creation/publishing/cancellation (`model_1_commercial`, `model_2_open_talent`, `model_3_cause_driven`) and Audience discovery (`/dashboard/organiser`, `/dashboard/audience`) — *avoiding legacy `organiser_id=None` VenueView events until `F-HIGH-06` is fixed*.
- **Model 2 Open-Talent End-to-End:** Opportunity creation, Performer Ops discovery/application prep/approval-gated submission (`/dashboard/performer`), acceptance, and `₹0.00` free RSVP/pass issuance.
- **Provider Operations Workspace:** Venue profile, availability/conflict checks, infrastructure checklists, compliance tracking, staff tasks, and VenueView 3D layouts (`/dashboard/provider`).
- **Deterministic Financial & Pass Workflows (Simulated):** Model 1 (70/15/15) and Model 3 (100% cause) ledger/settlement/HMAC-pass generation (`is_simulated=True`, `SIM-TXN-*`, `SIM-DON-*`).
- **Deterministic PG Agentic Orchestration & Approval Queue:** Task creation, deterministic DAG decomposition, single-step `AWAITING_APPROVAL` halting, approve/reject decisions, and task resume (`/dashboard/command`).

### 2. IMPLEMENTED BUT NOT READY
- **Live Google ADK Multi-Agent Planning & `StageAgentService`:** Implemented, but blocked on `GEMINI_API_KEY`; `StageAgentService` lacks `ctx_provider` for `pg_*` tools and its deterministic mode covers only 4 of 7 specialists; `PLANNING_SAFE_READ_ONLY_TOOLS` has 3 phantom names.
- **Civic Permissions (`civic_assist`):** Local ChromaDB RAG (`DOC-CIVIC-001`–`004`), case tracking, and draft docs work, but external portals fail closed at `MANUAL_ACTION_REQUIRED` and `F-HIGH-02` burns approvals on that path.
- **Autonomous Journeys, UCG & `device_bridge`:** 5-step journey prep and OSRM numeric-coord routing work, but live macOS Calendar/Reminders/Notes require a paired daemon + macOS TCC permissions, and `F-HIGH-03` / `F-HIGH-05` remain open.
- **Gmail Communications (`communications`):** Draft prep and SHA-256 `content_hash` binding work locally, but live sending/sync is blocked by missing OAuth env vars and user OAuth consent.
- **Worker Lease Fencing & Security-Gated Mutations:** Blocked from production sign-off by `F-HIGH-01`, `F-HIGH-02`, `F-HIGH-03`, `F-HIGH-05`, and `F-HIGH-06`.

### 3. NOT IMPLEMENTED
- **Live Payment Gateway / Real Money Payouts:** Deliberately simulated (`SIM-TXN-*`, `SIM-DON-*`); no Stripe/Razorpay/bank payout adapter exists.
- **Free-Text Address Geocoding:** No geocoding service exists; `TravelIntelligenceService` requires pre-populated numeric `origin_lat`/`lng` and `dest_lat`/`lng`.
- **Live Municipal Portal / Government API Integrations:** Only fail-closed stubs (`MANUAL_ACTION_REQUIRED` / `official_api_not_configured`) exist.
- **`pgvector` Runtime Retrieval:** Foundation model/extension check exists in `pgvector_foundation.py`, but no runtime RAG or search query uses it.
- **Frontend UI for Delegations, Settlements Execution, and Provider/Audience Real AI:** Backend endpoints exist for delegations and settlements without UI; `ProviderAiDecisionSupport` and `AudienceAiConcierge` are client-side heuristic stubs.

---

## Realistic Effort & Readiness Estimate

- **Engineering Tasks (Code & UI):**
  1. **Security Closure (`F-HIGH-01`, `02`, `03`, `05`, `06`) + `StageAgentService` `ctx_provider` / `PLANNING_SAFE_READ_ONLY_TOOLS` fixes:** ~3–5 engineering days (focused backend + security regression tests).
  2. **Missing Frontend UI (Delegations, Settlements execution/ledger, Task steps/activity, Provider/Audience AI wiring, missing Performer/Provider/Civic triggers):** ~5–8 engineering days.
  3. **Free-Text Geocoding Integration:** ~1–2 engineering days.
- **External Credential, OS & Deployment Dependencies (Non-Code Blockers):**
  1. Provisioning `.env` secrets (`GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `STAGE_TOKEN_ENCRYPTION_KEY`, `ALLOWED_OAUTH_REDIRECT_URIS`, optional `GOOGLE_MAPS_ROUTES_API_KEY`).
  2. Google Cloud OAuth verification & test-user consent for Gmail scopes (`gmail.send`, `gmail.readonly`).
  3. Live PostgreSQL 16, Redis, and Kafka (with SASL/TLS for non-local environments) infrastructure provisioning.
  4. macOS host pairing & TCC Automation grants (`Calendar`, `Reminders`, `Notes`) for any live UCG / `stage_daemon.py` demonstration.
  5. Commercial payment gateway & municipal portal partnerships (currently out-of-scope / simulated by design).
