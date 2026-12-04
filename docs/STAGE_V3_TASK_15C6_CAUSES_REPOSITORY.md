# STAGE v3.0.0 — Task 15C6: PostgreSQL CausesRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `causes`, `cause_change_history` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema, Ownership & Lifecycle Inspected

- **`causes` (`0002`):** `id TEXT PRIMARY KEY`, `title TEXT NOT NULL UNIQUE`, `tagline`, `description`, `target_amount NUMERIC(14, 2)`, `current_amount NUMERIC(14, 2) DEFAULT 0.00`, `currency DEFAULT '₹'`, `linked_performances_count INTEGER DEFAULT 0`, `organizer_name`, `organizer_type`, `organizer_verified BOOLEAN DEFAULT true`, `focus_area`, `image_url`, `is_demonstration BOOLEAN DEFAULT true`, `organizer_id TEXT NULL REFERENCES users(id) ON DELETE SET NULL`, `status` (`CHECK status IN ('active', 'paused', 'completed', 'withdrawn')`), `updated_at`, `paused_at`, `withdrawn_at` (`TIMESTAMPTZ`), `status_reason`, `created_at TIMESTAMPTZ`. Indexes: `idx_causes_status`, `idx_causes_organizer_id`.
- **`cause_change_history` (`0002`):** `id TEXT PRIMARY KEY`, `cause_id TEXT NOT NULL REFERENCES causes(id) ON DELETE CASCADE`, `actor_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `actor_name`, `actor_role`, `change_type` (`CHECK change_type IN ('status_change', 'details_update', 'created')`), `changed_fields JSONB`, `previous_values JSONB`, `new_values JSONB`, `reason`, `notification_refs JSONB NULL`, `created_at TIMESTAMPTZ`. Index: `idx_cause_change_history_cause(cause_id)`.
- **Callers:** `app/routers/causes.py` (list, get, create, update, pause/resume/withdraw/complete, history), `app/services/change_history.py` (`record_cause_modification`, `get_cause_change_history`), `app/routers/events.py`, `app/agents/impact_flow/tools.py`.
- **SQLite vs. PostgreSQL Compatibility:** `target_amount`/`current_amount` use `NUMERIC(14, 2)` (`Decimal`), `organizer_verified`/`is_demonstration` use `BOOLEAN`, `changed_fields`/`previous_values`/`new_values`/`notification_refs` use `JSONB`, and timestamps use `TIMESTAMPTZ`.

---

## 2. Repository Operations & Atomicity Boundary

### [`backend/app/repositories/causes.py`](../backend/app/repositories/causes.py)
- **Typed Models:** `CauseStatus`, `CauseChangeType`, `CauseRecord`, `CauseUpdate`, `CauseChangeHistoryRecord`.
- **`CausesRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; zero `commit()`/`rollback()`, zero outbox/notification side effects):
  - `create_cause(...) -> CauseRecord | None` — Quantizes `target_amount`/`current_amount` to `Decimal("0.01")` and translates PK/`title` unique violations to `DuplicateEntityError` and FK/CHECK violations to `RepositoryIntegrityError`.
  - `get_by_id(cause_id)` and `get_by_title_ci(title)`.
  - `list_causes(organizer_id=None, status=None, focus_area=None, organizer_verified=None, search=None, limit=50, offset=0)`.
  - `update_cause(cause_id, updates: CauseUpdate, organizer_id=None)` — Uses `model_fields_set` for partial updates and explicit `None` clearing; enforces `organizer_id` ownership when supplied.
  - `transition_status(cause_id, status, status_reason=None, organizer_id=None)` — Updates `status`, `paused_at`, `withdrawn_at`, `status_reason`, and `updated_at`.
  - `increment_current_amount(cause_id, amount)` — Atomic `current_amount + :amount`.
  - `record_change_history(...)` and `get_change_history(cause_id, limit=100, offset=0)`.

- **Cause/History/Outbox Atomicity:** `CausesRepository` does not commit between `update_cause`/`transition_status` and `record_change_history`, nor does it emit outbox events or notifications. The service layer executes the cause mutation, `record_change_history(...)`, `NotificationRepository.create_notification(...)`, and `OutboxRepository.record_event(...)` inside one caller-owned `AsyncSession` transaction.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results & Deferred Integration

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_causes_repository.py \
  test_postgres_performance_requests_repository.py \
  test_postgres_stage_venues_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **33 passed in 1.81s** (0 failed, 0 skipped).
- **Deferred Integration:** `app/routers/causes.py`, `app/services/change_history.py`, `events.py`, `impact_flow/tools.py`, Alembic migrations, and SQLite `stage.db` remain untouched.
