# STAGE v3.0.0 — Task 17B3: PostgreSQL `PassCheckinsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `pass_checkins` (Alembic revision `20261203_0002_core_application_schema.py`)

---

## 1. Implementation Details

Implemented in [`backend/app/repositories/pass_checkins.py`](../backend/app/repositories/pass_checkins.py) and exported from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- **Typed Models:**
  - `PassCheckinAction = Literal["admitted", "duplicate_rejected", "tampered_rejected", "revoked_rejected", "cancelled_rejected"]`
  - `PassCheckinRecord(BaseModel)` — mirrors all 8 `pass_checkins` columns (`id`, `pass_id`, `scanner_user_id`, `scanner_role`, `scanned_at`, `action`, `device_info`, `notes`).
  - `PassCheckinCreate(BaseModel)` — validated input for append-only audit insertion.
  - `CheckinAdmissionResult(BaseModel)` — pairs admission status (`admitted`, `http_status`, `message`) with `pass_record` and `checkin`.
  - `EventAttendanceSummary(BaseModel)` — event-level counts for `total_passes`, `admitted_count`, `valid_count`, `cancelled_or_revoked_count`, `duplicate_rejected_count`, `tampered_rejected_count`, and `revoked_or_cancelled_rejected_count`.
- **`PassCheckinsRepository(BaseAsyncRepository)`:**
  - `admit_pass(*, verification_token, scanner_user_id=None, scanner_role=None, device_info=None, signature_valid=True)` — executes atomic CAS `UPDATE digital_passes SET status = 'used', used_at = NOW(), ... WHERE id = :pass_id AND status = 'valid' RETURNING ...` paired with append-only `pass_checkins` logging (`admitted`, `duplicate_rejected`, `tampered_rejected`, `revoked_rejected`, `cancelled_rejected`) inside the caller's single transaction.
  - `record_checkin(payload)` — appends audit entry and blocks duplicate `action='admitted'` per `pass_id` with `DuplicateEntityError`.
  - `get_by_id`, `get_admitted_by_pass_id`, `list_by_pass_id`.
  - `list_by_event`, `list_by_booking`, `list_by_venue_or_provider` (supports `venue_id`, `provider_id`, `organiser_id`).
  - `get_event_attendance_summary(event_id)`.

### Invariants Preserved
- Never calls `commit()` or `rollback()`.
- Atomic CAS prevents concurrent duplicate admissions (tested with 5 concurrent workers: 1 admitted `200`, 4 `duplicate_rejected` `409`).
- Invalid/tampered, revoked, cancelled, and already-used passes are never admitted.
- Both `digital_passes.status` and `pass_checkins` roll back atomically on caller rollback.

---

## 2. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_pass_checkins_repository.py \
  test_postgres_digital_passes_repository.py \
  test_postgres_bookings_repository.py \
  test_postgres_events_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **37 passed in 2.12s** (0 failed, 0 skipped; 0 failed attempts).
  - `test_postgres_pass_checkins_repository.py`: 4 passed (2 unit + 2 live)
  - `test_postgres_digital_passes_repository.py`: 4 passed
  - `test_postgres_bookings_repository.py`: 4 passed
  - `test_postgres_events_repository.py`: 4 passed
  - `test_postgres_outbox_repository.py`: 9 passed
  - `test_postgres_repository_foundation.py`: 6 passed
  - `test_postgres_core_schema.py`: 6 passed

---

## 3. Deferred Items

- `ContributionsRepository` and `FinancialSettlementsRepository` remain to be implemented in Task `17B4`.
- Router/service cutover (`app/services/pass_service.py`, `app/routers/passes.py`) remains deferred.
