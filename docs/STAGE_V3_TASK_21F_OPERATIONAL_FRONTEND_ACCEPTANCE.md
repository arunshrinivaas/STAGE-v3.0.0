# STAGE v3.0.0 — Task 21F: Operational Frontend Acceptance

## 1. Files Changed
- `frontend/src/context/StageStoreContext.tsx` — ensured `login(email, password)` authenticates against `/api/v3/auth/login` (`stage_v3_auth_token`) before/independently of legacy `/api/auth/login` fallback.
- `frontend/src/app/dashboard/command/page.tsx` — added inline `STAGE v3 Session Required` (`401`) re-authentication form, explicit `depends_on_step_ids` and `error_message` rendering on steps, `actionBusy` button states, and live Unified Event Lifecycle Readiness cards.
- `frontend/e2e/command_workspace_21f.spec.ts` — added Playwright Chromium end-to-end acceptance test exercising real login, objective submission, specialist plan/dependencies, pause/resume, Civic Permissions, Schedule & Sync, Communications, Autonomy Policies, Approval Centre rejection, Audit History, and `401` session recovery.

## 2. Actual User Journeys Tested (Live Browser via Playwright)
Against live Next.js (`http://localhost:3000`, `next dev --webpack`) + FastAPI (`http://127.0.0.1:8000`) + PostgreSQL (`stage_v3_mig_test`):
1. Organiser signed in at `/login` (`organizer@deltamelody.org`) and verified `stage_v3_auth_token` + `stage_current_user` persistence.
2. Opened `/dashboard/command` and loaded the `"Full Event Lifecycle (500 Attendees, Chennai)"` preset.
3. Clicked `Launch Agentic Task` (`POST /api/v3/agentic/tasks`), verifying `Execution Plan & Specialist Activity`, `Steps Completed`, `Financial Preview` (`Model 1:`), and `Comms / Milestones`.
4. Executed `Pause` (`POST /api/v3/agentic/tasks/{id}/pause`) -> verified `Resume` button -> executed `Resume` (`POST /api/v3/agentic/tasks/{id}/resume`) -> verified `Pause` button restored.
5. Inspected **Civic Permissions** (`GET /api/v3/agentic/civic-cases`), **Schedule & Sync** (`GET /api/v3/agentic/schedules`), **Communications** (`GET /api/v3/agentic/comms`), and **Autonomy Policies** (`GET /api/v3/agentic/policies`).
6. Rejected a pending approval in **Approval Centre** (`POST /api/v3/agentic/approvals/{id}/decision` with `approved: false`).
7. Verified **Execution Audit History** on the **Orchestrator & Plan** tab.
8. Simulated an expired/legacy token (`stage_v3_auth_token` cleared, `stage_auth_token` invalid) and verified the inline `STAGE v3 Session Required` recovery form rendered on reload.

## 3. Browser & Screenshot Evidence
- **Playwright Chromium (`e2e/command_workspace_21f.spec.ts`):** `1 passed (9.3s)`.
- **Full-page screenshot captured:** `frontend/test-results/command-workspace-21f.png`.

## 4. API Endpoints Exercised in Live Browser
- `POST /api/v3/auth/login`
- `POST /api/v3/agentic/tasks`
- `GET /api/v3/agentic/tasks`, `GET /api/v3/agentic/tasks/{id}`
- `POST /api/v3/agentic/tasks/{id}/pause`, `POST /api/v3/agentic/tasks/{id}/resume`
- `GET /api/v3/agentic/approvals`, `POST /api/v3/agentic/approvals/{id}/decision`
- `GET /api/v3/agentic/policies`
- `GET /api/v3/agentic/schedules`
- `GET /api/v3/agentic/comms`
- `GET /api/v3/agentic/civic-cases`

## 5. Authentication & Ownership Verification
- `/api/v3/agentic/*` requests send `stage_v3_auth_token` (falling back to `stage_auth_token` only if `stage_v3_auth_token` is absent).
- Cross-user ownership (`403`) is enforced server-side and verified in the PostgreSQL backend test suite (`30 passed in 32.57s`).
- `401` expired/missing v3 session triggers the inline `STAGE v3 Session Required` re-auth form in `/dashboard/command`.

## 6. Test Results
- `cd frontend && NO_PROXY="localhost,127.0.0.1" npx playwright test e2e/command_workspace_21f.spec.ts --reporter=list`: **1 passed (9.3s)**.
- `cd frontend && npx tsc --noEmit`: **passed** (exit code `0`).
- PostgreSQL v3 backend regression (13 suites, `stage_v3_mig_test`): **30 passed, 80 warnings in 32.57s** (no backend changes made after that run).

## 7. Remaining Gaps
- Live external Gmail sending (`GOOGLE_OAUTH_CLIENT_ID`/`SECRET` absent), live Gemini ADK LLM planning (`GEMINI_API_KEY` absent), and live UCG local daemon pairing inside the browser session were not exercised interactively in Playwright (verified separately in backend/UCG acceptance suites).
