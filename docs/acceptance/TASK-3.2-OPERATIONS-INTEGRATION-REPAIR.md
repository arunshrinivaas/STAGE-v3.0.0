# STAGE v3.0.0 — Task 3.2: Operations Center Critical Blocker Repair Report

**Date:** 2026-12-13
**Workspace:** STAGE v3.0.0 repository root
**Zero Persistent DB Mutations Confirmed:** No Alembic migrations, no `POST /api/v3/operations/events/{event_id}/run` calls, and no approval mutations were executed against the runtime database (`stage_v3_mig_test`).

---

## 1. Root Cause & Resolution for Each Blocker

| Blocker | Root Cause | Resolution |
| :--- | :--- | :--- |
| `GET /api/v3/operations/overview` returned HTTP `500` | (1) `pg_agent_operations.py` called `self.repo.list_tasks_for_user(user_id, limit=limit)` with positional `user_id` (`TypeError`); (2) `AgenticRepository.list_approvals_for_user()` queries `expires_at` and `payload_digest`, which do not exist on `0016_journey_unknown_outcome`. | Fixed keyword-only call `list_tasks_for_user(user_id=user_id, limit=limit)`; added `_detect_schema_compatibility()` and `_list_pending_approvals_compat()` so `0016` skips missing `0017+` columns without aborting the PostgreSQL transaction. |
| `GET /api/v3/operations/events` returned HTTP `500` | `list_events_for_operations()` selected non-existent `events.total_capacity` and `events.is_published`. | Updated SQL to select `total_seats`, `status`, and `venue_layout_version_id`, normalizing `total_capacity` and `is_published` in Python and returning structured `503` on DB errors. |
| CivicAssist RAG call failed (`TypeError`) & parsed wrong keys | `_execute_civic_compliance()` passed unsupported `top_k=4` and read `results`/`status`. | Updated call to `retrieve_civic_guidance_rag(query=..., city=city, venue_type=venue_type, max_evidence_items=4)` and parsed `retrieved_evidence`, `retrieval_mode`, `missing_information`, `insufficient_evidence`, `document_status`, and `legal_disclaimer`. |
| Performer Curation bypassed StageMatch & used non-existent `updated_at` | `_execute_context_loader()` ordered `performer_profiles` by `updated_at` (only `created_at` exists); `_execute_performer_curation()` did not invoke StageMatch and ranked profiles as fallback. | Fixed `ORDER BY created_at DESC`; integrated `stagematch_calculate_match_score()`; when `performer_talent_applications` has 0 rows, returns explicit `NO_APPLICATIONS_FOUND` with empty `ranked_candidates` and required inputs. |
| Organiser navigation missing `Agent Operations` | `DashboardShell.tsx` only rendered `NAV_TABS` when `isMultiRole` (`admin` / `demoMode`) was true. | Added role-scoped organiser navigation bar (`Cause Organiser`, `Agent Operations`, `AI Command Centre`) for `currentUser?.role === "organiser"`. |

---

## 2. Exact SQL Schema Corrections (`backend/app/services/pg_agent_operations.py`)

- `events`: `total_capacity` → `total_seats`; `is_published` → derived from `status` (`status NOT IN ('cancelled', 'draft')`), ordered by `(venue_layout_version_id IS NOT NULL) DESC, date ASC, id ASC`.
- `stage_venues`: `capacity` → `seated_capacity + standing_capacity` (with fallback to `capacity`).
- `performer_profiles`: `ORDER BY updated_at DESC` → `ORDER BY created_at DESC`.
- `venue_layout_versions`: queries `id, name, status, validated_capacity` matching `id = :lid OR venue_id = :vid` and `status = 'published'`.

---

## 3. Migration Compatibility Approach (`0016` vs `0023`)

- `_detect_schema_compatibility()` inspects `information_schema.columns` for `agentic_approvals.expires_at`, `agentic_approvals.payload_digest`, and `agentic_task_steps.delegation_id`.
- On `0016_journey_unknown_outcome` (`stage_v3_mig_test`), read-only overview and event listing succeed in `compat_0016` mode and surface `ops-schema-compat-notice` in the UI.
- Persisted runs (`run_event_operations`) fail closed with a structured `409 Conflict` (`code: "SCHEMA_MIGRATION_REQUIRED"`, `required_migration: "0023_sec_pairing_consent_ttl"`) instead of an opaque `500`.

---

## 4. CivicAssist RAG Integration Evidence

- Calls `retrieve_civic_guidance_rag(..., max_evidence_items=4)` in `app/agents/civic_assist/rag.py`.
- Maps each item in `retrieved_evidence` to `compliance_findings` with `finding_id`, `category`, `severity`, `requirement_or_finding`, `evidence_reference`, `source_document`, `risk_classification`, `information_completeness`, and `verification_status`.
- When `retrieved_evidence` is empty or `insufficient_evidence` is true, records `CIVIC-RAG-INSUFFICIENT` (`severity: HIGH`), sets `risk_level: "HIGH"`, and blocks a `GO` verdict.

---

## 5. StageMatch Integration & `NO_APPLICATIONS_FOUND`

- `_execute_performer_curation()` invokes `app.agents.stage_match.tools.calculate_match_score()` for venue-event compatibility (`stagematch_venue_baseline` & `stagematch_used` flag).
- When `performer_talent_applications` has 0 rows, returns `status: "NO_APPLICATIONS_FOUND"`, `source_type: "NO_APPLICATIONS_FOUND"`, `ranked_candidates: []`, `recommended_lineup: []`, `available_profiles_count`, and explicit `missing_information` explaining what inputs are needed. No candidates are fabricated or auto-accepted.

---

## 6. Organiser Navigation & RBAC Verification (Live Runtime)

Verified against running backend (`localhost:8000`) and frontend (`localhost:3000`):
- **Organiser (`organizer@deltamelody.org`)**:
  - `GET /api/v3/operations/overview?limit=25` → `200 OK` (`active=3, future=2, compat=compat_0016`)
  - `GET /api/v3/operations/events` → `200 OK` (`15` events)
  - `GET /api/v3/operations/journeys` → `200 OK` (`0` journeys)
- **Audience (`rhea.sen@example.com`)**:
  - `GET /api/v3/operations/overview?limit=25` → `403 Forbidden`
  - `GET /api/v3/operations/events` → `403 Forbidden`
  - `GET /api/v3/operations/journeys` → `403 Forbidden`
- **Organiser Navigation (`DashboardShell.tsx`)**: Confirmed `hasAgentOpsNav: true` in live DOM (`Cause Organiser`, `Agent Operations`, `AI Command Centre`).

---

## 7. Test & Build Results

- **Backend Pytest** (`test_postgres_task3_agent_operations.py` + 4 regression suites): **24 passed, 0 failed, 0 skipped** (mocked DB/RAG/LLM).
- **Frontend TypeScript (`tsc --noEmit`)**: `0` errors.
- **Frontend Unit Tests (`node --test tests/*.test.mjs`)**: **77 passed, 0 failed**.
- **Frontend Production Build (`npm run build`)**: succeeded (`next build --webpack`, `/dashboard/operations` built cleanly).
- **`git diff --check`**: exited `0`.
- **Root `q` Integrity**: `0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

---

## 8. Updated Browser Screenshots

- Desktop Overview, Nav, Compat Notice & 3 Active / 2 Future-Ready Agents: [01-operations-overview-desktop.png](docs/acceptance/task-3.2/01-operations-overview-desktop.png)
- Approvals Tab: [02-operations-approvals-tab.png](docs/acceptance/task-3.2/02-operations-approvals-tab.png)
- Journeys Tab: [03-operations-journeys-tab.png](docs/acceptance/task-3.2/03-operations-journeys-tab.png)
- Mobile Responsive (`390x844`): [04-operations-mobile.png](docs/acceptance/task-3.2/04-operations-mobile.png)

---

## 9. Remaining Limitations

- Runtime DB `stage_v3_mig_test` remains at Alembic `0016_journey_unknown_outcome`; persisted Operations Center runs (`POST /api/v3/operations/events/{event_id}/run`) require a `0023_sec_pairing_consent_ttl` database (such as a fresh disposable test DB).
- `performer_talent_applications` has `0` rows in `stage_v3_mig_test`, so Performer Curation returns `NO_APPLICATIONS_FOUND` until an application is submitted/seeded.
- `gemini_configured` is `False` (`deterministic_data_mode`).

---

## 10. Confirmation of Zero Persistent DB Mutations

No migrations, seeds, `POST /events/{id}/run` calls, approvals, bookings, or database writes were executed against `stage_v3_mig_test` or `stage_v3`.
