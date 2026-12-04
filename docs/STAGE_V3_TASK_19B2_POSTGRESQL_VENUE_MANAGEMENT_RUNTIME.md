# STAGE v3.0.0 — Task 19B2: PostgreSQL-Native Venue Management Runtime

## 1. Executive Summary

Task 19B2 implements the PostgreSQL-native Venue Management API runtime under `/api/v3/venues`, completing the authenticated provider management side of venues alongside Task 19B1's discovery read path. All operations execute within request-scoped `AsyncSession` transactions via `StageVenuesRepository`, `EventsRepository`, `OutboxRepository`, `NotificationRepository`, and `CacheMetadataRepository`, with strict Bearer authentication, role authorization (`provider` / `admin`), and server-side ownership enforcement (`provider_id == current_user.id`).

## 2. Files Created & Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| `backend/app/services/pg_venue_management.py` | Created | `PostgresVenueManagementService`, `VenueUpdate`, `resolve_venue_image_url`, and ownership authorization |
| `backend/app/routers/v3_venues.py` | Created | FastAPI router exposing `/api/v3/venues/my`, `POST /api/v3/venues`, `PUT /api/v3/venues/{venue_id}`, `PATCH /api/v3/venues/{venue_id}/availability`, `POST /api/v3/venues/{venue_id}/publish`, `POST /api/v3/venues/{venue_id}/unpublish` |
| `backend/app/main.py` | Modified | Registered `v3_venues_router` before `v3_discovery_router` so `/api/v3/venues/my` is matched before `/api/v3/venues/{venue_id}` |
| `backend/test_postgres_venue_management_api.py` | Created | Route registration, fail-closed `503`, live CRUD, role/ownership, availability conflict, publish/unpublish lifecycle, outbox, notification, and `status_history` tests |
| `docs/STAGE_V3_TASK_19B2_POSTGRESQL_VENUE_MANAGEMENT_RUNTIME.md` | Created | Task 19B2 completion documentation |

## 3. API Endpoints Implemented

| Method | Path | Auth / Role | Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v3/venues/my` | Bearer + `provider` (or `admin`) | Lists venues owned by `current_user.id`, including unpublished spaces (`include_unpublished=true` default) |
| `POST` | `/api/v3/venues` | Bearer + `provider` (or `admin`) | Creates venue (`201`), checks case-insensitive duplicate name (`409`), resolves fallback image URL, creates provider notification, increments cache generation, records `venue.created` outbox event |
| `PUT` | `/api/v3/venues/{venue_id}` | Bearer + owning `provider` or `admin` | Applies full or partial `VenueUpdate`, checks duplicate name (`409`), increments cache generation, records `venue.modified` outbox event |
| `PATCH` | `/api/v3/venues/{venue_id}/availability` | Bearer + owning `provider` or `admin` | Updates `availabilityStatus` / `availabilityNotice`, blocks `blockedDates` that conflict with non-cancelled/non-withdrawn events (`409`), increments cache generation, records `venue.availability_updated` outbox event |
| `POST` | `/api/v3/venues/{venue_id}/publish` | Bearer + owning `provider` or `admin` | Idempotently transitions venue to `published` (`is_published=True`), appends `status_history`, increments cache generation, records `venue.published` outbox event |
| `POST` | `/api/v3/venues/{venue_id}/unpublish` | Bearer + owning `provider` or `admin` | Idempotently transitions venue to `unpublished` (`is_published=False`), appends `status_history`, creates provider alert notification, increments cache generation, records `venue.unpublished` outbox event |

## 4. Authorization, Ownership & Fail-Closed Guarantees

- **Fail-closed PostgreSQL dependency (`503`):** All `/api/v3/venues` management endpoints depend on `get_pg_db_required` and `require_pg_role(["provider"])`. When PostgreSQL is uninitialized or unavailable, requests fail closed with HTTP `503`.
- **Authentication (`401`):** Missing or invalid Bearer tokens are rejected by `get_pg_current_user` with HTTP `401`.
- **Role enforcement (`403`):** Non-provider roles (e.g., `audience`, `organiser`) receive HTTP `403`.
- **Ownership isolation (`403`):** Mutations check `venue.provider_id == current_user.id` (with `admin` role override). Unassigned legacy venues (`provider_id IS NULL`) are restricted to `admin`.

## 5. Discovery & Route Ordering Integration

- `v3_venues_router` is mounted before `v3_discovery_router` in `backend/app/main.py` so `GET /api/v3/venues/my` is resolved as the provider-owned listing endpoint rather than matching `GET /api/v3/venues/{venue_id}` with `venue_id="my"`.
- `PostgresVenueManagementService` reuses `_serialize_venue` from `app/services/pg_discovery.py`, ensuring identical `VenueResponse` camelCase serialization across discovery and management endpoints.

## 6. Transactional Outbox, Notifications & Cache Metadata

- Every write operation shares the single request `AsyncSession` transaction managed by `get_pg_db_required()`.
- Repositories never call `commit()` or `rollback()`.
- Confirmed persisted side effects in `stage_v3_mig_test`:
  - `event_outbox`: `venue.created`, `venue.modified`, `venue.availability_updated`, `venue.unpublished`, `venue.published`.
  - `notifications`: deduplicated provider notifications for `venue.created` and `venue.unpublished`.
  - `platform_cache_metadata`: durable generation increment in the `venues` namespace.

## 7. Legacy SQLite Isolation

- `backend/app/routers/venues.py` and `backend/stage.db` were not modified.
- Existing booking, financial, and Kafka/outbox pipelines were not modified.

## 8. Verification Results

Executed against live PostgreSQL database `stage_v3_mig_test` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test`):

- `pytest backend/test_postgres_venue_management_api.py -v -W ignore --tb=short` -> **2 passed in 3.04s**
- Regression suite (`test_postgres_venue_management_api.py`, `test_postgres_discovery_api.py`, `test_postgres_stage_venues_repository.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`, `test_postgres_auth_service.py`) -> **16 passed in 8.65s**

## 9. Next Step Readiness

Task 19B2 is complete and verified. Next slices (e.g., Task 19B3 for performer/organiser event management or frontend migration to `/api/v3/venues`) can proceed independently.
