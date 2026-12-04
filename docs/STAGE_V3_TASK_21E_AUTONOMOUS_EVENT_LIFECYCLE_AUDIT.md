# STAGE v3.0.0 — Task 21E: End-to-End Autonomous Event Lifecycle Audit

## 1. Architecture & Integration Map
- **Orchestrator & Worker:** `AgenticOrchestratorService` + `PgAgenticWorker` (`backend/app/services/pg_agentic_orchestrator.py`) backed by `AgenticRepository` (`agentic_tasks`, `agentic_task_steps`, `agentic_approvals`, `agentic_policies`, `agentic_audit_logs`) with PostgreSQL `FOR UPDATE SKIP LOCKED` leases.
- **Registered Specialists (`backend/app/agents/orchestrator.py`):**
  - `stage_match` → `pg_discover_performers_and_venues` (PostgreSQL `StageVenuesRepository`, `PerformerProfilesRepository`, capacity-fit scoring).
  - `civic_assist` → `civic_research_and_checklist` (ChromaDB RAG `retrieve_civic_guidance_rag` + `CivicPermissionService` → `civic_permission_cases`).
  - `impact_flow` → `pg_evaluate_causes_and_allocation` (`CausesRepository` + `PostgresFinancialWorkflowService.preview_model1_allocation`, non-mutating settlement preview).
  - `local_operator` → `pg_build_and_sync_schedule` / `pg_sync_external_schedule` (`AutonomousSchedulingService` + `UserRemindersRepository` + UCG Apple Calendar/Reminders).
  - `communications` → `pg_prepare_communications_drafts` / `pg_dispatch_approved_communications` (`AutonomousCommsService` + Gmail OAuth2).
  - `stage_orchestrator` → `PolicyEngineService` gating, dependency promotion, and readiness synthesis.

## 2. Files Created & Modified
- **Created:**
  - `backend/test_postgres_e2e_event_lifecycle.py`
  - `docs/STAGE_V3_TASK_21E_AUTONOMOUS_EVENT_LIFECYCLE_AUDIT.md`
- **Modified:**
  - `backend/app/services/pg_scheduling_engine.py` (added `"next month"` natural-language anchor parsing)
  - `backend/app/services/pg_agentic_orchestrator.py` (added attendee capacity extraction & venue `capacity_fit` scoring, attendance-scaled Model 1 / Model 3 budget preview, `"communicat"` routing, and scoped dependency graphs for partial completion)
  - `frontend/src/app/dashboard/command/page.tsx` (added Task 21E preset + live Unified Event Lifecycle Readiness summary strip)

## 3. Database Changes
- No new Alembic migration was required for Task 21E; all persistence uses the existing `stage_v3_mig_test` schema (`0010_civic_permission_cases (head)`).

## 4. Agent Delegation & Specialist Execution Evidence
- Verified in `test_e2e_autonomous_event_lifecycle_all_specialists_and_recovery` against `stage_v3_mig_test`:
  - Root parallel steps (`stage_match`, `civic_assist`, `impact_flow`) executed with `depends_on_step_ids == []`.
  - Downstream steps (`local_operator` scheduling, `communications` drafting & dispatch) respected explicit `depends_on_step_ids`.
  - Persisted outputs verified in `agentic_task_steps`, `civic_permission_cases`, `agentic_schedules`, `agentic_schedule_items`, `user_reminders`, `communication_messages`, and `agentic_audit_logs`.

## 5. Workflow Dependency Behavior
- Discovery (`stage_match`), civic assessment (`civic_assist`), and financial preview (`impact_flow`) run independently so missing civic documentation does not block venue discovery or budget allocation.
- External dispatch (`pg_dispatch_approved_communications`) depends on `prepare_comms` and yields at `AWAITING_APPROVAL` until approved by the owning organiser.

## 6. Approval & Policy Enforcement
- Zero external emails were dispatched while `task.status == "AWAITING_APPROVAL"`.
- Cross-user `resume_task` rejected with HTTP `403`.
- Server-side `PolicyEngineService.evaluate_action` re-runs before every step and dispatch.

## 7. Recovery & Idempotency Results
- Idempotent objective creation (`idempotency_key="21e-lifecycle-idem"`) returned the existing `task.id`.
- Pause (`PAUSED`) and Resume (`READY -> RUNNING -> AWAITING_APPROVAL`) preserved state across transitions.
- Simulated worker crash with expired lease (`lease_expires_at = NOW() - 10s`) was reclaimed via `PgAgenticWorker.recover_abandoned_tasks()` and `process_once()` without overwriting or duplicating the already-completed step (`output_payload == {"preserved": True}`).

## 8. Frontend Acceptance
- Extended `/dashboard/command` (`frontend/src/app/dashboard/command/page.tsx`) with the 500-attendee Chennai preset and live Unified Event Lifecycle Readiness overview.
- `cd frontend && npx tsc --noEmit`: **passed** (exit code `0`).
- Live browser screenshots were **not** captured in this session (Chrome `DevToolsActivePort` unavailable).

## 9. Exact Test Counts & Failures
- `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/pytest -q test_postgres_e2e_event_lifecycle.py ...` (13 suites): **30 passed, 80 warnings in 32.57s** (0 failures).

## 10. Mocked vs. Live Integrations
- **Live PostgreSQL (`stage_v3_mig_test`):** Tasks, steps, leases, policies, approvals, audit logs, schedules, reminders, civic cases, and communication threads/messages/follow-ups.
- **Live Local ChromaDB / RAG:** Civic guideline retrieval (`backend/data/civic_guidelines/`).
- **Mocked:** Gmail OAuth/send (`_MockEmailProvider`) and deterministic planner (`GEMINI_API_KEY` not configured).

## 11. Remaining Blockers
1. **Live Gemini API Key (`GEMINI_API_KEY`):** Absent from environment; agentic planning uses `deterministic_adk_tools` fallback.
2. **Live Gmail OAuth Credentials (`GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET`):** Absent from environment; live external email delivery remains unverified.
3. **Browser Automation (`DevToolsActivePort`):** Chrome remote debugging is not active on this host.
