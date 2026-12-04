# STAGE v3.0.0 — Task 15C3: PostgreSQL PerformerProfilesRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `performer_profiles` (`20261203_0002_core_application_schema.py`)

---

## 1. Existing Schema & Caller Behaviour Discovered

- **PostgreSQL Schema (`0002`):** `id TEXT PRIMARY KEY`, `user_id TEXT NULL REFERENCES users(id) ON DELETE SET NULL`, `name TEXT NOT NULL`, `handle TEXT NOT NULL UNIQUE`, `avatar_url TEXT NULL`, `bio TEXT NULL`, `art_form TEXT NOT NULL`, `sub_genre TEXT NULL`, `verified BOOLEAN NOT NULL DEFAULT true`, `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`.
- **Callers:**
  - `app/routers/auth.py` inserts a `performer_profiles` row during performer registration.
  - `app/routers/talent.py`, `app/routers/requests.py`, `app/routers/users.py`, and `app/services/reminder_service.py` resolve performer profiles and verify ownership by `user_id` and `(user_id, id)`.
- **SQLite vs. PostgreSQL Compatibility:** `verified` is `BOOLEAN` in PostgreSQL (`0/1` integer in SQLite), `created_at` is `TIMESTAMPTZ`, and no JSON columns exist on `performer_profiles`.

---

## 2. Repository Operations Implemented

### [`backend/app/repositories/performer_profiles.py`](../backend/app/repositories/performer_profiles.py)
- **Typed Models:** `PerformerProfileRecord`, `PerformerProfileUpdate`.
- **`PerformerProfilesRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`, zero `commit()`/`rollback()`):
  - `create_profile(name, handle, art_form, user_id=None, avatar_url=None, bio=None, sub_genre=None, verified=True, profile_id=None, on_conflict_ignore=False) -> PerformerProfileRecord | None` — Translates unique `id`/`handle` violations to `DuplicateEntityError` and `user_id` FK violations to `RepositoryIntegrityError`.
  - `get_by_id(profile_id) -> PerformerProfileRecord | None`
  - `get_by_user_id(user_id) -> PerformerProfileRecord | None`
  - `get_by_handle(handle) -> PerformerProfileRecord | None`
  - `list_profiles(art_form=None, verified=None, search=None, limit=50, offset=0) -> list[PerformerProfileRecord]` — Filters by `art_form`, `verified`, and `ILIKE` search across `name`, `handle`, `art_form`.
  - `update_profile(profile_id, user_id, updates: PerformerProfileUpdate) -> PerformerProfileRecord | None` — Enforces `WHERE id = :profile_id AND user_id = :user_id`, uses `model_fields_set` so omitted fields are preserved while explicit `None` clears nullable fields (`avatar_url`, `bio`, `sub_genre`), and translates `handle` collisions to `DuplicateEntityError`.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_performer_profiles_repository.py \
  test_postgres_user_reminders_repository.py \
  test_postgres_user_settings_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **24 passed in 1.48s** (0 failed, 0 skipped).
- **Deferred Integration:** `app/routers/auth.py`, `requests.py`, `talent.py`, `users.py`, `reminder_service.py`, Alembic migrations, and SQLite `stage.db` remain untouched.
