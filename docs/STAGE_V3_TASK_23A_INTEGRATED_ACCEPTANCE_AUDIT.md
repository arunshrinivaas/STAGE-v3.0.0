# STAGE v3.0.0 — Task 23A Integrated Acceptance Audit

## 1. Synthetic Data & Event-Model Classification Audit

### Root Causes Identified
1. **Empty PostgreSQL Demo Catalog:** `stage_v3_mig_test` contained `0` seeded causes, `0` seeded venues, and `0` seeded events (`evt-01`..`evt-06`).
2. **Legacy SQLite Discovery & Missing Model Metadata:** `frontend/src/context/StageStoreContext.tsx` fetched `/api/events`, `/api/venues`, and `/api/causes` from SQLite (`stage.db`), whose events lacked `eventModel` and `ticketingType`, triggering `LEGACY UNCLASSIFIED` badges in the UI.
3. **Outdated Split Percentages in Legacy Seeder:** `backend/app/services/seed_data.py` used legacy cause percentages (`30.0`, `25.0`, `40.0`, `20.0`) on Model 1 events and `50.0` on Model 3 `evt-05`.

### Fixes Implemented
- Created [`backend/app/services/pg_seed_data.py`](../backend/app/services/pg_seed_data.py) (`seed_postgres_synthetic_data`): idempotently seeds `venue-01`..`venue-04`, `cause-01`..`cause-04`, demo users/performers, `evt-01`..`evt-06` (`model_1_commercial` / `paid_pass` with `70/15/15` split; `evt-04` as `model_2_open_talent` / `free_rsvp`; `evt-05` as `model_3_cause_driven` / `open_walkin` with `100%` cause allocation), plus a published VenueView layout (`vlay-96a9027a44b2`) for `venue-01` linked to `evt-01`.
- Wired `seed_postgres_synthetic_data` into [`backend/app/main.py`](../backend/app/main.py) lifespan startup.
- Updated [`backend/app/services/seed_data.py`](../backend/app/services/seed_data.py) Model 1 (`70.0` + `STAGE_META`) and Model 3 (`100.0`) splits.
- Updated [`frontend/src/services/api.ts`](../frontend/src/services/api.ts) (`getV3Venues`, `getV3Events`, `getV3Causes`) and [`frontend/src/context/StageStoreContext.tsx`](../frontend/src/context/StageStoreContext.tsx) (`refreshData`) to load discovery data from PostgreSQL `/api/v3/*`.

---

## 2. Audience Booking & VenueView 2D/3D Seat Selection Integration

- **Seeded Published Layout:** `vlay-96a9027a44b2` for `venue-01` associated with `evt-01` (*Echoes of the Ghats: Sitar & Cello Dialogue*), containing `ORCH` (`10` seats including accessible `A1`–`A5` and restricted `B5`) and `GA-LAWN` (`20` standing capacity).
- **Modal Integration:** Updated [`frontend/src/lib/bookingAttendees.ts`](../frontend/src/lib/bookingAttendees.ts) (`BookingStep` with `"seat_selection"`), [`frontend/src/components/ui/ReservationModal.tsx`](../frontend/src/components/ui/ReservationModal.tsx) (embeds `<VenueViewAudienceViewer>` for 2D/3D seat selection, hold creation, and hold release on close/back), and [`frontend/src/context/StageStoreContext.tsx`](../frontend/src/context/StageStoreContext.tsx) (`bookEvent` passes `holdId` to `api.createV3Booking` when `holdId` or `stage_v3_auth_token` is present).

---

## 3. Continuous Fluid Responsive UI Audit

- [`frontend/src/app/globals.css`](../frontend/src/app/globals.css): Added `html, body { overflow-x: clip; }` and `.cq-panel { container-type: inline-size; }`.
- [`frontend/src/components/layout/Navbar.tsx`](../frontend/src/components/layout/Navbar.tsx): Removed inline `style={{ display: "flex" }}` overrides that bypassed `hidden lg:flex` below `1024px`, and tuned `lg`/`xl` spacing and tagline visibility so `1024px` fits without horizontal overflow.
- [`frontend/src/components/discover/HeroSection.tsx`](../frontend/src/components/discover/HeroSection.tsx): Fluid `clamp()` typography/grid spacing, warm gradient fallback behind hero `<Image>`, and non-overflowing spotlight card bounds.
- [`frontend/src/components/ui/ReservationModal.tsx`](../frontend/src/components/ui/ReservationModal.tsx): Fluid dialog sizing `max-w-[min(100vw-1.5rem,58rem)] max-h-[90dvh] overflow-y-auto`.
- [`frontend/src/components/dashboard/DashboardHeader.tsx`](../frontend/src/components/dashboard/DashboardHeader.tsx): Fluid role dropdown `w-[min(18rem,calc(100vw-1rem))]`.
- [`frontend/src/components/ai/UnifiedAiAssistant.tsx`](../frontend/src/components/ai/UnifiedAiAssistant.tsx): Fluid slide-over width `w-[min(100vw,560px)]` and mobile-safe trigger offsets.
- [`frontend/src/components/venueview/VenueViewCanvas.tsx`](../frontend/src/components/venueview/VenueViewCanvas.tsx), [`frontend/src/components/venueview/VenueViewAudienceViewer.tsx`](../frontend/src/components/venueview/VenueViewAudienceViewer.tsx), and [`frontend/src/components/venueview/VenueView3DViewer.tsx`](../frontend/src/components/venueview/VenueView3DViewer.tsx): Added `ResizeObserver` viewport tracking and `h-[clamp(300px,45vh,420px)]` responsive canvas heights.

---

## 4. Verification Results

| Check | Command | Outcome |
|---|---|---|
| TypeScript Typecheck | `cd frontend && npx tsc --noEmit` | **Passed** (0 errors) |
| Task 23A PostgreSQL Acceptance | `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task23a_acceptance.py -v` | **1 passed** (idempotent seeding, `evt-01` VenueView hold + booking + 70/15/15 `financial_settlements` + booked seat, `evt-04` free RSVP with 0 settlements, `evt-05` walk-in + ₹500 100% cause donation) |
| PostgreSQL Regression Suites | `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_venueview_seat_booking.py test_postgres_booking_workflow.py test_postgres_event_management_api.py -v` | **6 passed** |
| Playwright Continuous Resize & VenueView Modal E2E | `cd frontend && npx playwright test e2e/task23a_responsive_and_journeys.spec.ts --reporter=list` | **2 passed** (`320, 360, 390, 430, 600, 768, 900, 1024, 1180, 1280, 1440, 1600, 1920` px zero horizontal overflow, no `LEGACY UNCLASSIFIED`, `ReservationModal` VenueView 2D/3D toggle + responsive resize) |

---

## 5. Files Created / Modified

- `backend/app/services/pg_seed_data.py` (new)
- `backend/app/main.py` (modified)
- `backend/app/services/seed_data.py` (modified)
- `backend/test_postgres_task23a_acceptance.py` (new)
- `frontend/src/services/api.ts` (modified)
- `frontend/src/context/StageStoreContext.tsx` (modified)
- `frontend/src/lib/bookingAttendees.ts` (modified)
- `frontend/src/components/ui/ReservationModal.tsx` (modified)
- `frontend/src/app/globals.css` (modified)
- `frontend/src/components/layout/Navbar.tsx` (modified)
- `frontend/src/components/discover/HeroSection.tsx` (modified)
- `frontend/src/components/dashboard/DashboardHeader.tsx` (modified)
- `frontend/src/components/ai/UnifiedAiAssistant.tsx` (modified)
- `frontend/src/components/venueview/VenueViewCanvas.tsx` (modified)
- `frontend/src/components/venueview/VenueViewAudienceViewer.tsx` (modified)
- `frontend/src/components/venueview/VenueView3DViewer.tsx` (modified)
- `frontend/e2e/task23a_responsive_and_journeys.spec.ts` (new)
- `docs/STAGE_V3_TASK_23A_INTEGRATED_ACCEPTANCE_AUDIT.md` (new)
