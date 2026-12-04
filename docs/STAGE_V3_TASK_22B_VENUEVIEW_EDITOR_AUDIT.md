# STAGE v3.0.0 — Task 22B: VenueView Visual Layout Editor Audit

## 1. Files Created and Modified

### Created
- `frontend/src/lib/venueview/coordinates.ts` — Canonical right-handed metric (`m`) <-> canvas pixel (`px`) coordinate transformations, snap-to-grid, bounds checking, and seat-row position generator.
- `frontend/src/components/venueview/VenueViewCanvas.tsx` — Interactive 2D vector layout canvas with zoom, pan, configurable metric grid, origin `(0, 0)` marker, venue bounds, drag-to-reposition, and click-to-place components.
- `frontend/src/components/venueview/VenueViewEditor.tsx` — Full VenueView editor workspace (venue/version selectors, draft metadata form, component palette, levels manager, seat-row generator, properties inspector, live capacity & validation panel, version history).
- `frontend/src/app/dashboard/provider/venueview/page.tsx` — Authenticated provider/admin editor route (`/dashboard/provider/venueview`).
- `backend/test_postgres_venueview_editor_apis.py` — Live PostgreSQL integration tests for editor updates, deletes, bulk seat generation, bounds validation, publish immutability, and cloning.
- `frontend/e2e/venueview_editor_22b.spec.ts` — Playwright coordinate math + live browser E2E acceptance suite.
- `docs/screenshots/venueview-editor-draft.png` & `docs/screenshots/venueview-editor-published.png` — Browser E2E screenshots.

### Modified
- `backend/app/repositories/venueview.py` — Added layout-scoped `update_*` and `delete_*` methods for levels, sections, zones, rows, seats, and spatial features.
- `backend/app/services/pg_venueview_service.py` — Added draft-gated update/delete service methods, `generate_seating_row_and_seats`, `clone_layout_to_draft`, and enhanced `calculate_validated_capacity` (`out_of_bounds_items`, `missing_geometry_warnings`, `duplicate_seat_codes`).
- `backend/app/routers/v3_venueview.py` — Added `PATCH`/`DELETE` endpoints for draft components, `POST /layouts/{layout_id}/rows/generate-seats`, and `POST /layouts/{layout_id}/clone-draft`.
- `frontend/src/types/index.ts` — Added VenueView TypeScript domain interfaces (`VenueLayoutVersion`, `VenueLayoutDetail`, `VenueSection`, `VenueZone`, `VenueSeatingRow`, `VenueSeat`, `VenueSpatialFeature`, `VenueCapacityReport`, etc.).
- `frontend/src/services/api.ts` — Added `listMyVenuesV3` and all VenueView REST client methods.
- `frontend/src/app/dashboard/provider/page.tsx` — Added "VenueView Layout Editor" navigation link to `/dashboard/provider/venueview`.

---

## 2. Editor Architecture

The editor (`/dashboard/provider/venueview`) is restricted to `provider` and `admin` roles via `DashboardShell` and an explicit page-level role guard. It uses a 3-column workspace:
1. **Top Lifecycle Bar:** Venue selector, layout version selector, `New Draft`, `Edit as New Draft` (for `PUBLISHED` layouts), `Validate`, `Reload`, and `Publish Layout`, plus an `aria-live="polite"` status/alert region.
2. **Left Sidebar:** Component Palette (`Select`, `Pan`, `Stage Area`, `Seating Section`, `Standing Zone`, `Single Seat`, `Entrance`, `Exit`, `Accessible Facility`, `Restroom`, `Spatial Feature`), Levels/Floors filter & creator, and Seating Row Generator.
3. **Center Canvas:** Zoom/Pan/Grid/Snap toolbar + `VenueViewCanvas` with live world-coordinate HUD `(X m, Z m)`.
4. **Right Sidebar:** Selected-Object Properties inspector, live Capacity & Validation report, and Version History list.

---

## 3. Coordinate Transformation Mathematics

Canonical coordinates are stored in PostgreSQL in metres using a right-handed Y-up system with origin `(0, 0, 0)` at the center-front of the stage lip (`+X` stage-left, `+Y` elevation, `+Z` toward audience).

- **World to Canvas:**
  - `scale = pixelsPerMeter * zoom` (`DEFAULT_PIXELS_PER_METER = 18`)
  - `px = viewport.width / 2 + viewport.panX + x_m * scale`
  - `py = viewport.height / 2 + viewport.panY + z_m * scale`
- **Canvas to World (exact inverse):**
  - `x_m = (px - viewport.width / 2 - viewport.panX) / scale`
  - `z_m = (py - viewport.height / 2 - viewport.panY) / scale`
- **Snap-to-Grid:** `round(value_m / gridSpacingM) * gridSpacingM` (configurable `0.5m`, `1m`, `2m`, `5m`).
- **Row Seat Generation:** For `i` in `0..seatCount-1`, `offset = (i - (seatCount - 1) / 2) * seatSpacingM`, `x_m = originX + offset * cos(θ)`, `z_m = originZ + offset * sin(θ)`.

---

## 4. Implemented Visual Components

Users can place, select, drag-move, rotate, toggle active/accessible flags, edit properties, and delete:
1. Stage / performance area (`venue_spatial_features`, `feature_type="stage"`)
2. Seating sections (`venue_sections`)
3. General-admission standing zones (`venue_zones`)
4. Levels / floors (`venue_levels`)
5. Seating rows (`venue_seating_rows`)
6. Individual seats (`venue_seats`)
7. Entrances & Exits (`feature_type="entrance" | "exit"`)
8. Accessible facilities & Restrooms (`feature_type="accessible_facility" | "restroom"`)
9. Generic spatial features (`feature_type="spatial_feature"`)

---

## 5. API Integration

All mutations and queries persist directly to PostgreSQL through `/api/v3/venueview/*` and `/api/v3/venues/my` with Bearer JWT authentication:
- Draft lifecycle: `POST /layouts`, `PATCH /layouts/{id}`, `POST /layouts/{id}/publish`, `POST /layouts/{id}/clone-draft`
- Spatial entities: `POST`/`PATCH`/`DELETE` for `levels`, `sections`, `zones`, `rows`, `seats`, `features`
- Bulk seat generation: `POST /layouts/{id}/rows/generate-seats`
- Validation & capacity: `GET /layouts/{id}/capacity`

---

## 6. Persistence and Versioning Behavior

- No optimistic local-only success states: UI state reloads from PostgreSQL after every API confirmation.
- `PUBLISHED` layouts are read-only in the UI and enforced `409 Conflict` by `VenueViewService._require_draft_owner` on the backend.
- Editing a `PUBLISHED` layout uses `POST /layouts/{id}/clone-draft` (`Edit as New Draft` button) to create a new `DRAFT` version (`version_number + 1`) with all levels, sections, zones, rows, seats, and spatial features cloned cleanly.

---

## 7. Capacity and Validation Behavior

`VenueViewService.calculate_validated_capacity` computes capacity from active persisted records only (inactive seats and inactive zones are excluded):
- Displays `reserved_capacity`, `general_admission_capacity`, `total_capacity`, and per-section breakdown.
- Surfaces validation errors, `out_of_bounds_items`, `missing_geometry_warnings`, and `duplicate_seat_codes`.
- Disables `Publish Layout` in the UI and returns HTTP `400` on the backend whenever `is_valid` is `false`.

---

## 8. Browser Screenshots and Test Evidence

- Draft editor state with placed Stage, Section, generated 6 seats, zoom `115%`, and `2m` grid: `docs/screenshots/venueview-editor-draft.png`
- Published immutable layout state (`v1 · PUBLISHED`, `Save Draft` disabled, `Edit as New Draft` available): `docs/screenshots/venueview-editor-published.png`

---

## 9. Exact Test Results

1. **TypeScript Check (`cd frontend && npx tsc --noEmit`):**
   - Exited with code `0` (0 errors).
2. **VenueView PostgreSQL Backend Tests (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_venueview_foundation.py test_postgres_venueview_editor_apis.py -v`):**
   - **4 passed** in 6.55s:
     - `test_main_app_registers_v3_venueview_routes_and_fails_closed`
     - `test_live_venueview_versioning_immutability_capacity_and_event_inventory`
     - `test_live_venueview_invalid_dimensions_and_rollback`
     - `test_live_venueview_editor_updates_deletes_seat_gen_bounds_and_clone`
3. **Playwright E2E & Coordinate Math (`npx playwright test e2e/venueview_editor_22b.spec.ts`):**
   - **2 passed** in 7.7s:
     - `coordinate transformation math preserves right-handed metric conventions`
     - `provider creates draft, places components, generates seats, reloads, publishes, clones, and blocks non-provider`

---

## 10. Remaining Gaps

- 3D WebGL/Three.js rendering and `.glb`/`.ktx2` object-storage binary upload pipelines remain deferred to future tasks.
- Seat-level hold/reserve checkout integration (`event_seat_inventory` `FOR UPDATE`) remains deferred to future tasks.
