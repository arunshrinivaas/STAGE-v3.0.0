# STAGE v3.0.0 — Task 23B: Unified VenueView, Booking Journey & Financial Integrity

> **Verification levels used below:**
> **Unit-tested** · **PostgreSQL integration-tested** (pytest against `stage_v3_mig_test`) · **Browser-tested** (Playwright Chromium against live servers) · **Manually verified**.

---

## 1. Root Causes Identified

1. **Metadata Tag Mismatch (`STAGE_META` vs `STAGE_MODEL`) & Dual-Resolver Drift:**
   - `pg_seed_data.py` embedded `<!--STAGE_META:{"cause_percentage":70,"performer_percentage":15,"venue_percentage":15}-->`, whereas `backend/app/services/event_metadata.py` (`_STAGE_MODEL_PATTERN`) only matched `<!-- STAGE_MODEL: {...} -->`.
   - `pg_discovery.py` therefore received `meta = {}` and passed `(70.0, None, None)` to `resolve_model_1_allocation_state()`, returning `allocationComplete = False` (`Incomplete Model 1 financial allocation: Cause=70% (existing stored value), Performer=Not configured, Venue Provider=Not configured`), while `pg_booking_workflow.py` (`_resolve_model1_percentages`) silently defaulted `performer = 15%`, `venue = 15%` and created a 70/15/15 settlement.
2. **Unauthenticated `Promise.all` Hydration Abort (`StageStoreContext.tsx`):**
   - `StageStoreContext.refreshData()` called `api.getRequests()`, `api.getBookings()`, `api.getContributions()`, and `api.getNotifications()` inside `Promise.all` without `.catch(() => null)`. For unauthenticated homepage visitors, any `401` rejected the whole `Promise.all` and left `events` stuck on static `MOCK_PERFORMANCES` (`24 seats left of 120`, missing `allocationSummary`).
3. **Missing VenueView Layouts on `evt-02`..`evt-06` & Modal Race:**
   - Only `evt-01` had a `venue_layout_version_id`; `ReservationModal.tsx` started in `bookingStep = "attendees"` and `pg_booking_workflow.py` did not require `holdId` when a layout was present.

---

## 2. Files Modified and Why

- [`backend/app/services/event_metadata.py`](../backend/app/services/event_metadata.py): Updated `_STAGE_MODEL_PATTERN` to match both `STAGE_MODEL` and `STAGE_META`.
- [`backend/app/services/pg_seed_data.py`](../backend/app/services/pg_seed_data.py): Switched seeded Model 1 metadata to `STAGE_MODEL`, added `evt-07` (Model 2 open-air GA), `evt-08` (Model 3 reserved seating), and `evt-val-01` (`[Synthetic Validation Scenario]`, incomplete 50% Model 1 allocation, no layout), and seeded published VenueView layouts + event inventory for all 4 venues (`venue-01`..`venue-04`).
- [`backend/app/services/pg_booking_workflow.py`](../backend/app/services/pg_booking_workflow.py): Unified `_resolve_model1_percentages` with `resolve_model_1_allocation_state`, validated linked causes (`causes` table) before payment/pass issuance, and enforced mandatory `holdId` + `PUBLISHED` layout whenever `venue_layout_version_id` is set.
- [`backend/app/services/pg_venueview_holds.py`](../backend/app/services/pg_venueview_holds.py): Enforced Model 1 allocation completeness and Model 3 cause-linkage inside `resolve_event_pricing()`, blocking holds (`is_bookable = False`) on invalid events.
- [`backend/app/services/synthetic_validator.py`](../backend/app/services/synthetic_validator.py): Skipped deliberate `evt-val-*` validation fixtures and ephemeral non-seeded performer test accounts.
- [`frontend/src/context/StageStoreContext.tsx`](../frontend/src/context/StageStoreContext.tsx): Added `.catch(() => null)` per endpoint in `refreshData()` `Promise.all` so `getV3Events()`, `getV3Venues()`, and `getV3Causes()` always hydrate from PostgreSQL.
- [`frontend/src/components/ui/ReservationModal.tsx`](../frontend/src/components/ui/ReservationModal.tsx): Initialized `bookingStep` to `"seat_selection"` immediately for events and gated progression if `hasVenueLayout && !activeVenueHold`.
- [`frontend/src/components/discover/FeaturedPerformances.tsx`](../frontend/src/components/discover/FeaturedPerformances.tsx): Rendered `"Validation Blocked"` styling for incomplete Model 1 / `[Synthetic Validation Scenario]` listings.
- [`backend/test_postgres_task23b_booking_integrity.py`](../backend/test_postgres_task23b_booking_integrity.py) & [`frontend/e2e/task23b_unified_venueview.spec.ts`](../frontend/e2e/task23b_unified_venueview.spec.ts): Added comprehensive Task 23B integration and browser tests.

---

## 3. Database Changes and Migration Details

- **No schema migrations required.** All changes operate on the existing Alembic head `0012_venueview_seat_holds` in `stage_v3_mig_test` without destructive operations.

---

## 4. Model-Specific Booking Behaviour

- **Model 1 (`evt-01`, `evt-02`, `evt-03`, `evt-06`):** Enforces `70/15/15` allocation (`0%` platform fee), requires published VenueView layout + active user-owned seat/GA hold (`holdId`), calculates authoritative total on backend, simulates payment, issues exact pass count, and writes `financial_settlements`. (**PostgreSQL integration-tested & Browser-tested**)
- **Model 2 (`evt-04` reserved seating, `evt-07` open-air GA):** Enforces VenueView seat selection (`venue-04`) or open-air GA zone capacity hold (`venue-03`, no artificial individual seats), keeps RSVP free (`₹0.00`), blocks duplicate RSVPs (`409`), and creates `0` `financial_settlements`. (**PostgreSQL integration-tested & Browser-tested**)
- **Model 3 (`evt-08` reserved seating, `evt-05` open-air GA):** Enforces VenueView seat or GA zone hold for free admission (`₹0.00`) with `0` ticket settlements, while separate voluntary cause donations allocate `100%` to `cause_share` (`0.0` venue/performer). (**PostgreSQL integration-tested & Browser-tested**)

---

## 5. Synthetic Event Reconciliation Results

- `evt-01`, `evt-02`, `evt-03`, `evt-06`: `model_1_commercial` / `paid_pass`, `allocationComplete = True`, `Cause 70%, Performer 15%, Venue Provider 15%`, published VenueView layouts linked.
- `evt-04`, `evt-07`: `model_2_open_talent` / `free_rsvp`, published reserved (`venue-04`) and open-air GA (`venue-03`) layouts linked.
- `evt-05`, `evt-08`: `model_3_cause_driven` (`open_walkin` / `free_rsvp`), linked to `cause-04` and `cause-01` with `100%` cause allocation and published layouts.
- `evt-val-01`: Explicitly marked `[Synthetic Validation Scenario] Unconfigured Model 1 Showcase` (`cause_percentage = 50.0`, no layout), `allocationComplete = False`, `is_bookable = False`, booking blocked with `400`.

---

## 6. API and Transaction Validation

- Bypassing VenueView (`POST /api/v3/bookings` without `holdId` on a layout-backed event) returns `400`.
- Booking `evt-val-01` returns `400` before payment simulation, pass issuance, or seat decrement.
- Concurrent seat holds by two users return `[201, 409]`.
- Duplicate Model 2 RSVPs return `409`.
- All 9 PostgreSQL integration tests pass without orphaned bookings, passes, or settlements.

---

## 7. Tests Executed with Exact Commands and Results

1. **Frontend TypeScript:**
   - `cd frontend && npx tsc --noEmit` → **Passed (0 errors)** (**Unit/Static-checked**)
2. **PostgreSQL Integration & Regression Suites:**
   - `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task23b_booking_integrity.py test_postgres_task23a2_integrity.py test_postgres_venueview_seat_booking.py test_postgres_booking_workflow.py test_postgres_event_management_api.py -v` → **9 passed in 14.82s** (**PostgreSQL integration-tested**)
3. **Playwright Browser Acceptance & Responsive Suites:**
   - `cd frontend && npx playwright test e2e/task23b_unified_venueview.spec.ts e2e/task23a_responsive_and_journeys.spec.ts e2e/task23a2_full_acceptance.spec.ts --reporter=list` → **6 passed in 39.1s** (**Browser-tested**)

---

## 8. Browser Acceptance Results

- Confirmed `Allocation: Incomplete — settlement breakdown unavailable` is eliminated on valid Model 1 events (`Cause 70%, Performer 15%, Venue Provider 15%` displayed).
- Confirmed Model 1, Model 2 (reserved), and Model 3 (open-air GA) all enter VenueView (`venueview-audience-canvas`) first, preserve seat selection across 2D ↔ 3D toggle, and adapt across `320`–`1920` px (homepage) and `360`–`1440` px (workspaces & modals) with zero horizontal overflow.

---

## 9. Remaining Defects and Limitations

- Payment execution uses STAGE's existing simulated payment adapter (`is_simulated=True`); no live payment gateway is integrated.
- Legacy tests that create Model 1 events *without* a `venue_layout_version_id` (`test_postgres_booking_workflow.py`) continue to book directly when `venue_layout_version_id` is `NULL` so backward-compatibility regression tests remain valid.
