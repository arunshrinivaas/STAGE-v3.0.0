# STAGE v3.0.0 — Task 15C5: PostgreSQL PerformanceRequestsRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `performance_requests` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema, Ownership & Lifecycle Inspected

- **PostgreSQL Schema (`0002`):** `id TEXT PRIMARY KEY`, `performer_id TEXT NOT NULL`, `performer_name`, `performer_handle`, `title`, `art_form`, `preferred_location`, `venue_id TEXT NULL REFERENCES stage_venues(id) ON DELETE SET NULL`, `venue_name`, `date`, `time`, `expected_audience_size INTEGER`, `budget NUMERIC(14, 2) NOT NULL`, `currency` (default `'₹'`), `description`, `status` (`CHECK status IN ('pending', 'approved', 'rejected', 'returned', 'withdrawn')`), `review_note`, `created_at TEXT`, `technical_rider`, `duration_minutes`, `notes`, `updated_at TIMESTAMPTZ`, `status_history JSONB DEFAULT '[]'::jsonb`, `withdrawn_at TIMESTAMPTZ`, `withdrawal_reason TEXT`.
- **Callers:** `app/routers/requests.py` (list/filter by `performer_id`, `venue_id`, `status`; create; edit; approve/reject/return/resubmit/withdraw with `status_history`, `OutboxRepository`, `notifications`, and Model 2 event sync), `app/routers/users.py`, `app/agents/stage_match/tools.py`, `app/services/reminder_service.py`, `app/services/kafka_consumers.py`.
- **SQLite vs. PostgreSQL Compatibility:** `budget` is `NUMERIC(14, 2)` (`Decimal`) in PostgreSQL, `status_history` is `JSONB`, and `updated_at`/`withdrawn_at` are `TIMESTAMPTZ`.

---

## 2. Repository Methods & Outbox Transaction Boundary

### [`backend/app/repositories/performance_requests.py`](../backend/app/repositories/performance_requests.py)
- **Typed Models:** `PerformanceRequestStatus`, `PerformanceRequestRecord`, `PerformanceRequestUpdate`.
- **`PerformanceRequestsRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; zero `commit()`/`rollback()`, zero outbox/notification side effects):
  - `create_request(...) -> PerformanceRequestRecord | None` — Quantizes `budget` to `Decimal("0.01")` and translates PK `IntegrityError` to `DuplicateEntityError` and `venue_id` FK / `status` CHECK violations to `RepositoryIntegrityError`.
  - `get_by_id(request_id) -> PerformanceRequestRecord | None` and `get_for_performer(request_id, performer_id) -> PerformanceRequestRecord | None`.
  - `list_requests(performer_id=None, venue_id=None, status=None, art_form=None, date_from=None, date_to=None, limit=50, offset=0) -> list[PerformanceRequestRecord]`.
  - `list_for_venue_provider(provider_id, status=None, limit=50, offset=0) -> list[PerformanceRequestRecord]` — Joins `stage_venues` on `r.venue_id = v.id WHERE v.provider_id = :provider_id`.
  - `update_request(request_id, updates: PerformanceRequestUpdate, performer_id=None) -> PerformanceRequestRecord | None` — Uses `model_fields_set` for omitted vs. explicit `None` fields and optional `performer_id` ownership scoping.
  - `transition_status(request_id, status, review_note=None, status_history_entry=None, performer_id=None, withdrawn_at=None, withdrawal_reason=None) -> PerformanceRequestRecord | None` — Validates status, atomically appends `status_history_entry` to `status_history` JSONB, and sets `withdrawn_at`/`withdrawal_reason` on withdrawal.

- **Service-Layer Outbox Boundary:** `PerformanceRequestsRepository` does not emit outbox events or notifications. Callers execute `PerformanceRequestsRepository.transition_status(...)` + `OutboxRepository.record_event(...)` + `NotificationRepository.create_notification(...)` in one `AsyncSession` transaction.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results & Deferred Integration

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_performance_requests_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **29 passed in 1.66s** (0 failed, 0 skipped).
- **Deferred Integration:** `app/routers/requests.py`, `events.py` Model 2 event sync, Alembic migrations, and SQLite `stage.db` remain untouched.
