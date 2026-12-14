# STAGE v3.0.0 — Task 3.1: Live Agent Operations Center Acceptance Report

**Date:** 2026-12-13
**Scope:** Read-only live acceptance and diagnostic audit of the Agent Operations Center (`/dashboard/operations` and `/api/v3/operations/*`). No database writes, no service restarts, no code edits, and no persistent operations assessments were executed.

---

## 1. Browser and UI Acceptance Results

Browser acceptance was executed against the running Next.js frontend (`http://localhost:3000`) and FastAPI backend (`http://localhost:8000`) using Brave via Chrome DevTools Protocol (`http://127.0.0.1:9222`).

- **RBAC Enforcement (Audience Role):** When signed in as an `audience` user, `/dashboard/operations` rendered the role-guard alert (`"Organiser or Admin role is required to trigger Operations Center runs and decide approvals."`) and backend calls to `/api/v3/operations/{overview,events,journeys}` returned `403 Forbidden`.
- **Organiser Sign-In (`organizer@deltamelody.org`):**
  - `GET /api/v3/operations/journeys` returned `200 OK` (`[]`).
  - `GET /api/v3/operations/overview?limit=25` returned `500 Internal Server Error` (browser displayed `"Failed to fetch"` alert banner).
  - `GET /api/v3/operations/events` returned `500 Internal Server Error`.
- **Rendered Sections Observed:**
  - Header & execution mode badge (`data-testid="ops-execution-mode"`): rendered `Mode: deterministic_data_mode`.
  - Section A (`ops-agent-overview`): rendered header `A. AGENT ENSEMBLE & PORTABILITY (3 ACTIVE · 2 FUTURE-READY)` and portability pills (`PostgreSQL + ChromaDB RAG: Ready`, `macOS UCG: Optional / Portable Mode`). **Blocker:** Because `/api/v3/operations/overview` returned `500`, `overview` state remained `null` and the 3 active + 2 future-ready agent cards did not render in the live UI.
  - Section B (`ops-event-controls`): rendered the event `<select>` and the 3 action buttons (`Start Readiness Assessment`, `Start Performer Curation`, `Start Civic Compliance`), but the event dropdown had `0` options (`eventOptionsCount: 0`) because `/api/v3/operations/events` returned `500`.
  - Sections C, D, E: remained in initial prompt state (`"Select an event above and click Start Readiness Assessment..."`), as no assessment was triggered.
  - Section F (`ops-approval-center`, Approvals tab): rendered `"No pending consequential approvals."`
  - Section G (`ops-journeys-view`, Journeys tab): rendered `"No persisted post-booking journeys found for this account yet."`
  - Navigation: `DashboardShell` top `NAV_TABS` was not visible for the non-admin `organiser` role (`hasAgentOpsNav: false`).
  - Responsive layout (`390x844` mobile): stacked cleanly without horizontal overflow; the floating bottom-right `AI Assistant` button overlaps the bottom edge of Section B when scrolled near the bottom.
  - Console errors: `0` JS errors (only 1 Next.js smooth-scroll `warning`). Network errors under Organiser session: `403` on `/api/v3/talent/applications/my` (2x, expected for non-performer) and `500` on `/api/v3/operations/overview` and `/api/v3/operations/events`.

---

## 2. Screenshots and Paths

All screenshots were captured read-only from the live Brave session:

- Desktop Overview & Event Controls: [01-operations-overview-desktop.png](docs/acceptance/task-3.1/01-operations-overview-desktop.png)
- Desktop Approvals Tab: [02-operations-approvals-tab.png](docs/acceptance/task-3.1/02-operations-approvals-tab.png)
- Desktop Booking-to-Journey Tab: [03-operations-journeys-tab.png](docs/acceptance/task-3.1/03-operations-journeys-tab.png)
- Mobile Responsive (`390x844`): [04-operations-mobile.png](docs/acceptance/task-3.1/04-operations-mobile.png)

---

## 3. Selected Real Demo Event

Based on read-only inspection of `stage_v3_mig_test`:

- **Selected Event ID:** `evt-01` — *"Echoes of the Ghats: Sitar & Cello Dialogue"*
- **Suitability:**
  - Valid venue association: `venue-01` (*The Vault Amphitheater*, `Historic Brick Amphitheater`, address `14 River Heritage Way`, `Kolkata`, `venue_published: true`, `seated_capacity: 140`, `standing_capacity: 200`).
  - Published 3D VenueView layout linked: `venue_layout_version_id = vlay-120de25294c0`.
  - Known seating & booking activity: `total_seats = 30`, `available_seats = 19`, `11` confirmed/active bookings (`status = scheduled`, `event_model = model_1_commercial`).
  - CivicAssist RAG corpus coverage: `retrieve_civic_guidance_rag(query="Kolkata amphitheater performance sound curfew crowd safety", city="Kolkata", max_evidence_items=3)` returned **3 verified sample documents** (`matched_documents_count: 3`, `retrieval_mode: chromadb_semantic`, `insufficient_evidence: False`, including `DOC-CIVIC-003`).
  - **Data Gap Noted:** `performer_talent_applications` currently has `0` rows across the database (`performer_profiles` has `6` rows), so Performer Curation will evaluate candidate profiles rather than formal applications unless an application is seeded in a disposable test run.

---

## 4. Actual Database and Migration State

- **Git State:** Branch `main`, HEAD `611dbb8`, root `q` intact (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).
- **Configured `backend/.env`:** Only sets `DATABASE_PATH=./stage.db` (no `DATABASE_URL`).
- **Running Backend Process:** Started with `DATABASE_URL` pointing to local PostgreSQL `localhost:5432`, database `stage_v3_mig_test` (credentials omitted).
- **Database Comparison:**
  - `stage_v3_mig_test`: Alembic revision `0016_journey_unknown_outcome` (codebase head is `0023_sec_pairing_consent_ttl` — **7 revisions behind**). Contains `events`, `stage_venues`, `venue_layout_versions` (14), `bookings` (74), `performer_profiles` (6), `performer_talent_applications` (0), and `agentic_*` tables at `0016` schema.
  - `stage_v3`: No `alembic_version` table (`UndefinedTableError`).
- **Auxiliary Services:**
  - Redis (`127.0.0.1:6379`): reachable (`redis_url_set: True`).
  - Kafka (`127.0.0.1:9092`): reachable (`kafka_bootstrap_set: True`).
  - ChromaDB (`chromadb`): installed and operational (`chromadb_semantic` retrieval returned 3 documents).
  - Google ADK (`google.adk`): installed, `gemini_configured: False` (`deterministic_data_mode`).

---

## 5. Agent Execution and Reasoning Classification

Inspection of `backend/app/services/pg_agent_operations.py`:

| Agent | Execution Type | ADK LLM Reasoning? | StageMatch Tools? | CivicAssist RAG? | PostgreSQL Reads / Writes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `event_operations_agent` (Primary Orchestrator) | Deterministic 3-wave DAG orchestrator (`asyncio.gather` + `db_lock`) & weighted 100-point rubric | **No** (always deterministic Python; `execution_mode` label only reflects Gemini key presence) | No | No | Reads `events`, `stage_venues`, `bookings`, `venue_layout_versions`, `performer_talent_applications`, `performer_profiles`; writes `agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_audit_logs` |
| `performer_curation_agent` | Deterministic heuristic scoring (art form, city, bio length, same-date conflict check) | **No** | **No** (does not invoke `app/agents/stage_match/tools.py`) | No | Reads `events` (same-date conflicts) + context data; writes step output & audit log |
| `civic_compliance_agent` | Deterministic venue classification + checklist rules + ChromaDB RAG call | **No** | No | **Intended, currently broken** (wrong kwarg `top_k=4` & wrong result keys) | Reads context data; writes step output & audit log |

---

## 6. Tool and RAG Integration Status

- `classify_venue()` and `generate_permission_checklist()` (`app/agents/civic_assist/tools.py`): signature-compatible after Task 3 fix; operational.
- `retrieve_civic_guidance_rag()` (`app/agents/civic_assist/rag.py`): ChromaDB semantic corpus is healthy (`3` documents returned for Kolkata), **but** `pg_agent_operations.py` calls it with unsupported `top_k=4` (actual parameter: `max_evidence_items`) and reads `rag_res.get("results", [])` / `rag_res.get("status")` instead of `retrieved_evidence` / `retrieval_mode` / `missing_information`.
- `stage_match` tools (`app/agents/stage_match/tools.py`): **Not wired** into `performer_curation_agent`.

---

## 7. Persistence and Approval Behaviour

- **Persistence:** `run_event_operations()` persists task, 4 DAG steps (`read_context`, `performer_curation`, `civic_compliance`, `readiness_synthesis`), `PENDING` approvals, and audit logs via `AgenticRepository`.
- **Approval Enforcement:** `decide_approval()` enforces `404` for missing ID, `403` for non-owner non-admin, and `409` on replay of non-`PENDING` approvals, and writes `approval.approved` / `approval.rejected` audit entries. Consequential actions (shortlist/remediation) are proposed as `PENDING` approvals and never auto-executed.

---

## 8. Errors and Blockers Identified

1. **Blocker 1 — Database Migration Lag (`0016` vs `0023`):** Running DB `stage_v3_mig_test` is at `0016_journey_unknown_outcome`, missing `agentic_approvals.expires_at`, `agentic_approvals.payload_digest`, and `agentic_task_steps.delegation_id`. This causes `GET /api/v3/operations/overview` (and `create_approval` / `create_step`) to fail with `500 Internal Server Error` (`UndefinedColumnError`).
2. **Blocker 2 — SQL Column Mismatches in `pg_agent_operations.py`:**
   - Queries `events.total_capacity` and `events.is_published` (actual columns: `total_seats`, `status`), causing `GET /api/v3/operations/events` to return `500`.
   - Reads `venue.get("capacity")` (actual columns: `seated_capacity`, `standing_capacity`).
   - Queries `performer_profiles ORDER BY updated_at DESC` (actual table only has `created_at`).
3. **Blocker 3 — CivicAssist RAG Call & Key Mismatch:** `retrieve_civic_guidance_rag(..., top_k=4)` raises `TypeError` at runtime, and `rag_res.get("results", [])` misses `retrieved_evidence`.
4. **Blocker 4 — `DashboardShell` Navigation Visibility:** `Agent Operations` tab in `NAV_TABS` did not appear for the `organiser` role in the live UI (`hasAgentOpsNav: false`).
5. **Data Gap:** `performer_talent_applications` has `0` rows in `stage_v3_mig_test`.

---

## 9. Exact Steps for a Live Demo (Once Blockers 1–3 Are Resolved)

1. Upgrade the target database to Alembic head (`0023_sec_pairing_consent_ttl`) and ensure `pg_agent_operations.py` aligns with `events` (`total_seats`, `status`), `stage_venues` (`seated_capacity`, `standing_capacity`), `performer_profiles` (`created_at`), and `retrieve_civic_guidance_rag` (`max_evidence_items`, `retrieved_evidence`).
2. Sign in at `/login` as `organizer@deltamelody.org` (or `admin@stage.live`).
3. Navigate to `/dashboard/operations`.
4. Confirm `A. AGENT ENSEMBLE & PORTABILITY` shows all 3 `ACTIVE` and 2 `FUTURE READY` agent cards and `Mode: deterministic_data_mode` (or `adk_llm_assisted` if Gemini key is configured).
5. Select `evt-01` (*Echoes of the Ghats: Sitar & Cello Dialogue*) in `B. Event Operations Control` and click **Start Readiness Assessment**.
6. Inspect the 4-node DAG (`ops-execution-graph`), audit timeline (`ops-execution-timeline`), readiness score & RAG evidence (`ops-results-evidence`), and approve/reject a proposal in `F. Organiser Approval Center`.

---

## 10. Disposable Execution Test Feasibility

- **Can a safe disposable execution test be run?** **Yes, conditionally** — PostgreSQL on `localhost:5432` is running and accessible, and `stage_v3_mig_test` is already a separate test database (not `stage_v3`), **but** running `run_event_operations()` against `stage_v3_mig_test` as-is will fail due to Blockers 1–3 above.
- **Recommended Safe Path (with approval):** Create a fresh disposable database (e.g., `stage_v3_task3_accept`), run `alembic upgrade head` to `0023_sec_pairing_consent_ttl`, fix Blockers 2–3 in `pg_agent_operations.py`, run the full live execution test against `evt-01`, and drop only the disposable database afterward.
