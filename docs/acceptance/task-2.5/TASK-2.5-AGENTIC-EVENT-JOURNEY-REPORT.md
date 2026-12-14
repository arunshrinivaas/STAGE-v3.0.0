# STAGE v3.0.0 — Task 2.5: Agentic Event Journey Orchestration Engine Report

## 1. Existing Architecture Audit & Responsibility Mapping
- **Existing ADK Orchestrator & Ensemble:** [orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/orchestrator.py) hosts `stage_orchestrator` and specialist ADK agents (`stage_match`, `civic_assist`, `impact_flow`, `local_operator`, `communications`, `stage_provider_ops`, `performer_ops`).
- **PostgreSQL Journey Persistence & Coordinator:** [journeys.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/journeys.py) and [pg_journey_coordinator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_journey_coordinator.py) persist `event_journeys`, `journey_actions`, `journey_approvals`, `user_travel_origins`, and `journey_audit_logs` without introducing duplicate tables.
- **Logical Agent Responsibilities Reused/Completed:**
  - **Booking Intelligence & Owner Validation:** `JourneyCoordinator.prepare_journey_for_booking()` (resolves `bookings.user_id` -> `users.id`, validates ownership, event, venue, and pass refs).
  - **Communications (`communications`):** `AutonomousCommsService` + `GmailOAuthProvider` (policy-gated outbound confirmation email).
  - **Calendar (`calendar_agent`), Reminders (`reminder_agent`), Notes (`notes_agent`):** Dispatched through `ucg_gateway.execute_action()` to paired macOS adapters.
  - **Navigation & Travel (`navigation_travel_agent`):** `TravelIntelligenceService` + `AppleMapsAdapter.build_route_urls()`.
  - **Journey Supervisor (`journey_supervisor`):** `execute_journey_dag()` + `JourneyExecutionMetrics` audit logging.

## 2. Newly Implemented vs Existing Components
- **Newly Implemented:** [journey_dag_engine.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/journey_dag_engine.py) (`AgentExecutionResult`, `JourneyExecutionMetrics`, `build_action_dependencies()`, `execute_journey_dag()`).
- **Extended:** [pg_journey_coordinator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/services/pg_journey_coordinator.py), [v3_journeys.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/routers/v3_journeys.py), [AutonomousJourneyPanel.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/journeys/AutonomousJourneyPanel.tsx).

## 3. Task Dependency Graph & Parallel Execution
```text
BOOKING_CONFIRMED -> BOOKING_INTELLIGENCE -> JOURNEY_PLAN_CREATED
   ├── Wave 1 (Concurrent, bounded semaphore=4, per-agent timeout=15s):
   │     ├── gmail:send_email (communications)
   │     ├── maps:prepare_route (navigation_travel_agent)
   │     ├── calendar:create (calendar_agent)
   │     ├── reminders:prep (reminder_agent)
   │     └── reminders:event_day (reminder_agent)
   └── Wave 2 (Dependency-gated):
         ├── reminders:departure  <- depends on [maps:prepare_route]
         └── notes:create         <- depends on [maps:prepare_route, calendar:create, reminders:prep]
```
- `self.session` writes inside `asyncio.gather()` waves are serialized with `asyncio.Lock()` (`db_lock`) while external adapter dispatches execute concurrently.

## 4. Structured Agent Contracts & Dynamic Replanning
- **Contract (`AgentExecutionResult`):** Validates `journey_id`, `task_id`, `agent_identity`, `input_context_ref`, `structured_result`, `execution_status`, `fact_classification` (`verified_fact`, `inferred_recommendation`, `user_provided`, `missing_information`, `external_provider_result`), `missing_information`, `dependencies`, `error_details`, `timestamp`, `evidence_refs`, and `duration_ms`.
- **Dynamic Replanning:** If `maps:prepare_route` returns `route_unavailable` (missing origin / location permission), `reminders:departure` transitions to `REQUIRES_PERMISSION` (`AWAITING_AUTHORIZATION`) without blocking `gmail`, `calendar`, `reminders:prep`, `reminders:event_day`, or `notes:create`.

## 5. Idempotency, Recovery & Booking Ownership Fix
- **Booking Ownership Defect Fixed:** `prepare_journey_for_booking()` now resolves the booking owner from `bookings.user_id` first (`attendee_email` fallback only for legacy rows without `user_id`) and enforces `authenticated_user_id` (`403` on cross-user access), eliminating the `Booking user not found.` 404 warning.
- **Idempotency & Recovery:** Completed actions (`status == "COMPLETED"`) are seeded into `results_by_idem` and skipped on retry so retrying a failed `notes:create` action never re-sends Gmail or duplicates Calendar/Reminders. Payload-hash tamper verification (`compute_payload_hash`) and `UNKNOWN_OUTCOME` fail-closed handling remain enforced.
- **Lifecycle Hooks:** `cancel_journey()` and `sync_event_changes()` remain wired from `pg_booking_workflow.py` and `pg_event_management.py`.

## 6. Integrations, UCG, Frontend & Observability
- **Gmail, Calendar, 3-Step Reminders, 7-Section Notes (`STAGE | [Event Name] | [Event Date]`), Navigation/Maps:** All prepared with verified owner email, timezone, coordinates/missing-coordinate disclosure, and route provenance.
- **Frontend (`AutonomousJourneyPanel.tsx`):** Displays `specialist_agent`, `dependencies`, `retry_count`, `last_attempt_at`, `execution_metrics` (`parallel_waves`, `max_parallel_tasks`, `end_to_end_duration_ms`), and truthful status labels (`Completed`, `In progress`, `Awaiting authorization`, `Awaiting device connection`, `Awaiting location permission`, `Retry scheduled`, `Failed`, `Not applicable`).
- **Observability:** `JourneyExecutionMetrics` is logged with `journey_id`, `booking_code`, `correlation_id`, per-agent durations, wave counts, and persisted in `journey_audit_logs` (`event_type = "journey.metrics"`).

## 7. Verification Results (Mocked External Integrations)
- **Backend (`cd backend && .venv/bin/pytest test_postgres_task2_5_post_booking_journey.py test_postgres_task2_5_settings_reliability.py test_postgres_task1_adaptive_venue_booking.py test_postgres_batch2_product_workflows.py -v`):**
  - Exit code `0`: `17` passed, `0` failed, `0` skipped.
- **Frontend (`cd frontend && ./node_modules/.bin/tsc --noEmit && node --test tests/*.test.mjs && npm run build`):**
  - Exit code `0`: `tsc --noEmit` passed; `75` passed, `0` failed, `0` skipped; Next.js production build succeeded.
- **Mocked vs Live:** Automated tests mocked PostgreSQL sessions, Gmail, UCG/macOS adapters, and routing providers. Live Gmail OAuth, live macOS TCC/UCG execution, and live routing require user OAuth activation, paired macOS UCG daemon, and user location consent.

## 8. Git State & Safety Confirmation
- **Branch / HEAD:** `main` at `611dbb8944bd009667827045584794ae47b648f8` (`git diff --check` exit code `0`).
- **Root `q` Integrity:** Unchanged (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).
- **Safety Confirmation:** No persistent database mutations, migrations, live emails, live Gemini calls, bookings, holds, service restarts, commits, or pushes occurred.
