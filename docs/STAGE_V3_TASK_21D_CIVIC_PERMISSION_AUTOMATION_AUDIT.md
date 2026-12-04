# STAGE v3.0.0 — Task 21D: CivicAssist Autonomous Permission Management Audit

## 1. Existing Components Reused
- **CivicAssist RAG & Tools:** `backend/app/agents/civic_assist/rag.py` (`retrieve_civic_guidance_rag` with ChromaDB semantic retrieval + corpus `backend/data/civic_guidelines/DOC-CIVIC-001..004`) and `backend/app/agents/civic_assist/tools.py` (`classify_venue`, `generate_permission_checklist`).
- **PostgreSQL Agentic Core & Orchestrator:** `AgenticOrchestratorService`, `PolicyEngineService`, `AgenticRepository`, `EventsRepository`, `StageVenuesRepository`.
- **Communications & Scheduling:** `AutonomousCommsService` (`prepare_draft`, `process_incoming_reply`, `classify_incoming_reply`) and `AutonomousSchedulingService`.
- **Notifications & Outbox:** `NotificationRepository`, `OutboxRepository`.

## 2. Files Created & Modified
- **Created:**
  - `backend/alembic/versions/20261204_0010_civic_permission_cases.py`
  - `backend/app/repositories/civic_cases.py`
  - `backend/app/services/pg_civic_permission_service.py`
  - `backend/test_postgres_civic_permission_management.py`
  - `docs/STAGE_V3_TASK_21D_CIVIC_PERMISSION_AUTOMATION_AUDIT.md`
- **Modified:**
  - `backend/app/services/pg_agentic_orchestrator.py` (wired `civic_research_and_checklist` to persist `civic_permission_cases`)
  - `backend/app/routers/v3_agentic.py` (added `/api/v3/agentic/civic-cases/*` endpoints)
  - `frontend/src/types/index.ts`, `frontend/src/services/api.ts`, `frontend/src/app/dashboard/command/page.tsx` (added Civic Permissions tab & panel)

## 3. Database Migrations & Tables
- Applied `0010_civic_permission_cases` (`20261204_0010_civic_permission_cases.py`) cleanly to `stage_v3_mig_test` (`0010_civic_permission_cases (head)`).
- Tables added:
  - `civic_permission_cases` (FKs to `users.id`, `events.id`, `agentic_tasks.id`, `agentic_schedules.id`; unique `(user_id, idempotency_key)` partial index; stores `requirements_json`, `required_documents_json`, `missing_information_json`, `approval_evidence_json`).
  - `civic_permission_case_activities` (immutable lifecycle & correspondence audit log).

## 4. API Endpoints (`/api/v3/agentic`)
- `POST /api/v3/agentic/civic-cases/assess` — grounded permission assessment with source attribution and `unknown` handling.
- `POST /api/v3/agentic/civic-cases` — idempotent permission case creation from assessment.
- `GET /api/v3/agentic/civic-cases` — user-scoped list of permission cases.
- `GET /api/v3/agentic/civic-cases/{case_id}` — case detail + activity timeline (`403` on cross-user access).
- `POST /api/v3/agentic/civic-cases/{case_id}/transition` — lifecycle state transitions enforcing `VALID_CASE_TRANSITIONS`, `application_submission` policy, and verifiable `approval_evidence`.
- `POST /api/v3/agentic/civic-cases/{case_id}/correspondence` — prepares approval-gated civic enquiry draft via `AutonomousCommsService`.

## 5. ADK Delegation & Tool Execution
- `civic_assist` is registered in `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`).
- `AgenticOrchestratorService._execute_step_tool` (`civic_research_and_checklist`) invokes `classify_venue`, `retrieve_civic_guidance_rag`, `generate_permission_checklist`, and persists a `civic_permission_cases` record idempotently.

## 6. Frontend Changes
- Added `CivicPermissionCase` / `CivicRequirementItem` types in `frontend/src/types/index.ts`, `listCivicCases` / `prepareCivicCorrespondence` in `frontend/src/services/api.ts`, and the **Civic Permissions** tab in `frontend/src/app/dashboard/command/page.tsx`.
- `cd frontend && npx tsc --noEmit` passed with exit code `0`.

## 7. Tests & Exact Results
- `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/pytest -q test_postgres_civic_permission_management.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py test_postgres_agentic_durability_acceptance.py test_postgres_agentic_operating_core.py test_postgres_discovery_api.py test_postgres_venue_management_api.py test_postgres_cause_management_api.py test_postgres_event_management_api.py test_postgres_booking_workflow.py test_postgres_financial_workflow.py test_postgres_integration_gap_closure.py`: **29 passed, 98 warnings in 29.53s**.

## 8. What Was Genuinely Executed Against PostgreSQL
- `civic_permission_cases` and `civic_permission_case_activities` creation, idempotency, lifecycle transitions (`DISCOVERED -> ASSESSING -> READY_FOR_REVIEW -> PREPARED -> SUBMITTED -> CLARIFICATION_REQUIRED`), cross-user `403` isolation, legal safeguard blocks (`400`/`409`), correspondence draft creation in `communication_messages`, and reply association.
- Real ChromaDB / RAG corpus retrieval against `backend/data/civic_guidelines/`.

## 9. What Was Mocked
- Authority email correspondence and incoming authority replies were exercised via in-memory reply simulation without dispatching real external emails or submitting real municipal applications.

## 10. What Requires External Authority Integration
- Live municipal portal submission APIs and verified official municipal email directories (STAGE never invents authority emails; `authority_email` remains `None` unless provided from a verified source).

## 11. Remaining Security & Operational Gaps
- **Live Gmail OAuth & Browser UI:** `GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET` are not configured for live email sending, and Chrome remote debugging (`DevToolsActivePort`) was unavailable for interactive browser screenshots.
