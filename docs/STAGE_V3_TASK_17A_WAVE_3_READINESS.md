# STAGE v3.0.0 — Task 17A: Wave 3 Dependency & Implementation Readiness

**Status:** Read-Only Inspection Complete (No source, migration, or database changes made)  
**Scope:** `bookings`, `digital_passes`, `pass_checkins`, `financial_settlements`, `settlement_allocations`, `settlement_ledger` (plus `contributions` dependency)

---

## 1. Dependency Map & Schema Inventory (`0002` Alembic Core Schema)

```mermaid
flowchart LR
    Users["users (Wave 0/Identity)"] --> Bookings["bookings"]
    Events["events (Wave 2)"] --> Bookings
    Bookings -->|"ON DELETE CASCADE"| Passes["digital_passes"]
    Events --> Passes
    Users --> Passes
    Passes -->|"RESTRICT (append-only)"| Checkins["pass_checkins"]
    Bookings -->|"ON DELETE SET NULL"| Contribs["contributions"]
    Causes["causes (Wave 1)"] --> Contribs
    Events --> Contribs
    Contribs --> Settlements["financial_settlements"]
    Causes --> Settlements
    Events --> Settlements
    Settlements -->|"ON DELETE CASCADE"| Allocations["settlement_allocations"]
    Settlements -->|"RESTRICT (append-only)"| Ledger["settlement_ledger"]
    Outbox["event_outbox (Wave 0)"] -.->|"Booking / Pass / Payment / Settlement events"| Kafka["Post-commit Kafka"]
    Notif["notifications (Wave 0)"] -.->|"Booking / Cancel receipts"| Users
```

| Table | PK & Identity | Foreign Keys | Unique / Check Constraints | Indexes |
|---|---|---|---|---|
| `bookings` | `id TEXT PK` | `event_id -> events(id)`, `user_id -> users(id) ON DELETE SET NULL` | `UNIQUE(booking_code)`; `total_paid`, `cause_contribution_amount`, `refund_amount` are `NUMERIC(14,2)` | `idx_bookings_user_id`, `idx_bookings_event_status` |
| `digital_passes` | `id TEXT PK` | `booking_id -> bookings(id) ON DELETE CASCADE`, `event_id -> events(id)`, `user_id -> users(id)` | `UNIQUE(verification_token)`, `UNIQUE(booking_id, pass_index)` (`uq_digital_passes_booking_index`), `CHECK status IN ('valid','used','cancelled','revoked')` | `idx_passes_token`, `idx_passes_booking` |
| `pass_checkins` | `id BIGINT IDENTITY PK` | `pass_id -> digital_passes(id)` | `CHECK action IN ('admitted','duplicate_rejected','tampered_rejected','revoked_rejected','cancelled_rejected')` | `idx_checkins_pass` |
| `contributions` *(prereq)* | `id TEXT PK` | `cause_id -> causes(id)`, `event_id -> events(id)`, `booking_id -> bookings(id) ON DELETE SET NULL` | `gross_proceeds`, `impact_amount` `NUMERIC(14,2)`, `pledged_percentage` `NUMERIC(5,2)` | None in `0002` |
| `financial_settlements` | `id TEXT PK` | `contribution_id -> contributions(id)`, `campaign_id -> causes(id)`, `event_id -> events(id)` | `CHECK status IN ('pending','approved','settled','failed','reversed')`; money cols `NUMERIC(14,2)`, pct cols `NUMERIC(5,2)` | `idx_settlements_status` |
| `settlement_allocations` | `settlement_id TEXT PK` | `settlement_id -> financial_settlements(id) ON DELETE CASCADE` | 1:1 companion table; `NUMERIC(14,2)` & `NUMERIC(5,2)` | PK index |
| `settlement_ledger` | `id BIGINT IDENTITY PK` | `settlement_id -> financial_settlements(id)` | `CHECK entry_type IN ('credit','debit','allocation','payout','reversal')`, `CHECK account IN ('escrow','performer_payout','venue_payout','cause_endowment','platform_operations')` | `idx_ledger_settlement` |

---

## 2. Existing Implementation Trace

1. **Booking-to-Pass Issuance (`app/routers/events.py` L919–1329, `app/services/pass_service.py` L30–113):**
   - Validates event existence & non-cancelled status; resolves event discriminators (`model_1_commercial`, `model_2_open_talent`, `model_3_cause_driven`).
   - **Model 2 duplicate RSVP guard:** blocks if active booking (`status != 'cancelled'`) exists for `(event_id, LOWER(TRIM(attendee_email)))`.
   - **Model 1 allocation gate:** blocks paid bookings unless `cause_pct + performer_pct + venue_pct == 100.0` with `cause_pct` strictly largest.
   - **Payment simulation & idempotency:** checks `event_outbox` for `aggregate_type = 'payment_idempotency'` & `aggregate_id = idempotencyKey` (409 on duplicate); validates `paymentAmount`, `paymentMethod`, `simulatedOutcome` (`failed` -> 402, `cancelled` -> 400). Note: payment fields (`paymentStatus`, `paymentMethod`, `transactionRef`, `bookingType`) are **not** columns on `bookings`—they live in the `payment.simulated_transaction` outbox payload and `BookingResponse`.
   - **Quantity-to-pass mapping:** `issue_digital_passes_for_booking(..., ticket_count=payload.ticketCount, attendees=payload.attendees)` creates `N = max(1, ticket_count)` rows in `digital_passes` with `pass_index = 1..N`, each with its own `verification_token` (`stg_tok_...`) and HMAC-SHA256 `token_signature` bound to `{token}:{booking_code}:{event_id}`.
2. **Check-in (`app/services/pass_service.py` L230–325):**
   - Verifies HMAC signature -> logs `tampered_rejected` if invalid.
   - Rejects `used` (`duplicate_rejected`, 409) or `cancelled`/`revoked` (`revoked_rejected`, 400).
   - Executes atomic CAS `UPDATE digital_passes SET status = 'used', used_at = NOW(), ... WHERE verification_token = :token AND status = 'valid'`. If 0 rows updated, logs `duplicate_rejected` (409).
   - Appends `admitted` row to `pass_checkins` and records `pass.checked_in` in `event_outbox`.
3. **Cancellation & Refunds (`app/routers/events.py` L1333–1600):**
   - `cancel_booking`: idempotent if already `cancelled`; restores `events.available_seats` (if event not cancelled); sets `digital_passes.status = 'cancelled'`; for paid bookings, calls `reverse_settlement_for_refund(...)`, decrements `causes.current_amount` (`GREATEST(0, current_amount - cause_contrib)`), sets `refund_status = 'completed'`, `refund_amount = total_paid`, records `payment.refund_simulated` + `booking.cancelled` outbox events, and inserts audience/organiser notifications.
   - `cancel_event`: voids passes, refunds bookings, and emits stakeholder notifications/outbox events.
4. **Settlement & Ledger (`app/services/financial_settlement.py` L1–760, `app/routers/settlements.py`):**
   - **Model 1:** Default `model_1_70_15_15_v1` (`70%` Cause, `15%` Performer, `15%` Venue, `0%` Platform) on `net_distributable_amount = gross_amount - refunds_and_deductions` using exact `Decimal` (`ROUND_HALF_UP`); any rounding remainder goes to Cause. Creates `financial_settlements` (`pending`), `settlement_allocations`, `settlement_ledger` (`credit` to `escrow`), and `settlement.pending` outbox event.
   - **Model 2:** No financial settlement (`is_free_booking = True`).
   - **Model 3:** Voluntary cause donations / free RSVP (`create_booking` treats `free_rsvp`/`open_walkin` as free; no Model 1 tripartite settlement).
   - **Disbursement (`execute_settlement`):** idempotent if `settled`; blocks `reversed`/`failed`; appends `debit` (`escrow`) and `allocation` (`cause_endowment`, `performer_payout`, `venue_payout`), marks `settled`, emits `settlement.completed`.
   - **Reversal (`reverse_settlement_for_refund`):** idempotent if `reversed`; appends `reversal` ledger entries (`escrow` if `pending`, party accounts if `settled`), marks `reversed`, emits `settlement.reversed`.

---

## 3. Single-Transaction Boundaries & Outbox/Kafka Semantics

All multi-table mutations below must run inside **one caller-owned `AsyncSession` transaction**, with **post-commit** Redis invalidation and Kafka publishing via the existing `event_outbox` worker:

1. **Booking Creation Tx:** `EventsRepository.decrement_available_seats` + `BookingsRepository.create_booking` + `DigitalPassesRepository.issue_passes_for_booking` + (if Model 1 + linked cause) `CausesRepository` increment + `ContributionsRepository.create_contribution` + `FinancialSettlementsRepository.create_settlement` (with `settlement_allocations` & initial `settlement_ledger` credit) + `NotificationRepository` + `OutboxRepository` (`booking.created`, `contribution.recorded`, `settlement.pending`, `payment.simulated_transaction`).
2. **Booking Cancellation Tx:** `BookingsRepository.cancel_booking` + `EventsRepository.restore_available_seats` + `DigitalPassesRepository.cancel_by_booking` + `FinancialSettlementsRepository.reverse_settlement` + `CausesRepository` decrement + `NotificationRepository` + `OutboxRepository` (`booking.cancelled`, `payment.refund_simulated`, `settlement.reversed`).
3. **Pass Check-In Tx:** `DigitalPassesRepository.admit_by_token` (atomic CAS `WHERE status = 'valid'`) + `PassCheckinsRepository.record_checkin` + `OutboxRepository` (`pass.checked_in`).
4. **Settlement Disbursement Tx:** `FinancialSettlementsRepository.execute_settlement` (row lock `FOR UPDATE` + status guard + `settlement_ledger` debit/allocations) + `OutboxRepository` (`settlement.completed`).

---

## 4. Concurrency, Idempotency & Schema Gaps

- **Concurrency risks:**
  - Seat overselling: mitigated by `EventsRepository.decrement_available_seats` (`WHERE available_seats >= :count`).
  - Concurrent pass check-in: must use atomic `UPDATE ... WHERE verification_token = :token AND status = 'valid' RETURNING ...` (no read-then-write race).
  - Concurrent settlement execution/reversal: must lock `financial_settlements` row with `SELECT ... FOR UPDATE` before appending `settlement_ledger` entries.
  - Concurrent duplicate bookings with `idempotencyKey`: SQLite checks `event_outbox` before insert; in PostgreSQL, checking `event_outbox` without a unique constraint on `(aggregate_type, aggregate_id)` can race unless a unique partial index or `ON CONFLICT` / lock is used.
- **Idempotency invariants:**
  - `DigitalPassesRepository`: `UNIQUE(booking_id, pass_index)` (`ON CONFLICT DO NOTHING` + select existing).
  - `BookingsRepository`: `booking_code` unique; cancellation idempotent on `status = 'cancelled'`.
  - `FinancialSettlementsRepository`: `execute_settlement` idempotent on `settled`; `reverse_settlement` idempotent on `reversed`.
- **Schema gaps / observations (no migration required to start repository layer, but note before cutover):**
  1. **`contributions` table dependency:** `financial_settlements.contribution_id` is a `NOT NULL` FK to `contributions(id)`. Wave 3 must include a minimal `ContributionsRepository` (or handle it as Wave 3.0 prerequisite) before `FinancialSettlementsRepository` can be live-tested.
  2. **Model 2 RSVP uniqueness index:** `bookings` has no partial unique index on `(event_id, LOWER(TRIM(attendee_email))) WHERE status != 'cancelled'`; currently enforced at query/transaction level.
  3. **Outbox payment idempotency uniqueness:** `event_outbox` has no unique index on `(aggregate_type, aggregate_id)` for `payment_idempotency`.

---

## 5. Recommended Wave 3 Repository Implementation Sequence

1. **Task 17B1 — `BookingsRepository` (`bookings`)** — Core booking creation, `get_by_id`/`get_by_code`, listing by user/event, Model 2 active RSVP check, and idempotent cancellation state update.
2. **Task 17B2 — `DigitalPassesRepository` & `PassCheckinsRepository` (`digital_passes`, `pass_checkins`)** — Batch pass issuance (`1..ticket_count` with `uq_digital_passes_booking_index`), token lookup, atomic CAS check-in admission, `pass_checkins` append-only audit log, and booking-level pass cancellation.
3. **Task 17B3 — `ContributionsRepository` (`contributions`)** — Required FK parent for `financial_settlements`; creation, lookup by `booking_id`/`event_id`, and cause/event aggregation.
4. **Task 17B4 — `FinancialSettlementsRepository` (`financial_settlements`, `settlement_allocations`, `settlement_ledger`)** — Exact `Decimal` Model 1 (`70/15/15`) snapshot creation, `FOR UPDATE` disbursement (`execute_settlement`), idempotent reversal (`reverse_settlement`), and mathematical ledger reconciliation.
5. **Task 17C — Wave 3 Consolidated Acceptance Audit.**

### Exact Files Likely to Require Changes in Wave 3
- Create: `backend/app/repositories/bookings.py`, `backend/app/repositories/digital_passes.py`, `backend/app/repositories/contributions.py`, `backend/app/repositories/financial_settlements.py` (or split `pass_checkins.py` if preferred).
- Update: `backend/app/repositories/__init__.py`.
- Create tests: `backend/test_postgres_bookings_repository.py`, `backend/test_postgres_digital_passes_repository.py`, `backend/test_postgres_contributions_repository.py`, `backend/test_postgres_financial_settlements_repository.py`.

### Blockers & Deferred Items
- **No blockers** to starting Task 17B1 (`BookingsRepository`).
- **Deferred:** Router/service runtime cutover (`app/routers/events.py`, `settlements.py`, `users.py`, `app/services/pass_service.py`, `financial_settlement.py`), SQLite-to-PostgreSQL ETL, and optional partial unique indexes for Model 2 RSVPs / `payment_idempotency`.
