# STAGE v3.0.0 — Task 17C: Wave 3 Consolidated Acceptance Audit

**Status:** Complete (Read-Only Acceptance Audit; SQLite Remains Active Runtime)  
**Scope:** Wave 3 PostgreSQL Repositories (`BookingsRepository`, `DigitalPassesRepository`, `PassCheckinsRepository`, `ContributionsRepository`, `FinancialSettlementsRepository`, and `EventsRepository` capacity dependency)  
**Verdict:** **PASS WITH DEFERRED ITEMS**

---

## 1. Executive Summary

All six Wave 3 repositories pass public export checks, schema/FK/constraint fidelity, booking-to-pass quantity mapping, concurrent pass issuance and check-in CAS safety, event capacity atomicity, Model 1/2/3 financial invariants, exact `Decimal` arithmetic, cross-repository transaction commit/rollback, and Wave 0/1/2 regression verification against `stage_v3_mig_test`.

Wave 3 is **safe to close at the repository layer**. Runtime router/service integration, ETL/backfill, and optional partial unique indexes remain deferred.

---

## 2. Acceptance Matrix

| Repository | Tables (`0002`) | Exports in `__init__.py` | Concurrency & Idempotency | Cross-Repo Tx & Isolation | Tests | Status |
|---|---|---|---|---|---|---|
| `BookingsRepository` (`bookings.py`) | `bookings` (25 cols, `UNIQUE(booking_code)`, `NUMERIC(14,2)`) | `BookingStatus`, `RefundStatus`, `BookingRecord`, `BookingCreate`, `BookingUpdate`, `BookingWithPaymentMetadata`, `BookingsRepository` | `DuplicateEntityError` on `id`/`booking_code`; `FOR UPDATE` + idempotent `cancel_booking`; `get_by_idempotency_key` | User/email & organiser scoping; shared tx with `EventsRepository` + `OutboxRepository` | 4/4 passed | **PASS** |
| `DigitalPassesRepository` (`digital_passes.py`) | `digital_passes` (16 cols, `uq_digital_passes_booking_index`, `UNIQUE(verification_token)`) | `DigitalPassStatus`, `DigitalPassRecord`, `DigitalPassCreate`, `DigitalPassUpdate`, `DigitalPassesRepository` | `ON CONFLICT (booking_id, pass_index) DO NOTHING`; contiguous `1..N` pass mapping; CAS `admit_by_token`; HMAC-SHA256 compatible | `user_id` isolation; shared tx with `BookingsRepository` + `EventsRepository` + `OutboxRepository` | 4/4 passed | **PASS** |
| `PassCheckinsRepository` (`pass_checkins.py`) | `pass_checkins` (8 cols, `BIGINT IDENTITY`, `action` CHECK) | `PassCheckinAction`, `PassCheckinRecord`, `PassCheckinCreate`, `CheckinAdmissionResult`, `EventAttendanceSummary`, `PassCheckinsRepository` | Atomic CAS `valid -> used` (`admit_pass`): 5 concurrent scans -> 1 admitted (`200`), 4 `duplicate_rejected` (`409`); blocks tampered/revoked/cancelled | Event/booking/venue/provider/organiser scoping; atomic rollback of both `digital_passes` & `pass_checkins` | 4/4 passed | **PASS** |
| `ContributionsRepository` (`contributions.py`) | `contributions` (16 cols, `NUMERIC(14,2)`, `NUMERIC(5,2)`) | `ContributionStatus`, `ContributionType`, `ContributionRecord`, `ContributionCreate`, `ContributionUpdate`, `ContributionWithPaymentMetadata`, `CauseContributionSummary`, `ContributionsRepository` | `ON CONFLICT (id) DO NOTHING`; Model 3 voluntary donation invariants (`tickets_sold=0`, `booking_id=None`, `100%` to cause); exact `Decimal` summary | `user_id` isolation via `bookings`; `organiser_id` scoping; shared tx + rollback with `OutboxRepository` | 4/4 passed | **PASS** |
| `FinancialSettlementsRepository` (`financial_settlements.py`) | `financial_settlements`, `settlement_allocations`, `settlement_ledger` | `SettlementStatus`, `LedgerEntryType`, `LedgerAccount`, `EventSettlementModel`, `SettlementRecord`, `SettlementAllocationRecord`, `SettlementLedgerRecord`, `FinancialSettlementCreate`, `SettlementAllocationSummary`, `FinancialSettlementsRepository` | Serializes concurrent `create_settlement` via `FOR UPDATE` on `contributions`; `ON CONFLICT` on `settlement_allocations`; `FOR UPDATE` on `transition_status`; append-only `settlement_ledger` | Respects `contribution_id` FK; shared rollback with `OutboxRepository` | 4/4 passed | **PASS** |
| `EventsRepository` (`events.py`) | `events` (33 cols, `canonical_matrix` CHECK) | `EventStatus`, `EventModelType`, `TicketingType`, `EventRecord`, `EventUpdate`, `EventsRepository` | Atomic `decrement_available_seats` (`WHERE available_seats >= :count`) & `restore_available_seats` | Organiser ownership; shared tx with `BookingsRepository`, `DigitalPassesRepository`, `OutboxRepository` | 4/4 passed | **PASS** |

---

## 3. Verification Commands & Actual Results

### 3.1 Full Wave 0–3 + Foundation + Core Schema Suite

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_bookings_repository.py \
  test_postgres_digital_passes_repository.py \
  test_postgres_pass_checkins_repository.py \
  test_postgres_contributions_repository.py \
  test_postgres_financial_settlements_repository.py \
  test_postgres_events_repository.py \
  test_postgres_talent_applications_repository.py \
  test_postgres_municipal_documents_repository.py \
  test_postgres_user_saved_events_repository.py \
  test_postgres_user_settings_repository.py \
  test_postgres_user_reminders_repository.py \
  test_postgres_performer_profiles_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_performance_requests_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_cache_metadata_repository.py \
  test_postgres_analytics_repository.py \
  test_postgres_dead_letter_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **110 passed in 4.72s** (0 failed, 0 skipped).
  - **Wave 3 (including `events`):** 24 passed (`bookings`: 4, `digital_passes`: 4, `pass_checkins`: 4, `contributions`: 4, `financial_settlements`: 4, `events`: 4)
  - **Wave 2 (remaining):** 16 passed (`talent_applications`: 4, `municipal_documents`: 7, `user_saved_events`: 5)
  - **Wave 1:** 24 passed
  - **Wave 0:** 34 passed
  - **Foundation & Core Schema:** 12 passed

### 3.2 Transaction-Neutrality Check

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0" && grep -rn "\.commit(\|\.rollback(" backend/app/repositories/
```

- **Result:** Exit code `1` (0 matches). Zero `.commit()` or `.rollback()` calls exist in `backend/app/repositories/`.

---

## 4. Failed Attempts & Root Causes

- **Task 17C Audit Run:** **0 failures** (110/110 passed on the first execution).
- **Task 17B1–17B5 Implementation Runs:** All five Wave 3 repositories (`17B1`–`17B5`) passed on their initial test runs with **0 failed test runs**.

---

## 5. Cross-Repository Transaction & Financial Invariant Findings

1. **Cross-Repository Atomicity:** All Wave 3 repositories share the caller-injected `AsyncSession` cleanly. Verified under live commit and rollback:
   - `EventsRepository.decrement_available_seats` + `BookingsRepository.create_booking` + `DigitalPassesRepository.issue_passes_for_booking` + `OutboxRepository.record_event`
   - `PassCheckinsRepository.admit_pass` (atomic CAS on `digital_passes` + append to `pass_checkins`)
   - `ContributionsRepository.create_contribution` + `FinancialSettlementsRepository.create_settlement` + `OutboxRepository.record_event`
2. **Financial Invariants Verified:**
   - **Model 1:** `70.00%` Cause / `15.00%` Performer / `15.00%` Venue / `0.00%` Platform on `net_distributable_amount` via `calculate_exact_allocation` (`ROUND_DOWN` party shares + remainder to Cause; `100.01` -> `70.01 + 15.00 + 15.00 = 100.01`).
   - **Model 2:** Rejected for financial settlement (`ValueError`).
   - **Model 3:** `100.00%` voluntary donations allocated to Cause (`booking_id=None`, zero performer/venue/platform deductions).

---

## 6. Deferred Integration Dependencies & Pre-Existing Limitations

1. **Runtime Cutover:** Wiring `app/routers/events.py`, `causes.py`, `passes.py`, `settlements.py`, `users.py`, `app/services/pass_service.py`, and `app/services/financial_settlement.py` to PostgreSQL repositories remains deferred.
2. **Schema Observations (Pre-existing in `0002`):**
   - `contributions` has no `status` or `user_id` column (`status` is derived from linked `bookings`/`financial_settlements`; `list_by_user` scopes via `bookings.user_id`).
   - `bookings` has no partial unique index for Model 2 active RSVPs by `(event_id, LOWER(TRIM(attendee_email))) WHERE status != 'cancelled'`, and `event_outbox` has no unique index on `(aggregate_type, aggregate_id)` for `payment_idempotency` / `donation_idempotency`.
3. **Minor Non-Blocking Warning:** `backend/app/repositories/contributions.py:219` uses `datetime.utcnow().strftime("%Y-%m-%d")` (Python 3.12 `DeprecationWarning`).

---

## 7. Final Verdict

**PASS WITH DEFERRED ITEMS** — All six Wave 3 PostgreSQL repositories are accepted at the repository layer.
