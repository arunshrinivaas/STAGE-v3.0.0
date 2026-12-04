# STAGE v3.0.0 — Task 6: PostgreSQL Migration Finalization

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)

---

## 1. Files Modified

- `backend/alembic/versions/20261203_0002_core_application_schema.py` — Removed redundant `ck_<table>_` prefixes from all 19 `sa.CheckConstraint(..., name=...)` definitions so `PostgresBase.metadata` naming convention (`ck_%(table_name)s_%(constraint_name)s`) emits a single consistent `ck_` prefix.
- `backend/test_postgres_core_schema.py` — Added `test_single_consistent_constraint_naming_and_full_downgrade_sql` verifying zero duplicated constraint prefixes (`ck_..._ck_`, `uq_..._uq_`, `fk_..._fk_`), all 19 single-prefix check constraint names, and full `0002_core_schema -> base` downgrade SQL.

*(Note: `backend/app/pgvector_foundation.py` did not require modification; keeping `POSTGRES_NAMING_CONVENTION` intact and passing logical constraint names in `0002` resolved the double prefix cleanly.)*

---

## 2. Constraint Naming Correction

All 19 `CheckConstraint`s in `0002_core_schema` now emit single-prefixed names in PostgreSQL DDL:
- `ck_users_role`, `ck_stage_venues_status`, `ck_performance_requests_status`, `ck_causes_status`, `ck_cause_change_history_type`
- `ck_events_status`, `ck_events_model`, `ck_events_ticketing_type`, `ck_events_canonical_matrix`
- `ck_performer_talent_applications_status`, `ck_municipal_intimation_documents_status`
- `ck_digital_passes_status`, `ck_pass_checkins_action`
- `ck_financial_settlements_status`, `ck_settlement_ledger_entry_type`, `ck_settlement_ledger_account`
- `ck_event_outbox_status`, `ck_user_reminders_category`, `ck_user_reminders_status`

All check expressions, `UNIQUE` constraints (`uq_*`), and `FOREIGN KEY` constraints (`fk_*`) were preserved unchanged.

---

## 3. Upgrade and Downgrade SQL Validation

Executed via `backend/.venv/bin/alembic -c alembic.ini` in offline `--sql` mode (no live PostgreSQL server accessed):
- **`upgrade head --sql`:** Emits `CREATE EXTENSION IF NOT EXISTS vector;` (`0001_enable_pgvector`), `33` `CREATE TABLE` statements (`32` application tables + `alembic_version`), and `44` `FOREIGN KEY` constraints.
- **`downgrade 0002_core_schema:base --sql`:** Emits `32` `DROP TABLE` statements in strict reverse foreign-key dependency order (`0` FK drop-order violations) followed by `DROP EXTENSION IF EXISTS vector;`.
- **`alembic history --verbose`:** Confirmed linear chain `base -> 0001_enable_pgvector -> 0002_core_schema (head)`.

---

## 4. Test Results

Command executed in `backend/`:
```bash
.venv/bin/python -m pytest -v test_postgres_core_schema.py test_postgres_foundation.py
```

Result: **`12 passed, 1 skipped in 0.82s`**
- `test_postgres_core_schema.py` (**6 passed**):
  - `test_alembic_revision_chain_0001_to_0002`
  - `test_all_32_tables_created_and_dropped_reversibly`
  - `test_monetary_columns_use_exact_numeric_14_2`
  - `test_event_discriminator_canonical_matrix_and_identity_columns`
  - `test_outbox_passes_ucg_and_notification_constraints`
  - `test_single_consistent_constraint_naming_and_full_downgrade_sql`
- `test_postgres_foundation.py` (**6 passed, 1 skipped**):
  - 6 offline/asyncpg-driver tests passed; `test_live_postgres_connectivity_and_pgvector` skipped (`LIVE_POSTGRES_TEST_URL` unset).

---

## 5. Remaining Risks

1. **Live PostgreSQL 16 Execution Untested:** Offline SQL generation is verified, but actual execution against a running PostgreSQL 16 + `pgvector` instance has not yet been performed (deferred to live DB setup/execution).
2. **Legacy SQLite ETL Null Coalescing:** Tightened `NOT NULL` defaults in `0002_core_schema` require `COALESCE(col, default)` when migrating any legacy `stage.db` rows.

---

## 6. Final `git status --short`

```text
 M backend/app/config.py
 M backend/app/main.py
 M backend/requirements.txt
?? backend/alembic.ini
?? backend/alembic/
?? backend/app/pgvector_foundation.py
?? backend/app/postgres.py
?? backend/test_postgres_core_schema.py
?? backend/test_postgres_foundation.py
?? docs/STAGE_V3_MILESTONE_0_BASELINE_AUDIT.md
?? docs/STAGE_V3_MILESTONE_1_ARCHITECTURE_BLUEPRINT.md
?? docs/STAGE_V3_TASK_1_POSTGRESQL_READINESS.md
?? docs/STAGE_V3_TASK_2_POSTGRESQL_FOUNDATION.md
?? docs/STAGE_V3_TASK_3_POSTGRESQL_VERIFICATION.md
?? docs/STAGE_V3_TASK_4_ENVIRONMENT_SETUP.md
?? docs/STAGE_V3_TASK_5_1_SCHEMA_PARITY_AUDIT.md
?? docs/STAGE_V3_TASK_5_POSTGRESQL_CORE_SCHEMA.md
?? docs/STAGE_V3_TASK_6_MIGRATION_FINALIZATION.md
```
