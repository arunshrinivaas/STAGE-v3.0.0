# STAGE v3.0.0 — Task 3.4: StageMatch Integration & Readiness Integrity Report

**Date:** 2026-12-13
**Workspace:** STAGE v3.0.0 repository root

---

## 1. Actual StageMatch Implementation Path

- Refactored `backend/app/agents/stage_match/tools.py` to extract the pure 5-dimension deterministic scorer `score_venue_compatibility(venue, *, city, expected_audience, art_form, budget=None)` (location 25, capacity 25, art_form 25, budget 15, availability 10).
- `calculate_match_score(venue_id, ...)` continues delegating to `get_stage_details()` + `score_venue_compatibility()` for SQLite callers.
- `backend/app/services/pg_agent_operations.py` imports `score_venue_compatibility` directly and **never accesses SQLite** (`get_db` is never called).
- `stagematch_used: true` is reported only when `score_venue_compatibility()` executes cleanly against a mapped PostgreSQL venue; missing venues or scoring errors return `stagematch_used: false` with an explicit `stagematch_error`.

---

## 2. PostgreSQL-to-StageMatch Input Mapping

`AgentOperationsService._map_pg_venue_to_stagematch_contract()` maps PostgreSQL `stage_venues` columns into the StageMatch contract:
- `id`, `name`, `city`, `availability_status`, `host_name`, `host_policy`
- `seated_capacity`, `standing_capacity`
- `suitable_categories` (parsed from JSON array string or list into `List[str]`)

Performer applications (`performer_talent_applications`) are matched with `performer_profiles` (by `user_id` or `id`) to supply `art_form`, `bio`/`statement`, `sample_work_url`, `technical_requirements`, and cross-ID same-date conflict detection (`events.performer_id` matching either `user_id` or `profile_id`).

---

## 3. Three Candidate Score Breakdowns (`stage_v3_ops_demo` Run `atask-97adb04e9b48`)

Event: `evt-ops-demo-01` (*[DEMO] Monsoon Raga & Strings Showcase*, `Kolkata`, `200` seats, `Music`), `stagematch_used: true`:

1. **`[DEMO] Ananya Sen Ensemble`** (`app-demo-1`, `usr-demo-p1`, `perf-demo-1`) — **`100/100`** (`RECOMMEND_SHORTLIST`)
   - StageMatch `100/100` (`location 25/25`, `capacity 25/25`, `art_form 25/25`, `budget 15/15`, `availability 10/10`) + full statement (`+15`), sample URL (`+10`), technical requirements (`+10`); `has_schedule_conflict: false`, `missing_information: []`.
2. **`[DEMO] Rohan Das Acoustic`** (`app-demo-2`, `usr-demo-p2`, `perf-demo-2`) — **`75/100`** (`RECOMMEND_SHORTLIST`)
   - StageMatch `100/100` + sample URL (`+10`); `has_schedule_conflict: false`; flagged `missing_information: ["Incomplete statement/pitch", "Missing technical_requirements"]`.
3. **`[DEMO] Kabir Folk Collective`** (`app-demo-3`, `usr-demo-p3`, `perf-demo-3`) — **`65/100`** (`REVIEW_NEEDED`)
   - StageMatch `100/100` + full completeness (`+35`), penalized `-35` for **`has_schedule_conflict: true`** on `2026-12-28` (`evt-ops-demo-conflict`).

---

## 4. Event Operations Specialist Output (`astep-6ca9599a70db`)

Added distinct Wave 2 step `event_operations_assessment` (`assess_event_operations`, `depends_on_step_ids=[astep-31af4eb46fbf]`):
- `status`: `"PASSED"`
- `operational_readiness_score`: `25 / 25` (`0` critical blockers, `0` warnings)
- `capacity_check`: `event_total_seats=200`, `available_seats=195`, `layout_validated_capacity=200`, `venue_total_capacity=300`, `inventory_consistent=True`
- `booking_consistency`: `confirmed_bookings=2`, `tickets_booked=5`, `expected_available_seats=195`

---

## 5. CivicAssist Evidence References (`astep-7318bc2eebf1`)

- `retrieval_mode`: `"chromadb_semantic"`, `rag_sources_count: 4`, `insufficient_evidence: False`, `risk_level: "LOW"`, `unknowns: []`.
- Retrieved sources include `DOC-CIVIC-002` (`data/civic_guidelines/DOC-CIVIC-002_kolkata_riverfront_heritage_precincts.json`, SEC-1.1) and 3 additional ChromaDB matches, plus 4 structured checklist items.

---

## 6. Readiness Calculation & Verdict Rationale (`astep-20a4e189675a`)

Separated into four 25-point integrity dimensions (`100` total):
- `operational_readiness`: `25 / 25` (from `event_operations_assessment`)
- `performer_readiness`: `25 / 25` (from `performer_curation`, `stagematch_used: true`, conflict-free shortlist)
- `compliance_evidence_sufficiency`: `25 / 25` (from `civic_compliance`, `4` RAG sources, `0` unknowns)
- `execution_integration_completeness`: `25 / 25` (all 3 Wave 2 specialists executed + StageMatch + CivicAssist RAG)

**Verdict:** **`GO` (`100/100`)**. Any missing specialist, `stagematch_used: false`, `NO_APPLICATIONS_FOUND`, `insufficient_evidence: true`, or critical operational blocker strictly blocks `GO`.

---

## 7. Persisted Task & Step Identifiers (`stage_v3_ops_demo`)

- **Previous Run Retained Untouched:** `atask-a86e4cf4f0b6` (`COMPLETED`, `GO (100/100)`)
- **New Task 3.4 Run:** `atask-97adb04e9b48` (`COMPLETED`, `9739.33ms`, `deterministic_data_mode`)
  - Step 1: `astep-31af4eb46fbf` (`read_context`)
  - Step 2: `astep-6ca9599a70db` (`event_operations_assessment`)
  - Step 3: `astep-81057c1450f2` (`performer_curation`)
  - Step 4: `astep-7318bc2eebf1` (`civic_compliance`)
  - Step 5: `astep-20a4e189675a` (`readiness_synthesis`)
- **Pending Approval:** `aapp-5dbe2bac9e38` (`status: PENDING`, `[DEMO] Ananya Sen Ensemble`, not auto-approved).

---

## 8. Automated Test Results

- **Backend Pytest** (`test_postgres_task3_agent_operations.py` + 4 regression suites): **25 passed in 10.98s** (0 failed, 0 skipped; mocked Gemini/RAG; verified `stage_match.tools.get_db` SQLite is never called).
- **`git diff --check`:** exited `0`.
- **Root `q`:** `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
- **`stage_v3_mig_test`:** Untouched (`events=15, bookings=74, agentic_tasks=61, agentic_approvals=84`).

---

## 9. Remaining Limitations

- Live browser acceptance against `stage_v3_ops_demo` was not executed in Task 3.4 (services were not restarted per safety rules).
- `gemini_configured` is `False` (`deterministic_data_mode`); no live ADK LLM calls occurred.
