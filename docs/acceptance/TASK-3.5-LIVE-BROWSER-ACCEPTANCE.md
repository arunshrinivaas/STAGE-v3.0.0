# STAGE v3.0.0 — Task 3.5: Live Browser Acceptance Report

**Date:** 2026-12-13
**Workspace:** STAGE v3.0.0 repository root

---

## 1. Isolated Service Configuration & Ports

- **Isolated Backend (`127.0.0.1:8001`):**
  - PID: **`47575`** (Uvicorn, `STAGE_SKIP_STARTUP_SEED=1`, `DATABASE_URL` pointing exclusively to `stage_v3_ops_demo`, `CORS_ORIGINS` including `localhost:3001` / `127.0.0.1:3001`).
  - `GET http://127.0.0.1:8001/docs` → `200 OK`
  - `GET /api/v3/operations/overview` → `200 OK` (`active=3`, `compat=full_0023`)
  - `GET /api/v3/operations/events` → `200 OK` (`events=2`)
- **Isolated Frontend (`localhost:3001`):**
  - PID: **`47408`** (`next dev -p 3001`, `NEXT_DIST_DIR=".next_ops_demo"`, `NEXT_PUBLIC_API_URL="http://127.0.0.1:8001"`).
- **Original Services Untouched:** Port `8000` (`stage_v3_mig_test`) and Port `3000` were not stopped, restarted, or modified.

---

## 2. Browser Authentication & Navigation

- Opened `http://localhost:3001/login` in Brave (CDP `http://127.0.0.1:9222`), signed in as `[DEMO] Cause Organiser` (`ops-demo-org@stage.demo`), and navigated to `http://localhost:3001/dashboard/operations`.
- Verified:
  - `Agent Operations` navigation tab visible (`hasAgentOpsNav: true`).
  - `Mode: deterministic_data_mode` badge displayed.
  - All `3` `ACTIVE` agents (`Event Operations Agent`, `Performer Curation Agent`, `Civic Compliance Agent`) and `2` `FUTURE READY` agents (`Audience Demand & Capacity Optimisation Agent`, `Financial & Social Impact Auditor Agent`) displayed.
  - Event selector populated with `evt-ops-demo-01` (*[DEMO] Monsoon Raga & Strings Showcase*).

---

## 3. UI-Triggered Assessment & Persisted Database Verification

Clicked **Start Readiness Assessment** (`ops-run-readiness-btn`) with `evt-ops-demo-01` selected, invoking `POST http://127.0.0.1:8001/api/v3/operations/events/evt-ops-demo-01/run`:

- **New Persisted Task ID:** **`atask-90db93ee63d2`** (`status: COMPLETED`, `15676.92ms`, `deterministic_data_mode`)
- **Previous Runs Retained Untouched:** `atask-a86e4cf4f0b6` and `atask-97adb04e9b48`.
- **5-Step DAG Persisted in `agentic_task_steps`:**
  1. `astep-f919eb436b0d` (`read_context`, `event_operations_agent`) → `COMPLETED`
  2. `astep-a358e0e1f268` (`event_operations_assessment`, `event_operations_agent`, Wave 2) → `COMPLETED`
  3. `astep-582a638761a9` (`performer_curation`, `performer_curation_agent`, Wave 2, `requires_approval: true`) → `COMPLETED`
  4. `astep-a8162ec1aa54` (`civic_compliance`, `civic_compliance_agent`, Wave 2) → `COMPLETED`
  5. `astep-5d29cf2826e9` (`readiness_synthesis`, `event_operations_agent`, Wave 3, `requires_approval: true`) → `COMPLETED`
- **Audit Logs:** `10` entries persisted in `agentic_audit_logs`.

---

## 4. Specialist Outputs, StageMatch & CivicAssist Evidence

- **Event Operations Assessment:** `25 / 25`, `0` blockers, `0` warnings (`evt-ops-demo-01`, `venue-demo-kolkata`, `vlay-demo-kolkata`, `2` confirmed bookings, `5` tickets, `195` available seats).
- **Performer Curation (`stagematch_used: true`):**
  1. `[DEMO] Ananya Sen Ensemble` — `100/100` (`RECOMMEND_SHORTLIST`)
  2. `[DEMO] Rohan Das Acoustic` — `75/100` (`Missing: Incomplete statement/pitch, Missing technical_requirements`)
  3. `[DEMO] Kabir Folk Collective` — `65/100` (`Schedule Conflict Detected` on `2026-12-28`)
- **Civic Compliance (`chromadb_semantic`, `Risk: LOW`):**
  - Retrieved `4` ChromaDB RAG evidence excerpts (`DOC-CIVIC-002` SEC-2.1, `DOC-CIVIC-003` SEC-2.2, `DOC-CIVIC-004` SEC-2.1, `DOC-CIVIC-002` SEC-1.1) with `UNVERIFIED_SAMPLE_GUIDANCE_FOR_SIMULATION_ONLY` disclaimer and `0` unknowns.

---

## 5. Readiness Decision & Explanation

- **Verdict:** **`GO · 100/100`** (`Performer Readiness 25/25`, `Operational Readiness 25/25`, `Compliance Evidence Sufficiency 25/25`, `Execution Integration Completeness 25/25`).
- **Why `GO` Holds Despite 1 Conflict & 1 Incomplete Secondary Applicant:**
  - `FND-CURATION-RANKED` (`INFO`) confirms at least one complete, conflict-free applicant (`[DEMO] Ananya Sen Ensemble`, `100/100`) is ready to shortlist.
  - `FND-CURATION-CANDIDATE-WARNINGS` (`LOW`, non-blocking) records that `[DEMO] Kabir Folk Collective` had a schedule conflict and `[DEMO] Rohan Das Acoustic` had incomplete metadata, advising the organiser to exclude the conflicted applicant and request missing details only if considering secondary candidates.

---

## 6. Pending Approval Verification

- Approval **`aapp-3d4cd6aaf9bf`** (*"Approve Recommended Lineup Candidate: [DEMO] Ananya Sen Ensemble"*) persisted with `status: PENDING` and visible in `F. Organiser Approval Center` with `Approve` / `Reject` buttons. Neither button was clicked; no consequential action was executed.

---

## 7. Screenshots & Diagnostics

- Before Run (Nav, 3 Active + 2 Future-Ready Agents): [01-operations-before-run.png](docs/acceptance/task-3.5/01-operations-before-run.png)
- 5-Step DAG, Timeline, StageMatch Rankings & Findings: [02-operations-execution-graph-and-results.png](docs/acceptance/task-3.5/02-operations-execution-graph-and-results.png)
- Civic RAG Evidence & Findings: [03-operations-civic-rag-and-findings.png](docs/acceptance/task-3.5/03-operations-civic-rag-and-findings.png)
- Pending Approval Center: [04-operations-pending-approval.png](docs/acceptance/task-3.5/04-operations-pending-approval.png)
- Mobile Layout (`390x844`): [05-operations-mobile.png](docs/acceptance/task-3.5/05-operations-mobile.png)
- **Console / Network Observation:** Zero JS console errors. On the cold first `POST /run`, `sentence-transformers` model initialization took `15.68s`, slightly exceeding the `15s` frontend `AbortController` timeout (`"Request timed out while contacting STAGE backend."` appeared in `04`/`05` while the backend completed and persisted `atask-90db93ee63d2` cleanly).

---

## 8. Integrity Confirmation

- `stage_v3_mig_test`: Untouched (`events=15, bookings=74, agentic_tasks=61, agentic_approvals=84`).
- `git diff --check`: Exited `0`.
- Root `q`: `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
- Isolated processes left running as instructed (`8001` PID `47575`, `3001` PID `47408`).
