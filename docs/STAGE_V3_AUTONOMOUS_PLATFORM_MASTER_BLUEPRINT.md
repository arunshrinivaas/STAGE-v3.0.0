# STAGE v3.0.0 — Autonomous Platform Architecture & Product Evolution Master Blueprint

> **Historical / Superseded Notice:** This Milestone 1 planning blueprint predates Tasks 12–27.7 and is preserved for historical context. For the current authoritative architecture and implementation status, see [STAGE_V3_MASTER_ARCHITECTURE.md](STAGE_V3_MASTER_ARCHITECTURE.md), [STAGE_V3_AGENT_ARCHITECTURE.md](STAGE_V3_AGENT_ARCHITECTURE.md), and [STAGE_V3_IMPLEMENTATION_STATUS.md](STAGE_V3_IMPLEMENTATION_STATUS.md).

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Foundation Completed (Tasks 1–10D):** PostgreSQL 16.15 + `pgvector 0.8.6` (`0001_enable_pgvector`, `0002_core_schema`, `0003_identity_sessions`), `BaseAsyncRepository`, `UserRepository`, `UserSessionRepository`, `PostgresAuthService`, `/api/v3/auth/*`.  
**Mode:** Architecture & planning only (no source, database, or dependency modifications).

---

## 1. Product Architecture: From CRUD Dashboards to Autonomous Operations

STAGE evolves from five role-siloed CRUD dashboards into an **Autonomous Event & Social-Impact Operating Platform** where manual coordination is replaced by goal-driven workflows, while deterministic financial (`Decimal` 70/15/15) and pass-verification invariants remain strictly non-LLM.

### 1.1 Domain Pillars & Autonomous vs. Manual Classification

| Domain | Core Capabilities | Autonomous Workflows (Agent-Executed) | Manual / HITL Surfaces |
| :--- | :--- | :--- | :--- |
| **Organiser Operations** | Event creation (Model 1/2/3), cause linking, municipal compliance, settlements | Draft event + compliance checklist + municipal letter from a natural-language brief; auto-monitor ticket velocity | Final event publish, municipal submission (`Submitted`), settlement execution |
| **Performer Management** | Venue discovery, pitch submission, technical riders, Model 2 talent apps | Match performer profile + local rider (`~/STAGE_Workspace`) to open venues/calls; flag schedule conflicts | Final pitch submission, contract/terms sign-off |
| **Venue / Provider Management** | Space listing, availability, incoming pitch review, gate check-in | Score incoming pitches deterministically (`StageMatch`), draft approval/return notes, detect double-bookings | Approve/reject/return pitch, unpublish venue, gate QR scan |
| **Audience Experience** | Discovery, multi-attendee passes, reminders, local calendar sync | Personalized event/cause curation, automatic reminder & `.ics` / local calendar sync | Ticket checkout/cancellation, voluntary donation |
| **Cause & Fundraising** | Campaign lifecycle, impact ledger, donor transparency | Predictive shortfall alerts, automated impact audit reports, donor update drafts | Pause/withdraw campaign, financial disbursement |
| **Sponsorship & Opportunity Marketplace** *(New v3)* | Brand/patron cause-sponsorship matching, open talent & grant calls | Proactive sponsor-to-cause matching, sponsorship proposal drafting | Sponsor commitment & fund transfer approval |
| **Autonomous Event Operations** | Cross-role pre-event readiness, DLQ/outbox health, post-event reconciliation | Pre-event readiness sweeps (T-21d permits, T-24h reminders), post-event settlement prep | Incident redrive (`ops.redrive_event`), manual overrides |

---

## 2. Hybrid Multi-Agent Architecture (Google ADK + Selective CrewAI)

**Architectural Rule:** **Google ADK** is the single primary runtime, router, session manager, and control plane. **CrewAI** is integrated *selectively* as a bounded collaborative sub-runtime for multi-perspective creative/analytical tasks (e.g., sponsorship pitch synthesis, multi-angle campaign strategy) and **never** duplicates ADK routing, session state, or tool authorization.

```mermaid
flowchart TB
    User["User / Trigger (HTTP, Kafka, Cron)"] --> ADK["Google ADK Primary Orchestrator (Supervisor)"]
    ADK --> Reg["Dynamic YAML Agent Registry"]
    ADK --> ToolReg["Central Typed Tool Registry (RBAC + Policy + Idempotency)"]
    ADK --> WF["Durable Workflow Engine (PostgreSQL)"]

    ADK -->|"Bounded TaskEnvelope"| ADKSpec["ADK Specialists (Venue, Civic, Finance, Ops, LocalOperator)"]
    ADK -->|"Bounded TaskEnvelope via UCG/A2A"| Crew["Selective CrewAI Collaborative Crews (Campaign Strategy, Sponsorship)"]

    ADKSpec --> ToolReg
    Crew -->|"Strictly via shared adapter"| ToolReg
    ToolReg --> HITL["Human Approval Service"]
    ToolReg --> MCP["MCP Servers"]
    ToolReg --> UCG["UCG Device Gateway"]
    ToolReg --> PG["PostgreSQL + pgvector"]
    ADK & Crew --> Trace["Unified OpenTelemetry + Token/Cost Ledger"]
```

### 2.1 Core Control-Plane Components
- **Dynamic Agent Registry:** Versioned YAML manifests (`agent_manifests`, `agent_manifest_versions`) declaring `agent_id`, `runtime` (`adk` | `crewai`), `capabilities`, `input_schema`, `output_schema`, `allowed_tools`, `required_roles`, `model_profile`, `token_budget`, `timeout_s`, and `max_delegation_depth`.
- **Standardised Task Envelopes (`AgentTaskEnvelope`):** Agents exchange concise structured JSON artifacts (`<= 4 KB`) containing `workflow_id`, `task_id`, `parent_task_id`, `correlation_id`, `from_agent`, `to_agent`, `actor_context`, `task_type`, `structured_input`, `expected_output_schema`, `priority`, `deadline`, `status`, `retry_count`, `idempotency_key`, `created_at` — never raw conversation dumps.
- **UCG-Based Cross-Framework Communication:** CrewAI crews are wrapped behind an ADK-compatible `CrewExecutorTool` that accepts an `AgentTaskEnvelope`, injects read-only/scoped tools from the **Shared Tool Registry** (enforcing the caller's `ActorContext`), and returns a schema-validated `AgentTaskResult`.
- **Shared Tool Registry:** Single chokepoint enforcing Pydantic input validation, `ActorContext` RBAC, risk tier (`read` / `draft` / `reversible` / `consequential`), idempotency keys, and HITL gates.
- **Failure Recovery, Budgets & Tracing:** Zero retries on mutating tools (`partial_failure` + audit); max 2 retries on read-only transient errors; per-workflow token/USD ceilings; unified OpenTelemetry `trace_id` across ADK, CrewAI, MCP, and UCG.

---

## 3. STAGE Local Runtime (macOS-First Companion)

Evolves `backend/daemon/stage_daemon.py` + `app/ucg/` into a **cross-platform Local Runtime** (macOS native adapters first, pluggable Linux/Windows adapters via `daemon/adapters/base.py`).

### 3.1 Capabilities & Action Classification
| Tier | Capabilities | Execution Policy |
| :--- | :--- | :--- |
| **1. Read-Only** | Capability discovery, `~/STAGE_Workspace` file search/read, local calendar free/busy check, OS notification status | Allowed automatically if adapter `allow_read = 1` |
| **2. Draft** | Draft Apple Notes / Mail composer / `.ics` file in `~/STAGE_Workspace/drafts/` | Allowed without blocking; clearly marked `DRAFT` |
| **3. Reversible** | Create local calendar event, create Apple Reminder, sync pass to local wallet/folder | Requires user consent or scoped `allow_mutate = 1` + idempotency key |
| **4. Consequential** | Browser automation form submission, sending emails, modifying/deleting existing local files, desktop app actions | **Mandatory one-time `ucg_approval_tokens` with `action_digest` + UI preview** |

### 3.2 Transport, Security & Offline Behavior
- **MCP + UCG Convergence:** Local runtime exposes capabilities over outbound authenticated WebSocket (`/api/ucg/ws`) using SHA-256 hashed `stg_dev_*` tokens stored in macOS Keychain (`STAGE_UCG`), wrapped into the backend **Shared Tool Registry** as `ucg.*` / local MCP tools.
- **Strict Containment:** `SecuritySandbox` enforces `realpath` containment within `~/STAGE_Workspace`, bans arbitrary shell execution (`sh`/`bash`/`subprocess` from agent params), and logs every call in `ucg_audit_ledger`.
- **Offline & Reconnection:** Exponential-backoff WebSocket reconnect; queued outbound syncs (e.g., booking calendar sync) buffered via Kafka/PostgreSQL `user_reminders` and reconciled on reconnect using `idempotency_key`.

---

## 4. Autonomous Workflow Engine

Backed by PostgreSQL (`workflow_runs`, `workflow_tasks`, `human_approvals`), **Redis**, and **Apache Kafka** (no additional brokers or workflow engines introduced):

1. **Goal Interpretation & Planning:** Supervisor classifies intent; deterministic fast paths execute immediately (0 LLM tokens); multi-step goals emit a DAG of `workflow_tasks`.
2. **Execution Patterns:** Sequential pipelines, `asyncio.gather` parallel fan-out, conditional branching, and long-running background workflows dispatched via Kafka topic `stage.agent.tasks`.
3. **Checkpoints & Resumability:** Every `workflow_task` state transition (`pending` -> `running` -> `waiting_approval` -> `completed` | `failed`) persists `structured_output_json` to PostgreSQL so interrupted workflows resume without re-executing completed steps.
4. **Redis & Kafka Justification:**
   - **Redis:** Short-lived working memory (`wf:{id}:ctx`, TTL 2h), distributed worker locks (`SET NX PX`), sliding-window rate limits, and venue/manifest cache.
   - **Kafka:** Durable outbox domain events (`stage.events`), async long-running agent tasks (`stage.agent.tasks`), notifications, analytics, and DLQ/redrive.

---

## 5. Intelligence Capabilities (Prioritised)

| Priority | Capability | Data Required | Agent / Deterministic Split | Automation & Business Value |
| :--- | :--- | :--- | :--- | :--- |
| **P0 (Wave 1)** | **Performer & Venue Matching** | `stage_venues`, `performance_requests`, `~/STAGE_Workspace` riders | Deterministic `calculate_match_score` + `venue_intelligence` synthesis | Cuts booking coordination time by ~70% |
| **P0 (Wave 1)** | **Persistent User & Org Memory** | `memory_records` (`working`/`episodic`/`semantic`/`profile`, `vector(384)`) | `pgvector` hybrid retrieval + deterministic `ActorContext` SQL isolation | Eliminates repetitive prompting across sessions |
| **P0 (Wave 1)** | **Contract / Civic Compliance Assist** | `DOC-CIVIC-001..N`, `stage_venues`, `municipal_intimation_documents` | `pgvector` RAG + deterministic checklist/template + `civic_compliance` | Prevents missed municipal deadlines; zero fabricated citations |
| **P1 (Wave 2)** | **Autonomous Campaign Management** | `causes`, `events`, `financial_settlements`, `bookings` | `campaign_strategist` (ADK/CrewAI) + deterministic `Decimal` 70/15/15 | Automates Model 1/2/3 setup & shortfall alerts |
| **P1 (Wave 2)** | **Opportunity & Sponsorship Matching** | `causes`, `performer_talent_applications`, sponsor profiles | `pgvector` semantic match + `performer_intelligence` / `campaign_strategist` | Unlocks recurring cause funding & artist gigs |
| **P1 (Wave 2)** | **Predictive Operational Monitoring** | `event_outbox`, `consumer_dead_letter_events`, `pass_checkins`, `agent_traces` | Deterministic threshold rules + `operations` root-cause diagnosis | Proactive DLQ & capacity anomaly alerts |
| **P2 (Wave 3)** | **Predictive Fundraising & Trust/Impact Scoring** | Historical `contributions`, `settlement_ledger`, NGO verification tiers | Deterministic ledger metrics + regression/heuristics + `impact_finance` | Credible donor transparency & target forecasting |
| **P2 (Wave 3)** | **Audience Intelligence & Personalised Recs** | `user_saved_events`, `bookings`, `user_settings` | Deterministic SQL/vector filtering + `audience_growth` | Higher ticket conversion & repeat attendance |
| **P3 (Future)** | **Voice Interaction** | Audio stream -> STT/TTS + `ActorContext` | Speech adapter -> Supervisor | Hands-free performer/gate-scanner workflows |

---

## 6. UI/UX Architecture

**Core Principle:** Expose **outcomes, decisions, and approvals** — never internal agent plumbing to end users.

- **Preserved Design System:** Retain STAGE's editorial light/dark palette (`#FAFAF7`, `#C85A32` terracotta, `--font-serif` + `--font-sans` in `globals.css`) and WCAG-accessible responsive layouts.
- **Three Clean Surfaces (Replacing Fragmented Copilot Widgets):**
  1. **Context-Aware Role Workspaces:** Existing `/dashboard/{performer,provider,audience,organiser}` streamlined around action cards rather than raw forms.
  2. **Unified Conversational Workspace (Slide-Over / Command):** Single authenticated `ActorContext`-bound assistant (fixing `command/page.tsx` `"usr-aarav"` hardcoding) with progressive disclosure (concise answer first, expandable citations/steps).
  3. **Unified Task & Approval Centre + Background Execution:** Shows in-flight background workflows, proactive notifications, and one-click Approve/Reject cards for pending HITL actions.
- **Dedicated Admin/Ops Console (`/dashboard/ops`):** Separated strictly for `admin`/`ops` roles — exposes Agent Registry, Workflow DAGs, Inter-Agent Traces, Tool Invocations, Approval Queue, Memory/RAG Inspector, Token/Cost Ledger, and Latency/DLQ Analytics.

---

## 7. Performance Architecture & Measurable SLAs

- **Fast Deterministic Paths:** CRUD, venue search, `Decimal` 70/15/15 previews, and QR pass checks bypass LLMs (`0` tokens, `< 50ms` p95).
- **Model Routing:** `gemini-2.5-flash` for routing/search/UCG; `gemini-2.5-pro` only for complex strategy/ops diagnosis.
- **Semantic Caching & Context Compression:** Redis caches venue/manifest/RAG queries; A2A envelopes pass `<= 4 KB` structured summaries.
- **Measurable Targets:**
  - Deterministic API p95: `< 80 ms` | Cached search p95: `< 25 ms`
  - AI SSE First-Token / Ack Latency: `< 500 ms` | Single-agent turn p95: `< 4.0 s` | Multi-agent workflow p95: `< 12.0 s`
  - Per-workflow token ceiling: `15,000` tokens (hard stop) | Hard workflow deadline: `60 s` | Cost tracking per `workflow_id` & `org_id`.

---

## 8. Database & Migration Strategy (Accounting for All 18 `users(id)` FKs)

From Tasks 1–10D, **18 SQLite tables** carry foreign keys referencing `users(id)` (`PRAGMA foreign_keys = ON`):
1. `user_sessions` (PostgreSQL `0003` ready)
2. `user_settings`
3. `performer_profiles`
4. `stage_venues` (`provider_id`)
5. `causes` (`organizer_id`)
6. `events` (`organiser_id`)
7. `bookings` (`user_id`)
8. `notifications` (`recipient_id`)
9. `user_reminders`
10. `digital_passes`
11. `user_devices`
12. `ucg_approval_tokens`
13. `ucg_audit_ledger`
14. `user_saved_events`
15. `user_notification_reads`
16. `cause_change_history` (`actor_id`)
17. `performer_talent_applications` (`performer_id`)
18. `municipal_intimation_documents` (`organiser_id`)

```mermaid
flowchart LR
    M1["1. Venues, Causes & Profiles\n(stage_venues, causes, performer_profiles, user_settings)"] --> M2["2. Events, Requests & Talent\n(events, performance_requests, performer_talent_applications, municipal_docs)"]
    M2 --> M3["3. Bookings, Passes & Finance\n(bookings, digital_passes, pass_checkins, contributions, settlements, ledger)"]
    M3 --> M4["4. Outbox, Notifications, UCG\n(event_outbox, processed_events, notifications, reminders, user_devices, ucg_*)"]
    M4 --> M5["5. ETL + Integrity Gate\n(Migrate users + active sessions + 32 tables)"]
    M5 --> M6["6. Identity Cutover\n(Switch /api/auth/* & /api/users/* to PostgreSQL)"]
```

### Mandatory Sequencing Rule
- **No production identity cutover** while any SQLite table still enforces `REFERENCES users(id)`.
- **Order:** Implement PostgreSQL repositories/services for Groups 1–4 -> Run idempotent `stage.db -> PostgreSQL` ETL (migrating `users`, non-expired `user_sessions` as `token_hash` with `token=NULL`, and all 32 tables with `COALESCE` for tightened `NOT NULL` defaults) -> Pass **Referential-Integrity & Financial Reconciliation Gate** (`SUM(credit) == SUM(debit)`, 0 orphan FKs, all `bcrypt`/SHA-256 hashes verify) -> Cut over all 13 auth-dependent routers + `/api/auth/*` + `/api/users/*` atomically.
- **Rollback:** Pre-cutover snapshot of `stage.db`; config/route revert if triggered before post-cutover writes diverge.

---

## 9. Security & Governance

- **Identity & Auth:** Eliminate `X-STAGE-Role`, `ADMIN_DEV_SECRET`, and hardcoded `SIGNING_SECRET` fallback; gate `demo-login` to `STAGE_ENV=local_demo`; enforce `get_pg_current_user` on all protected & `/api/ai/*` endpoints (and replace hardcoded `"usr-aarav"` in `command/page.tsx`). Future milestone upgrades opaque tokens to short-lived JWT + rotating `HttpOnly` refresh cookies (`Argon2id` password re-hash on login).
- **Org & Tool RBAC:** Immutable `ActorContext(user_id, org_id, role, scopes, trace_id)` checked at HTTP route, Agent Manifest, Tool Registry, and SQL `org_id` row filter levels.
- **Containment & Audit:** Prompt-injection delimiters separating system/user/RAG-UCG data; `human_approvals` for consequential actions; immutable `tool_invocations`, `ucg_audit_ledger`, and `agent_traces`.

---

## 10. Prioritised Execution Roadmap

| Milestone | Tier | Objective & Scope | Key Dependencies | DB / Schema Changes | Tests & Acceptance Criteria | Risks & Rollback |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **M2: Domain Repositories & ETL Cutover** | **Essential Foundation** | Port remaining 30 tables to async PostgreSQL repositories; execute ETL + reconciliation; cut over `/api/auth/*`, `/api/users/*`, and all domain routers; secure `/api/ai/*` & `command/page.tsx`. | Tasks 1–10D | None to `0001`–`0003`; add `organisations` & `org_memberships` in `0004` | 0 SQLite FK/runtime calls in prod; `SUM(credit)==SUM(debit)`; `X-STAGE-Role` returns `401`; Playwright E2E passes. | Risk: SQL dialect drift (`FOR UPDATE` lock ordering). Rollback: pre-cutover `stage.db` snapshot + router revert. |
| **M3: Agentic Control Plane & Durable Workflows** | **Essential Foundation** | Implement YAML Agent Registry, Shared Typed Tool Registry, `AgentTaskEnvelope`, PostgreSQL ADK `SessionService`, `workflow_runs`/`tasks`, `human_approvals`, `pgvector` Civic RAG, real SSE streaming. | M2 | `0005_agent_control_plane` & `0006_memory_pgvector_rag` | Manifest validation; RBAC blocks unauthorized tools; HITL pauses/resumes workflows; `pgvector` RAG matches `DOC-CIVIC-001..004`. | Risk: ADK `BaseSessionService` async integration. Rollback: feature-flag fallback to v2 `agent_service`. |
| **M4: Observability, Budgets & Kafka Workflows** | **High-Value** | Add OpenTelemetry tracing, `agent_traces`, token/USD budgets, Redis rate limits & semantic cache, Kafka `stage.agent.tasks` async workers. | M3 | `agent_traces` columns/indexes | Token budget halts runaway loops; Kafka async tasks resume durable workflows; Redis rate-limit 429s verified. | Risk: Kafka consumer lag. Rollback: disable async task topic, run inline. |
| **M5: Hybrid CrewAI + Wave 2 Intelligence & v3 UI** | **High-Value** | Integrate selective CrewAI executor via UCG/A2A; launch `campaign_strategist`, `performer_intelligence`, `audience_growth`; decompose `StageStoreContext.tsx`; ship Unified Approval Centre & Admin Ops Console. | M3, M4 | Sponsorship & intelligence tables (`0007`) | CrewAI respects Tool Registry RBAC; zero mock data in prod frontend; Ops Console renders live traces & approvals. | Risk: Frontend context refactor regressions. Rollback: incremental route-by-route UI cutover. |
| **M6: Local Runtime Expansion & Voice** | **Optional Enhancement** | Harden macOS Local Runtime (drafts, browser approval gates), add Linux/Windows adapters, predictive fundraising/trust scoring, voice interface. | M5 | Optional analytics/scoring views | Local consequential actions require `ucg_approval_tokens`; cross-OS adapter tests pass. | Risk: OS permission prompts. Rollback: disable mutating local adapters. |

---

## 11. STAGE VenueView (Interactive Venue Digital Twin & Cinema-Style Seating)

VenueView is integrated as a first-class v3 product capability on top of M2's PostgreSQL `stage_venues`, `events`, `bookings`, and `digital_passes` foundations (scheduled across **M5+ / M6** without interrupting M2):
- **Reusable Digital Twins:** Versioned `venue_layouts` (external GLB assets + PostgreSQL metric metadata/bounds) with `event_stage_configs` overlays.
- **Seating & Concurrency:** Cinema-style numbered seats (`A1`, `B1`, sections, balconies, accessibility/obstruction flags) and general-admission zones in `event_seat_inventory`, governed by PostgreSQL `SELECT ... FOR UPDATE` row locks, idempotent holds, and immutable layout protection once reservations exist.
- **Visualisation Modes & Accuracy:** Seamless switching across `2D` (universal accessible fallback), `3D Explorer`, `First-Person Sightline`, `AR` (`WebXR`), and `VR` (`WebXR`), with explicit `calibration_status` disclosures.
- **Deterministic Agent Boundary:** Agents may assist with layout validation and seat recommendations, but **never** probabilistically allocate seats or compute `Decimal` pricing/settlements.
- **Full Specification:** See [STAGE_V3_TASK_13B_ARCHITECTURE_INTEGRATION.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_13B_ARCHITECTURE_INTEGRATION.md).

---

## 12. Migration Sequence Correction Addendum (Tasks 13A & 13B)

Per [STAGE_V3_TASK_13A_WAVE_0_READINESS_REVIEW.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_13A_WAVE_0_READINESS_REVIEW.md) and [STAGE_V3_TASK_13B_ARCHITECTURE_INTEGRATION.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_13B_ARCHITECTURE_INTEGRATION.md):
- **Repository Readiness != Runtime Cutover:** Task 13 implements and tests PostgreSQL **repositories only** (`OutboxRepository`, `KafkaConsumerRepository`, `NotificationRepository`, `CacheMetadataRepository`) against `stage_v3_mig_test` with **zero runtime cutover** and **no dual writes**.
- **Atomic Coupling Preserved:** `event_outbox` cuts over per-producer; `notifications`/`user_notification_reads` wait for `users` + producers; `processed_events` stays transactionally coupled to consumer targets + Kafka offset commits; `platform_cache_metadata` cuts over atomically with `stage_venues` + Redis version bump.
