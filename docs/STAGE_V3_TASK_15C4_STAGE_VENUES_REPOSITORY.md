# STAGE v3.0.0 — Task 15C4: PostgreSQL StageVenuesRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `stage_venues` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema & Callers Inspected

- **PostgreSQL Schema (`0002`):** `id TEXT PRIMARY KEY`, `name`, `venue_type`, `address`, `neighborhood`, `city`, `seated_capacity INTEGER`, `standing_capacity INTEGER`, `formatted_capacity`, `suitable_categories JSONB`, `amenities JSONB`, `availability_notice`, `availability_status` (default `'open_slots'`), `host_name`, `host_role`, `host_policy`, `image_url`, `is_demonstration BOOLEAN`, `provider_id TEXT NULL REFERENCES users(id) ON DELETE SET NULL`, `is_published BOOLEAN`, `status TEXT` (`CHECK status IN ('published', 'unpublished', 'archived')`), `status_reason TEXT NULL`, `status_history JSONB DEFAULT '[]'::jsonb`, `updated_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ`. Indexes: `idx_stage_venues_provider(provider_id)`, `idx_stage_venues_published(is_published, status)`.
- **Callers:** `app/routers/venues.py` (create, list, get, update, availability update, publish/unpublish/archive transitions), `app/agents/stage_match/tools.py`, `app/routers/events.py`, `requests.py`, `talent.py`.
- **SQLite vs. PostgreSQL Compatibility:** `suitable_categories`, `amenities`, and `status_history` are `JSONB` in PostgreSQL (`TEXT` JSON in SQLite); `is_demonstration` and `is_published` are `BOOLEAN`; `updated_at` and `created_at` are `TIMESTAMPTZ`.

---

## 2. Repository Methods & Cache Boundary

### [`backend/app/repositories/stage_venues.py`](../backend/app/repositories/stage_venues.py)
- **Typed Models:** `VenueStatus`, `StageVenueRecord`, `StageVenueUpdate`.
- **`StageVenuesRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; zero `commit()`/`rollback()`, zero Redis calls):
  - `create_venue(...) -> StageVenueRecord | None`
  - `get_by_id(venue_id) -> StageVenueRecord | None` and `get_by_name_ci(name) -> StageVenueRecord | None`
  - `list_venues(provider_id=None, city=None, is_published=None, status=None, availability_status=None, min_capacity=None, max_capacity=None, search=None, limit=50, offset=0) -> list[StageVenueRecord]`
  - `list_by_provider(provider_id, status=None, limit=50, offset=0) -> list[StageVenueRecord]`
  - `update_venue(venue_id, updates: StageVenueUpdate, provider_id=None) -> StageVenueRecord | None` — Uses `model_fields_set` for partial updates and explicit `None` clearing; enforces `provider_id` ownership when supplied.
  - `update_availability(venue_id, availability_status, availability_notice=None, provider_id=None) -> StageVenueRecord | None`
  - `transition_status(venue_id, status, is_published, status_reason=None, status_history_entry=None, provider_id=None) -> StageVenueRecord | None` — Atomically appends `status_history_entry` to `status_history` JSONB.

- **Cache-Generation & Invalidation Boundary:** `StageVenuesRepository` does not touch Redis or increment `platform_cache_metadata`. At runtime integration, the service layer executes `StageVenuesRepository` + `CacheMetadataRepository.increment_generation('venues')` + `OutboxRepository.record_event` in **one** PostgreSQL `AsyncSession` transaction, commits PostgreSQL, and **only then** calls `invalidate_venue_cache()` in Redis.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results & Deferred Work

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_stage_venues_repository.py \
  test_postgres_cache_metadata_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **21 passed in 1.62s** (0 failed, 0 skipped).
- **Deferred Work:** `app/routers/venues.py`, `venue_cache.py`, `stage_match/tools.py`, VenueView geometry, and seat inventory remain untouched and deferred to later tasks.
