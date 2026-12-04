# STAGE v3.0.0 — Task 8: Live PostgreSQL Migration Execution & Verification

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Target Isolated Database:** `stage_v3_mig_test` (`127.0.0.1:5432`)

---

## 1. Preflight Results

- **PostgreSQL Server:** `PostgreSQL 16.15 (Homebrew)` accepting connections on `127.0.0.1:5432`.
- **pgvector Availability:** `vector` `0.8.6` available in `pg_available_extensions`.
- **Alembic & Environment:** `backend/.venv/bin/alembic` (`alembic 1.19.1`) and `backend/alembic.ini` verified.
- **`stage_v3_mig_test` Pre-check:** Confirmed database did not exist prior to Task 8 (`0` rows).

---

## 2. Database Isolation Confirmation

- Created fresh database `stage_v3_mig_test` (`createdb -h 127.0.0.1 -p 5432 stage_v3_mig_test`).
- Confirmed empty initial state (`0` tables in `public`, only `plpgsql 1.0` extension).
- `stage_v3_test` and all SQLite databases remained completely untouched.
- `LIVE_POSTGRES_TEST_URL` and `DATABASE_URL` were passed via ephemeral shell environment variables only (no credentials written to source files, scripts, or docs).

---

## 3. Upgrade Results (`alembic upgrade head`)

- `alembic current` (initial): empty.
- `alembic upgrade head`:
  - `Running upgrade  -> 0001_enable_pgvector, Enable pgvector extension for PostgreSQL 16 vector(384) embeddings.`
  - `Running upgrade 0001_enable_pgvector -> 0002_core_schema, Create STAGE v3.0.0 core PostgreSQL application schema (32 tables).`
- `alembic current` (post-upgrade): `0002_core_schema (head)`.

---

## 4. PostgreSQL Catalog Verification Results

Queried `pg_tables`, `pg_constraint`, `pg_indexes`, and `pg_extension` on `stage_v3_mig_test`:
- **Application Tables:** `32` (`alembic_version`: `1`).
- **Foreign Keys:** `44`.
- **Check Constraints:** `19` (all single-prefixed `ck_*`, including `ck_events_canonical_matrix`, `ck_events_model`, `ck_events_ticketing_type`, `ck_events_status`, `ck_digital_passes_status`, `ck_event_outbox_status`).
- **Unique Constraints:** `11` (including `uq_digital_passes_booking_index`, `uq_digital_passes_verification_token`).
- **Primary Keys:** Preserved across all 32 tables (including `pk_processed_events (consumer_group, event_id)`).
- **Partial Unique Indexes:**
  - `idx_notifications_recipient_dedup`: `CREATE UNIQUE INDEX ... ON public.notifications USING btree (recipient_id, dedup_key) WHERE ((recipient_id IS NOT NULL) AND (dedup_key IS NOT NULL))`
  - `idx_notifications_role_dedup`: `CREATE UNIQUE INDEX ... ON public.notifications USING btree (role, dedup_key) WHERE ((recipient_id IS NULL) AND (dedup_key IS NOT NULL))`
- **pgvector Extension:** `vector | 0.8.6` enabled.

---

## 5. Downgrade Results (`alembic downgrade base`)

- Executed `alembic downgrade base` against `stage_v3_mig_test`:
  - `Running downgrade 0002_core_schema -> 0001_enable_pgvector`
  - `Running downgrade 0001_enable_pgvector -> `
- `alembic current`: empty.
- `pg_tables` in `public`: only `alembic_version` (`0` application tables remaining).
- `pg_extension`: only `plpgsql 1.0` (`vector` extension cleanly removed).

---

## 6. Re-Upgrade Results & Test Suite

- Re-ran `alembic upgrade head` -> `0002_core_schema (head)`.
- Rechecked catalog: `32` application tables, `44` foreign keys, `vector 0.8.6` enabled.
- Ran pytest against `stage_v3_mig_test`:
  ```bash
  cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/python -m pytest -v test_postgres_foundation.py test_postgres_core_schema.py
  ```
- **Result:** **`13 passed in 0.66s`** (`0` failed, `0` skipped — all 7 tests in `test_postgres_foundation.py` including `test_live_postgres_connectivity_and_pgvector`, plus all 6 tests in `test_postgres_core_schema.py`).

---

## 7. Migration Defects & Remaining Limitations

- **Migration Defects Discovered:** **None (`0`).**
- **Remaining Limitations:**
  - `stage_v3_mig_test` now holds an empty v3 core schema (no seed/ETL data yet); application routers and services still target SQLite until repository/service migration in subsequent tasks.
  - `alembic_version` table itself remains in `public` (with 0 rows) after `downgrade base`, which is standard Alembic behavior.
