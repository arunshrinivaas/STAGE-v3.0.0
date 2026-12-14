# STAGE v3.0.0 — Task 3.3: Isolated End-to-End Agent Execution Report

**Date:** 2026-12-13
**Workspace:** STAGE v3.0.0 repository root

---

## 1. Initial Environment & Database Inspection

- **Git Baseline:** Branch `main`, HEAD `611dbb8`, root `q` (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).
- **Existing PostgreSQL Databases (Pre-Task):** `stage_v3`, `stage_v3_mig_test`, `stage_v3_test`, `postgres` (confirmed `stage_v3_ops_demo` did not exist).
- **`stage_v3_mig_test` Baseline:** Alembic `0016_journey_unknown_outcome`; `events=15`, `bookings=74`, `agentic_tasks=61`, `agentic_approvals=84`.
- **Alembic Head:** `0023_sec_pairing_consent_ttl`.

---

## 2. Confirmation of Database Isolation

- **New Isolated Database Created:** `stage_v3_ops_demo` (`postgresql://arun@localhost:5432/stage_v3_ops_demo`).
- **`stage_v3_mig_test` Post-Task Verification:** Alembic `0016_journey_unknown_outcome`; `events=15`, `bookings=74`, `agentic_tasks=61`, `agentic_approvals=84` (byte-for-byte / row-for-row untouched).
- **`stage_v3` and `stage_v3_test`:** Untouched.

---

## 3. Migration Revision

- `alembic upgrade head` executed exclusively against `stage_v3_ops_demo`:
  - Migrated cleanly from `0001_enable_pgvector` through **`0023_sec_pairing_consent_ttl (head)`**.

---

## 4. Synthetic Records Created in `stage_v3_ops_demo`

All synthetic records are clearly labelled `[DEMO]` / `*.demo`:
- **Users (6):** `usr-demo-org` (`ops-demo-org@stage.demo`, `organiser`), `usr-demo-aud` (`ops-demo-aud@stage.demo`, `audience`), `usr-demo-prov` (`ops-demo-prov@stage.demo`, `provider`), and 3 performer users (`usr-demo-p1`, `usr-demo-p2`, `usr-demo-p3`).
- **Venue (1):** `venue-demo-kolkata` (*[DEMO] Heritage Riverfront Amphitheatre*, `Historic Brick Amphitheater`, `Kolkata`, `seated_capacity=200`, `standing_capacity=100`, `is_published=True`, `is_demonstration=True`).
- **Published Layout (1):** `vlay-demo-kolkata` (`status='PUBLISHED'`, `admission_mode='reserved_seating'`, `validated_capacity=200`).
- **Events (2):** `evt-ops-demo-01` (*[DEMO] Monsoon Raga & Strings Showcase*, `Music`, `2026-12-28`, `18:30`, `Kolkata`, `model_1_commercial`, `paid_pass`, `total_seats=200`, `available_seats=195`, `venue_layout_version_id='vlay-demo-kolkata'`) + `evt-ops-demo-conflict` (`2026-12-28`).
- **Simulated Bookings (2):** `bk-demo-1` (`ticket_count=3`) and `bk-demo-2` (`ticket_count=2`) — `5` confirmed tickets matching `200 - 195 = 5`, `is_simulated=True`.
- **Performer Profiles (3) & Formal Applications (3):**
  - `app-demo-1` (`usr-demo-p1`, *[DEMO] Ananya Sen Ensemble*, complete profile/rider)
  - `app-demo-2` (`usr-demo-p2`, *[DEMO] Rohan Das Acoustic*, missing `technical_requirements` & short statement)
  - `app-demo-3` (`usr-demo-p3`, *[DEMO] Kabir Folk Collective*, complete profile/rider)

---

## 5. Event Identifier Used

- **`evt-ops-demo-01`** (*[DEMO] Monsoon Raga & Strings Showcase*).

---

## 6. Exact API Calls & Response Statuses (`stage_v3_ops_demo`)

Executed via `httpx.AsyncClient` against FastAPI `app` bound to `stage_v3_ops_demo`:
- `POST /api/v3/auth/login` (`ops-demo-org@stage.demo`) → **`200 OK`**
- `GET /api/v3/operations/overview` → **`200 OK`**
- `GET /api/v3/operations/events` → **`200 OK`**
- `POST /api/v3/operations/events/evt-ops-demo-01/run` (`{"run_type": "readiness_assessment"}`) → **`200 OK`**
- `GET /api/v3/operations/runs/atask-a86e4cf4f0b6` → **`200 OK`**
- Approval decision endpoint (`POST /api/v3/operations/approvals/{id}/decide`): **Not called** (approval remained `PENDING`).

---

## 7. Specialist Execution Mode per Agent

`gemini_configured = false` (`execution_mode: "deterministic_data_mode"`). No live Gemini or ADK LLM calls were made:
- **Event Operations Agent (`event_operations_agent`):** Deterministic 3-wave DAG orchestrator (`asyncio.gather` + `asyncio.Lock`) and 100-point rubric synthesis.
- **Performer Curation Agent (`performer_curation_agent`):** Deterministic multi-factor applicant scoring + SQL same-date conflict check (`stage_match/tools.py` `calculate_match_score` was attempted, returned `stagematch_used: false` because `venue-demo-kolkata` is in PostgreSQL rather than SQLite).
- **Civic Compliance Agent (`civic_compliance_agent`):** Deterministic venue classification + checklist rules (`civic_assist/tools.py`) + **real ChromaDB semantic RAG retrieval** (`retrieve_civic_guidance_rag`, `retrieval_mode: "chromadb_semantic"`).

---

## 8. Task / Delegation Execution Trace

- **Parent Task:** `atask-a86e4cf4f0b6` (`status: "COMPLETED"`, `8066.45ms`).
  - Transitions enforced by `AgenticRepository.transition_task`: `SUBMITTED -> PLANNING -> READY -> RUNNING -> VERIFYING -> COMPLETED`.
- **DAG Steps (4):**
  1. `astep-8a0faa9abd4f` (`event_operations_agent` / `load_event_operations_context`, `deps: []`, `14.55ms`) → `COMPLETED`
  2. `astep-77aca0223345` (`performer_curation_agent` / `curate_event_performers`, `deps: [astep-8a0faa9abd4f]`, `requires_approval: true`, `8017.52ms`) → `COMPLETED`
  3. `astep-507b0ec1c41f` (`civic_compliance_agent` / `evaluate_civic_compliance`, `deps: [astep-8a0faa9abd4f]`, `requires_approval: false`) → `COMPLETED`
  4. Readiness Synthesis (`event_operations_agent` / `synthesize_event_readiness`, `deps: [astep-77aca0223345, astep-507b0ec1c41f]`, `requires_approval: true`, `0.61ms`) → `COMPLETED`
- **Audit Log Entries (`8` persisted in `agentic_audit_logs`):** `objective.received`, `context.retrieved`, `specialist.assigned` (x2), `decision.produced`, `evidence.retrieved`, `approval.requested`, `task.completed`.

---

## 9. Actual Findings & Evidence References

- **Context Evidence:** `event_id: evt-ops-demo-01`, `venue_id: venue-demo-kolkata`, `layout_id: vlay-demo-kolkata`, `confirmed_bookings: 2` (`5` tickets), `applications_count: 3`, `profiles_inspected: 3`.
- **Performer Curation (`formal_applications`):**
  - `[DEMO] Kabir Folk Collective` (`app-demo-3`, `90/100`, `RECOMMEND_SHORTLIST`)
  - `[DEMO] Ananya Sen Ensemble` (`app-demo-1`, `90/100`, `RECOMMEND_SHORTLIST`)
  - `[DEMO] Rohan Das Acoustic` (`app-demo-2`, `75/100`, flagged `Incomplete statement/pitch`, `Missing technical_requirements`)
- **Civic Compliance (`chromadb_semantic`):**
  - `risk_level: "LOW"`, `unknowns: []`, `4` checklist items (`Municipal Corporation & Heritage Preservation Authority`, `Local Police Intimation / Sound Control Board`, `Venue Facility Operations`, `STAGE Impact Transparency Registry`), `4` ChromaDB RAG sources retrieved.
- **Synthesis Finding:** `FND-CURATION-RANKED` (`category: performer_curation`, `severity: INFO`, `requires_approval: true`).

---

## 10. Readiness Recommendation & Rationale

- **Verdict:** **`GO` (`100 / 100`)**
  - `venue_and_layout`: `25 / 25` (verified venue + published layout `vlay-demo-kolkata`)
  - `ticketing_and_capacity`: `25 / 25` (`scheduled` event, `200` capacity, `2` confirmed simulated bookings)
  - `performer_curation`: `25 / 25` (`3` formal applications ranked, top score `90/100`)
  - `civic_compliance`: `25 / 25` (`0` unknowns, `4` ChromaDB RAG sources retrieved)

---

## 11. Pending Approval Records

- **`aapp-1a5b9f284f28`:**
  - `status`: **`PENDING`** (not auto-approved)
  - `action_category`: `performer_lineup_proposal`
  - `specialist_agent`: `performer_curation_agent`
  - `title`: `"Approve Recommended Lineup Candidate: [DEMO] Kabir Folk Collective"`
  - `expires_at`: `2026-12-14T15:41:59.436581Z`
  - `payload_digest`: `a5c746aa6619dae026361c960839892931ac9314534570ed02de292aadf527d9`

---

## 12. Browser Acceptance Results

- Live read-only UI acceptance on `/dashboard/operations` was completed in Task 3.2 (see screenshots in `docs/acceptance/task-3.2/`).
- **Live Browser Execution Against `stage_v3_ops_demo` (Incomplete — Requires Service Restart Approval):** The running backend on port `8000` is bound to `stage_v3_mig_test` (`0016`), and per task rules ("Do not install dependencies or start/stop services without first establishing that they are necessary and obtaining approval"), no service was restarted or spawned on port `8000`/`8001` to bind the live browser UI to `stage_v3_ops_demo`.

---

## 13. Automated Test Results

- **Backend Pytest** (`test_postgres_task3_agent_operations.py` + 4 regression suites): **24 passed in 10.26s** (0 failed, 0 skipped; mocked DB/RAG/LLM).
- **Frontend `tsc --noEmit`:** `0` errors.
- **Frontend Unit Tests (`node --test tests/*.test.mjs`):** **77 passed, 0 failed**.
- **`git diff --check`:** exited `0`.
- **Root `q`:** `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

---

## 14. Screenshots

- Task 3.2 live Operations Center screenshots:
  - [01-operations-overview-desktop.png](docs/acceptance/task-3.2/01-operations-overview-desktop.png)
  - [02-operations-approvals-tab.png](docs/acceptance/task-3.2/02-operations-approvals-tab.png)
  - [03-operations-journeys-tab.png](docs/acceptance/task-3.2/03-operations-journeys-tab.png)
  - [04-operations-mobile.png](docs/acceptance/task-3.2/04-operations-mobile.png)

---

## 15. Incomplete Items & Limitations

1. **Live Browser Run on `stage_v3_ops_demo`:** Pending explicit approval to point a running backend process at `stage_v3_ops_demo` (instead of `stage_v3_mig_test`) so the browser UI on `localhost:3000` can trigger and render `evt-ops-demo-01` directly.
2. **StageMatch SQLite Coupling:** `app/agents/stage_match/tools.py` (`calculate_match_score`) reads from SQLite `stage.db` rather than PostgreSQL, so `stagematch_used` was `false` for PostgreSQL-only venue `venue-demo-kolkata`.
3. **Runtime Fixes Applied During Isolated Execution:** Real PostgreSQL execution surfaced and resolved 3 bugs in `pg_agent_operations.py`: `VALID_TASK_TRANSITIONS` state transitions (`PLANNING -> READY -> RUNNING -> VERIFYING -> COMPLETED`), `performer_talent_applications` ordering (`applied_at DESC`), `venue_layout_versions` case-insensitive status (`LOWER(status) = 'published'`), and keyword-only `list_approvals_for_task(task_id=task.id)`.
