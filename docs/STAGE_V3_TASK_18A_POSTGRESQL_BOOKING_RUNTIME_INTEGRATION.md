# STAGE v3.0.0 — Task 18A: PostgreSQL Runtime Integration — Event-to-Booking Workflow

**Status:** Complete (Working `/api/v3` vertical slice; legacy SQLite runtime remains untouched)  
**Scope:** PostgreSQL-backed Event-to-Booking, Digital Pass Issuance, Cancellation & Check-in runtime integration under `/api/v3`

---

## 1. Exact Files Changed / Created

- [`backend/app/services/pg_booking_workflow.py`](../backend/app/services/pg_booking_workflow.py) (created): `PostgresBookingWorkflowService` orchestrating `EventsRepository`, `BookingsRepository`, `DigitalPassesRepository`, `PassCheckinsRepository`, `CausesRepository`, `ContributionsRepository`, `FinancialSettlementsRepository`, `NotificationRepository`, and `OutboxRepository`.
- [`backend/app/routers/v3_bookings.py`](../backend/app/routers/v3_bookings.py) (created): Namespaced `/api/v3` endpoints:
  - `GET /api/v3/events`, `GET /api/v3/events/{event_id}` (authenticated via `get_pg_current_user`)
  - `POST /api/v3/bookings` (`require_pg_role(["audience"])`)
  - `GET /api/v3/bookings`, `GET /api/v3/bookings/{booking_id}`, `POST /api/v3/bookings/{booking_id}/cancel`
  - `GET /api/v3/bookings/{booking_id}/passes`, `GET /api/v3/passes/my-passes`
  - `POST /api/v3/passes/check-in`, `GET /api/v3/events/{event_id}/attendance` (`require_pg_role(["provider", "organiser"])`)
- [`backend/app/main.py`](../backend/app/main.py) (updated): Registered `v3_bookings_router`.
- [`backend/test_postgres_booking_workflow.py`](../backend/test_postgres_booking_workflow.py) (created): End-to-end `/api/v3` API + concurrency + rollback tests against `stage_v3_mig_test`.

---

## 2. Transaction Boundaries & Security Guarantees

- **Single Caller-Owned Transaction:** `get_pg_db_required()` in `app/services/pg_auth.py` provides one `AsyncSession` per request, commits on normal return, and rolls back on `HTTPException` or unhandled errors. Repositories never call `commit()` or `rollback()`.
- **Booking Creation Atomicity:** `EventsRepository.decrement_available_seats` (atomic conditional `UPDATE`) + `BookingsRepository.create_booking` + `CausesRepository.increment_current_amount` / `ContributionsRepository` / `FinancialSettlementsRepository` (when Model 1 + linked cause) + `NotificationRepository` + `OutboxRepository` (`booking.created`, `payment_idempotency`, `contribution.recorded`, `settlement.pending`) + `DigitalPassesRepository.issue_passes_for_booking` (`N` HMAC-SHA256 signed passes).
- **Rejection Audit Persistence in Check-In:** When `PassCheckinsRepository.admit_pass` rejects a scan (`duplicate_rejected`, `tampered_rejected`, `revoked_rejected`, `cancelled_rejected`), `v3_checkin_pass` explicitly commits the append-only `pass_checkins` audit row before raising `HTTPException(409/400)` so rejection telemetry is not rolled back.
- **Identity & Isolation:** User identity and roles are derived strictly from `get_pg_current_user` / `require_pg_role` (never from caller-supplied `user_id`). Fails closed with HTTP `503` if PostgreSQL is unconfigured.

---

## 3. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_booking_workflow.py \
  test_postgres_auth_service.py \
  test_postgres_bookings_repository.py \
  test_postgres_digital_passes_repository.py \
  test_postgres_pass_checkins_repository.py \
  test_postgres_events_repository.py
```

- **Result:** **22 passed in 9.79s** (0 failed, 0 skipped).
- **Failures encountered & resolved during Task 18A:**
  1. `v3_checkin_pass` initially raised `HTTPException(409)` without committing the `duplicate_rejected` audit row, causing `get_pg_db_required()` to roll it back; fixed in `app/routers/v3_bookings.py` by committing `result.checkin` before raising `HTTPException`.
  2. Test route assertion initially inspected `main_app.routes` directly (`_IncludedRouter` lacked `.path`); fixed in `test_postgres_booking_workflow.py` to inspect `main_app.openapi()["paths"]`.

---

## 4. Blockers & Deferred Work

- **No schema blockers** encountered for the `/api/v3` event-to-booking vertical slice.
- **Prerequisite for live runtime usage:** PostgreSQL must be populated with venues, causes, and events (via future ETL/admin endpoints); `stage_v3_mig_test` starts empty and does not fall back to SQLite.
- **Deferred:** Legacy SQLite router cutover, frontend API switch, PostgreSQL-backed outbox Kafka publisher worker cutover (currently `outbox_publisher` polls SQLite unless adapted), and `/api/v3` event/venue/cause creation endpoints.
