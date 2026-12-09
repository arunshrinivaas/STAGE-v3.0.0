# STAGE v3.0.0 — Event Models & Financial Rules

All financial calculations use `Decimal` precision in `backend/app/services/financial_settlement.py`, `pg_booking_workflow.py`, `pg_provider_ops_service.py`, and `pg_performer_ops_service.py`, backed by `financial_settlements`, `settlement_allocations`, and `settlement_ledger`.

> **Simulated Ledger Notice:** All payments, refunds, and settlements in STAGE v3.0.0 are **simulated** (`is_simulated = true`). No live payment gateway charges or real bank transfers are executed.

---

## 1. Model 1 (`model_1_commercial`) — Paid Ticketed Fundraising

- **Ticketing Type:** `paid_pass` (enforced by `events.ck_events_canonical_matrix`).
- **Authoritative Revenue Split (on net distributable revenue):**
  - **Cause:** **70%** (`70.00%`)
  - **Performer:** **15%** (`15.00%`)
  - **Venue Provider:** **15%** (`15.00%`)
- **Verified Example (from Task 27.2 / 27.3 PostgreSQL tests):**
  - Gross / Net amount = `100.00`
  - `cause_share` = `70.00`, `performer_share` = `15.00`, `venue_share` = `15.00` (sum = `100.00`).

---

## 2. Model 2 (`model_2_open_talent`) — Open Talent Showcase

- **Ticketing Type:** `free_rsvp` or `open_walkin`.
- **Financial Rule:** Free audience entry by default; generates **`0.00`** artificial ticket revenue. Any separately agreed performer compensation must be represented explicitly rather than fabricated from ticket sales.

---

## 3. Model 3 (`model_3_cause_driven`) — Community & Voluntary Cause

- **Ticketing Type:** `free_rsvp`, `open_walkin`, or `paid_pass` (free admission with voluntary donations in standard Model 3 flows).
- **Financial Rule:** **100%** of voluntary donations go to the cause (`cause_share = 100.00%`, `performer_share = 0.00`, `venue_share = 0.00`).
- **Separation Invariant:** Voluntary donations are never represented as performer earnings or venue provider revenue (`ContributionsRepository` and `ProviderOperationsService` / `PerformerOperationsService` flag any non-zero performer/venue split on Model 3 as a discrepancy).
