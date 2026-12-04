# STAGE v3.0.0 — Task 13C4: PostgreSQL CacheMetadataRepository Report

**Status:** Completed (Repository & Tests Only; SQLite Remains Active Runtime, Redis Unchanged)  
**Target Schema:** `platform_cache_metadata` (`20261203_0002_core_application_schema.py`)

---

## 1. Implemented Methods & Data Model

### [`backend/app/repositories/cache_metadata.py`](../backend/app/repositories/cache_metadata.py)
- **Typed Model:** `CacheMetadataRecord` (`namespace: str`, `generation: int`, `updated_at: datetime`).
- **`CacheMetadataRepository(BaseAsyncRepository)`:**
  - `get_metadata(namespace="venues") -> CacheMetadataRecord | None` — Pure `SELECT` lookup by `namespace` (returns `None` if absent).
  - `ensure_initialized(namespace="venues", initial_generation=1) -> CacheMetadataRecord` — Conflict-safe initialization using `INSERT ... ON CONFLICT (namespace) DO NOTHING` followed by `get_metadata`.
  - `get_generation(namespace="venues") -> int` — Performs a non-blocking `get_metadata` `SELECT` first; only calls `ensure_initialized(..., initial_generation=1)` if absent.
  - `increment_generation(namespace="venues") -> CacheMetadataRecord` — Single-statement atomic upsert:
    ```sql
    INSERT INTO platform_cache_metadata (namespace, generation, updated_at)
    VALUES (:namespace, 2, NOW())
    ON CONFLICT (namespace) DO UPDATE
    SET generation = platform_cache_metadata.generation + 1,
        updated_at = NOW()
    RETURNING namespace, generation, updated_at
    ```
  - `list_metadata(limit=100) -> list[CacheMetadataRecord]` — Lists namespaces ordered by `namespace ASC`.

Exported `CacheMetadataRecord` and `CacheMetadataRepository` from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py).

---

## 2. Atomic Generation, Concurrency, Transaction Ownership & Redis Consistency

- **Atomic Generation & No Lost Updates:** `increment_generation` uses PostgreSQL `INSERT ... ON CONFLICT (namespace) DO UPDATE SET generation = platform_cache_metadata.generation + 1`, serializing concurrent row updates at the database engine level so 10 concurrent writers on an initialized namespace (`1`) reliably produce generations `2..11` without lost updates.
- **Compatibility with Venue Semantics:** Matches `venue_cache.py`: `get_generation` initializes absent namespaces to `1`, and the first `increment_generation` on an absent namespace initializes directly to `2`.
- **Transaction Ownership:** None of the methods call `session.commit()` or `session.rollback()`. A rolled-back venue mutation transaction also rolls back the generation increment.
- **Redis Consistency Implications:** PostgreSQL is the authoritative store for generation metadata; Redis remains a read-through cache only. Post-commit Redis invalidation/version propagation (`invalidate_venue_cache()`) is NOT wired yet and must execute only after the PostgreSQL transaction commits.

---

## 3. Previous Test Failures & Root Causes

1. **Sandboxed `PermissionError` (18 failed, 27 passed):** Running `pytest` inside the restricted sandbox blocked TCP connections to `127.0.0.1:5432` (`PermissionError: [Errno 1] Operation not permitted`). Re-running outside the sandbox (`BypassSandbox: true`) resolved connectivity to `stage_v3_mig_test`.
2. **Uncommitted-Writer Lock Wait (`task-631` hang):** Initially, `get_generation()` always executed `INSERT ... ON CONFLICT (namespace) DO NOTHING` before `SELECT`. When `writer_session` held an uncommitted `ON CONFLICT DO UPDATE` row lock on `ns_a` in `test_live_rollback_caller_commit_visibility_and_namespace_isolation`, a concurrent `reader_session.get_generation()` blocked waiting for the speculative `INSERT` lock. Updating `get_generation()` to run `get_metadata()` (`SELECT`) first and only call `ensure_initialized()` when absent eliminated unnecessary write-lock contention on existing namespaces and restored non-blocking MVCC reads.

---

## 4. Final Verification Results

### Focused `CacheMetadataRepository` suite
```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v test_postgres_cache_metadata_repository.py
```
- **Result:** `5 passed in 0.70s`

### Consolidated PostgreSQL repository suite
```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
  .venv/bin/python -m pytest -v \
  test_postgres_cache_metadata_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_kafka_consumer_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_foundation.py \
  test_postgres_core_schema.py
```
- **Result:** `45 passed in 1.80s` (0 failed, 0 skipped).
- **Limitations:** Repository-only; runtime venue routes (`app/routers/venues.py`), `app/services/venue_cache.py`, Redis key formats/TTLs, and SQLite `platform_cache_metadata` remain active and untouched.
