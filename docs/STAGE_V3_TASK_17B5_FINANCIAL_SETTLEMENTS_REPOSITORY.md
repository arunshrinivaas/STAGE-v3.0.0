# STAGE v3.0.0 — Task 17B5: PostgreSQL `FinancialSettlementsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Tables:** `financial_settlements`, `settlement_allocations`, `settlement_ledger` (Alembic revision `20261203_0002_core_application_schema.py`)

---

## 1. Implementation Details

Implemented in [`backend/app/repositories/financial_settlements.py`](../backend/app/repositories/financial_settlements.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- **Typed Models:**
  - `SettlementStatus = Literal["pending", "approved", "settled", "failed", "reversed"]`
  - `LedgerEntryType = Literal["credit", "debit", "allocation", "payout", "reversal"]`
  - `LedgerAccount = Literal["escrow", "performer_payout", "venue_payout", "cause_endowment", "platform_operations"]`
  - `EventSettlementModel = Literal["model_1_commercial", "model_2_open_talent", "model_3_cause_driven"]`
  - `SettlementRecord`, `SettlementAllocationRecord`, `SettlementLedgerRecord`, `FinancialSettlementCreate`, `SettlementAllocationSummary`.
- **`FinancialSettlementsRepository(BaseAsyncRepository)`:**
  - `create_settlement(payload, *, idempotent=True)` — locks parent `contributions` row `FOR UPDATE`, enforces Model 1 (`70/15/15/0`), Model 2 (rejected with `ValueError`), and Model 3 (`100/0/0/0`), delegates exact `Decimal` math to `calculate_exact_allocation` in `app.services.financial_settlement`, and atomically writes `financial_settlements`, `settlement_allocations`, and the initial `settlement_ledger` credit entry inside the caller's transaction.
  - `get_by_id`, `get_by_contribution_id`, `get_allocation`, `list_ledger_entries`.
  - `list_by_event`, `list_by_cause`, `list_by_organiser`.
  - `create_allocation`, `append_ledger_entry` (append-only journal).
  - `transition_status(settlement_id, status)` — row-locked `FOR UPDATE` with validated transitions (`pending -> approved|settled|failed|reversed`, `approved -> settled|failed|reversed`, `settled -> reversed`; `settled`/`reversed`/`failed` cannot revert).
  - `get_allocation_summary(event_id=None, cause_id=None, status=None)` — exact `Decimal` (`NUMERIC(14,2)`) aggregation.

---

## 2. Financial Invariant Verification

- **Model 1:** `70.00%` Cause, `15.00%` Performer, `15.00%` Venue, `0.00%` Platform on `net_distributable_amount`. Tested with `gross_amount=100.01`: `performer_share=15.00`, `venue_share=15.00`, `cause_share=70.01`, `rounding_remainder=0.01`, `cause + performer + venue + platform == 100.01`.
- **Model 2:** `create_settlement(..., event_model="model_2_open_talent")` raises `ValueError`.
- **Model 3:** `100.00%` allocated to Cause (`performer_share=0.00`, `venue_share=0.00`, `platform_fee=0.00`); non-zero performer/venue/platform percentages raise `ValueError`.
- **Idempotency & Concurrency:** 3 concurrent `create_settlement(..., idempotent=True)` calls for the same `contribution_id` serialized cleanly via `SELECT ... FOR UPDATE` on `contributions` and produced 1 settlement row; `idempotent=False` raised `DuplicateEntityError`.
- **Transaction Neutrality:** Never calls `commit()` or `rollback()`; shared rollback with `OutboxRepository` leaves no settlement, allocation, ledger, or outbox rows.

---

## 3. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_financial_settlements_repository.py \
  test_postgres_contributions_repository.py \
  test_postgres_bookings_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **37 passed in 2.09s** (0 failed, 0 skipped; 0 failed attempts).
  - `test_postgres_financial_settlements_repository.py`: 4 passed (2 unit + 2 live)
  - `test_postgres_contributions_repository.py`: 4 passed
  - `test_postgres_bookings_repository.py`: 4 passed
  - `test_postgres_causes_repository.py`: 4 passed
  - `test_postgres_outbox_repository.py`: 9 passed
  - `test_postgres_repository_foundation.py`: 6 passed
  - `test_postgres_core_schema.py`: 6 passed

---

## 4. Deferred Integration Dependencies

- Router/service cutover (`app/services/financial_settlement.py`, `app/routers/settlements.py`, `app/routers/events.py`, `app/routers/causes.py`) remains deferred.
- Consolidated Wave 3 Acceptance Audit (`Task 17C`) is the next step before any runtime cutover.
