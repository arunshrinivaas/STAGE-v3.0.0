# STAGE v3.0.0 — Task 16B2: PostgreSQL TalentApplicationsRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `performer_talent_applications` (`20261203_0002_core_application_schema.py`)

---

## 1. Schema, Callers & Event Relationship Findings

- **PostgreSQL Schema (`0002`):** `id TEXT PRIMARY KEY`, `event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE`, `performer_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `performer_name`, `performer_handle`, `art_form`, `sample_work_url`, `statement`, `technical_requirements`, `status` (`CHECK status IN ('submitted', 'under_review', 'accepted', 'rejected', 'withdrawn')`), `status_reason`, `applied_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`, `withdrawn_at TIMESTAMPTZ`. Unique constraint: `UNIQUE(event_id, performer_id)` (`uq_talent_apps_event_performer`). Indexes: `idx_talent_apps_event`, `idx_talent_apps_performer`.
- **Callers (`app/routers/talent.py`):**
  - Application creation checks uniqueness on `(event_id, performer_id)`.
  - Performer listing (`/applications/my`) scopes by `performer_id`.
  - Organiser/provider incoming listing (`/applications/incoming`) scopes by `e.organiser_id = :user_id OR (e.event_model = 'model_2_open_talent' AND v.provider_id = :user_id)`.
  - Withdrawal and organiser review (`under_review`, `accepted`, `rejected`) do **not** mutate `events` capacity or status; they record `OutboxRepository` + `NotificationRepository` in the same transaction, and withdrawn applications cannot be transitioned by review.

---

## 2. Repository Operations & Transaction Boundaries

### [`backend/app/repositories/talent_applications.py`](../backend/app/repositories/talent_applications.py)
- **Typed Models:** `TalentApplicationStatus`, `TalentApplicationRecord`, `TalentApplicationUpdate`.
- **`TalentApplicationsRepository(BaseAsyncRepository)`** (caller-owned `AsyncSession`; zero `commit()`/`rollback()`, zero outbox/notification side effects):
  - `create_application(...)` — Translates `UNIQUE(event_id, performer_id)` / PK collisions to `DuplicateEntityError` and FK/CHECK violations to `RepositoryIntegrityError`.
  - `get_by_id(application_id)`, `get_by_event_and_performer(event_id, performer_id)`, `get_for_performer(application_id, performer_id)`.
  - `list_for_event(event_id, status=None, limit=50, offset=0)`, `list_for_performer(performer_id, status=None, limit=50, offset=0)`, `list_for_organiser_or_provider(user_id, status=None, limit=50, offset=0)`.
  - `update_application(application_id, updates: TalentApplicationUpdate, performer_id=None)` — Uses `model_fields_set` for partial updates and explicit `None` clearing.
  - `transition_status(application_id, status, status_reason=None, performer_id=None)` — Enforces withdrawn immutability (`ValueError` if transitioning away from `'withdrawn'`) and sets `withdrawn_at` on withdrawal.

Exported all public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 3. Verification Results & Deferred Integration

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_talent_applications_repository.py \
  test_postgres_events_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** **34 passed in 1.75s** (0 failed, 0 skipped).
- **Deferred Integration:** `app/routers/talent.py`, `kafka_consumers.py`, Alembic migrations, and SQLite `stage.db` remain untouched.
