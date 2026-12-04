# STAGE v3.0.0 — Task 19B1: PostgreSQL-Native Discovery API Runtime

**Status:** Complete (PostgreSQL-native `/api/v3` discovery read path for Events, Venues, and Causes)

---

## 1. Files Inspected & Created/Modified

- **Inspected:** `backend/app/repositories/events.py`, `stage_venues.py`, `causes.py`; `backend/app/routers/v3_bookings.py`, `v3_auth.py`, `events.py`, `venues.py`, `causes.py`; `backend/app/schemas/event.py`, `venue.py`, `cause.py`; `backend/app/postgres.py`, `backend/app/main.py`; `frontend/src/services/api.ts`.
- **Created:**
  - [`backend/app/services/pg_discovery.py`](../backend/app/services/pg_discovery.py): `PostgresDiscoveryService` + `_serialize_event`, `_serialize_venue`, `_serialize_cause`.
  - [`backend/app/routers/v3_discovery.py`](../backend/app/routers/v3_discovery.py): `/api/v3/events*`, `/api/v3/venues*`, `/api/v3/causes*`.
  - [`backend/test_postgres_discovery_api.py`](../backend/test_postgres_discovery_api.py): Discovery, visibility, camelCase, pagination, and fail-closed tests.
- **Modified:**
  - [`backend/app/services/pg_auth.py`](../backend/app/services/pg_auth.py): Added `get_pg_optional_user` (anonymous `None` when no `Authorization` header, strict `401` on invalid Bearer token).
  - [`backend/app/routers/v3_bookings.py`](../backend/app/routers/v3_bookings.py): Removed the superseded `/events` and `/events/{event_id}` read routes (now served by `v3_discovery.py`).
  - [`backend/app/main.py`](../backend/app/main.py): Registered `v3_discovery_router`.
  - [`backend/test_postgres_booking_workflow.py`](../backend/test_postgres_booking_workflow.py): Updated `/api/v3/events/{id}` assertion for `v3_discovery_router` (`401` on invalid token + camelCase `seats.available`).

---

## 2. Repository Methods Reused & Endpoints Implemented

- **Events (`EventsRepository.list_events`, `get_by_id`):** `GET /api/v3/events`, `GET /api/v3/events/{event_id}` -> `EventResponse` (`performer`, `location`, `seats`, `linkedCause`, `eventModel`, `ticketingType`, sanitized `description`, Model 1 allocation metadata).
- **Venues (`StageVenuesRepository.list_venues`, `get_by_id`):** `GET /api/v3/venues`, `GET /api/v3/venues/{venue_id}` -> `VenueResponse` (`venueType`, `location`, `capacity`, `suitableCategories`, `amenities`, `host`, `providerId`, `isPublished`).
- **Causes (`CausesRepository.list_causes`, `get_by_id`):** `GET /api/v3/causes`, `GET /api/v3/causes/{cause_id}` -> `CauseResponse` (`targetAmount`, `currentAmount`, `organizer`, `focusArea`, `organizerId`, `status`).

---

## 3. Authentication & Visibility Rules

- **Public Discovery with Safe Filtering:**
  - **Events:** Public/non-owner callers see only non-cancelled events (`status != 'cancelled'`); cancelled events return `404` unless authenticated as the owning `organiser` or `admin`.
  - **Venues:** Public/non-owner callers see only `status == 'published'` and `is_published == True`; unpublished venues return `404` unless authenticated as the owning `provider` or `admin`.
  - **Causes:** Public/non-owner callers see non-withdrawn causes (`status != 'withdrawn'`); withdrawn causes return `404` unless authenticated as the owning `organizer_id` or `admin`.
  - **Invalid Tokens:** Passing a malformed or invalid Bearer token returns `401` even on public discovery endpoints.
  - **PostgreSQL Unavailable:** Fails closed with HTTP `503` (zero SQLite fallback).

---

## 4. Verification Results

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_discovery_api.py \
  test_postgres_booking_workflow.py \
  test_postgres_financial_workflow.py \
  test_postgres_events_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_causes_repository.py \
  test_postgres_auth_service.py
```

- **Result:** **22 passed in 8.03s** (0 failed, 0 skipped).

---

## 5. Frontend Contract Compatibility & Remaining Limitations

- **Compatible Now:** `GET /api/v3/events`, `GET /api/v3/venues`, `GET /api/v3/venues/{id}`, `GET /api/v3/causes`, `GET /api/v3/causes/{id}` now match `PerformanceEvent[]`, `StageVenue[]`, and `SocialCause[]` camelCase shapes in `frontend/src/services/api.ts` and `frontend/src/types/index.ts`.
- **Remaining Limitations:**
  - `GET /api/v3/events` uses default `limit=50` pagination (whereas legacy `GET /api/events` is unbounded).
  - Write/mutation routes (`/api/v3/events` POST/PUT/cancel, `/api/v3/venues` POST/PUT/publish, `/api/v3/causes` POST/PUT/pause/resume/withdraw) remain for subsequent Task 19B slices.
  - PostgreSQL (`stage_v3_mig_test`) requires ETL/backfill before frontend cutover; legacy SQLite routers and frontend remain untouched.
