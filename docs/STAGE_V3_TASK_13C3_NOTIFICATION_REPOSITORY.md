# STAGE v3.0.0 — Task 13C3: PostgreSQL NotificationRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime)  
**Target Schema:** `notifications`, `user_notification_reads` (`20261203_0002_core_application_schema.py`)

---

## 1. Implemented Methods & Data Model

### [`backend/app/repositories/notifications.py`](../backend/app/repositories/notifications.py)
- **Typed Models:**
  - `NotificationRecord` (`id`, `role`, `title`, `message`, `timestamp`, `read`, `type`, `recipient_id`, `source_entity_id`, `source_entity_type`, `dedup_key`, `created_at`)
  - `UserNotificationReadRecord` (`user_id`, `notification_id`, `read_at`)
- **`NotificationRepository(BaseAsyncRepository)`:**
  - `create_notification(...) -> NotificationRecord | None` — Inserts a notification, optionally suppressing deduplication/PK conflicts via `ON CONFLICT DO NOTHING` (`on_conflict_ignore=True`), while translating unique violations to `DuplicateEntityError` (when `on_conflict_ignore=False`), foreign-key violations to `RepositoryIntegrityError`, and generic DB failures to `RepositoryQueryError`.
  - `get_by_id(notification_id) -> NotificationRecord | None` — Fetches a notification by `id`.
  - `get_for_user(notification_id, user_id, user_role) -> NotificationRecord | None` — Fetches a notification only if visible to `(user_id, user_role)` with per-user read state resolved via `LEFT JOIN user_notification_reads`.
  - `list_for_user(user_id, user_role, unread_only=False, notif_type=None, limit=50, offset=0) -> list[NotificationRecord]` — Lists visible direct and role-broadcast notifications ordered newest first (`created_at DESC, id DESC`).
  - `count_unread_for_user(user_id, user_role) -> int` — Counts unread notifications visible to `(user_id, user_role)`.
  - `get_read_receipt(user_id, notification_id) -> UserNotificationReadRecord | None` — Retrieves a `user_notification_reads` row.
  - `mark_as_read(notification_id, user_id, user_role) -> bool` — Verifies visibility, inserts into `user_notification_reads` (`ON CONFLICT DO NOTHING`), and updates `notifications.read = TRUE` only when `recipient_id == user_id`. Returns `False` if not found or not visible.
  - `mark_all_as_read(user_id, user_role) -> int` — Bulk-inserts `user_notification_reads` for all notifications visible to `(user_id, user_role)` and updates `notifications.read = TRUE` strictly `WHERE recipient_id = :user_id AND read = FALSE`.

---

## 2. Recipient Isolation, Transaction Ownership & Kafka Compatibility

- **Recipient Isolation:** `get_for_user`, `list_for_user`, `count_unread_for_user`, `mark_as_read`, and `mark_all_as_read` all enforce visibility predicates (`n.recipient_id = :user_id` or eligible role broadcast `n.recipient_id IS NULL`) and store per-user read receipts in `user_notification_reads` so marking a broadcast read for one user never marks it read for another, and bulk updates never cross recipient boundaries.
- **Transaction Ownership:** None of the methods call `session.commit()` or `session.rollback()`.
- **Kafka Transaction Compatibility:** Tested `NotificationRepository.create_notification(...)` and `KafkaConsumerRepository.record_event_processed(...)` sharing a single caller-owned `AsyncSession` transaction (both commit atomicity and rollback isolation) without modifying `KafkaConsumerRepository` or runtime consumers.

---

## 3. Verification Results

Executed against `stage_v3_mig_test` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test`):

```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_notification_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_foundation.py \
  test_postgres_core_schema.py
```

- **Result:** `40 passed in 1.67s` (0 failed, 0 skipped).
- **Runtime Boundary Check:** Existing SQLite runtime (`backend/app/routers/notifications.py`, `backend/app/services/kafka_consumers.py`, outbox, Redis, Alembic migrations, and `stage.db`) remain untouched.
