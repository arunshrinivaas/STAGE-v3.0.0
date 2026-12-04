# STAGE v3.0.0 — Task 17B2: PostgreSQL `DigitalPassesRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `digital_passes` (Alembic revision `20261203_0002_core_application_schema.py`)

---

## 1. Implementation Details

Implemented in [`backend/app/repositories/digital_passes.py`](../backend/app/repositories/digital_passes.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- **Typed Models:**
  - `DigitalPassStatus = Literal["valid", "used", "cancelled", "revoked"]`
  - `DigitalPassRecord(BaseModel)` — mirrors all 16 `digital_passes` columns.
  - `DigitalPassCreate(BaseModel)` — enforces `pass_index >= 1`, `verification_token`, and `token_signature`.
  - `DigitalPassUpdate(BaseModel)` — partial update fields.
- **`DigitalPassesRepository(BaseAsyncRepository)`:**
  - `create_pass(payload, *, idempotent=True)` — uses `ON CONFLICT (booking_id, pass_index) DO NOTHING` when `idempotent=True` (returning the existing row on conflict) and raises `DuplicateEntityError` on non-idempotent duplicates or `verification_token`/PK collisions.
  - `issue_passes_for_booking(*, booking_id, items, idempotent=True)` — validates contiguous `1..N` `pass_index` mapping and matching `booking_id`, issuing `N` individual passes.
  - `get_by_id`, `get_by_verification_token`, `get_for_user`, `get_by_booking_and_index`.
  - `list_by_booking`, `list_by_user`, `list_by_event` (ordered deterministically).
  - `update_status` (locks row `FOR UPDATE`, validates transitions: `valid -> valid|used|cancelled|revoked`, terminal states `used`/`cancelled`/`revoked` cannot revert to `valid`).
  - `admit_by_token` — atomic CAS `UPDATE ... WHERE verification_token = :token AND status = 'valid' RETURNING ...`.
  - `revoke_by_booking` (cancels/revokes non-used passes while preserving `used` passes) and `revoke_pass`.

### Invariants Preserved
- Never calls `commit()` or `rollback()`.
- Never stores plaintext signing secrets; preserves compatibility with `generate_verification_token`, `sign_token`, and `verify_token_signature` in `app.services.pass_service`.
- Enforces `uq_digital_passes_booking_index` `(booking_id, pass_index)` and `verification_token` uniqueness.
- Shares transactions cleanly with `EventsRepository`, `BookingsRepository`, and `OutboxRepository`.

---

## 2. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_digital_passes_repository.py \
  test_postgres_bookings_repository.py \
  test_postgres_events_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **33 passed in 2.59s** (0 failed, 0 skipped; 0 failed attempts).
  - `test_postgres_digital_passes_repository.py`: 4 passed (2 unit + 2 live)
  - `test_postgres_bookings_repository.py`: 4 passed
  - `test_postgres_events_repository.py`: 4 passed
  - `test_postgres_outbox_repository.py`: 9 passed
  - `test_postgres_repository_foundation.py`: 6 passed
  - `test_postgres_core_schema.py`: 6 passed

---

## 3. Limitations & Deferred Runtime Integration

- `PassCheckinsRepository` (`pass_checkins`), `ContributionsRepository` (`contributions`), and `FinancialSettlementsRepository` (`financial_settlements`, `settlement_allocations`, `settlement_ledger`) remain to be implemented in subsequent Wave 3 tasks.
- Router/service cutover (`app/services/pass_service.py`, `app/routers/events.py`) remains deferred.
