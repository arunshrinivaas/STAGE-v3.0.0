# STAGE v3.0.0 — Task 23A.2: Synthetic Data Integrity, Workflow Validation & Responsive Acceptance

> **Status tags used below:**
> **Discovered** (observed in files/DB before repair) · **Implemented** (code written in this task) · **Database-verified** (checked directly against `stage_v3_mig_test`) · **Integration-tested** (pytest against PostgreSQL + FastAPI ASGI) · **Browser-tested** (Playwright Chromium against live servers) · **Pending** (remaining limitations).

---

## 1. Complete Synthetic Data Inventory

| Source | Location | Data Types | Status |
|---|---|---|---|
| **PostgreSQL Seeder** | [`backend/app/services/pg_seed_data.py`](../backend/app/services/pg_seed_data.py) | `stage_venues` (`venue-01`..`04`), `causes` (`cause-01`..`04`), `performer_profiles` (`perf-*`), `events` (`evt-01`..`06`), `venue_layout_versions` (`vlay-96a9027a44b2`), `venue_sections`, `venue_seating_rows`, `venue_seats`, `event_seat_inventory`, `event_inventory_sections` | **Implemented & Database-verified** (restricted to dev/test via `is_synthetic_seeding_allowed()`) |
| **SQLite Legacy Seeder** | [`backend/app/services/seed_data.py`](../backend/app/services/seed_data.py) | Legacy SQLite `stage.db` demo venues, causes, events | **Discovered & Updated** (Model 1 `70.0%` + Model 3 `100.0%`) |
| **Frontend Static Fallback** | [`frontend/src/data/mockData.ts`](../frontend/src/data/mockData.ts) | `MOCK_PERFORMANCES`, `MOCK_VENUES`, `MOCK_CAUSES`, `STATS` | **Discovered & Aligned** (Model 1/2/3 discriminators + `70%` / `0%` / `100%` splits) |
| **Frontend Context Initializers** | [`frontend/src/context/StageStoreContext.tsx`](../frontend/src/context/StageStoreContext.tsx) | `INITIAL_REQUESTS`, `INITIAL_BOOKINGS`, `INITIAL_LEDGER`, `INITIAL_NOTIFICATIONS`, `DEMO_PERSONAS` | **Discovered & Fixed** (API responses — including empty `[]` — now overwrite `INITIAL_*` state on hydration) |
| **ADK / CivicAssist Sample Guidance** | [`backend/app/services/agent_service.py`](../backend/app/services/agent_service.py), [`backend/app/services/municipal_letter_service.py`](../backend/app/services/municipal_letter_service.py) | Offline deterministic fallback & `UNVERIFIED_SAMPLE_GUIDANCE_FOR_SIMULATION_ONLY` | **Discovered** (used only when `GEMINI_API_KEY` is absent or sample RAG docs are queried) |

---

## 2. Data Sources & Frontend Consumers

- **Public Homepage & Discovery (`/`):** [`frontend/src/app/page.tsx`](../frontend/src/app/page.tsx) consumes `StageStoreContext` (`getV3Events`, `getV3Venues`, `getV3Causes` from PostgreSQL `/api/v3/*`), falling back to `MOCK_*` only before API hydration or if backend is offline.
- **Hero Metrics (`HeroSection.tsx`):** Displays `STATS` from `mockData.ts` as platform-level marketing highlights.
- **Authenticated Workspaces (`/dashboard/audience`, `/dashboard/organiser`, `/dashboard/performer`, `/dashboard/provider`, `/dashboard/command`):** Consume `StageStoreContext` + `/api/v3/*` endpoints. Fixed `refreshData` so empty backend arrays (`[]`) replace `INITIAL_BOOKINGS`, `INITIAL_REQUESTS`, `INITIAL_LEDGER`, and `INITIAL_NOTIFICATIONS` instead of leaving stale hardcoded arrays in state.

---

## 3. Cross-Entity Integrity Results (Read-Only Validator)

Implemented [`backend/app/services/synthetic_validator.py`](../backend/app/services/synthetic_validator.py) (`validate_postgres_integrity`, strictly read-only `SELECT` queries) checking all 14 integrity categories across:
- `users` (46), `performer_profiles` (6), `stage_venues` (12), `causes` (4), `events` (10), `bookings` (13), `contributions` (8), `financial_settlements` (8), `notifications` (53), `agentic_tasks` (3).

---

## 4. Critical and High-Severity Defects Found

1. **High (4 findings in PostgreSQL before repair):** `causes.current_amount` on `cause-01`..`cause-04` contained hardcoded seeded totals (`387390.00`, `295000.00`, `560000.00`, `215000.00`) that did not match `SUM(contributions.impact_amount)` (`2890.00`, `0.00`, `0.00`, `0.00`).
2. **High (Frontend state hydration):** `StageStoreContext.tsx` checked `if (bookingsData && bookingsData.length > 0)` (and same for `requests`, `ledger`, `notifications`), causing clean/empty accounts to display hardcoded `INITIAL_*` records.
3. **High (Production safety):** `seed_postgres_synthetic_data` lacked an explicit environment guard blocking production execution.
4. **Medium (Frontend fallback mismatch):** `frontend/src/data/mockData.ts` had outdated `30%`/`25%`/`40%`/`20%`/`50%` percentages and omitted `eventModel` / `ticketingType`.

---

## 5. Exact Records Repaired

- Reconciled `causes.current_amount` and `causes.linked_performances_count` for `cause-01`..`cause-04` (`is_demonstration = true`) in `stage_v3_mig_test` strictly from persisted `contributions` and `events` rows (`cause-01`: `2890.00`, `cause-02`: `0.00`, `cause-03`: `0.00`, `cause-04`: `0.00`).
- Preserved all non-synthetic/user-created records without deletion or truncation.

---

## 6. Before / After Validation Reports

| Metric | Before Repair | After Repair |
|---|---:|---:|
| `total_findings` | **4** | **0** |
| `critical` | 0 | **0** |
| `high` | **4** (`cause-01`..`cause-04` `current_amount` mismatch) | **0** |
| `medium` | 0 | **0** |
| `low` | 0 | **0** |

---

## 7. Model 1 / 2 / 3 Operational Scenario Results

- **Model 1 (`evt-01`, `model_1_commercial` / `paid_pass`):** **Integration-tested & Browser-tested.** VenueView layout `vlay-96a9027a44b2` loads in `ReservationModal`, available seat selected and held via `/api/v3/venueview/events/evt-01/holds`, booking confirmed via `/api/v3/bookings`, digital pass issued, seat marked `booked`, and `financial_settlements` splits `70%` cause / `15%` venue / `15%` performer / `0%` platform fee.
- **Model 2 (`evt-04`, `model_2_open_talent` / `free_rsvp`):** **Integration-tested & Browser-tested.** Free RSVP confirms booking, issues digital passes, creates `0` `financial_settlements` rows, and enforces duplicate RSVP blocking (`409`).
- **Model 3 (`evt-05`, `model_3_cause_driven` / `open_walkin`):** **Integration-tested & Browser-tested.** Open walk-in issues free pass with `0` ticket settlement; voluntary ₹500 contribution via `/api/v3/causes/cause-01/contribute` allocates `100%` (`500.0`) to `cause_share` (`0.0` venue/performer).

---

## 8. Financial & Booking Consistency

- All 13 PostgreSQL `bookings` have valid `event_id` references and confirmed bookings match `COUNT(digital_passes) == ticket_count`.
- All 8 `contributions` have matching `financial_settlements` where `performer_share + venue_share + cause_share + platform_fee == gross_amount`.
- `0` `financial_settlements` exist on `model_2_open_talent` events.

---

## 9. Dashboard Aggregate Verification

- `causes.current_amount` reconciles within `0.05` of `SUM(contributions.impact_amount)` for all causes in `stage_v3_mig_test` (**Database-verified & Integration-tested**).
- `StageStoreContext.tsx` now checks `localStorage.getItem("stage_auth_token") || localStorage.getItem("stage_v3_auth_token")` and replaces `INITIAL_*` arrays with real API responses even when `[]`.

---

## 10. Kafka Notification Findings (Read-Only)

- Inspected `consumer_dead_letter_events` and `event_outbox` in `stage_v3_mig_test` without modifying Kafka topics or offsets:
  - Outbox entries for `venue-editor-hall-*`, `venue-rb-hall-*`, `evt-1796369680589-*`, and `evt-1796369934358-*` are `status = 'published'` from earlier automated tests that cleaned up temporary PostgreSQL rows after publishing.
  - `consumer_dead_letter_events` (`stage-notifications-pg`) contains historical `unknown_event_type` (`smoke.test`, `venue.created`, `campaign.created`, `request.status_changed`) and `missing_entity` entries from prior test runs before `cause-01`/`cause-04` were seeded.
  - All 53 current `notifications` rows in PostgreSQL have `0` stale `event_id` or `venue_id` references.

---

## 11. Responsive Acceptance Results

- **Public homepage (`/`):** Zero horizontal overflow (`scrollWidth <= innerWidth + 1`) across all 13 tested widths (`320, 360, 390, 430, 600, 768, 900, 1024, 1180, 1280, 1440, 1600, 1920` px), zero `LEGACY UNCLASSIFIED` badges (**Browser-tested**).
- **Authenticated Workspaces (`/dashboard/audience`, `/dashboard/organiser`, `/dashboard/performer`, `/dashboard/provider`, `/dashboard/command`):** Zero horizontal overflow across `360, 600, 768, 1024, 1280, 1440` px (**Browser-tested**).
- **VenueView 2D/3D & `ReservationModal`:** Dynamic resize tested at `360, 768, 1280` px while open, plus 2D ↔ 3D toggle (**Browser-tested**).

---

## 12. Exact Test Commands & Results

1. **TypeScript:**
   - `cd frontend && npx tsc --noEmit` → **Passed (0 errors)**
2. **Backend Integrity, Seeder Guard & PostgreSQL Regression Suites:**
   - `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task23a2_integrity.py test_postgres_task23a_acceptance.py test_postgres_venueview_seat_booking.py test_postgres_booking_workflow.py test_postgres_event_management_api.py -v` → **9 passed in 11.33s**
3. **Playwright Responsive & 3-Model Browser Suite:**
   - `cd frontend && npx playwright test e2e/task23a_responsive_and_journeys.spec.ts e2e/task23a2_full_acceptance.spec.ts --reporter=list` → **4 passed in 22.7s**

---

## 13. Remaining Limitations (Pending)

- **Hero `STATS` (`mockData.ts`):** `HeroSection.tsx` still displays static platform-wide highlight counters (`2,400+`, `185+`, `₹24.8L`, `98.4%`) as marketing copy rather than live aggregate queries; clearly scoped as promotional copy, not operational dashboard metrics.
- **Offline / Unauthenticated Fallback:** If the backend is completely unreachable, `StageStoreContext` retains pre-seeded `MOCK_*` / `INITIAL_*` fallback arrays so the UI remains inspectable offline.
