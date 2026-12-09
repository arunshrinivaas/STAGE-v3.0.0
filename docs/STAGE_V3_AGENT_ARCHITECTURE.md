# STAGE v3.0.0 — Agentic AI Architecture

STAGE uses **Google ADK** (`google.adk.agents.llm_agent.LlmAgent`, `Gemini`, `FunctionTool`) orchestrated by `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`). **CrewAI is not implemented** (`NO_CREWAI` across `backend/app/` and `backend/requirements.txt`).

---

## 1. Registered Agents & Actual ADK Tool Wiring

`create_stage_orchestrator(model=None, timeout_ms=20_000, mcp_toolset=None, ctx_provider=None)` registers 7 specialist sub-agents. Following **Task 27.6**, `ctx_provider` is propagated to `communications`, `stage_provider_ops`, and `performer_ops`:

| Agent Name | Role / Domain | Module | Wired ADK Tools on `LlmAgent` | Context Wiring |
|---|---|---|---|---|
| `stage_orchestrator` | Root coordinator routing requests across 7 specialists | `backend/app/agents/orchestrator.py` | Routes via `sub_agents=[...]` | Accepts `ctx_provider` & propagates to the 3 Task 27.6 specialists |
| `stage_match` | Venue & performer discovery, match scoring | `backend/app/agents/stage_match/` | 4 legacy/MCP tools (`tools.py` or `mcp_toolset`) | Does not accept `ctx_provider`; 6 `pg_tools.py` specs not wired to `LlmAgent` |
| `civic_assist` | Civic permission discovery, RAG, checklists, letter drafts | `backend/app/agents/civic_assist/` | 5 tools (`tools.py` + `rag.py`) | Does not accept `ctx_provider`; 6 `pg_tools.py` specs not wired to `LlmAgent` |
| `impact_flow` | Cause lookup, Model 1/2/3 allocations & impact reports | `backend/app/agents/impact_flow/` | 4 tools (`tools.py`) | Does not accept `ctx_provider`; 5 `pg_tools.py` specs not wired to `LlmAgent` |
| `local_operator` | UCG device status & `~/STAGE_Workspace` inspection | `backend/app/agents/local_operator/` | 4 tools (`tools.py`) | Does not accept `ctx_provider`; 4 `pg_tools.py` specs not wired to `LlmAgent` |
| `communications` | Verified contact discovery, approval-gated drafts & Gmail | `backend/app/agents/communications/` | **3 PostgreSQL `FunctionTool`s** (`get_communications_adk_tools`) | **Accepts `ctx_provider`**; fails closed (`PermissionError`) if omitted |
| `stage_provider_ops` | Provider profiles, availability, bookings, compliance, checklists, staff, settlements | `backend/app/agents/provider_ops/` | **8 PostgreSQL `FunctionTool`s** (`get_provider_ops_adk_tools`) | **Accepts `ctx_provider`**; fails closed (`PermissionError`) if omitted |
| `performer_ops` | Performer profiles, portfolio, opportunities, Model 2 apps, calendar, earnings | `backend/app/agents/performer_ops/` | **6 PostgreSQL `FunctionTool`s** (`get_performer_ops_adk_tools`) | **Accepts `ctx_provider`**; fails closed (`PermissionError`) if omitted |

---

## 2. Tool Execution, Principal Identity & Delegation Boundaries

All PostgreSQL specialist tools are defined using `SpecialistToolSpec` (`backend/app/agents/pg_tools_base.py`) and wrapped into ADK `FunctionTool`s via `build_adk_function_tools(specs, ctx_provider=...)`:

- **Five-Principal Security Context (`TrustedToolContext`):** Distinguishes `requesting_user_id` (authenticated initiator), `executing_user_id` (authenticated execution principal, matched to `current_user.id`), `target_user_id` (target resource owner under delegation), `agent_name` (specialist identity, matched to `spec.metadata.specialist_owner`), and `approval_reference` (verified `AgenticApprovalRecord.id`). Injected exclusively server-side via `ctx_provider` — never exposed as LLM-callable parameters, and untrusted identity keys in planner JSON are stripped.
- **Persistent Scoped Delegation (`DelegationService`, Task 27.10):** Cross-principal execution (e.g. an `organiser` coordinating `performer_ops`) requires an explicit `ACTIVE`, non-expired, non-revoked `principal_delegations` record granted by the target principal (`PENDING` -> `ACTIVE` -> `REVOKED`/`EXPIRED`). Missing, pending, expired, or revoked delegations fail closed (`PermissionError`), and consequential delegated mutations route their `AgenticApprovalRecord` to `target_user_id` rather than `requesting_user_id`.
- **Fail-Closed Default:** All 7 specialist constructors default `ctx_provider` to `_unauthenticated_ctx_provider()`, raising `PermissionError` if any tool is invoked without an authenticated `TrustedToolContext` (except `stage_match` when explicitly invoked with `mcp_toolset` for legacy `/api/ai/command`).
- **Role, Ownership & Approval Enforcement:** Every `SpecialistToolSpec` declares `required_permissions` and `requires_approval`, and `build_adk_function_tools` sets `FunctionTool(..., require_confirmation=spec.metadata.requires_approval)`. `execute_specialist_tool` enforces `executing_user_id == current_user.id`, `agent_name == specialist_owner`, and `tool_name in authorization_scope` when `delegation_id` is set.
- **MCP Security Boundary:** `backend/app/mcp_server/venue_server.py` is a legacy SQLite read-only `stdio` server used only by `StageAgentService` (`/api/ai/command`) and is **not** wired into the PostgreSQL specialist execution path (`pg_agentic_orchestrator.py` passes `mcp_toolset=None`). `backend/app/mcp_server/device_bridge.py` enforces `Depends(verify_bridge_token)` (`X-STAGE-Bridge-Token`) and `user_consent_granted=True` on `/tools/*`.

---

## 3. ADK Registration vs. Deterministic Execution vs. Live Gemini Orchestration

It is important to distinguish three execution layers in STAGE:

1. **ADK Tool Registration & `FunctionTool` Invocation:** Verified in Task 27.6 (`backend/test_postgres_task27_6_adk_tool_wiring.py`) against a disposable PostgreSQL 16 database — `communications`, `stage_provider_ops`, and `performer_ops` register their full PostgreSQL `FunctionTool` lists, preserve `TrustedToolContext` user/role/ownership/approval boundaries, and fail closed when unauthenticated.
2. **Deterministic Backend Execution:** `AgenticOrchestratorService` (`backend/app/services/pg_agentic_orchestrator.py`) executes planned steps deterministically in-process via `_execute_step_tool(...)` against PostgreSQL repositories and services, and all v3 REST endpoints (`/api/v3/*`) execute deterministically without requiring an LLM.
3. **Live Gemini LLM-Driven Orchestration:** `_plan_with_adk_orchestrator(...)` passes `ctx_provider=_task_ctx_provider` into `create_stage_orchestrator(...)` and runs `google.adk.Runner.run_async(...)` only when `GEMINI_API_KEY` or `GOOGLE_API_KEY` (or a test `_adk_runner_factory`) is present; otherwise it falls back to deterministic `_decompose_objective(...)`.
   - **Verification Boundary:** Task 27.6 verified deterministic ADK `FunctionTool` wiring and PostgreSQL integration, **not** live Gemini `Runner` LLM turns.
   - **Known Planner Discrepancy:** In `backend/app/services/pg_agentic_orchestrator.py`, the planner prompt lists `stage_provider_ops` and `performer_ops`, but `_ALLOWED_AGENTS` (`line 75`) currently includes only `stage_orchestrator`, `stage_match`, `civic_assist`, `impact_flow`, `local_operator`, and `communications`.

---

## 4. Role-Level Autonomous Workflows

1. **Organiser Agent (`civic_assist` + `impact_flow` + `communications`):** Assesses event civic permissions against `civic_authorities` and CivicAssist RAG, prepares `MunicipalDocumentsRepository` drafts, routes official submissions through `ManualSubmissionChannel` / `OfficialEmailSubmissionChannel` / `VerifiedPortalSubmissionChannel` / `OfficialApiSubmissionChannel` (halting at `MANUAL_ACTION_REQUIRED` for CAPTCHA/OTP/payment/unconfigured portals), and schedules timezone-aware reminders.
2. **Stage Provider Operations Agent (`stage_provider_ops` + `stage_match`):** Manages `venue_operations_profiles`, locks `stage_venues` rows (`FOR UPDATE`) to prevent double booking with setup/teardown buffers, gates commercial booking confirmations behind `approval_id`, tracks `UNVERIFIED` venue licences, generates equipment checklists distinguishing `provider_confirmed` vs `ai_inferred_requirement`, assigns staff tasks, and aggregates Model 1/2/3 settlements.
3. **Performer Operations Agent (`performer_ops` + `stage_match`):** Maintains `performer_operations_profiles`, enforces `performer_portfolio_assets` ownership, scores opportunities idempotently, prepares & submits Model 2 applications via `PostgresTalentService` (approval-gated, never blocking calendars on `SUBMITTED`), coordinates conflict-checked calendar commitments, and tracks Model 1/2/3 earnings.
