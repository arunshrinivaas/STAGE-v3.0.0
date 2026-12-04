# STAGE v3 — Kafka Notification Consumer Lookup Diagnostic (Read-Only)

## 1. Exact Files and Functions Inspected

- `backend/app/main.py` — `lifespan` (lines 64–80): Starts **both** legacy SQLite (`outbox_publisher`, `consumer_manager`) and PostgreSQL (`pg_outbox_publisher`, `pg_consumer_manager`) workers simultaneously when `settings.kafka_enabled` is `True` and `get_session_factory()` is initialized.
- `backend/app/config.py` — `Settings.kafka_topic` (`"stage.events"`), `get_kafka_consumer_groups()` (`("stage-notifications", "stage-analytics")`).
- `backend/app/services/kafka_consumers.py` — Legacy SQLite consumer service:
  - `_handle_missing_entity` (lines 304–318) & `_record_missing_entity` (lines 281–301)
  - `event.created` handler (lines 541–592): `SELECT e.*, v.provider_id as venue_provider_id FROM events e LEFT JOIN stage_venues v ON e.venue_id = v.id`
  - `venue.created` handler (lines 1065–1083): `SELECT * FROM stage_venues WHERE id = ?;`
  - `record_consumer_failure` (lines 83–120) & `record_event_processed` (lines 43–50).
- `backend/app/services/pg_kafka_consumers.py` — PostgreSQL consumer service:
  - `process_pg_notification_event` (lines 40–248)
  - `PgConsumerManager.__init__` (lines 520–528): Uses group `stage-notifications-pg` and `stage-analytics-pg`, subscribed to `settings.kafka_topic` (`stage.events`).
- `backend/app/services/outbox_publisher.py` (line 116) & `backend/app/services/pg_outbox_publisher.py` (line 149): Both publish to `settings.kafka_topic` (`"stage.events"`).

---

## 2. Consumer Group, Topics, and Database Source

| Worker Manager | Consumer Group | Subscribed Topic | Database Source |
| :--- | :--- | :--- | :--- |
| `consumer_manager` (legacy) | `stage-notifications` | `stage.events` | SQLite (`backend/stage.db`) |
| `pg_consumer_manager` (v3) | `stage-notifications-pg` | `stage.events` | PostgreSQL (`stage_v3_mig_test`) |

Both `outbox_publisher` (SQLite) and `pg_outbox_publisher` (PostgreSQL) publish to the **same** Kafka topic `stage.events`.

---

## 3. Evidence for Each Failed Entity Lookup (Confirmed)

### A. Legacy SQLite `stage-notifications` (`backend/stage.db`)
Querying `backend/stage.db` (`consumer_dead_letter_events`) in read-only mode confirmed:

1. **Venue lookup failures (`venue-editor-hall-*`, `venue-rb-hall-*`):**
   - Example DLQ rows in SQLite `consumer_dead_letter_events`:
     - `('stage-notifications', 'missing_entity', 'venue', 'venue-rb-hall-af5ea8513a', "Entity lookup failed: venue 'venue-rb-hall-af5ea8513a' not found.", 1, '2026-12-04 07:48:42')`
     - `('stage-notifications', 'missing_entity', 'venue', 'venue-editor-hall-ba6f1850ac', "Entity lookup failed: venue 'venue-editor-hall-ba6f1850ac' not found.", 1, '2026-12-04 07:48:42')`
   - Originating outbox records confirmed in PostgreSQL `stage_v3_mig_test.event_outbox`:
     - `evt_ca98a331dd4a42b8a2ef369aa3c7fcd5 | venue.created | venue | venue-editor-hall-ba6f1850ac | published`
     - `evt_a5f8577838194f3498443cd936530f34 | venue.created | venue | venue-rb-hall-af5ea8513a | published`
   - **SQLite `stage_venues`:** `0` matching rows. **PostgreSQL `stage_venues`:** `0` matching rows currently (these were created and deleted in `finally:` teardown by `test_postgres_venueview_foundation.py` / `test_postgres_venueview_editor_apis.py` after their `event_outbox` rows were committed).

2. **Event lookup failures (`evt-1796369680589-*`, `evt-1796369934358-*`):**
   - Exact DLQ rows in SQLite `consumer_dead_letter_events`:
     - `('stage-notifications', 'missing_entity', 'event', 'evt-1796369680589-b875c2', "Entity lookup failed: event 'evt-1796369680589-b875c2' not found.", 1, '2026-12-04 07:48:42')`
     - `('stage-notifications', 'missing_entity', 'event', 'evt-1796369934358-d62dd5', "Entity lookup failed: event 'evt-1796369934358-d62dd5' not found.", 1, '2026-12-04 07:48:42')`
   - Exact matching outbox rows confirmed in PostgreSQL `stage_v3_mig_test.event_outbox`:
     - `evt_0f112c13b047483390c43e4a91e9be68 | event.created | event | evt-1796369680589-b875c2 | published`
     - `evt_408ed9b3814a49469dbcfdcd176eee43 | event.created | event | evt-1796369934358-d62dd5 | published`
   - **SQLite `events`:** `0` matching rows. **PostgreSQL `events`:** Both `evt-1796369680589-b875c2` and `evt-1796369934358-d62dd5` **exist** in PostgreSQL `events`.

### B. Secondary Finding in PostgreSQL `stage-notifications-pg` (`stage_v3_mig_test`)
Querying PostgreSQL `consumer_dead_letter_events` confirmed:
- `stage-notifications-pg` logs `unknown_event_type` for `venue.created` (`Unrecognized event type 'venue.created'.`) because `process_pg_notification_event` in `pg_kafka_consumers.py` (lines 207–225) does not yet include `venue.created` / `venue.updated` / `venue.availability_updated` in its recognized event-type allowlist.

### C. Failed Message Handling (Retry vs Processed vs DLQ)
- In `kafka_consumers.py` (`_handle_missing_entity`, lines 304–318):
  - Records the failure in SQLite `consumer_dead_letter_events` (`failure_category='missing_entity'`).
  - Immediately calls `record_event_processed(conn, group_id, event_id)` and returns `True`, so the Kafka offset is committed and the message is **not retried**.

---

## 4. Root Cause Classification

**Confirmed Primary Root Cause — Legacy/PostgreSQL Stream Mixing & Dual Consumer Startup:**
1. `backend/app/main.py` starts both the legacy SQLite `consumer_manager` (`stage-notifications`) and the PostgreSQL `pg_consumer_manager` (`stage-notifications-pg`) simultaneously.
2. Both `outbox_publisher` (SQLite) and `pg_outbox_publisher` (PostgreSQL) publish to the exact same Kafka topic (`stage.events`).
3. Consequently, the legacy SQLite `stage-notifications` consumer receives PostgreSQL-originated `venue.created` and `event.created` events from `stage.events` and attempts to look up PostgreSQL IDs inside SQLite `stage.db`, where they do not exist.
4. For `venue-editor-hall-*` and `venue-rb-hall-*`, `pg_outbox_publisher` also published `event_outbox` rows created during integration tests whose `stage_venues` rows were subsequently deleted by test teardown (contributing to missing rows even in PostgreSQL if replayed).

**Confirmed Secondary Root Cause — Missing `venue.*` Handler in `pg_kafka_consumers.py`:**
- `process_pg_notification_event` lacks `venue.created` / `venue.updated` / `venue.availability_updated` handling, causing `stage-notifications-pg` to dead-letter `venue.created` as `unknown_event_type`.

---

## 5. Data Integrity and Duplicate-Notification Risks

- **No silent infinite retry loop:** Because `_handle_missing_entity` marks `processed_events` and commits the Kafka offset, failed messages do not spin in an infinite retry loop.
- **Duplicate / Cross-Contaminated Notifications Risk (High):** For any entity ID that happens to exist in **both** SQLite and PostgreSQL (e.g., seeded demo IDs), both `stage-notifications` (writing to SQLite `notifications`) and `stage-notifications-pg` (writing to PostgreSQL `notifications`) consume the same `stage.events` stream independently.
- **False DLQ Noise:** PostgreSQL-only test or production events pollute SQLite `consumer_dead_letter_events` and startup logs with false `missing_entity` warnings.

---

## 6. Recommended Minimal Corrective Action (Not Implemented)

1. **Isolate Kafka Topics or Disable Legacy SQLite Workers in PostgreSQL Mode:**
   - When `get_session_factory() is not None` (PostgreSQL v3 mode), do **not** start legacy SQLite `outbox_publisher` / `consumer_manager` in `main.py` unless explicitly requested via a legacy flag, **or** route PostgreSQL events to a dedicated topic (e.g., `stage.v3.events`).
2. **Add `venue.*` Event Handling to `pg_kafka_consumers.py`:**
   - Handle `venue.created`, `venue.updated`, `venue.availability_updated`, `venue.published`, and `venue.unpublished` in `process_pg_notification_event` so `stage-notifications-pg` does not dead-letter them as `unknown_event_type`.
3. **Test Isolation:**
   - Ensure integration tests that clean up `stage_venues` / `events` also clean up their corresponding `event_outbox` rows (or set `KAFKA_ENABLED=false` during unit/API tests) so ephemeral test IDs are not published to shared local Kafka topics.

---

## 7. Tests Required Before Implementing a Fix

1. **Startup Isolation Test:** Verify `main.py` lifespan with PostgreSQL configured starts `pg_outbox_publisher` / `pg_consumer_manager` without starting legacy SQLite `consumer_manager` on the PostgreSQL topic.
2. **Topic/Consumer Routing Test:** Verify PostgreSQL `venue.created` and `event.created` outbox events are consumed cleanly by `stage-notifications-pg` without producing `unknown_event_type` or `missing_entity` DLQ entries.
3. **Regression Test:** Run existing `test_postgres_kafka_consumer_repository.py` and `test_postgres_outbox_repository.py` against `stage_v3_mig_test`.
