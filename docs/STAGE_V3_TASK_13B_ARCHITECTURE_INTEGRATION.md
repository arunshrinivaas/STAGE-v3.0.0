# STAGE v3.0.0 — Task 13B: Architecture Integration & VenueView Specification

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**References:**
- [STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_AUTONOMOUS_PLATFORM_MASTER_BLUEPRINT.md)
- [STAGE_V3_TASK_12_DOMAIN_MIGRATION_EXECUTION_PLAN.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_12_DOMAIN_MIGRATION_EXECUTION_PLAN.md) *(historical baseline plan)*
- [STAGE_V3_TASK_13A_WAVE_0_READINESS_REVIEW.md](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/docs/STAGE_V3_TASK_13A_WAVE_0_READINESS_REVIEW.md) *(verified dependency review)*

**Mode:** Documentation-only (no source, SQL, migration, config, or database changes).

---

## Part I — STAGE VenueView Product & Technical Specification

### 1. Product Vision & Requirements
**STAGE VenueView** is a first-class product capability providing an interactive venue digital twin integrated directly into event discovery, stage configuration, and seat reservations.

#### 1.1 Venue Directory & Reusable Digital Twins
- **Venue Directory & Profiles:** Publicly browsable directory of `stage_venues` with verified capacity, acoustic/accessibility specs, and interactive layout previews.
- **Reusable Venue Geometry:** Base venue architectural geometry (walls, stage deck, balconies, aisles, pillars, acoustic shells) is modeled **independently of individual events**.
- **Versioned Venue Layouts:** `venue_layouts` are immutable once published and referenced by events (`layout_version`); structural edits create a new version without mutating past or active events.
- **Event-Specific Stage Configuration:** Events layer an `event_stage_configs` overlay (stage thrust/in-the-round orientation, sound console footprint, blocked sightlines, pricing tiers) onto a specific `venue_layout_id`.
- **External Geometry Assets + PostgreSQL Metadata:** Heavy 3D meshes (`glTF`/`GLB`, compressed `Draco`/`KTX2`) live in object storage / CDN (`asset_uri`, `asset_sha256`), while PostgreSQL stores structured layout metadata, bounding boxes, calibration status, and seat coordinates.
- **Canonical Coordinate System:** Right-handed Y-up metric coordinates (`1 unit = 1.0 meter`), origin `(0, 0, 0)` at center-front of the primary stage lip, `+Z` toward audience, `+Y` elevation, `+X` stage-left.

#### 1.2 Cinema-Style Seating & Inventory
- **Individual & General-Admission Support:** Supports both individually allocated seats (e.g., `A1`, `A2`, `B1`, custom row/seat labels) and general-admission standing/lawn zones (`zone_capacity`).
- **Sections & Tiers:** Sections, balconies, VIP/Premium/Standard categories, standing zones, and wheelchair/companion accessible seats.
- **Obstruction & Accessibility Metadata:** Per-seat `elevation_m`, `yaw_deg`, `pitch_deg`, `obstruction_flag`, `obstruction_note` (e.g., pillar/overhang), and `is_accessible`.
- **Authoritative States:** `available`, `held` (time-bounded TTL), `reserved` / `sold`, `blocked` (event-specific). Event-specific seat pricing (`NUMERIC(14, 2)`) overrides section defaults without mutating the base layout.

#### 1.3 Visualisation Modes & Device Fallbacks
- **2D Seating Plan (Universal Baseline):** Accessible, keyboard-navigable SVG/Canvas 2D plan with screen-reader ARIA labels and high-contrast tier badges.
- **Interactive 3D Explorer:** WebGL/Three.js orbit/pan/zoom/scroll exploration of the venue twin with live seat-availability coloring.
- **First-Person Seat Sightline Preview:** Camera positioned at the selected seat's calibrated `(x, y + eye_height_m, z)` looking toward the stage focal point.
- **AR Mode (WebXR `immersive-ar`):** Tabletop scale or portal placement on supported iOS/Android/XR devices.
- **VR Mode (WebXR `immersive-vr`):** First-person seat inspection on compatible headsets.
- **Seamless State Preservation:** Switching between `2D <-> 3D <-> Sightline <-> AR <-> VR` preserves the user's selected seats, active hold timer, and booking cart in client state.
- **Graceful Fallback:** `navigator.xr?.isSessionSupported(...)` + WebGL2 capability detection automatically hides unsupported AR/VR triggers and falls back cleanly to 3D or 2D.

#### 1.4 Accuracy & Limitations
- **Calibrated vs. Estimated:** Every layout carries `calibration_status` (`calibrated_laser_scan` | `architectural_plan` | `estimated_concept`).
- **Mandatory UI Disclosure:** Sightline previews depend on calibrated coordinates, seat elevation, stage dimensions, obstructions, and assumed viewer eye height (`1.15m` seated / `1.65m` standing). AR/VR immersion is explicitly labeled as an illustrative spatial preview and **must not** be presented as a guarantee of exact physical sightlines when `calibration_status != 'calibrated_laser_scan'`.

---

### 2. Data Model, Concurrency & Component Boundaries

- **PostgreSQL (Authoritative Source of Truth):**
  - `venue_layouts` (`id`, `venue_id`, `version`, `coordinate_unit='meters'`, `calibration_status`, `asset_uri`, `asset_sha256`, `bounds_json`, `is_published`)
  - `venue_seats` (`id`, `layout_id`, `section`, `row_label`, `seat_label`, `seat_code`, `category`, `x_m`, `y_m`, `z_m`, `is_accessible`, `obstruction_flag`, `obstruction_note`)
  - `event_stage_configs` (`id`, `event_id`, `layout_id`, `stage_overrides_json`, `locked_at`)
  - `event_seat_inventory` (`id`, `event_id`, `seat_id`, `status` [`available`/`held`/`reserved`/`blocked`], `price_amount NUMERIC(14,2)`, `hold_id`, `hold_expires_at`, `booking_id`, `UNIQUE(event_id, seat_id)`)
- **Redis (Non-Authoritative Acceleration Only):** Caches read-only availability bitmaps/summaries and optional short-lived hold advisory keys; **never** authoritative for seat allocation.
- **Booking & Concurrency Invariants:**
  - Seat holds and final reservations acquire row-level locks (`SELECT ... FROM event_seat_inventory WHERE event_id = $1 AND seat_id = ANY($2) ORDER BY seat_id FOR UPDATE`) in deterministic `seat_id` order to prevent deadlocks and duplicate allocation.
  - Expired holds (`status = 'held' AND hold_expires_at < NOW()`) are reclaimed atomically during lock acquisition.
  - Idempotency keys prevent duplicate hold/checkout submissions.
  - **Financial & Pass Invariants Preserved:** Payment confirmation occurs **before** paid `digital_passes` issuance; `Decimal` 70/15/15 net-distributable-revenue settlement rules and `settlement_ledger` remain unchanged; `venue_layouts` edits are blocked from mutating any `event_stage_configs` / `event_seat_inventory` that has existing reservations.

---

### 3. Agent Integration & Deterministic Boundaries

- **Allowed Agent Assistance:**
  - `venue_intelligence` / `campaign_strategist` may assist providers/organisers with drafting `venue_layouts` metadata, validating coordinate/obstruction completeness, checking capacity against `performance_requests`, suggesting `event_stage_configs`, and recommending seats to audience members (e.g., `"accessible aisle seat near stage"`).
- **Strict Deterministic Boundary:**
  - Agents **must never** probabilistically allocate seats, override `event_seat_inventory` availability, bypass hold TTLs, or compute ticket pricing / `Decimal` settlement splits. All inventory locks, seat assignments, and financial math remain 100% deterministic PostgreSQL transactions.

---

### 4. VenueView Phased Implementation & Roadmap Placement

VenueView is scheduled **after** Milestone M2 (PostgreSQL Domain Cutover) so it builds directly on PostgreSQL `stage_venues`, `events`, `bookings`, and `digital_passes` without interrupting the M2 migration:

1. **Phase VV-1 (M5+): Venue Geometry & Layout Foundation** — `venue_layouts` table, external GLB asset pipeline, metric coordinate validation. *(Depends on M2 `stage_venues` in PG)*
2. **Phase VV-2 (M5+): Numbered Seating & Inventory Model** — `venue_seats`, `event_stage_configs`, `event_seat_inventory` (`FOR UPDATE` locking). *(Depends on VV-1 + M2 `events`/`bookings`)*
3. **Phase VV-3 (M6): Interactive 3D Explorer & Seat Sightline Previews** — 2D SVG fallback + Three.js 3D + calibrated first-person camera. *(Depends on VV-1, VV-2)*
4. **Phase VV-4 (M6): AR/VR WebXR Support & Fallbacks** — WebXR `immersive-ar`/`immersive-vr` + capability detection. *(Depends on VV-3)*
5. **Phase VV-5 (M6): Transactional Reservation Integration** — Seat-hold -> checkout -> `digital_passes` (seat-bound QR) -> `financial_settlements`. *(Depends on VV-2, M2 `bookings`/`passes`/`settlements`)*
6. **Phase VV-6 (M6+): Agent-Assisted Venue Management** — Typed Tool Registry tools for layout validation & seat recommendation. *(Depends on VV-2 + M3 Tool Registry)*

---

## Part II — Task 13A Migration Corrections & Task 13 Scope

### 5. Verified Migration Corrections (Addendum to Task 12)
Task 12 remains preserved as historical planning material. Per Task 13A source verification, the following 5-layer distinction governs all Wave 0 work:
1. **Schema/Migration Work** (`0001`–`0003` already cover all 8 Wave 0 tables).
2. **Repository Implementation** (safe to build & test against `stage_v3_mig_test` now).
3. **Data Migration** (ETL from `stage.db` — requires parent `users` first for `notifications` / `user_notification_reads`).
4. **Runtime Cutover** (switching live traffic/workers — must wait for producers).
5. **Atomic Transactional Coupling** (business mutation + outbox/cache-gen/consumer-offset must share one DB transaction).

**Verified Rules:**
- `event_outbox` and `outbox_redrive_history` repositories can be developed independently, **but runtime cutover must wait** until all business mutation producers use the same PostgreSQL transaction. **Never** dual-write SQLite and PostgreSQL outbox records.
- `notifications` and `user_notification_reads` data migration and runtime cutover depend on migrated `users` identities and their producers.
- `processed_events` must remain transactionally coupled to notification processing (`stage-notifications`) and Kafka offset commit semantics.
- `platform_cache_metadata` runtime cutover must be coordinated with `stage_venues` generation updates and Redis `stage:venues:version` cache-version consistency.
- `event_analytics` and `consumer_dead_letter_events` have independent schemas/repositories, but their runtime cutover must be validated against `stage-analytics` and `events_stats.py` operational workflows.

### 6. Corrected Task 13 Implementation Scope
- **Scope:** Implement and test PostgreSQL repositories **only** (zero runtime wiring changes, zero router/Kafka/Redis/business-workflow modifications, SQLite remains active runtime):
  1. `OutboxRepository` (`backend/app/repositories/outbox.py`)
  2. `KafkaConsumerRepository` (`backend/app/repositories/kafka_consumers.py`)
  3. `NotificationRepository` (`backend/app/repositories/notifications.py`)
  4. `CacheMetadataRepository` (`backend/app/repositories/cache_metadata.py`)
- **Schema Check:** All 8 target tables (`event_outbox`, `outbox_redrive_history`, `processed_events`, `event_analytics`, `consumer_dead_letter_events`, `notifications`, `user_notification_reads`, `platform_cache_metadata`) already exist in `0002_core_schema`. **No additional Alembic migration is required for Task 13.**

---

## 7. Explicit Decisions, Assumptions & Unresolved Questions

- **Decision:** Repository readiness (`Task 13`) != runtime migration completion (`Wave 5`).
- **Assumption:** VenueView 3D GLB assets will be hosted on CDN/object storage rather than stored as `BYTEA` in PostgreSQL.
- **Unresolved Questions:**
  1. Which object storage / CDN provider will host `venue_layouts` GLB assets in production?
  2. What default seat-hold TTL (e.g., `5` vs `10` minutes) should apply during checkout?
  3. Will Model 2 (`free_rsvp`) events use `venue_seats` or default to `zone_capacity` general admission?
