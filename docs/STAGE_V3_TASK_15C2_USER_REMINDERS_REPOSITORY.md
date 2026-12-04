# STAGE v3.0.0 — Task 15C2: PostgreSQL UserRemindersRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `user_reminders` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema & Behaviour Discovered

- **PostgreSQL Schema (`0002`):** `id TEXT PRIMARY KEY`, `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `title TEXT NOT NULL`, `category TEXT NOT NULL` (`CHECK category IN ('booking', 'schedule', 'request_deadline', 'civic_deadline', 'campaign_milestone', 'settlement', 'custom')`), `target_date TEXT NOT NULL`, `target_time TEXT NULL`, `target_timestamp TEXT NULL`, `venue TEXT NULL`, `status TEXT NOT NULL DEFAULT 'pending'` (`CHECK status IN ('pending', 'completed', 'missed', 'cancelled')`), `advance_hours INTEGER NOT NULL DEFAULT 24`, `dedup_key TEXT NULL UNIQUE`, `metadata_json JSONB NULL`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`, and index `idx_reminders_user_status(user_id, status)`.
- **Callers (`app/routers/reminders.py`, `app/services/reminder_service.py`):**
  - Lists reminders ordered by `target_date ASC, target_time ASC` and filters/partitions by `status`.
  - Rescheduling sets `target_date`, `target_time` (default `'19:00'`), `target_timestamp` (`+05:30`), and resets `status = 'pending'`.
  - `DELETE /api/reminders/{reminder_id}` performs a soft cancellation (`status = 'cancelled'`), not a hard `DELETE`.
- **SQLite vs. PostgreSQL Compatibility:** `metadata_json` is `JSONB` in PostgreSQL (`TEXT` in SQLite), and `ON CONFLICT DO NOTHING` replaces `INSERT OR IGNORE`.

---

## 2. Repository Methods Implemented

### [`backend/app/repositories/user_reminders.py`](../backend/app/repositories/user_reminders.py)
- **Typed Models:** `ReminderCategory`, `ReminderStatus`, `UserReminderRecord`, `UserReminderUpdate`.
- **`UserRemindersRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`, zero `commit()`/`rollback()`):
  - `create_reminder(...) -> UserReminderRecord | None` — Inserts with `CAST(:metadata_json AS jsonb)` and `ON CONFLICT DO NOTHING` when `on_conflict_ignore=True` (or `DuplicateEntityError` when `False`), translating FK/`CHECK` violations to `RepositoryIntegrityError`.
  - `get_by_id(reminder_id) -> UserReminderRecord | None` and `get_for_user(reminder_id, user_id) -> UserReminderRecord | None`.
  - `list_for_user(user_id, status=None, category=None, target_date_from=None, target_date_to=None, include_cancelled=True, limit=100, offset=0) -> list[UserReminderRecord]`.
  - `update_reminder(reminder_id, user_id, updates: UserReminderUpdate) -> UserReminderRecord | None` — Uses `updates.model_fields_set` so omitted fields are untouched while explicitly passed `None` values clear nullable columns (`target_time`, `target_timestamp`, `venue`, `metadata_json`).
  - `reschedule_reminder(reminder_id, user_id, new_date, new_time=None, target_timestamp=None) -> UserReminderRecord | None`.
  - `update_status(reminder_id, user_id, status) -> UserReminderRecord | None` and `mark_completed(reminder_id, user_id) -> UserReminderRecord | None`.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_user_reminders_repository.py \
  test_postgres_user_settings_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **20 passed in 1.43s** (0 failed, 0 skipped).
- **Deferred Integration:** `app/routers/reminders.py`, `app/services/reminder_service.py` (including `sync_user_reminders_from_platform_state`), Alembic migrations, and SQLite `stage.db` remain untouched.
