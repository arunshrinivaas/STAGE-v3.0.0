# STAGE v3.0.0 — Task 27.3: Autonomous Performer Operations Agent Report

**Status:** Completed and Verified  
**Scope:** Autonomous Performer Operations Agent (`0021_performer_ops`)

---

## 1. Initial Architecture Audit

- **Performer Identity & Profiles:** `performer_profiles` (`PerformerProfilesRepository`) stored basic performer identity (`id`, `user_id`, `name`, `handle`, `avatar_url`, `bio`, `art_form`, `sub_genre`, `verified`). Task 27.3 extends this additively with `performer_operations_profiles` keyed by `user_id`.
- **Model 2 Applications:** `performer_talent_applications` (`TalentApplicationsRepository`, `PostgresTalentService`, `/api/v3/talent/*`, `/api/v3/opportunities`, `/api/v3/applications`) is the authoritative Model 2 application record. Task 27.3 integrates directly with `PostgresTalentService.submit_application(...)` rather than creating a second application system.
- **Orchestration & Services:** Reused `create_stage_orchestrator`, `pg_tools_base.py`, `AutonomousCommsService` (`prepare_draft`), `UserRemindersRepository`, `NotificationRepository`, `timezone_service.py` (Task 26.4), and `FinancialSettlementsRepository` (Model 1 70/15/15, Model 2 0.00, Model 3 100% cause-only).

## 2. Existing Components Reused

- `PerformerProfilesRepository`, `TalentApplicationsRepository`, `PostgresTalentService`
- `EventsRepository`, `FinancialSettlementsRepository`, `NotificationRepository`, `UserRemindersRepository`
- `AutonomousCommsService` (`prepare_draft`), `timezone_service.py`
- `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`), `pg_tools_base.py`
- `frontend/src/app/dashboard/performer/page.tsx` and `frontend/src/services/api.ts`

## 3. New Components and Files

- `backend/alembic/versions/20261208_0021_performer_ops.py`
- `backend/app/repositories/performer_operations.py`
- `backend/app/services/pg_performer_ops_service.py`
- `backend/app/agents/performer_ops/__init__.py`
- `backend/app/agents/performer_ops/agent.py`
- `backend/app/agents/performer_ops/pg_tools.py`
- `backend/app/routers/v3_performer_ops.py`
- `frontend/src/lib/performerOpsStatus.ts`
- `frontend/src/components/performer/PerformerOperationsWorkspace.tsx`
- `backend/test_postgres_task27_3_performer_ops.py`
- `frontend/tests/performerOps.test.mjs`

## 4. Database Migrations

- `0021_performer_ops` (revises `0020_provider_ops`) creates:
  - `performer_operations_profiles`
  - `performer_portfolio_assets`
  - `performer_opportunity_matches` (unique index `uq_perf_opp_match` on `(user_id, event_id)`)
  - `performer_application_workflows` (unique index `uq_perf_app_wf_event` on `(user_id, event_id)`)
  - `performer_calendar_commitments`

## 5. API Endpoints (`/api/v3/performer-ops`)

- `GET /profile`, `PUT /profile`
- `GET /portfolio`, `POST /portfolio`, `GET /portfolio/{asset_id}`
- `POST /opportunities/discover`
- `GET /applications`, `POST /applications/prepare`, `POST /applications/{workflow_id}/submit`, `POST /applications/{workflow_id}/followup`
- `GET /calendar`, `POST /calendar`, `POST /calendar/{commitment_id}/cancel`
- `GET /earnings`

## 6. ADK Agent and Tool Changes

- Added `performer_ops` specialist agent and 6 tools in `PERFORMER_OPS_PG_TOOLS`:
  - `pg_get_performer_operations_profile`, `pg_discover_performer_opportunities`, `pg_prepare_performer_application`, `pg_submit_performer_application` (`requires_approval=True`), `pg_schedule_performer_commitment`, `pg_get_performer_earnings_summary`.
- Extended `ToolMetadata.specialist_owner` in `backend/app/schemas/agentic_execution.py` to include `"performer_ops"`.
- Registered `performer_ops` in `create_stage_orchestrator` (`backend/app/agents/orchestrator.py`).

## 7. Frontend Implementation

- Added `PerformerOperationsWorkspace` under the **Autonomous Operations** tab in `frontend/src/app/dashboard/performer/page.tsx`, wired to `/api/v3/performer-ops/*` via `frontend/src/services/api.ts`.
- Added `getPerformerApplicationBadgeMeta` in `frontend/src/lib/performerOpsStatus.ts` distinguishing recommendations, drafts, awaiting approval, submitted/under-review/shortlisted, accepted, and terminal states.

## 8. Opportunity Discovery and Matching Logic

- `PerformerOperationsService.discover_opportunities` deterministically scores published/scheduled `events` against the performer's verified genres/categories (+0.40), base city (+0.25 / +0.15), Model 2 open-talent preference (+0.20 / +0.10), and active calendar availability (+0.15).
- Matches are persisted idempotently in `performer_opportunity_matches` with `is_new` tracking so previously evaluated opportunities are distinguished from new ones and duplicate notifications are prevented.

## 9. Application Lifecycle

- Supports `DISCOVERED`, `ELIGIBILITY_CHECK`, `NEEDS_INFORMATION`, `DRAFT_PREPARED`, `AWAITING_APPROVAL`, `SUBMITTED`, `UNDER_REVIEW`, `SHORTLISTED`, `ACCEPTED`, `REJECTED`, `WITHDRAWN`, and `EXPIRED`.
- Unique index on `(user_id, event_id)` prevents duplicate applications.
- Submitting an application routes through `PostgresTalentService.submit_application(...)` and does **not** block the performer's calendar as a confirmed booking.

## 10. Autonomy and Approval Controls

- By default, application submission requires explicit `approval_id` (HTTP 409 `AWAITING_APPROVAL` if omitted) unless `autonomy_policy_json.auto_submit_predefined_model2` is explicitly enabled.
- Follow-up communications route through `AutonomousCommsService.prepare_draft` (approval-gated outbox).
- Portfolio asset access enforces `user_id` ownership (HTTP 403 for non-owners).

## 11. Cross-Role Coordination

- Performer applications created by `performer_ops` persist directly into `performer_talent_applications`, making them visible to organisers and venue providers in existing Model 2 review flows without creating parallel application tables.
- Calendar commitments and Model 1/2/3 earnings share the same `events` and `financial_settlements` tables used by Organiser and Provider Operations (Task 27.2).

## 12. Test Commands and Exact Results

- **PostgreSQL Migration & Pytest Suite (Disposable DB `stage_v3_task27_3_test`, dropped after run):**
  - `alembic -c alembic.ini upgrade head`: `0001_enable_pgvector` through `0021_performer_ops` applied cleanly.
  - `pytest test_postgres_task27_3_performer_ops.py test_postgres_task27_2_provider_ops.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task24d2_specialist_toolsets.py -v`: **8 passed, 0 failed** (12.40s).
- **Frontend Unit Tests:**
  - `node --test tests/*.test.mjs`: **57 passed, 0 failed** (including `tests/performerOps.test.mjs`).
- **Frontend TypeScript & Production Build:**
  - `npx tsc --noEmit && npm run build`: **Passed** (0 errors, 16 routes built).
- **Diff Hygiene:**
  - `git diff --check`: **Passed** (exit code 0).

## 13. Known Limitations

- External Apple Calendar / UCG writes and real Gmail OAuth sends require live connected device/OAuth credentials; tests verify outbox draft creation and PostgreSQL calendar commitment persistence.
- Earnings figures reflect deterministic PostgreSQL `financial_settlements` allocations (`simulated_ledger_only = true`); live bank payouts are not executed.

## 14. Features Requiring External Credentials or Human Intervention

- Performer approval (`approval_id`) for application submissions (unless bounded auto-submit is enabled) and external follow-up emails.
- Connected Gmail OAuth account for sending follow-up emails.
- Connected UCG macOS/Linux daemon for Apple Calendar synchronization.

## 15. Implemented vs. Mocked vs. Live Functionality

- **Implemented & Live (PostgreSQL + FastAPI + Next.js):** Performer operational profile, owner-isolated portfolio assets, deterministic opportunity discovery & monitoring, Model 2 application workflow & duplicate prevention, overlap-checked calendar commitments & timezone-aware reminders, Model 1/2/3 earnings summary, ADK `performer_ops` agent, and Performer Dashboard **Autonomous Operations** workspace.
- **Simulated / Local-Only:** Financial settlement ledger (`simulated_ledger_only = true`, no live bank payouts).
- **External-Gated:** Live Gmail delivery and external Apple Calendar daemon writes.
