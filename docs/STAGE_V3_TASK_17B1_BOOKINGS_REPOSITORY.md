# STAGE v3.0.0 — Task 17B1: PostgreSQL `BookingsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `bookings` (Alembic revision `20261203_0002_core_application_schema.py`)

---

## 1. Implementation Details

Implemented in [`backend/app/repositories/bookings.py`](../backend/app/repositories/bookings.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- **Typed Models:**
  - `BookingStatus = Literal["confirmed", "cancelled"]`
  - `RefundStatus = Literal["none", "not_applicable", "pending", "completed", "failed"]`
  - `BookingRecord(BaseModel)` — mirrors all 25 `bookings` columns with `Decimal` monetary fields (`total_paid`, `cause_contribution_amount`, `refund_amount`).
  - `BookingCreate(BaseModel)` — enforces `ticket_count >= 1` and non-negative `Decimal` amounts.
  - `BookingUpdate(BaseModel)` — partial status/cancellation/refund fields.
  - `BookingWithPaymentMetadata(BaseModel)` — pairs `BookingRecord` with simulated payment metadata queried from `event_outbox` (`aggregate_type = 'payment_idempotency'`), without inventing payment columns on `bookings`.
- **`BookingsRepository(BaseAsyncRepository)`:**
  - `create_booking(payload: BookingCreate) -> BookingRecord`
  - `get_by_id(booking_id: str) -> BookingRecord | None`
  - `get_by_code(booking_code: str) -> BookingRecord | None`
  - `get_for_user(*, booking_id, user_id=None, attendee_email=None) -> BookingRecord | None`
  - `has_active_rsvp_for_email(*, event_id, attendee_email) -> BookingRecord | None`
  - `get_by_idempotency_key(*, idempotency_key) -> dict[str, Any] | None`
  - `list_by_user(*, user_id=None, attendee_email=None, event_id=None, status=None, limit=50, offset=0)`
  - `list_by_event(*, event_id, status=None, attendee_email=None, limit=50, offset=0)`
  - `list_by_organiser(*, organiser_id, event_id=None, status=None, limit=50, offset=0)`
  - `update_status(*, booking_id, status, cancellation_reason=None, refund_status=None, refund_amount=None, cancelled_at=None)` (locks row `FOR UPDATE`, validates `confirmed -> cancelled`, rejects `cancelled -> confirmed`, idempotent on `cancelled -> cancelled`)
  - `cancel_booking(*, booking_id, reason=..., refund_status="not_applicable", refund_amount=Decimal("0.00"), cancelled_at=None, user_id=None, attendee_email=None)`
  - `get_with_payment_metadata(*, booking_id, user_id=None, attendee_email=None)`

### Invariants Preserved
- Never calls `commit()` or `rollback()`.
- Never issues digital passes or mutates `events.available_seats`.
- Never invents payment columns absent from `bookings`.
- Preserves `ticket_count` and exact `Decimal` (`NUMERIC(14,2)`) values.
- Translates `id` / `booking_code` unique violations (`23505`) to `DuplicateEntityError`, FK violations (`23503`) to `RepositoryIntegrityError`, and SQLAlchemy driver errors to `RepositoryQueryError`.

---

## 2. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_bookings_repository.py \
  test_postgres_events_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **29 passed in 1.72s** (0 failed, 0 skipped; 0 failed attempts).
  - `test_postgres_bookings_repository.py`: 4 passed (2 unit + 2 live)
  - `test_postgres_events_repository.py`: 4 passed
  - `test_postgres_outbox_repository.py`: 9 passed
  - `test_postgres_repository_foundation.py`: 6 passed
  - `test_postgres_core_schema.py`: 6 passed

---

## 3. Unresolved Dependencies & Limitations

- `DigitalPassesRepository`, `ContributionsRepository`, and `FinancialSettlementsRepository` remain to be implemented in Tasks `17B2`–`17B4`.
- Router/service cutover (`app/routers/events.py`, `app/routers/users.py`) and Model 2 partial unique index on `(event_id, LOWER(TRIM(attendee_email))) WHERE status != 'cancelled'` remain deferred.
