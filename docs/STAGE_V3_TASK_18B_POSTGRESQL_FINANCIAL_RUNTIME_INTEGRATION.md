# STAGE v3.0.0 — Task 18B: PostgreSQL Contribution & Settlement Runtime Integration

**Status:** Complete (Working `/api/v3` vertical slice; legacy SQLite runtime remains untouched)  
**Scope:** PostgreSQL-backed voluntary contributions, Model 1/2/3 financial settlements, allocation breakdowns, ledger history, and status transitions under `/api/v3`

---

## 1. Exact Files Changed / Created

- [`backend/app/services/pg_financial_workflow.py`](../backend/app/services/pg_financial_workflow.py) (created): `PostgresFinancialWorkflowService` orchestrating `CausesRepository`, `ContributionsRepository`, `FinancialSettlementsRepository`, `EventsRepository`, `StageVenuesRepository`, `NotificationRepository`, and `OutboxRepository`.
- [`backend/app/routers/v3_financial.py`](../backend/app/routers/v3_financial.py) (created): Namespaced `/api/v3` endpoints:
  - `POST /api/v3/causes/{cause_id}/contribute` (`require_pg_role(["audience", "performer", "organiser"])`)
  - `GET /api/v3/contributions` (`get_pg_current_user` — user/organiser/admin scoped)
  - `GET /api/v3/causes/{cause_id}/contributions/summary` (`get_pg_current_user`)
  - `POST /api/v3/settlements/calculate-preview` (`get_pg_current_user` — reuses `calculate_exact_allocation`)
  - `GET /api/v3/events/{event_id}/settlements` (`require_pg_role(["organiser", "provider"])`)
  - `GET /api/v3/settlements/{settlement_id}`, `GET /api/v3/settlements/{settlement_id}/allocations`, `GET /api/v3/settlements/{settlement_id}/ledger` (`require_pg_role(["organiser", "provider"])`)
  - `POST /api/v3/settlements/{settlement_id}/execute`, `POST /api/v3/settlements/{settlement_id}/transition` (`require_pg_role(["organiser"])`)
- [`backend/app/main.py`](../backend/app/main.py) (updated): Registered `v3_financial_router`.
- [`backend/test_postgres_financial_workflow.py`](../backend/test_postgres_financial_workflow.py) (created): End-to-end `/api/v3` HTTP + concurrency + rollback tests against `stage_v3_mig_test`.

---

## 2. Financial Invariants & Transaction Boundaries

- **Model 1 (`70/15/15/0`):** Reuses `calculate_exact_allocation` and `validate_model_1_percentages` from `app.services.financial_settlement` with `Decimal` arithmetic (`100.01` -> `70.01` Cause / `15.00` Performer / `15.00` Venue / `0.00` Platform, rounding remainder `0.01` to Cause).
- **Model 2:** Free RSVP bookings create zero settlements; `FinancialSettlementsRepository.create_settlement` rejects `model_2_open_talent` with `ValueError`.
- **Model 3:** `POST /api/v3/causes/{cause_id}/contribute` enforces verified & active cause, allocates `100.00%` to the cause (`performer_share=0.00`, `venue_share=0.00`), increments `causes.current_amount`, creates `contributions`, `financial_settlements` (`settled`), `settlement_allocations`, `settlement_ledger` (`credit` to `cause_endowment`), `event_outbox`, and `notifications` in one caller-owned `AsyncSession` transaction.
- **Concurrency & Idempotency:** Locks parent `causes` row `FOR UPDATE` before checking `event_outbox` (`donation_idempotency`), ensuring concurrent duplicate requests with the same `idempotencyKey` serialize cleanly (1 succeeds `201`, 2 blocked `409`).
- **Immutability & Ownership:** Completed (`settled`), `reversed`, and `failed` settlements cannot be mutated back to `pending` (`400`); organiser/provider/user ownership is enforced from `get_pg_current_user` (never caller-supplied user IDs).

---

## 3. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_financial_workflow.py \
  test_postgres_booking_workflow.py \
  test_postgres_financial_settlements_repository.py \
  test_postgres_contributions_repository.py
```

- **Result:** **13 passed in 5.27s** (0 failed, 0 skipped; 0 failed attempts).

---

## 4. Deferred Work

- Legacy SQLite router cutover (`causes.py`, `settlements.py`), frontend API switch, and PostgreSQL-backed outbox Kafka publisher worker cutover remain deferred.
