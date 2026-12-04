# STAGE v3.0.0 — Task 19B4: PostgreSQL-Native Event Management Runtime

## 1. Executive Summary

Task 19B4 implements the PostgreSQL-native Event Management runtime under `/api/v3/events`, connecting organisers, venue providers, performers, causes, bookings, digital passes, and financial settlements in a single `AsyncSession` transactional model.

## 2. Implementation Details & Files Changed

| File | Action | Purpose |
| :--- | :--- | :--- |
| `backend/app/services/pg_event_management.py` | Created | `PostgresEventManagementService` implementing creation, organiser/performer/provider-scoped listing, updates, publish/unpublish, Model 1 standard allocation application, cancellation cascade (bookings, digital passes, settlement reversals, attendee notifications), and outbox-backed event history |
| `backend/app/routers/v3_events.py` | Created | FastAPI router exposing `GET /api/v3/events/my`, `POST /api/v3/events`, `PUT /api/v3/events/{event_id}`, `POST /api/v3/events/{event_id}/publish`, `POST /api/v3/events/{event_id}/unpublish`, `POST /api/v3/events/{event_id}/apply-standard-allocation`, `POST /api/v3/events/{event_id}/cancel`, `GET /api/v3/events/{event_id}/history` |
| `backend/app/services/pg_discovery.py` | Modified | Restricted public event discovery (`list_events` / `get_event`) so events with `opportunity_status` in `("unpublished", "draft")` are hidden from anonymous and non-owning callers |
| `backend/app/main.py` | Modified | Registered `v3_events_router` before `v3_discovery_router` so `/api/v3/events/my` is matched before `/api/v3/events/{event_id}` |
| `backend/test_postgres_event_management_api.py` | Created | Route registration, fail-closed `503`, Model 1/2/3 creation, validation, ownership, publish/unpublish, standard allocation, cancellation cascade, outbox, history, and rollback tests |
| `docs/STAGE_V3_TASK_19B4_POSTGRESQL_EVENT_MANAGEMENT_RUNTIME.md` | Created | Task 19B4 completion report |

## 3. API Contracts

| Method | Path | Auth / Role | Request / Response |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v3/events` | Optional Bearer | `List[EventResponse]` — hides `cancelled`, `unpublished`, `draft` unless owning organiser or admin (via `v3_discovery.py`) |
| `GET` | `/api/v3/events/{event_id}` | Optional Bearer | `EventResponse` (`404` if missing or `cancelled`/`unpublished`/`draft` for non-owner/non-admin) |
| `GET` | `/api/v3/events/my` | Bearer (`organiser`, `performer`, `provider`, `admin`) | `List[EventResponse]` — lists events owned by `organiser_id` (or `performer_id` for performers) |
| `POST` | `/api/v3/events` | Bearer (`organiser`, `performer`, `provider`, `admin`) | `EventCreate` -> `EventResponse` (`201`) |
| `PUT` | `/api/v3/events/{event_id}` | Bearer (`organiser`, `provider`, `admin`) | `EventUpdate` -> `EventResponse` (`200`) |
| `POST` | `/api/v3/events/{event_id}/publish` | Bearer (`organiser`, `provider`, `admin`) | Optional `EventCancelRequest` -> `EventResponse` (`200`, idempotent) |
| `POST` | `/api/v3/events/{event_id}/unpublish` | Bearer (`organiser`, `provider`, `admin`) | Optional `EventCancelRequest` -> `EventResponse` (`200`, idempotent) |
| `POST` | `/api/v3/events/{event_id}/apply-standard-allocation` | Bearer (`organiser`, `admin`) | `EventResponse` (`200`) — applies 70/15/15 to unpublished incomplete Model 1 events with zero financial activity |
| `POST` | `/api/v3/events/{event_id}/cancel` | Bearer (`organiser`, `provider`, `admin`) | Optional `EventCancelRequest` -> `EventResponse` (`200`, idempotent) |
| `GET` | `/api/v3/events/{event_id}/history` | Optional Bearer | `List[EventChangeHistoryResponse]` from `event_outbox` (`aggregate_type='event'`) |

## 4. Lifecycle & Business Rules

- **Canonical Matrix & Financial Models:**
  - `model_1_commercial` requires `paid_pass` and validates `validate_model_1_percentages` (default 70% cause / 15% performer / 15% venue / 0% platform fee).
  - `model_2_open_talent` permits `free_rsvp` or `open_walkin` (`cause_percentage = 0`); venue `provider` callers are restricted to creating/managing `model_2_open_talent` events at venues they own.
  - `model_3_cause_driven` requires `cause_id` or `beneficiary_name` (`100%` voluntary donation allocation to the cause, `0%` performer/venue).
- **Venue & Cause Validation:**
  - Linked venues must exist, be published (`is_published=True`, `status != 'unpublished'`), and not `unavailable`/`closed`.
  - Linked causes must exist, have `status == 'active'`, and have `organizer_verified=True`.
- **Seat Capacity Integrity:**
  - Updates cannot reduce `total_seats` below already booked seats (`total_seats - available_seats`).
- **Publish / Unpublish Semantics:**
  - PostgreSQL `events.status` constraint enforces `('scheduled', 'rescheduled', 'completed', 'cancelled')`. Publish/unpublish state is persisted via `opportunity_status` in `STAGE_MODEL` metadata (`embed_event_metadata`), matching legacy behavior without modifying Alembic migrations.
- **Cancellation Cascade:**
  - Cancelling an event transitions `events.status = 'cancelled'`, `seat_status = 'cancelled'`, `available_seats = 0`, cancels all non-cancelled bookings with refund status/amount, revokes digital passes, reverses paid settlements (`status = 'reversed'` + `reversal` ledger entry + `settlement.reversed` outbox), emits `payment.refund_simulated` and `event.cancelled` outbox events, and notifies booked attendees.
- **Fail-Closed & Atomicity:**
  - All endpoints depend on `get_pg_db_required()` and fail closed with HTTP `503` when PostgreSQL is unavailable.
  - Business mutations, `platform_cache_metadata` (`events` generation increment), notifications, and `event_outbox` records commit or roll back together.

## 5. Test Commands & Results

Executed against isolated PostgreSQL database `stage_v3_mig_test` (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`):

1. `pytest backend/test_postgres_event_management_api.py -v -W ignore --tb=short`
   - **Result:** `2 passed in 2.80s`
2. Regression suite (`test_postgres_event_management_api.py`, `test_postgres_events_repository.py`, `test_postgres_cause_management_api.py`, `test_postgres_venue_management_api.py`, `test_postgres_discovery_api.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`, `test_postgres_auth_service.py`):
   - **Result:** `20 passed in 11.73s`

## 6. Deferred Items & Limitations

- Event change history (`GET /api/v3/events/{event_id}/history`) reads from `event_outbox` (`aggregate_type='event'`) because `event_change_history` is not part of the current Alembic PostgreSQL schema; this avoids any schema changes while preserving full auditability.
- Frontend `api.ts` migration from `/api/events*` to `/api/v3/events*` is deferred to the frontend cutover task.

## 7. Final Acceptance Verdict

**PASS**
