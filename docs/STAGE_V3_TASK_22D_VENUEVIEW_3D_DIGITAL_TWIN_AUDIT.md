# STAGE v3.0.0 — Task 22D: VenueView 3D Digital Twin Audit

## 1. Rendering Architecture

The 3D VenueView Digital Twin is implemented in `frontend/src/components/venueview/VenueView3DViewer.tsx` using pure **Three.js** (`three` + `@types/three`), `OrbitControls`, `GLTFLoader`, and `Raycaster` seat picking.

- **Canvas Lifecycle:** Initializes `THREE.WebGLRenderer` with DPR clamping (`Math.min(devicePixelRatio, 2)`), responsive resize listener, animation loop cleanup (`cancelAnimationFrame`), and full disposal of geometries, materials, controls, and renderer on unmount.
- **WebGL Fallback:** If WebGL context creation fails, `VenueView3DViewer` renders a clear fallback notice and a one-click `Switch to 2D Seating Map` action (`onFallbackTo2D`).

---

## 2. Dependencies

- Added `three` and `@types/three` to `frontend/package.json`. Pure Three.js was chosen over `@react-three/fiber` to avoid React 19 peer-dependency conflicts while providing native `GLTFLoader`, `OrbitControls`, and deterministic disposal.

---

## 3. Coordinate Transformations

Implemented in `frontend/src/lib/venueview/spatial3d.ts`:

- **Canonical to Three.js (`canonicalToThree`):** Both VenueView's canonical coordinate system and Three.js are right-handed Y-up in metres (`+X` stage-left, `+Y` vertical elevation, `+Z` toward audience). Canonical `(x_m, y_m, z_m)` maps 1:1 to Three.js `(x, y, z)` with optional `layout.transform_json` (`offset_x`, `offset_y`, `offset_z`, `scale`) applied uniformly.
- **Seat Orientation:** `seat.yaw_deg` is applied via `THREE.MathUtils.degToRad(-seat.yaw_deg)` around the Y-axis.

---

## 4. Geometry Sources & Asset-Loading Behavior

- `backend/app/services/pg_venueview_holds.py` (`get_event_viewer_data`) now includes `assets` from `venue_geometry_assets`.
- `validateGlbAssetUri` checks `format` (`glb` or `gltf`) and restricts URIs to safe browser-loadable schemes (`https:`, `http://localhost`, `http://127.0.0.1`, or relative `/...` paths), rejecting `s3://`, `javascript:`, `file:`, and arbitrary untrusted schemes.
- No `.glb`/`.gltf` binary assets exist in the workspace; therefore, `VenueView3DViewer` displays a clear `Procedural 3D Fallback` badge whenever no loadable GLB/GLTF asset is present or when `GLTFLoader` errors.

---

## 5. Procedural Fallback Behavior

When no loadable GLB/GLTF asset is available, `VenueView3DViewer` constructs procedural 3D geometry directly from the published PostgreSQL layout:
- Floor plane (`bounds_json.width_m` × `bounds_json.depth_m`) and elevated `levels` slabs (`elevation_m > 0.05`).
- Spatial features (`stage`, `entrance`, `exit`, `accessible_facility`, `restroom`, `spatial_feature`).
- Translucent `sections` and `zones` pads.
- Individual `seats` meshes (`BoxGeometry`) positioned in metres.

---

## 6. Seat & Inventory Synchronization

- `VenueViewAudienceViewer.tsx` (`frontend/src/components/venueview/VenueViewAudienceViewer.tsx`) provides a `2D Map` / `3D Digital Twin` toggle sharing the exact same `selectedSeatIds`, `activeSectionId`, `activeLevelId`, and `toggleSeatSelection` handler.
- Seat mesh colors and scale update dynamically from PostgreSQL `seat_inventory` (`available`, `selected_by_user`, `held`, `booked`, `unavailable`, `restricted`). Restricted, held, booked, and unavailable seats cannot be selected in 3D or 2D.
- Hold creation and checkout continue to use the authoritative PostgreSQL `/api/v3/venueview/events/{event_id}/holds` and `/api/v3/bookings` endpoints.

---

## 7. Camera & Sightline Implementation

- **Navigation:** `OrbitControls` (orbit, zoom, pan, touch), `Fit Venue`, `Focus Section`, and `Inspect Seat Sightline`.
- **Sightline Preview (`computeSeatCameraAndSightline`):**
  - Places camera at `(seat.x_m, seat.y_m + 1.15, seat.z_m)` (seated eye height).
  - Resolves stage target via `resolveStageTarget` (explicit `stage` feature height + `0.6m`, or default `(0, 1.0, 0)`).
  - Computes normalized direction vector, distance in metres, yaw/pitch angles, and renders a visible `THREE.Line` sightline ray.
  - Explicitly labels all previews as approximate (`isApproximate: true`).

---

## 8. Exact Test Results

1. **TypeScript Check (`cd frontend && npx tsc --noEmit`):**
   - Exited with code `0` (0 errors).
2. **PostgreSQL Seat Booking & Regression (`test_postgres_venueview_seat_booking.py` against `stage_v3_mig_test`):**
   - **1 passed** in `3.89s`.
3. **3D Coordinate, Asset Safety & Sightline Unit Tests (`npx playwright test e2e/venueview_3d_22d.spec.ts -g "deterministic"`):**
   - **1 passed**.
4. **Live Browser E2E (`e2e/venueview_3d_22d.spec.ts` full flow):**
   - Written and type-checked, but live execution against `uvicorn` on port `8000` was not run in this session because starting the unsandboxed `uvicorn` daemon was declined by user permission.

---

## 9. Mocked vs Real Components & Remaining Limitations

- **Real:** PostgreSQL layout geometry, `assets` metadata, `event_seat_inventory`, `venueview_holds`, `three` WebGL scene, `OrbitControls`, `GLTFLoader`, `Raycaster` seat picking, and `computeSeatCameraAndSightline`.
- **Procedural / Approximate:** No `.glb` binary models are hosted in the workspace yet, so the 3D scene uses procedural geometry fallback and geometric sightlines without ray-traced occlusion against architectural meshes.
