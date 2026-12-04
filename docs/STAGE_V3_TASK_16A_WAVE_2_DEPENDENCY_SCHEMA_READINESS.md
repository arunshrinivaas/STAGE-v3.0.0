# STAGE v3.0.0 — Task 16A: Wave 2 Dependency & Schema Readiness Assessment

**Scope:** Read-only dependency, schema, and transaction-readiness assessment for Wave 2 (`events`, `performer_talent_applications`, `municipal_intimation_documents`, `user_saved_events`)  
**SQLite Runtime Status:** Active (no repositories implemented or runtime changes made)

---

## 1. Executive Summary

All four Wave 2 tables already exist in [`20261203_0002_core_application_schema.py`](../backend/alembic/versions/20261203_0002_core_application_schema.py) with full parity against SQLite, requiring **zero** additional Alembic migrations.

| Wave 2 Domain | Table | Readiness | Key Finding |
|---|---|---|---|
| **Events** | `events` | **READY WITH DESIGN CONDITIONS** | `canonical_matrix` `CHECK` constraint enforces Model 1/2/3 + ticketing matrix; `description` carries embedded `event_metadata`; atomic seat updates (`available_seats >= :count`) must be supported without VenueView geometry. |
| **Performer Talent Applications** | `performer_talent_applications` | **READY** | Composite `UNIQUE(event_id, performer_id)`; status updates emit outbox + notification in one tx and do **not** mutate `events` capacity/status directly. |
| **Municipal Intimation Documents** | `municipal_intimation_documents` | **READY** | Stores structured `JSONB` + `rendered_text` in DB; **no binary file bytes or filesystem/object-storage paths exist**, so no object-storage abstraction is needed. |
| **User Saved Events** | `user_saved_events` | **READY** | Simple join table (`UNIQUE(user_id, event_id)`) with `ON CONFLICT DO NOTHING` save, `DELETE` unsave, and `JOIN events` listing. |

---

## 2. Source Files & Schemas Inspected

- **Alembic Core Schema:** `backend/alembic/versions/20261203_0002_core_application_schema.py` (`events` L223–278, `performer_talent_applications` L281–304, `municipal_intimation_documents` L307–340, `user_saved_events` L770–779).
- **SQLite Schema & Migrations:** `backend/app/database.py`, `app/migrations/m002_unified_listing_foundation.py`, `app/migrations/m006_performer_and_venue_lifecycle.py`.
- **Callers:** `backend/app/routers/events.py`, `app/routers/talent.py`, `app/routers/civic_documents.py`, `app/routers/users.py`, `app/services/municipal_letter_service.py`, `app/services/event_metadata.py`, `app/services/kafka_consumers.py`.
- **Architecture & Audits:** `STAGE_V3_TASK_12`, `STAGE_V3_TASK_13B`, `STAGE_V3_TASK_15A`, `STAGE_V3_TASK_15B`, `STAGE_V3_TASK_15C7`, `STAGE_V3_MILESTONE_1`.

---

## 3. Domain-by-Domain Assessments

### 3.1 `events` — **READY WITH DESIGN CONDITIONS**
- **PostgreSQL Schema:** 33 columns; PK `id`; FKs `venue_id -> stage_venues(id) ON DELETE SET NULL`, `cause_id -> causes(id) ON DELETE SET NULL`, `organiser_id -> users(id) ON DELETE SET NULL`. `performer_id` is nullable `TEXT` with no DB FK.
- **Constraints & Indexes:** `CHECK status IN ('scheduled', 'rescheduled', 'completed', 'cancelled')`, `CHECK event_model IN ('model_1_commercial', 'model_2_open_talent', 'model_3_cause_driven')`, `CHECK ticketing_type IN ('paid_pass', 'free_rsvp', 'open_walkin')`, and `canonical_matrix` check constraint. Indexes: `idx_events_organiser_id`, `idx_events_status`.
- **Types:** `cause_percentage NUMERIC(5, 2)`, `is_indoor`/`featured`/`is_demonstration` `BOOLEAN`, `created_at TIMESTAMPTZ`.
- **Design Conditions:**
  1. Preserve `description` verbatim (carries `embed_event_metadata` JSON comment from `app/services/event_metadata.py`).
  2. Provide atomic conditional seat-inventory adjustment (`available_seats = available_seats - :count WHERE id = :id AND available_seats >= :count`) for Wave 3 bookings, without adding VenueView seat-map geometry.

### 3.2 `performer_talent_applications` — **READY**
- **PostgreSQL Schema:** 14 columns; PK `id`; FKs `event_id -> events(id) ON DELETE CASCADE`, `performer_id -> users(id) ON DELETE CASCADE`; `UNIQUE(event_id, performer_id)` (`uq_talent_apps_event_performer`); `CHECK status IN ('submitted', 'under_review', 'accepted', 'rejected', 'withdrawn')`; indexes `idx_talent_apps_event`, `idx_talent_apps_performer`.
- **Workflow (`app/routers/talent.py`):** Duplicate submissions for `(event_id, performer_id)` are blocked; withdrawal/status changes update `status`, `status_reason`, `updated_at`, `withdrawn_at` and record `OutboxRepository` + `NotificationRepository` in the same transaction. Approval/rejection does **not** mutate `events` capacity or status.

### 3.3 `municipal_intimation_documents` — **READY**
- **PostgreSQL Schema:** 21 columns; PK `id`; FKs `cause_id -> causes(id) ON DELETE SET NULL`, `event_id -> events(id) ON DELETE SET NULL`, `venue_id -> stage_venues(id) ON DELETE SET NULL`, `organiser_id -> users(id) ON DELETE CASCADE`; `CHECK status IN ('Draft', 'Reviewed by organiser', 'Submitted', 'Acknowledged', 'Approved', 'Rejected')`; `JSONB` columns (`structured_data_json`, `validation_report_json`, `rag_sources_json`, `status_history_json`); `version INTEGER DEFAULT 1`.
- **Document Storage Assessment:** `app/routers/civic_documents.py` and `app/services/municipal_letter_service.py` store only structured `JSONB` payloads and `rendered_text` in the database—no binary file bytes, local filesystem paths, MIME types, or S3 keys exist. **No object-storage abstraction is required.**

### 3.4 `user_saved_events` — **READY**
- **PostgreSQL Schema:** 4 columns (`id`, `user_id -> users(id) ON DELETE CASCADE`, `event_id -> events(id) ON DELETE CASCADE`, `created_at TIMESTAMPTZ`); `UNIQUE(user_id, event_id)` (`uq_saved_events_user_event`); indexes `idx_saved_events_user`, `idx_saved_events_event`.
- **Workflow (`app/routers/users.py:396-456`):** Idempotent save (`ON CONFLICT (user_id, event_id) DO NOTHING`), unsave (`DELETE WHERE user_id = :user_id AND event_id = :event_id`), and `JOIN events` listing ordered by `se.created_at DESC`.

---

## 4. Cross-Domain Dependency Graph

```mermaid
flowchart TB
    W0["Wave 0: OutboxRepository, NotificationRepository, CacheMetadataRepository"]
    W1["Wave 1: StageVenuesRepository, CausesRepository, PerformerProfilesRepository"]
    Ev["Wave 2.1: EventsRepository (events)"]
    Tal["Wave 2.2: TalentApplicationsRepository (performer_talent_applications)"]
    Doc["Wave 2.3: MunicipalDocumentsRepository (municipal_intimation_documents)"]
    Saved["Wave 2.4: UserSavedEventsRepository (user_saved_events)"]
    W3["Wave 3: Bookings, Passes, Settlements"]

    W1 --> Ev
    W0 --> Ev
    Ev --> Tal
    Ev --> Doc
    W1 --> Doc
    Ev --> Saved
    Ev --> W3
```

---

## 5. Transaction-Boundary, Outbox & Cache Analysis

- **Events:** Event creation/rescheduling/cancellation shares one caller-owned `AsyncSession` with `OutboxRepository.record_event` and `NotificationRepository.create_notification` (and `CausesRepository` when `linked_performances_count` changes). Venue cache generation (`CacheMetadataRepository`) is not mutated by `events` unless venue availability itself changes.
- **Talent Applications:** Application submission, withdrawal, and organiser review share one `AsyncSession` with `OutboxRepository.record_event` and `NotificationRepository.create_notification` (`talent.py:440,521,541`).
- **Municipal Documents:** Document generation, edits, and status transitions operate within `municipal_intimation_documents` (version increment + `status_history_json` append) inside one caller-owned `AsyncSession`.
- **Saved Events:** Single-table save/unsave + `JOIN events` read; no outbox or notification coupling.

---

## 6. Recommended Wave 2 Implementation Sequence

1. **Task 16B1 — `EventsRepository`** (`events`): Unblocks all three other Wave 2 repositories and Wave 3 bookings/passes.
2. **Task 16B2 — `TalentApplicationsRepository`** (`performer_talent_applications`): Depends on `events`; couples with `OutboxRepository` & `NotificationRepository` at service layer.
3. **Task 16B3 — `MunicipalDocumentsRepository`** (`municipal_intimation_documents`): Depends on `causes`, `events`, `stage_venues`; pure DB `JSONB` + text.
4. **Task 16B4 — `UserSavedEventsRepository`** (`user_saved_events`): Depends on `events`; smallest/cleanest Wave 2 join table.
5. **Task 16C — Wave 2 Consolidated Acceptance Audit**: Cross-repository verification before Wave 3.

---

## 7. Deferred Decisions, Risks & Final Recommendation

- **Deferred Decisions:** VenueView seat-map inventory remains deferred until after Wave 3/5 PostgreSQL cutover; `events(venue_id)` / `events(cause_id)` secondary indexes are optional performance additions not blocking Wave 2.
- **Final Recommendation:** Proceed to **Task 16B1 (`EventsRepository`)** first, keeping SQLite as the active runtime.
