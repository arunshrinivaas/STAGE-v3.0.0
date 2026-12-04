# STAGE v3.0.0 — Task 22C: Interactive 2D Venue Viewer & Seat Selection Audit

## 1. Viewer Architecture

The audience-facing interactive 2D VenueView experience is built as a reusable, read-only geometry component (`VenueViewAudienceViewer`) separate from the provider layout editor (`VenueViewEditor`), sharing the canonical metric coordinate utilities in `frontend/src/lib/venueview/coordinates.ts`:

- **Viewer Component:** `frontend/src/components/venueview/VenueViewAudienceViewer.tsx`
- **Audience Event Seat Selection & Checkout Route:** `frontend/src/app/dashboard/audience/events/[id]/page.tsx`
- **Navigation Entry Point:** `frontend/src/components/dashboard/EventDetailsModal.tsx` ("Select Seats / Venue Map" link to `/dashboard/audience/events/{event.id}`).

---

## 2. Geometry Rendering

- Fetches only the `PUBLISHED` layout version linked to `events.venue_layout_version_id` via `GET /api/v3/venueview/events/{event_id}/viewer`.
- Renders Stage, Levels filter, Sections, Standing/GA Zones, Seating Rows, Individual Seats, Entrances, Exits, Accessible Facilities, and Restrooms using `worldToCanvas` (`right_handed_y_up`, `1 unit = 1m`, origin `(0, 0)` at center-front of stage lip).
- Supports grid-independent presentation, zoom (`Zoom -`, `Reset`, `Zoom +`), pointer drag-panning, hover tooltips (`seat_code`, status, accessibility, restricted view, authoritative price), and never mutates saved geometry.

---

## 3. Availability Model

Availability is sourced exclusively from PostgreSQL `event_seat_inventory` and `event_inventory_sections` (never inferred from reusable `venue_seats` geometry):

- `available` — Bookable seat
- `selected_by_user` — Temporarily held by the current authenticated user
- `held` — Temporarily held by another user (non-selectable)
- `booked` — Confirmed reservation (`status = 'reserved'`, non-selectable)
- `unavailable` — Inactive seat or `blocked` inventory (non-selectable)
- `restricted` — `restricted_view = true` (non-selectable with explicit `R` / `(Restr.)` designation)

Section cards display authoritative `total_capacity`, `available_capacity`, `held_capacity`, `reserved_capacity`, and pricing.

---

## 4. Seat-Hold Implementation

- **Schema:** Additive migration `backend/alembic/versions/20261204_0012_venueview_seat_holds.py` (`0012_venueview_seat_holds`) adds `venueview_holds` (`id`, `event_id`, `layout_version_id`, `user_id`, `section_id`, `admission_type`, `seat_ids_json`, `quantity`, `unit_price`, `total_amount`, `status`, `idempotency_key`, `booking_id`, `expires_at`).
- **Service:** `backend/app/services/pg_venueview_holds.py` (`VenueViewHoldService`) handles:
  - `GET /api/v3/venueview/events/{event_id}/viewer`
  - `POST /api/v3/venueview/events/{event_id}/holds`
  - `GET /api/v3/venueview/events/{event_id}/holds/my`
  - `DELETE /api/v3/venueview/holds/{hold_id}`
- **Expiry & Ownership:** `expire_stale_holds` automatically frees expired holds (`expires_at <= now()`) before reads, holds, and confirmations. `release_hold` enforces `user_id` ownership (`403 Forbidden` on cross-user release attempts).

---

## 5. PostgreSQL Concurrency Guarantees

PostgreSQL is the sole authoritative source of seat ownership and inventory:

- `create_hold` acquires `SELECT ... FOR UPDATE` on `event_inventory_sections` and deterministic `ORDER BY esi.seat_id ASC FOR UPDATE OF esi` on `event_seat_inventory`, guaranteeing atomic seat claiming with zero overselling under concurrent requests.
- `expire_stale_holds` uses `FOR UPDATE SKIP LOCKED` to avoid contention across concurrent readers.
- Idempotency is enforced at the database level via `uq_vv_hold_user_event_idem (user_id, event_id, idempotency_key)`.

---

## 6. Booking Integration

Integrated directly into the existing PostgreSQL booking workflow (`backend/app/services/pg_booking_workflow.py` and `POST /api/v3/bookings`):

- `BookingCreate` (`backend/app/schemas/booking.py`) accepts optional `holdId`.
- `create_booking_and_issue_passes` validates the active hold, derives authoritative `total_paid` from `hold.total_amount` / `event` pricing, executes Model 1/2/3 financial & payment rules, creates the booking + digital passes, and only then calls `validate_and_confirm_hold_for_booking` to transition seats from `held` to `reserved` (`booking_id = booking.id`).
- `cancel_booking_workflow` calls `release_inventory_for_cancelled_booking` to restore `event_seat_inventory` to `available` and restore `event_inventory_sections` capacities.

---

## 7. Pricing Behavior

- `resolve_event_pricing` derives pricing strictly from `event_inventory_sections.price_amount` / `event_seat_inventory.price_amount` and `EventRecord` (`price_label`, `event_model`, `ticketing_type`).
- Free Model 2 / RSVP / walk-in events resolve to `₹0.00`.
- Paid events without valid positive pricing are flagged `is_bookable = false` and blocked from hold/booking creation.

---

## 8. Accessibility

- An equivalent textual **Accessible Seat & Zone Selector** (labeled checkboxes for seats + numeric quantity input for GA sections) is rendered alongside the SVG canvas, enabling full keyboard and screen-reader operation.
- Status updates and errors are announced via `aria-live="polite"` (`role="status"` / `role="alert"`).
- Non-color cues (`A` for Accessible, `R` for Restricted View, textual `(ADA)` / `(Restr.)` tags) supplement color coding.

---

## 9. Browser Evidence

- Interactive seat selection, restricted-seat disablement, and active hold summary: `docs/screenshots/venueview-audience-selection.png`
- Confirmed reservation and digital-pass issuance: `docs/screenshots/venueview-audience-confirmed.png`

---

## 10. Exact Test Results

1. **TypeScript Check (`cd frontend && npx tsc --noEmit`):**
   - Exited with code `0` (0 errors).
2. **PostgreSQL Integration & Regression Tests (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_venueview_seat_booking.py test_postgres_venueview_foundation.py test_postgres_venueview_editor_apis.py test_postgres_booking_workflow.py -v`):**
   - **8 passed** in 11.94s (covering concurrent seat holds with 1 win / 1 conflict, restricted-seat rejection, cross-user hold release `403`, idempotency, hold expiration, simulated payment failure `402`, booking confirmation + pass issuance, booking cancellation + seat restoration, GA capacity enforcement, and existing Model 1/2/3 booking regression tests).
3. **Playwright E2E (`npx playwright test e2e/venueview_audience_22c.spec.ts`):**
   - **1 passed** in 4.3s (opening event, verifying restricted seat is disabled, selecting 2 seats, holding them, proceeding to checkout, confirming reservation, and verifying 2 issued digital passes).

---

## 11. Mocked Versus Live Payment Behavior

- Checkout uses STAGE's existing simulated payment gateway inside `PostgresBookingWorkflowService.create_booking_and_issue_passes` (`simulatedOutcome: "successful" | "failed"`), which exercises real PostgreSQL transactions, financial settlement records, and digital-pass issuance without external PSP network calls.

---

## 12. Remaining Limitations

- 3D WebGL/Three.js rendering and sightline camera previews remain out of scope for Task 22C.
- Background cron-based hold expiration is supplemented by inline transactional expiration (`expire_stale_holds`) on viewer, hold, and booking operations.
