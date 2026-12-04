# STAGE v3.0.0 — Task 16B1: PostgreSQL EventsRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `events` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema, Model/Ticketing Rules & Callers Inspected

- **PostgreSQL Schema (`0002`):** 33 columns, PK `id`, FKs `venue_id -> stage_venues(id) ON DELETE SET NULL`, `cause_id -> causes(id) ON DELETE SET NULL`, `organiser_id -> users(id) ON DELETE SET NULL`; indexes `idx_events_organiser_id`, `idx_events_status`.
- **Authoritative Constraints:**
  - `status IN ('scheduled', 'rescheduled', 'completed', 'cancelled')`
  - `event_model IN ('model_1_commercial', 'model_2_open_talent', 'model_3_cause_driven')`
  - `ticketing_type IN ('paid_pass', 'free_rsvp', 'open_walkin')`
  - `canonical_matrix`: Model 1 requires `paid_pass`; Model 2 allows `free_rsvp` or `open_walkin`; Model 3 allows all three.
- **Callers:** `app/routers/events.py` (create, update, cancel/reschedule, seat decrement/restore), `talent.py`, `users.py`, `requests.py`, `change_history.py`, `kafka_consumers.py`.
- **SQLite vs. PostgreSQL Compatibility:** `cause_percentage` is `NUMERIC(5, 2)` (`Decimal`), `is_indoor`/`featured`/`is_demonstration` are `BOOLEAN`, `created_at` is `TIMESTAMPTZ`, and `description` preserves embedded `event_metadata` comments verbatim.

---

## 2. Repository Operations & Capacity Concurrency Design

### [`backend/app/repositories/events.py`](../backend/app/repositories/events.py)
- **Typed Models:** `EventStatus`, `EventModelType`, `TicketingType`, `EventRecord`, `EventUpdate`.
- **`EventsRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; zero `commit()`/`rollback()`, zero Redis/outbox/notification side effects):
  - `create_event(...) -> EventRecord | None` — Delegates Model/ticketing validation to PostgreSQL `canonical_matrix` and translates CHECK/FK violations to `RepositoryIntegrityError` and PK collisions to `DuplicateEntityError`.
  - `get_by_id(event_id)` and `get_for_organiser(event_id, organiser_id)`.
  - `list_events(organiser_id=None, venue_id=None, performer_id=None, cause_id=None, status=None, event_model=None, ticketing_type=None, city=None, date_from=None, date_to=None, featured=None, search=None, limit=50, offset=0)`.
  - `update_event(event_id, updates: EventUpdate, organiser_id=None)` — Uses `model_fields_set` for partial updates and explicit `None` clearing; enforces `organiser_id` when supplied.
  - `transition_status(event_id, status, seat_status=None, available_seats=None, organiser_id=None)`.
  - `decrement_available_seats(event_id, count)` — Atomic conditional `UPDATE`: `WHERE id = :event_id AND status != 'cancelled' AND available_seats >= :count`, recalculating `seat_status` (`sold_out` at `0`, `limited` at `<= 5`) in the same statement; returns `None` when capacity is insufficient.
  - `restore_available_seats(event_id, count)` — Atomic `LEAST(total_seats, available_seats + :count)` restoration.

- **Service-Layer Outbox & Cache Boundary:** Callers execute `EventsRepository` mutations + `OutboxRepository.record_event(...)` + `NotificationRepository` (+ `CacheMetadataRepository` if venue availability changes) inside one `AsyncSession` transaction, and trigger Redis `invalidate_venue_cache()` only after `session.commit()`.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results & Deferred Work

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_events_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_cache_metadata_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **38 passed in 2.15s** (0 failed, 0 skipped).
- **Deferred Work:** Bookings, payments, digital passes, seat-map inventory, VenueView geometry, and router/service runtime cutover remain deferred.
