# STAGE v3.0.0 — Milestone 1: Architecture and Migration Blueprint

> **Historical / Superseded Notice:** This Milestone 1 design blueprint predates Tasks 12–27.7 and is preserved for historical context. For the current authoritative architecture, see [STAGE_V3_MASTER_ARCHITECTURE.md](STAGE_V3_MASTER_ARCHITECTURE.md), [STAGE_V3_DATABASE_REFERENCE.md](STAGE_V3_DATABASE_REFERENCE.md), and [STAGE_V3_IMPLEMENTATION_STATUS.md](STAGE_V3_IMPLEMENTATION_STATUS.md).

**Repository:** `https://github.com/arunshrinivaas/STAGE-v2.0.0`  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Baseline Audit:** [STAGE_V3_MILESTONE_0_BASELINE_AUDIT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_MILESTONE_0_BASELINE_AUDIT.md)  
**Scope:** Design and migration blueprint only (no application source, dependency, environment, or database changes).

---

## 1. Architecture Diagrams

### 1.1 Target Platform Context & Control Plane

```mermaid
flowchart TB
    subgraph Client["Next.js 16 / React 19 Frontend"]
        PublicUI["Public Discovery & Pass Verify"]
        RoleWorkspaces["5 Role Workspaces + User AI Copilot"]
        OpsConsole["Agent Operations Console (Admin / Ops)"]
    end

    subgraph Gateway["FastAPI API Gateway & Security Layer"]
        AuthMW["AuthN (Argon2id + JWT + Refresh Cookies)"]
        ActorMW["ActorContext & Org/Tenant Isolation"]
        RateLimit["Redis Rate Limiter"]
        DomainAPI["Domain Routers (Events, Venues, Bookings, Settlements, Passes)"]
        AgentAPI["Agent & Workflow API (SSE Stream, Approvals, Registry)"]
    end

    subgraph ControlPlane["Agentic Control Plane (Google ADK Primary Runtime)"]
        ManifestReg["Agent Registry (Versioned YAML Manifests)"]
        Supervisor["Supervisor & Orchestration Engine"]
        A2ABus["Typed A2A Task Protocol"]
        WorkflowEng["Durable Workflow Engine"]
        ToolReg["Central Typed Tool Registry (RBAC + Idempotency + Policy)"]
        HITL["Human-in-the-Loop Approval Service"]
        Telemetry["OpenTelemetry + Token/Cost Budget Guard"]
    end

    subgraph Integrations["Tool Execution & External Bridges"]
        DomainSvc["Pure Domain Services (Decimal Finance, HMAC Passes, Matching)"]
        MCP["MCP Tool Servers (Stdio / Streamable HTTP)"]
        UCG["UCG WebSocket Gateway -> Local macOS/Linux Daemon"]
    end

    subgraph Backbone["Data, Memory & Event Backbone"]
        PG["PostgreSQL 16 + pgvector (Domain, Outbox, ADK Sessions, Memory, RAG)"]
        Redis["Redis (Cache, Locks, Rate Limits, Short-Lived Workflow Coordination)"]
        Kafka["Apache Kafka (Domain Events, Async Agent Tasks, Notifications, DLQ)"]
    end

    PublicUI & RoleWorkspaces & OpsConsole --> AuthMW
    AuthMW --> ActorMW --> RateLimit
    RateLimit --> DomainAPI & AgentAPI
    DomainAPI --> DomainSvc --> PG
    AgentAPI --> Supervisor
    ManifestReg --> Supervisor
    Supervisor <--> A2ABus <--> WorkflowEng
    Supervisor --> ToolReg
    ToolReg --> HITL
    ToolReg --> DomainSvc & MCP & UCG
    Supervisor & WorkflowEng & ToolReg --> Telemetry
    WorkflowEng & Supervisor --> PG
    DomainSvc --> Kafka
    WorkflowEng <--> Kafka
    DomainSvc & WorkflowEng & RateLimit <--> Redis
```

### 1.2 Multi-Agent Bounded Delegation & Tool Enforcement Flow

```mermaid
sequenceDiagram
    participant U as Authenticated User
    participant API as FastAPI + ActorContext
    participant SUP as Supervisor (ADK)
    participant REG as Agent & Tool Registry
    participant W as Specialist Agent (ADK)
    participant HITL as Approval Service
    participant DB as PostgreSQL + pgvector

    U->>API: POST /api/v3/workflows/run (JWT + Cookie)
    API->>API: Build immutable ActorContext (user, role, org_id, scopes)
    API->>SUP: Start WorkflowRun (budget, deadline, max_depth=2)
    SUP->>REG: Resolve eligible agents from YAML manifests
    SUP->>W: Dispatch Typed AgentTaskEnvelope (structured_input, idempotency_key)
    W->>REG: Request tool invocation via Central Tool Registry
    REG->>REG: Validate Pydantic args + ActorContext RBAC + rate/budget
    alt Tool requires human approval
        REG->>HITL: Create pending approval record & pause WorkflowTask
        HITL-->>U: Surface in Approval Queue (SSE + Notification)
        U->>HITL: Approve / Reject with decision note
        HITL->>SUP: Resume WorkflowTask
    end
    REG->>DB: Execute tool + record tool_invocation & audit log
    W-->>SUP: Return concise structured artifact (no raw chat dump)
    SUP-->>U: Stream SSE progress + final consolidated response
```

---

## 2. Component Responsibilities (Target Backend Architecture)

All modules live under `backend/app/v3/` (or replace legacy modules incrementally under `backend/app/`).

| Module | Responsibility |
| :--- | :--- |
| **`core/config.py` & `core/lifespan.py`** | Typed `pydantic-settings` configuration (no hardcoded secret fallbacks; fail-fast on missing `JWT_SIGNING_KEY`, `PASS_HMAC_SECRET`, `DATABASE_URL` in non-test environments). Manages async startup/shutdown of PostgreSQL pool, Redis, Kafka producer/consumers, MCP clients, and UCG gateway. |
| **`identity/`** | Password hashing (`Argon2id` via `argon2-cffi`), short-lived JWT access tokens (15 min), rotating revocable refresh sessions stored in PostgreSQL (`user_sessions`), HttpOnly/Secure/SameSite cookie issuance, and OAuth/OIDC provider adapters. |
| **`security/actor.py` & `security/rbac.py`** | Constructs immutable `ActorContext(user_id, org_id, role, permissions, session_id, trace_id)` strictly from verified credentials. Enforces role-based and organisation-scoped access control across HTTP routes, agents, and tools. |
| **`domain/`** | Pure business logic decoupled from HTTP and raw SQL: `financial_settlement.py` (`Decimal` 70/15/15 net-distributable-revenue rules), `pass_service.py` (HMAC-SHA256 passes), `event_models.py` (`CANONICAL_EVENT_MATRIX`), `venue_matching.py`, `campaign_lifecycle.py`. |
| **`agents/runtime.py`** | **Google ADK (`google-adk`)** `Runner` wrapper configured with PostgreSQL-backed `SessionService`, bounded HTTP timeouts, real-time `run_async` event streaming, and deterministic fast-path bypasses for non-LLM operations. (No CrewAI or LangGraph.) |
| **`agents/registry.py` & `agents/manifests/*.yaml`** | Loads, validates (Pydantic schema), and versions YAML agent manifests into `agent_manifests` / `agent_manifest_versions`. Exposes active agents, capabilities, allowed tools, model profiles, and budgets. |
| **`agents/models.py`** | Maps logical model profiles (`fast_router`, `balanced_specialist`, `deep_reasoning`, `deterministic_only`) to concrete Gemini models (`gemini-2.5-flash`, `gemini-2.5-pro`), temperature, and timeout settings. |
| **`tools/registry.py` & `tools/policy.py`** | **Central Typed Tool Registry.** Every domain function, MCP tool, and UCG adapter must be registered with Pydantic input/output schemas, `read`/`write`/`admin` risk tier, required RBAC permissions, idempotency behavior, and HITL requirement. Agents **cannot** invoke unregistered functions. |
| **`orchestration/supervisor.py`** | Supervisor agent / orchestration engine that classifies intent, checks deterministic fast paths first, decomposes compound goals into typed `AgentTaskEnvelope`s, enforces `max_delegation_depth`, `max_hops`, and parallel/sequential/conditional routing. |
| **`orchestration/protocol.py`** | Defines `AgentTaskEnvelope`, `AgentTaskResult`, and artifact size/schema validation so agents exchange concise structured JSON artifacts rather than full conversation transcripts. |
| **`workflows/engine.py`** | Durable workflow state machine backed by `workflow_runs` and `workflow_tasks` in PostgreSQL. Supports pause/resume (for HITL approvals or async Kafka tasks), retries with backoff, cancellation, and checkpoint recovery across restarts. |
| **`memory/` & `rag/`** | Four-tier memory manager (`working`, `episodic`, `semantic`, `profile`) + `pgvector` Civic Compliance RAG over `DOC-CIVIC-001`..`004` and future knowledge corpora. |
| **`integrations/mcp_client.py`** | Manages lifecycle and typed wrapping of MCP servers (`venue_server`, future external MCPs), registering their tools into the central Tool Registry with RBAC wrappers. |
| **`integrations/ucg/`** | Evolves existing `app/ucg/` WebSocket gateway, pairing, and `daemon/` sandbox; routes all agent-initiated device actions through the central Tool Registry and HITL approval tokens. |
| **`approvals/service.py`** | Generic Human-in-the-Loop (HITL) approval service (`human_approvals` table). Suspends mutating workflows/tools until an authorized actor approves or rejects, with expiry and audit trail. |
| **`observability/`** | OpenTelemetry span propagation (`trace_id`, `span_id`), `agent_traces` and `tool_invocations` persistence, token/cost accounting, and per-user/org budget enforcement. |

---

## 3. Agent Workforce Specification

All agents run on **Google ADK** (`LlmAgent` / `Runner`) and are defined via versioned YAML manifests.

### 3.1 Workforce Release Waves
- **Wave 1 (Initial Rebuild Workforce — Milestone 2/3):** `venue_intelligence`, `civic_compliance`, `impact_finance`, `local_operator`, `operations` (plus Supervisor). Directly replaces and upgrades v2's `stage_match`, `civic_assist`, `impact_flow`, `local_operator`, and `stage_orchestrator`.
- **Wave 2 (Expanded Workforce — Milestone 4):** `campaign_strategist`, `performer_intelligence`, `audience_growth`.

### 3.2 Agent Specifications

| Agent ID | Wave | Persona & Purpose | Capabilities | Input / Output Schemas | Allowed Tools | Required Roles & Permissions | Memory Scope | Model Profile | Token / Exec Budget | Delegation Rules | Human Approval | Failure & Retry |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`venue_intelligence`** | Wave 1 | *Curatorial Space Analyst.* Evaluates venues, acoustics, capacities, and availability. | Venue search, deterministic match scoring, conflict & capacity checks. | `VenueQueryInput` -> `VenueMatchArtifact` (ranked venue IDs, scores, rationale). | `venues.search` (MCP), `venues.get_details` (MCP), `venues.score_match`, `requests.list_by_performer`. | `performer`, `provider`, `organiser`, `admin` (`venues:read`). | Working + Semantic (venue specs). | `fast_router` (`gemini-2.5-flash`). | 4,000 tokens / 15s timeout. | Leaf specialist; cannot sub-delegate. | None (read-only). | Retry transient provider errors 2x; deterministic SQL fallback on read. |
| **`civic_compliance`** | Wave 1 | *Municipal & Acoustic Compliance Advisor.* Evaluates venue tiers, retrieves civic guidelines via `pgvector` RAG, drafts checklists & letters. | Venue classification, semantic RAG retrieval (`DOC-CIVIC-001..004`), checklist & draft letter generation. | `CivicComplianceInput` -> `CivicGuidanceArtifact` (tier, citations, missing info, draft doc ID). | `civic.classify_venue`, `civic.rag_search`, `civic.generate_checklist`, `civic.draft_letter`. | `performer`, `provider`, `organiser`, `admin` (`civic:read`, `civic:draft`). | Working + Semantic (org compliance history). | `balanced_specialist` (`gemini-2.5-flash` / `pro` for complex drafts). | 8,000 tokens / 25s timeout. | Leaf specialist; may request `venue_intelligence` data via Supervisor. | **Required** before marking any municipal document `Submitted`. | Never fabricate citations; fail closed to `insufficient_evidence=True`. |
| **`impact_finance`** | Wave 1 | *Transparent Ledger & Settlement Auditor.* Computes Model 1 (70/15/15) & Model 3 allocations, audits ledgers, previews settlements. | Deterministic `Decimal` allocation preview, contribution ledger queries, impact reports, reconciliation checks. | `FinanceQueryInput` -> `FinancialAuditArtifact` (exact decimal strings, reconciled status). | `finance.get_campaigns`, `finance.get_ledger`, `finance.preview_allocation`, `finance.impact_report`, `finance.execute_settlement` (restricted). | `organiser`, `provider`, `admin` (`finance:read`; `finance:execute` for `organiser`/`admin`). | Working + Org Episodic. | `fast_router` (LLM only for narrative; **math is 100% deterministic tools**). | 4,000 tokens / 15s timeout. | Leaf specialist; cannot delegate. | **Mandatory HITL** for `finance.execute_settlement` or any ledger mutation. | **Zero retry on mutating tools**; idempotency key required. |
| **`local_operator`** | Wave 1 | *Sandboxed Device Context Specialist.* Inspects paired local devices, reads `~/STAGE_Workspace` riders/setlists, syncs calendar/reminders. | UCG device status, sandboxed FS search/read, booking-to-calendar sync. | `LocalDeviceInput` -> `LocalContextArtifact` (device status, bounded file excerpts, sync ref). | `ucg.device_status`, `ucg.workspace_search`, `ucg.workspace_read`, `ucg.sync_booking`. | Authenticated owner of paired `device_id` (`ucg:read`, `ucg:sync`). | Working + User Profile (device prefs). | `fast_router` (`gemini-2.5-flash`). | 4,000 tokens / 15s timeout. | Leaf specialist; strict user-owned device binding. | **Mandatory UCG Approval Token** for any `allow_mutate` action. | Fail closed if device offline or sandbox violation; no retry on permission denial. |
| **`operations`** | Wave 1 | *Platform Operations & Incident Coordinator.* Monitors outbox/Kafka DLQs, pass check-in anomalies, and workflow health. | Inspect outbox/consumer DLQ metrics, diagnose failed events, propose redrives, audit pass check-ins. | `OpsDiagnosticInput` -> `OpsActionPlanArtifact` (DLQ summary, root cause, proposed redrive IDs). | `ops.outbox_stats`, `ops.dlq_list`, `ops.consumer_stats`, `ops.redrive_event` (HITL). | `admin` (`ops:read`, `ops:redrive`). | Working + Episodic (incident history). | `deep_reasoning` (`gemini-2.5-pro`). | 8,000 tokens / 30s timeout. | May query `impact_finance` or `civic_compliance` via Supervisor. | **Mandatory HITL** for `ops.redrive_event` or bulk state repair. | Exponential backoff on read; halt on mutation failure. |
| **`campaign_strategist`** | Wave 2 | *Social Impact Campaign Architect.* Designs Model 1/2/3 event & cause strategies, pricing, and milestone plans. | Campaign structuring, cause-event pairing, target feasibility analysis. | `CampaignBriefInput` -> `CampaignBlueprintArtifact` (event model, split, milestones). | `causes.list`, `events.list`, `finance.preview_allocation`, `civic.classify_venue`. | `organiser`, `admin` (`causes:write`, `events:write`). | Working + Org Episodic + Semantic. | `deep_reasoning` (`gemini-2.5-pro`). | 10,000 tokens / 30s timeout. | Can request `venue_intelligence`, `civic_compliance`, `impact_finance` via Supervisor (depth <= 2). | **Required** to publish/create campaigns or events. | Graceful degradation to structured draft template. |
| **`performer_intelligence`** | Wave 2 | *Artist Career & Pitch Coach.* Matches performers to Model 2 open talent calls, refines technical riders, detects schedule clashes. | Talent opportunity matching, pitch drafting, rider validation against venue amenities. | `PerformerGoalInput` -> `PerformerPitchArtifact` (matched calls, rider gaps, draft pitch). | `talent.list_opportunities`, `requests.list_by_performer`, `venues.search`, `ucg.workspace_read`. | `performer`, `admin` (`talent:apply`, `requests:write`). | Working + User Profile + Episodic. | `balanced_specialist` (`gemini-2.5-flash`). | 6,000 tokens / 20s timeout. | May request `venue_intelligence` or `local_operator` via Supervisor. | **Required** before submitting `performance_requests` or `talent_applications`. | Retry reads 2x; never auto-submit pitches. |
| **`audience_growth`** | Wave 2 | *Patron Discovery & Impact Storyteller.* Recommends events, explains cause impact, manages saved-event & reminder suggestions. | Personalized event discovery, cause-impact explanation, pass/calendar reminders. | `AudienceQueryInput` -> `DiscoveryArtifact` (ranked event IDs, impact summary). | `events.search`, `causes.list`, `users.saved_events`, `reminders.create`. | `audience`, `admin` (`events:read`, `reminders:write`). | Working + User Profile (art preferences). | `fast_router` (`gemini-2.5-flash`). | 4,000 tokens / 15s timeout. | Leaf specialist; cannot delegate. | **Required** before creating bookings; optional/lightweight for reminders. | Deterministic SQL recommendation fallback if LLM unavailable. |

---

## 4. Multi-Agent Communication Protocol

### 4.1 Typed `AgentTaskEnvelope` Schema
Agents communicate exclusively through typed Pydantic envelopes persisted in `workflow_tasks`. Full conversation histories are **never** forwarded between agents; instead, each task carries `structured_input` and returns a concise, schema-validated `structured_output` artifact (target <= 4 KB JSON).

```python
class AgentTaskEnvelope(BaseModel):
    workflow_id: str                  # UUID of parent WorkflowRun
    task_id: str                      # Unique UUID for this task
    parent_task_id: Optional[str]     # Calling task ID (None for root)
    correlation_id: str               # End-to-end request/trace correlation ID
    from_agent: str                   # Sender agent ID (e.g. "supervisor")
    to_agent: str                     # Target agent ID (e.g. "civic_compliance")
    actor_context: ActorContext       # Immutable caller identity, role, org_id, scopes
    task_type: str                    # Typed intent (e.g. "assess_venue_compliance")
    structured_input: Dict[str, Any]  # Validated against target agent's input schema
    expected_output_schema: str       # Name/version of expected output Pydantic model
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    deadline: datetime                # UTC hard deadline for this task
    status: Literal["pending", "running", "waiting_approval", "completed", "failed", "cancelled"]
    retry_count: int = 0
    idempotency_key: str              # Deterministic key preventing duplicate side effects
    created_at: datetime
```

### 4.2 Supported Orchestration Patterns
1. **Sequential Pipeline:** Output artifact of Task A (e.g. `venue_intelligence` selects `venue-01`) populates `structured_input` of Task B (`civic_compliance` assesses `venue-01`).
2. **Parallel Fan-Out / Gather:** Supervisor dispatches independent tasks concurrently via `asyncio.gather` (e.g. `venue_intelligence` + `impact_finance` + `local_operator`) with a shared `workflow_deadline`, then synthesizes their compact artifacts.
3. **Conditional Routing:** Supervisor evaluates deterministic predicates on Task A's output (e.g. if `venue.is_public_space == True`, invoke `civic_compliance`; otherwise skip).
4. **Human-Approved (HITL) Pause/Resume:** When any tool requires approval, the task transitions to `waiting_approval`, persists checkpoint state to PostgreSQL, emits an SSE `approval_required` event, and resumes only when `human_approvals` records an authorized `approved` decision.

### 4.3 Delegation Limits & Loop Prevention
- **Max Delegation Depth:** `max_depth = 2` (User -> Supervisor [depth 0] -> Specialist [depth 1] -> Optional helper via Supervisor [depth 2]). Depth 3 is rejected at protocol validation.
- **Cycle Prevention:** Each `AgentTaskEnvelope` maintains an ancestor path (via `parent_task_id` chain); dispatching to an agent already active in the current ancestor chain raises `DelegationCycleError`.
- **Hop & Budget Caps:** Hard cap of `max_tasks_per_workflow = 8` and cumulative token/time ceiling enforced by the Supervisor before each dispatch.

---

## 5. Database Architecture (PostgreSQL 16 + `pgvector`)

### 5.1 Entity Relationship Design

```mermaid
erDiagram
    organisations ||--o{ org_memberships : has
    users ||--o{ org_memberships : belongs_to
    users ||--o{ user_sessions : owns
    users ||--o{ stage_venues : provides
    users ||--o{ causes : organises
    organisations ||--o{ causes : owns
    organisations ||--o{ events : hosts
    stage_venues ||--o{ events : hosts
    causes ||--o{ events : linked_to
    events ||--o{ bookings : receives
    bookings ||--o{ digital_passes : issues
    bookings ||--o{ contributions : generates
    contributions ||--|| financial_settlements : settles
    financial_settlements ||--o{ settlement_ledger : records

    agent_manifests ||--o{ agent_manifest_versions : versions
    users ||--o{ workflow_runs : initiates
    workflow_runs ||--o{ workflow_tasks : contains
    workflow_tasks ||--o{ tool_invocations : executes
    workflow_tasks ||--o{ agent_traces : logs
    workflow_tasks ||--o{ human_approvals : pauses_for
    agent_sessions ||--o{ agent_session_events : appends
    knowledge_documents ||--o{ knowledge_chunks : embeds_pgvector
    users ||--o{ memory_records : scopes
    event_outbox ||--o{ processed_events : consumed_by
```

### 5.2 Core & Agentic Table Groups
1. **Identity & Multi-Tenancy:** `users` (with `argon2id` `password_hash`), `user_sessions` (hashed refresh tokens, rotation family ID, `revoked_at`), `organisations`, `org_memberships` (`user_id`, `org_id`, `role`, `is_verified`).
2. **Preserved Domain & Financial Core:** `performer_profiles`, `stage_venues`, `performance_requests`, `causes`, `cause_change_history`, `events` (explicit `event_model` & `ticketing_type` columns replacing `<!-- STAGE_MODEL: ... -->` HTML comments), `performer_talent_applications`, `bookings`, `digital_passes`, `pass_checkins`, `contributions`, `financial_settlements`, `settlement_allocations`, `settlement_ledger` (immutable append-only), `municipal_intimation_documents`, `user_reminders`, `user_saved_events`, `notifications`, `user_notification_reads`.
3. **Agentic Control Plane:**
   - `agent_manifests` & `agent_manifest_versions` (YAML content, SHA-256 checksum, `is_active`, `created_by`).
   - `agent_sessions` & `agent_session_events` (durable PostgreSQL ADK session store).
   - `workflow_runs` (`id`, `user_id`, `org_id`, `status`, `token_budget`, `tokens_used`, `cost_usd`, `started_at`, `completed_at`).
   - `workflow_tasks` (all 16 `AgentTaskEnvelope` fields + `structured_output_json`).
   - `tool_invocations` (`id`, `task_id`, `tool_name`, `actor_id`, `idempotency_key`, `status`, `duration_ms`, `sanitized_args_json`).
   - `agent_traces` (`trace_id`, `span_id`, `parent_span_id`, `workflow_id`, `agent_id`, `model_name`, `prompt_tokens`, `completion_tokens`, `latency_ms`).
   - `human_approvals` (`id`, `workflow_id`, `task_id`, `tool_name`, `requested_by`, `org_id`, `preview_payload_json`, `status`, `decided_by`, `decided_at`, `expires_at`).
4. **Memory, RAG & Outbox:**
   - `memory_records` (`id`, `memory_type` [`working`/`episodic`/`semantic`/`profile`], `user_id`, `org_id`, `role_visibility`, `content`, `embedding vector(384)`, `provenance_json`, `dedup_hash`, `expires_at`).
   - `knowledge_documents` & `knowledge_chunks` (`document_id`, `section_id`, `citation`, `jurisdiction`, `applicable_regions`, `embedding vector(384)` with HNSW index `vector_cosine_ops`).
   - `event_outbox`, `outbox_redrive_history`, `processed_events`, `consumer_dead_letter_events`, `event_analytics`, `user_devices`, `device_adapter_permissions`, `ucg_approval_tokens`, `ucg_audit_ledger`.

### 5.3 Embedding Model & Dimension Recommendation
- **Recommended Model:** `sentence-transformers/all-MiniLM-L6-v2` (**384 dimensions**, `vector(384)`).
- **Rationale:** Already pinned in `backend/requirements.txt` (`sentence-transformers==6.3.0`, `torch==2.15.0`), runs 100% locally/offline with zero API cost or network latency, matches the existing `civic_assist/rag.py` embedding pipeline, and keeps `pgvector` HNSW indexes compact. `knowledge_chunks` and `memory_records` will store `embedding_model` and `embedding_dim` metadata so a future upgrade (e.g. `gemini-embedding-001` truncated to 768 dims via MRL) can be re-indexed cleanly without schema breakage.

### 5.4 Proposed Alembic Migration Sequence
1. `0001_extensions_and_identity`: Enable `pgcrypto`, `vector` (`pgvector`); create `users`, `user_sessions`, `organisations`, `org_memberships`, `user_settings`.
2. `0002_domain_core`: Create `performer_profiles`, `stage_venues`, `causes`, `events` (explicit `event_model`, `ticketing_type`, `cause_pct`, `performer_pct`, `venue_pct`), `performance_requests`, `performer_talent_applications`, `municipal_intimation_documents`.
3. `0003_bookings_passes_finance`: Create `bookings`, `digital_passes`, `pass_checkins`, `contributions`, `financial_settlements`, `settlement_allocations`, `settlement_ledger` (with `NUMERIC(14, 2)` and `CHECK` constraints preserving exact cent reconciliation).
4. `0004_outbox_kafka_ucg`: Create `event_outbox`, `outbox_redrive_history`, `processed_events`, `consumer_dead_letter_events`, `event_analytics`, `notifications`, `user_notification_reads`, `user_reminders`, `user_devices`, `device_adapter_permissions`, `ucg_approval_tokens`, `ucg_audit_ledger`.
5. `0005_agent_control_plane`: Create `agent_manifests`, `agent_manifest_versions`, `agent_sessions`, `agent_session_events`, `workflow_runs`, `workflow_tasks`, `tool_invocations`, `agent_traces`, `human_approvals`.
6. `0006_memory_and_pgvector_rag`: Create `memory_records`, `knowledge_documents`, `knowledge_chunks` with `vector(384)` HNSW indexes (`m=16, ef_construction=64`).

---

## 6. Memory and RAG Design

### 6.1 Four-Tier Memory Architecture

| Tier | Storage | Scoping & Isolation | Retention & Deletion | Deduplication & Summarisation |
| :--- | :--- | :--- | :--- | :--- |
| **Working** | Redis (`wf:{id}:ctx`, TTL 2h) + `workflow_tasks` | Bound strictly to `workflow_id` & `actor_context`. | Auto-expires on workflow completion + 2h TTL. | Only compact `AgentTaskEnvelope` artifacts stored. |
| **Episodic** | PostgreSQL `memory_records` (`memory_type='episodic'`) | Scoped by `(org_id, user_id, role_visibility)`. | 90-day default TTL; user-deletable (`DELETE /api/v3/memory/{id}`). | Summarised at workflow end by deterministic/lightweight summariser. |
| **Semantic** | PostgreSQL + `pgvector` (`memory_type='semantic'`) | Scoped by `org_id` (shared org knowledge) or `user_id`. | Retained until superseded or org-deleted; GDPR/user purge supported. | SHA-256 `dedup_hash` on normalized text + cosine similarity > 0.92 merge check. |
| **Profile** | PostgreSQL `memory_records` (`memory_type='profile'`) + `user_settings` | Strictly `(user_id)` private; never cross-user. | Retained for account lifetime; wiped on account deletion. | Upserted by key (`preferred_art_forms`, `home_city`, `device_prefs`). |

- **Retrieval & Provenance:** Every retrieved memory includes `source_workflow_id`, `created_at`, `confidence`, and `cosine_similarity`. Role-based SQL `WHERE` filters enforce `org_id = :actor_org_id` and `role_visibility @> ARRAY[:actor_role]` *before* vector ranking (preventing cross-tenant leakage).

### 6.2 Civic Compliance RAG (`pgvector`)
- Retains all 4 existing corpus documents (`DOC-CIVIC-001` through `DOC-CIVIC-004` in `backend/data/civic_guidelines/`) plus future municipal docs.
- Section-aware chunking (`max_chars=260` sentence boundaries from `civic_assist/rag.py`) ingested into `knowledge_documents` and `knowledge_chunks` with `embedding vector(384)`.
- Hybrid query: SQL metadata pre-filter (`applicable_regions`, `applicable_venue_types`) + `pgvector` cosine similarity (`1 - (embedding <=> query_vec) >= 0.30`). Preserves explicit `insufficient_evidence`, `document_status`, and `legal_disclaimer` fields.

---

## 7. Redis, Kafka, MCP and UCG Boundaries

| Infrastructure | Exact v3 Responsibilities | Strict Boundaries |
| :--- | :--- | :--- |
| **Redis** | 1. Query/venue/manifest caching (`stage:venues:g{gen}:v{ver}:{hash}`).<br>2. Short-lived workflow working memory (`TTL`).<br>3. Distributed locks (`SET NX PX`) for outbox/scheduler coordination.<br>4. Sliding-window API & AI rate limiting. | **Never** the source of truth for financial, booking, pass, or approval state. Must degrade cleanly on read cache miss. |
| **Apache Kafka** | 1. Domain events via `event_outbox` (`stage.events`).<br>2. Asynchronous long-running agent tasks (`stage.agent.tasks`).<br>3. Notification & analytics consumer groups.<br>4. Durable retry & dead-letter topics (`stage.events.dlq`). | Producers write to PostgreSQL `event_outbox` inside the business transaction; **never** dual-write directly to Kafka from HTTP handlers. |
| **MCP** | 1. Standardized external/domain tool connectivity (`venue_server`, future civic/calendar MCPs).<br>2. Typed tool schemas & transport isolation. | Every MCP tool is wrapped and registered in the **Central Typed Tool Registry**; agents cannot bypass RBAC or call raw MCPs directly. |
| **UCG** | 1. Local macOS/Linux device identity (`user_devices`, SHA-256 token hash).<br>2. 6-digit single-use pairing.<br>3. Least-privilege per-adapter permissions & `~/STAGE_Workspace` sandbox.<br>4. One-time `ucg_approval_tokens` for mutations. | Invoked only via `ucg.*` tools registered in the Central Tool Registry; legacy unauthenticated `device_bridge.py` PoC is retired or gated behind UCG. |

---

## 8. Authentication and Security Architecture

### 8.1 Eliminating Identified Legacy Gaps
1. **Eliminate `X-STAGE-Role` Header Bypass:** Completely remove `x_stage_role` and `ADMIN_DEV_SECRET` from `auth.py`. All authenticated endpoints require a valid JWT access token.
2. **Eliminate Unauthenticated AI Endpoints:** All `/api/v3/ai/*` and `/api/v3/workflows/*` endpoints require `Depends(get_current_actor)`; `user_id` is **never** accepted from request payloads (fixing `command/page.tsx:55` hardcoding `"usr-aarav"`).
3. **Eliminate Hardcoded Pass Secret:** Require `PASS_HMAC_SECRET` via `pydantic-settings` (startup fails if missing in non-test mode).
4. **Gate Demo Shortcuts:** `/api/auth/demo-login` and hardcoded OTP `"123456"` are disabled by default and allowed **only** when `STAGE_ENV=local_demo` and `ENABLE_DEMO_AUTH=true`.

### 8.2 Target Security Controls
- **Password Hashing:** `Argon2id` (`time_cost=3, memory_cost=65536, parallelism=4`), with transparent re-hash on login for legacy `bcrypt` hashes.
- **Tokens & Cookies:** Short-lived JWT access tokens (15 min, `HS256`/`EdDSA` signed with `JWT_SIGNING_KEY`) + rotating, revocable refresh tokens stored hashed (SHA-256) in `user_sessions` and delivered via `HttpOnly; Secure; SameSite=Lax` cookies (removing `localStorage` token exposure).
- **RBAC & `ActorContext`:** Every request builds an immutable `ActorContext` checked at route level, agent manifest level, tool registry level, and SQL `org_id` row filter level.
- **Prompt Injection Defenses:** Strict separation of `system` instructions, untrusted `user` input, and retrieved RAG/UCG `data` delimiters; tool arguments validated against strict Pydantic types; mutating tools gated by HITL approvals.
- **Rate Limiting & Audit Trails:** Redis per-user/IP rate limits on auth and AI endpoints; immutable `tool_invocations`, `human_approvals`, and `ucg_audit_ledger` records.

---

## 9. Frontend Integration Design

- **Preserved Design System & Workspaces:** Keep the editorial Tailwind v4 theme (`globals.css`, `--terracotta: #C85A32`, `--font-serif`), public discovery (`/`), `/verify-pass`, and the 5 role workspaces (`/dashboard/{performer,provider,audience,organiser,command}`).
- **State Refactor:** Decompose the 1,855-line `StageStoreContext.tsx` into domain-scoped React Query / Zustand stores with zero embedded mock data in production builds.
- **Strict Separation of User AI vs. Operations Console:**
  - **User-Facing AI Assistance (`UnifiedAiAssistant` & role copilots):** Role-scoped natural language assistant using authenticated `ActorContext`, real-time SSE progress, inline HITL confirmation cards, and concise cited answers.
  - **Agent Operations Console (`/dashboard/ops` / upgraded `/dashboard/command`, `admin` & `ops` only):**
    1. **Agent Workforce Registry:** Active YAML manifest versions, personas, and model profiles.
    2. **Agent Status & Capabilities:** Health, allowed tools, and permission scopes.
    3. **Workflow Monitoring:** Live `workflow_runs` & `workflow_tasks` DAG/timeline state.
    4. **Inter-Agent Collaboration Traces:** Structured `AgentTaskEnvelope` handoffs and artifact diffs.
    5. **Tool Invocation Details:** Sanitized args, RBAC decision, duration, and idempotency keys.
    6. **Human Approval Queue:** Pending `human_approvals` with payload preview and Approve/Reject actions.
    7. **Memory & Knowledge Inspection:** Scoped memory records, provenance, and `pgvector` RAG chunk hits.
    8. **Token Usage & Model Cost:** Per-workflow, per-agent, and per-org token/USD breakdown.
    9. **Latency & Failure Analytics:** p50/p95 stage latencies, retry counts, and outbox/Kafka DLQ metrics.

---

## 10. Performance and Cost Architecture

- **Deterministic Fast Paths:** Pure CRUD, venue filtering, `Decimal` 70/15/15 allocation previews, and pass verification bypass the LLM completely (`0` tokens).
- **Model Routing:** `fast_router` (`gemini-2.5-flash`) for intent routing, search synthesis, and UCG reads; `deep_reasoning` (`gemini-2.5-pro`) reserved for complex campaign strategy and ops root-cause analysis.
- **Context Minimisation & Structured Outputs:** Pass compact Pydantic artifacts between agents instead of full chat histories; enforce `response_schema` JSON outputs.
- **Parallel Delegation & Caching:** Run independent specialist tasks concurrently (`asyncio.gather`); cache venue searches and static manifest/RAG lookups in Redis.
- **Budgets, Timeouts & Cancellation:** Per-agent timeouts (15–30s), workflow deadline (60s), per-workflow token/USD ceiling, max 2 retries on **read-only** transient errors (0 retries on mutating tools), and `asyncio.CancelledError` propagation on client disconnect.

---

## 11. Migration Plan & Implementation Sequence

### Controlled Migration Strategy (Preserving Invariants)
1. **Extract Pure Domain Core:** Isolate `financial_settlement.py`, `pass_service.py`, `event_metadata.py`, and `CANONICAL_EVENT_MATRIX` from `sqlite3` so exact `Decimal` and HMAC invariants are tested identically against PostgreSQL.
2. **Data Migration Script (`sqlite -> postgres`):** One-time idempotent ETL script migrating `users`, `stage_venues`, `causes`, `events` (backfilling explicit `event_model` / `ticketing_type` from `<!-- STAGE_MODEL: ... -->`), `bookings`, `digital_passes`, `contributions`, `financial_settlements`, and `settlement_ledger`, followed by a **reconciliation gate** verifying every settlement's `SUM(credit) == SUM(debit)` and pass counts match.
3. **Cutover:** Run `DOC-CIVIC-001`..`004` ingestion into `pgvector` (`knowledge_chunks`), enable PostgreSQL `event_outbox`, and retire `stage.db` & ChromaDB.

### Prioritized Implementation Sequence & Acceptance Criteria

| Milestone | Scope | Acceptance Criteria |
| :--- | :--- | :--- |
| **M2: Security, PostgreSQL & Domain Core** | Argon2id + JWT + refresh cookies; remove `X-STAGE-Role` & hardcoded secrets; Alembic `0001`–`0004`; port domain services & ETL + reconciliation gate. | Zero unauthenticated AI/admin routes; `pytest` passes all financial/pass/booking invariant tests on PostgreSQL; ETL reconciliation 100% exact. |
| **M3: Agentic Control Plane (Wave 1)** | YAML Agent Registry, Central Typed Tool Registry, `ActorContext` RBAC, `AgentTaskEnvelope`, Supervisor, PostgreSQL ADK sessions, HITL Approvals, `pgvector` Civic RAG, real SSE streaming. | Wave 1 agents (`venue_intelligence`, `civic_compliance`, `impact_finance`, `local_operator`, `operations`) run via manifests; mutating tools block on `human_approvals`; real-time SSE streams tokens/events. |
| **M4: Observability, Budgets & Kafka Workflows** | OpenTelemetry tracing, `agent_traces`, token/cost budgets, Redis rate limits, Kafka async agent tasks (`stage.agent.tasks`). | Every workflow records trace spans, token counts, and USD cost; exceeding token budget halts cleanly; async Kafka tasks resume durable workflows. |
| **M5: Frontend v3 & Agent Operations Console** | Split `StageStoreContext`, HttpOnly cookie auth, Wave 2 agents (`campaign_strategist`, `performer_intelligence`, `audience_growth`), 9-panel Agent Operations Console. | Zero mock data in prod build; Playwright E2E passes all 5 roles + HITL approval queue + Ops Console; `user_id` never hardcoded. |

---

## 12. Technical Risks and Unresolved Decisions

### Technical Risks
- **SQL Dialect Translation:** SQLite `CURRENT_TIMESTAMP` and `datetime('now')` expressions in `outbox.py` and `ucg/security.py` must be converted to timezone-aware PostgreSQL `TIMESTAMPTZ` (`NOW() AT TIME ZONE 'UTC'`).
- **Google ADK Session & Streaming Integration:** Customizing ADK `BaseSessionService` for PostgreSQL and streaming `Runner.run_async` events without buffering requires early spike validation in M3.
- **Frontend Context Decomposition:** Splitting `StageStoreContext.tsx` (46+ dependent components) risks UI regressions without incremental strangler-pattern migration.

### Unresolved Decisions (Require Sign-Off Before M2)
1. **OIDC / Social Login Provider:** Confirm whether Google/Apple OAuth will be implemented via Authlib/OIDC in FastAPI or NextAuth/Auth.js, or deferred behind Argon2id email/password for M2.
2. **Legacy `device_bridge.py` Disposition:** Confirm whether `backend/app/mcp_server/device_bridge.py` (loopback PoC) will be retired in favor of the UCG daemon or hardened and kept as a lightweight browser companion.
3. **Multi-Org User Switching:** Confirm whether a single user account can belong to multiple `organisations` (requiring an active `X-Org-Id` switcher) or 1:1 user-to-org in M2.
