# STAGE v3.0.0 — Task 22A: VenueView Architecture & PostgreSQL Data Foundation Audit

## 1. Executive Summary & Task Scope

Task 22A establishes the PostgreSQL-native domain architecture, versioned spatial schema, transactional service layer, and authenticated REST API surface (`/api/v3/venueview/*`) for **VenueView**, STAGE's interactive venue digital twin.

This task delivers the **data, validation, versioning, and event-inventory foundation** only. Object-storage binary upload pipelines, 2D/3D WebGL/Three.js rendering, and seat-level checkout holds are explicitly out of scope for Task 22A.

---

## 2. Existing Architecture Inspection

Before designing the VenueView foundation, the following existing components were inspected:

- `docs/STAGE_V3_TASK_13B_ARCHITECTURE_INTEGRATION.md`: Canonical VenueView architectural specification defining right-handed Y-up metric coordinates, external GLB/KTX2 asset metadata, `calibration_status`, `NUMERIC(14,2)` pricing, and `FOR UPDATE` locking.
- `backend/app/repositories/stage_venues.py`: `StageVenuesRepository` and `StageVenueRecord` (`id`, `name`, `seated_capacity`, `standing_capacity`, `provider_id`, `is_published`, `status`).
- `backend/alembic/versions/20261203_0002_core_application_schema.py`: Core PostgreSQL schema (`stage_venues`, `events`, `users`), confirming FK conventions and `ck_events_canonical_matrix`.

---

## 3. Spatial & Coordinate System Specification

All VenueView layout versions standardize on a single canonical spatial reference frame:

- **Coordinate System:** `right_handed_y_up` (`+X` stage-left, `+Y` vertical elevation, `+Z` toward audience).
- **Unit:** `meters` (`1.0 unit = 1.0 meter`).
- **Origin:** `(0.0, 0.0, 0.0)` at center-front of the stage lip, stored in `origin_json` with optional `transform_json` and `bounds_json` (`width_m`, `depth_m`, `height_m` > 0).
- **Calibration Status:** `calibration_status` tracks fidelity (e.g., `architectural_plan`, `calibrated_lidar`).
- **Validation:** `VenueViewService` rejects non-finite (`NaN`/`Inf`) coordinates and non-positive (`<= 0`) bounding dimensions with HTTP `400`.

---

## 4. PostgreSQL Schema & Entity Relationship Diagram

Migration `20261204_0011_venueview_foundation.py` (`0011_venueview_foundation`, revising `0010_civic_permission_cases`) adds 11 VenueView tables and `events.venue_layout_version_id`:

```mermaid
erDiagram
    stage_venues ||--o{ venue_layout_versions : "has versions"
    venue_layout_versions ||--o{ venue_geometry_assets : "references"
    venue_layout_versions ||--o{ venue_levels : "contains"
    venue_layout_versions ||--o{ venue_sections : "contains"
    venue_levels ||--o{ venue_sections : "hosts"
    venue_sections ||--o{ venue_zones : "contains GA zones"
    venue_sections ||--o{ venue_seating_rows : "contains rows"
    venue_seating_rows ||--o{ venue_seats : "contains seats"
    venue_sections ||--o{ venue_seats : "contains seats"
    venue_layout_versions ||--o{ venue_spatial_features : "has features"
    venue_layout_versions ||--o{ venue_sightline_metadata : "has sightlines"
    venue_seats ||--o{ venue_sightline_metadata : "measured for"
    venue_layout_versions ||--o{ events : "assigned to"
    events ||--o{ event_inventory_sections : "initializes"
    events ||--o{ event_seat_inventory : "initializes"
    venue_sections ||--o{ event_inventory_sections : "instantiated as"
    venue_seats ||--o{ event_seat_inventory : "instantiated as"
```

---

## 5. Versioning & Immutability Model

- Each venue supports sequential layout versions (`version_number` 1, 2, 3...) enforced by `uq_vv_layout_venue_ver (venue_id, version_number)`.
- Lifecycle statuses: `DRAFT`, `PUBLISHED`, `ARCHIVED`.
- **Immutability:** Once `publish_layout` transitions a layout to `PUBLISHED`, `VenueViewService._require_draft_owner` rejects all subsequent structural mutations (updates, levels, sections, zones, rows, seats, assets, features, sightlines) with HTTP `409 Conflict`.
- Creating a new draft increments `version_number` without mutating historical published layouts or active event inventories.

---

## 6. Geometry Asset Metadata Architecture

- `venue_geometry_assets` stores external asset descriptors (`asset_type`, `storage_uri`, `format_name`, `size_bytes`, `checksum_sha256`, `asset_version`).
- Binary 3D meshes and textures are **never** stored as `BYTEA` blobs in PostgreSQL.
- Allowed formats are strictly validated (`glb`, `gltf`, `ktx2`, `svg`) alongside `size_bytes > 0` and 64-character SHA-256 checksums.

---

## 7. Deterministic Capacity & Density Calculation

`VenueViewService.calculate_validated_capacity(layout_id)` computes authoritative capacity deterministically from active layout entities:

- **`reserved_seating` sections:** Count of active `venue_seats` in the section.
- **`general_admission` sections:** Sum of active `venue_zones.capacity` (or `section.capacity` when no zones are defined).
- **`hybrid` sections:** Active seat count + standing zone capacity.
- **Standing Density Guard:** `VenueViewService.add_zone` enforces `capacity / area_sqm <= 4.0` persons/m² (`MAX_STANDING_DENSITY_PER_SQM`), rejecting overcrowded configurations with HTTP `400`.
- Publishing requires `is_valid == True` and `total_capacity > 0`, persisting the computed `validated_capacity` on `venue_layout_versions`.

---

## 8. Event-Specific Seat & Section Inventory Isolation

- `associate_layout_and_initialize_inventory(event_id, layout_id, current_user)` binds an `events` row to a `PUBLISHED` layout (`events.venue_layout_version_id`) and materializes event-isolated rows in `event_inventory_sections` and `event_seat_inventory`.
- Pricing uses `NUMERIC(14, 2)` (`Decimal`).
- Two events sharing the same published `venue_layout_version_id` receive completely independent `event_inventory_sections` and `event_seat_inventory` rows, preventing cross-event state leakage.

---

## 9. API Surface & Ownership / Role Authorization

Exposed in `backend/app/routers/v3_venueview.py` and registered in `backend/app/main.py` under `/api/v3/venueview`:

| Endpoint | Method | Purpose | Authorization |
| :--- | :--- | :--- | :--- |
| `/layouts` | `POST` | Create draft layout version | Venue owner (`provider`) or `admin` |
| `/venues/{venue_id}/layouts` | `GET` | List all layout versions for venue | Authenticated user |
| `/venues/{venue_id}/published-layout` | `GET` | Fetch latest `PUBLISHED` layout detail | Authenticated user |
| `/layouts/{layout_id}` | `GET` | Fetch full layout detail | Authenticated user |
| `/layouts/{layout_id}` | `PATCH` | Update draft metadata/bounds | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/levels` | `POST` | Add level/floor to draft | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/sections` | `POST` | Add section to draft | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/zones` | `POST` | Add GA/standing zone to draft | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/rows` | `POST` | Add seating row to draft | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/seats` | `POST` | Add individual seat to draft | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/assets` | `POST` | Register external GLB/KTX2/SVG metadata | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/features` | `POST` | Add spatial feature (stage, exit, etc.) | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/sightlines` | `POST` | Add sightline visibility metadata | Draft owner (`provider`) or `admin` |
| `/layouts/{layout_id}/capacity` | `GET` | Compute validated capacity breakdown | Authenticated user |
| `/layouts/{layout_id}/publish` | `POST` | Validate and publish immutable layout | Draft owner (`provider`) or `admin` |
| `/events/{event_id}/associate-layout/{layout_id}` | `POST` | Bind published layout & init event inventory | Event organiser, venue owner, or `admin` |
| `/events/{event_id}/inventory` | `GET` | Read event-isolated inventory summary | Authenticated user |

---

## 10. Concurrency, Integrity & Transaction Boundaries

- **Unique Constraints:** Duplicate section codes (`uq_vv_section_layout_code`), row labels (`uq_vv_row_section_label`), and seat codes (`uq_vv_seat_layout_code`) are caught in `VenueViewRepository` (handling `IntegrityError` and `BaseAsyncRepository`'s `RepositoryQueryError` wrapping) and surfaced as HTTP `409 Conflict`.
- **Concurrent Inventory Initialization:** `associate_layout_and_initialize_inventory` uses `ON CONFLICT (event_id, section_id) DO NOTHING` and `ON CONFLICT (event_id, seat_id) DO NOTHING` so concurrent initialization calls for the same event remain idempotent without duplicate rows or race failures.
- **Transaction Boundaries:** Repositories never call `commit()` or `rollback()`, delegating transaction lifecycle to FastAPI's `get_pg_db_required` dependency.

---

## 11. Verification & Test Coverage

Verified against live PostgreSQL (`stage_v3_mig_test` at Alembic revision `0011_venueview_foundation (head)`):

- `backend/test_postgres_venueview_foundation.py`:
  - OpenAPI route registration & fail-closed (`503`) verification when PostgreSQL is uninitialized.
  - Draft creation, versioning (`v1`, `v2`), draft editing, and `409` immutability enforcement after publishing.
  - Uniqueness (`409`), asset format validation (`400`), standing density (`400`), invalid bounds rollback (`400`), and hybrid capacity calculation (`2 reserved + 50 GA = 52`).
  - Concurrent inventory initialization (`asyncio.gather`) and cross-event inventory isolation.
  - Provider/admin/organiser ownership & role isolation (`401`/`403`).
- Core v3 PostgreSQL regression suites (`test_postgres_venue_management_api.py`, `test_postgres_event_management_api.py`, `test_postgres_booking_workflow.py`) executed alongside Task 22A changes.

---

## 12. Deferred Scope & Next Steps

- **Task 22B (Future):** Object-storage presigned upload/download pipeline for `.glb`/`.ktx2` assets.
- **Task 22C (Future):** Interactive 2D/3D VenueView canvas and sightline preview in the frontend.
- **Task 22D (Future):** Seat-level hold/reserve checkout integration using `event_seat_inventory` `FOR UPDATE` row locking.
