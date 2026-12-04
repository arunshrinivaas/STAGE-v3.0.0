# STAGE v3.0.0 — Task 17B4: PostgreSQL `ContributionsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `contributions` (Alembic revision `20261203_0002_core_application_schema.py`)

---

## 1. Implementation Details

Implemented in [`backend/app/repositories/contributions.py`](../backend/app/repositories/contributions.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- **Typed Models:**
  - `ContributionStatus = Literal["recorded", "refunded"]`
  - `ContributionType = Literal["voluntary_donation", "ticket_pledge"]`
  - `ContributionRecord(BaseModel)` — mirrors all 16 `contributions` columns with exact `Decimal` monetary fields (`gross_proceeds`, `pledged_percentage`, `impact_amount`), derived `contribution_type`, and derived `status` (based on linked `bookings.status == 'cancelled'` or `financial_settlements.status == 'reversed'`).
  - `ContributionCreate`, `ContributionUpdate`, `ContributionWithPaymentMetadata`, `CauseContributionSummary`.
- **`ContributionsRepository(BaseAsyncRepository)`:**
  - `create_contribution(payload, *, idempotent=True)` — enforces Model 3 voluntary donation invariants (`tickets_sold == 0` must have `booking_id=None`, `pledged_percentage == 100.00`, and `impact_amount == gross_proceeds`), uses `ON CONFLICT (id) DO NOTHING` when `idempotent=True`, and raises `DuplicateEntityError` when `idempotent=False`.
  - `get_by_id(contribution_id)`
  - `list_by_cause`, `list_by_event`, `list_by_user` (via `bookings.user_id`), `list_by_organiser` (via `causes.organizer_id` / `events.organiser_id`)
  - `update_status(contribution_id, updates)` — validates status transitions (`refunded -> recorded` blocked with `ValueError`)
  - `get_with_payment_metadata(contribution_id, idempotency_key=None)` — queries `event_outbox` (`donation_idempotency` / `payment_idempotency`) without inventing columns on `contributions`
  - `get_cause_summary(cause_id)` — exact `Decimal` (`NUMERIC(14,2)`) aggregation of voluntary donations vs. ticket pledges

### Invariants Preserved
- Never calls `commit()` or `rollback()`.
- Never uses floating-point arithmetic for monetary values.
- Never creates `financial_settlements` rows or applies Model 1 performer/venue splits to Model 3 voluntary donations.
- Preserves existing `contributions` schema without inventing columns (`status` and `user_id` do not exist on `contributions` in `0002`).

---

## 2. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_contributions_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_bookings_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **33 passed in 1.86s** (0 failed, 0 skipped; 0 failed attempts).
  - `test_postgres_contributions_repository.py`: 4 passed (2 unit + 2 live)
  - `test_postgres_causes_repository.py`: 4 passed
  - `test_postgres_bookings_repository.py`: 4 passed
  - `test_postgres_outbox_repository.py`: 9 passed
  - `test_postgres_repository_foundation.py`: 6 passed
  - `test_postgres_core_schema.py`: 6 passed

---

## 3. Limitations & Deferred Integration

- `contributions` is an append-only ledger table in Alembic `0002` without a dedicated `status` or `user_id` column; `status` is derived from linked `bookings`/`financial_settlements`, and `list_by_user` scopes via `bookings.user_id` (voluntary donations with `booking_id=None` do not carry a `user_id` FK in `0002`).
- `FinancialSettlementsRepository` (`financial_settlements`, `settlement_allocations`, `settlement_ledger`) and router/service cutover (`app/routers/causes.py`, `app/routers/events.py`) remain deferred.
