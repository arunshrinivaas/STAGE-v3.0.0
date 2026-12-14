# STAGE v3.0.0 — POC Demo Readiness & Execution Runbook

## 1. Local Service Prerequisites & URLs
- **Frontend (Next.js 16.4.6):** `http://localhost:3000` (running PID `39141`)
- **Backend (FastAPI + Uvicorn):** `http://127.0.0.1:8000` (`http://127.0.0.1:8000/docs`, running PID `39927`, backed by PostgreSQL `stage_v3_mig_test` on `localhost:5432`)
- **Optional Live Integrations:**
  - **Gmail OAuth:** Connect via `"Connect Gmail"` inside the Journey Panel (`/auth/gmail/callback`).
  - **macOS UCG Device Daemon:** Pair & connect local macOS workstation for live Apple Calendar / Reminders / Notes execution.
  - **Origin / Location Consent:** Provide origin address or location consent in `"Edit Origin & Travel Mode"` inside the Journey Panel.

---

## 2. Demo User & Existing Seeded Records
- **Demo Audience Account:** `usr-rhea` (`rhea.sen@example.com`, Role: `audience`)
- **Existing Confirmed Demo Booking (safe to inspect without creating new bookings):**
  - Booking ID: `book-1797168831401-a128a9ce` (`STG-39AC4A-MUM`)
  - Event: `evt-02` — *Shadows in Concrete: Contemporary Kathak* (The Heritage Mill Loft, Mumbai)
- **Existing Outdoor Event for New Booking Walkthrough:**
  - Event: `evt-01` — *Echoes of the Ghats: Sitar & Cello Dialogue* (The Vault Amphitheater, Kolkata, Model 1 Commercial)

---

## 3. UI & API Execution Path
1. **Booking Creation:** `POST /api/v3/bookings` → `PostgresBookingWorkflowService.create_booking_and_issue_passes()` persists `bookings` with `user_id = authenticated_user.id` + `event_outbox`.
2. **Journey Planning:** `JourneyCoordinator.prepare_journey_for_booking()` resolves the owner via `bookings.user_id` (`403` on cross-user access), creates `event_journeys` (`AWAITING_APPROVAL`), and idempotently upserts 7 `journey_actions`.
3. **Frontend Display:** `AutonomousJourneyPanel.tsx` loads `GET /api/v3/journeys/booking/{bookingId}` (or `POST /api/v3/journeys/prepare/{bookingId}`).
4. **Consolidated Approval & DAG Execution:** Clicking **Approve & Run All** calls `POST /api/v3/journeys/{journeyId}/approve` → `execute_journey_dag()` (`journey_dag_engine.py`):
   - **Wave 1 (Concurrent, semaphore=4, 15s per-agent timeout):**
     - `gmail:send_email` (`communications`)
     - `maps:prepare_route` (`navigation_travel_agent`)
     - `calendar:create` (`calendar_agent`)
     - `reminders:prep` (`reminder_agent`)
     - `reminders:event_day` (`reminder_agent`)
   - **Wave 2 (Dependency-gated):**
     - `reminders:departure` (`reminder_agent`, depends on `maps:prepare_route`)
     - `notes:create` (`notes_agent`, depends on `maps:prepare_route`, `calendar:create`, `reminders:prep`)
5. **Observability:** `JourneyExecutionMetrics` (`parallel_waves`, `max_parallel_tasks`, `per_agent_durations_ms`, `end_to_end_duration_ms`) is logged with `correlation_id` and persisted in `journey_audit_logs`.

---

## 4. Integration Readiness Classification

| Integration | Current Local State | Truthful UI Status Shown |
| :--- | :--- | :--- |
| **Orchestrator & DAG Engine** | **COMPLETED** (PostgreSQL + `execute_journey_dag`) | `SYNCHRONIZED` / `PARTIAL ATTENTION` + wave metrics |
| **Maps / Navigation** | **PREPARED** (Apple/Google Maps URLs generated; live routing `UNAVAILABLE` without origin consent) | `Completed` (URLs prepared) / `Awaiting location permission` for `reminders:departure` |
| **Gmail Confirmation** | **AWAITING_PERMISSION** until user completes OAuth (`communication_accounts` empty for `usr-rhea`) | `Awaiting authorization` |
| **Apple Calendar / Reminders / Notes** | **AWAITING_PERMISSION** until macOS UCG device daemon is paired & connected (`user_devices` empty for `usr-rhea`) | `Awaiting device connection` |

---

## 5. How to Verify Outcomes & Handle Unavailable Integrations
- **Calendar / Reminders / Notes (when UCG daemon connected):** Verify the created `"STAGE: <Event>"` Calendar event, the 3 Reminders (`Prepare`, `Depart`, `Event Day`), and the 7-section `"STAGE | <Event> | <Date>"` Apple Note.
- **When Gmail or UCG Device is Not Connected:** Show the audience that STAGE **never fabricates success** — it truthfully displays `Awaiting authorization` / `Awaiting device connection` / `Awaiting location permission`, preserves the completed actions, and offers one-click `"Connect Gmail"` or `"Retry Failed / Pending"` recovery without duplicating completed steps.
- **Failure Recovery Demo (Zero Data Damage):** Click `"Retry Failed / Pending"` (`POST /api/v3/journeys/{journeyId}/retry`) or `"Revoke Consent"` (`POST /api/v3/journeys/{journeyId}/revoke`) on an existing journey to show idempotent recovery (`COMPLETED` actions are never re-executed).

---

## 6. Live & Recording Script (3–5 Minutes)
1. **[0:00–0:45] Problem & Architecture:** Explain STAGE's Google ADK ensemble, PostgreSQL + Transactional Outbox persistence, UCG device bridge, and dependency-aware DAG engine.
2. **[0:45–1:45] Event & VenueView Discovery:** Open `http://localhost:3000/dashboard/audience`, open `evt-01`, show the 3D Digital Twin & Native 3D Outdoor Explore.
3. **[1:45–3:00] Booking → Autonomous Journey Plan:** Show a confirmed booking (`STG-39AC4A-MUM` or demo booking) and point out the `AutonomousJourneyPanel` showing the 7 coordinated actions, assigned specialist agents, and explicit dependency tags (`Depends on: maps:prepare_route`, `calendar:create`, `reminders:prep`).
4. **[3:00–4:00] Bounded Parallel Execution & Truthful Statuses:** Trigger **Approve & Run All**, highlight Wave 1 concurrent execution + Wave 2 dependency gating + `parallel_waves` / `end_to_end_duration_ms` metrics, and show how missing OAuth / UCG device / location consent surfaces truthful `Awaiting authorization` / `Awaiting device connection` / `Awaiting location permission` states without blocking unrelated tasks.
5. **[4:00–4:45] Recovery & Wrap-up:** Click **Retry Failed / Pending** to demonstrate idempotent resumption without duplicating completed actions.

---

## 7. Known Limitations to Disclose
- `stage_v3_mig_test` is at Alembic revision `0016_journey_unknown_outcome` (schema-compatible via `UserSettingsRepository._has_timezone_column()`).
- Live Gmail delivery requires an active Gmail OAuth connection; live Apple Calendar/Reminders/Notes execution requires a paired macOS UCG daemon; live travel duration/distance requires user origin consent + a configured routing provider.
