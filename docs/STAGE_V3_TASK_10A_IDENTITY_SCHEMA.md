# STAGE v3.0.0 — Task 10A: PostgreSQL Identity Session Schema

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Target Isolated Database:** `stage_v3_mig_test` (`127.0.0.1:5432`)

---

## 1. Phase 1 Reinspect Summary

- Inspected `0002_core_application_schema.py`, `backend/app/repositories/`, `backend/app/postgres.py`, `backend/app/services/auth.py`, and `backend/app/routers/auth.py`.
- Confirmed `user_sessions` in `0002_core_schema` had `(token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, role TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL)`.
- Confirmed `auth.py` uses opaque `stg_tok_...` bearer tokens with 14-day expiry and stores `session_role` (`role` snapshot), and `stage_v3_mig_test` was at `0002_core_schema (head)` with `0` rows in `users` and `user_sessions`.

---

## 2. Migration `0003_identity_sessions` Schema

**File:** `backend/alembic/versions/20261203_0003_identity_sessions.py`  
**Revision:** `0003_identity_sessions` (`down_revision = "0002_core_schema"`)

### Additive Changes to `public.user_sessions`
| Column / Object | Type / Definition | Purpose |
| :--- | :--- | :--- |
| `id` | `TEXT NOT NULL` (`pk_user_sessions` PRIMARY KEY) | Stable session identifier (replaces plaintext `token` as PK). |
| `token` | `TEXT NULL` (altered from `NOT NULL`) | Legacy column preserved (not dropped/renamed); `NULL` for new v3 sessions so no plaintext bearer token is stored. |
| `token_hash` | `TEXT NOT NULL` (`uq_user_sessions_token_hash` UNIQUE) | SHA-256 hex digest of the opaque `stg_tok_...` bearer token. |
| `user_id` | `TEXT NOT NULL` (`fk_user_sessions_user_id_users` -> `users(id) ON DELETE CASCADE`) | Preserved user FK & cascade behavior. |
| `role` | `TEXT NOT NULL` | Preserved role snapshot matching `auth.py` `session_role` semantics. |
| `created_at` | `TIMESTAMPTZ NOT NULL DEFAULT now()` | Preserved creation timestamp. |
| `expires_at` | `TIMESTAMPTZ NOT NULL` | Preserved 14-day session expiry timestamp. |
| `last_used_at` | `TIMESTAMPTZ NULL` | Optional last-authenticated timestamp. |
| `revoked_at` | `TIMESTAMPTZ NULL` | Explicit session revocation timestamp. |
| `revoked_reason` | `TEXT NULL` | Optional revocation audit reason (e.g. `logout`, `password_change`, `admin_revoke`). |
| `idx_user_sessions_user_active` | `INDEX (user_id, revoked_at, expires_at)` | Fast active-session lookup & per-user revocation. |
| `idx_user_sessions_expires_at` | `INDEX (expires_at)` | Expiry filtering & cleanup. |

- No `refresh_sessions` table was created.
- `downgrade()` drops the new indexes/unique constraint, backfills `token = token_hash WHERE token IS NULL`, restores `token NOT NULL` + `PRIMARY KEY (token)`, and drops the 5 added columns.

---

## 3. Tests & Live Verification Results (`stage_v3_mig_test`)

1. **Upgrade:** `alembic upgrade head` -> `0003_identity_sessions (head)`.
2. **Catalog Inspection (`\d user_sessions`):** Confirmed all 10 columns, `pk_user_sessions (id)`, `uq_user_sessions_token_hash`, `idx_sessions_user_id`, `idx_user_sessions_user_active`, `idx_user_sessions_expires_at`, and `fk_user_sessions_user_id_users (ON DELETE CASCADE)`.
3. **Pytest (`test_postgres_identity_sessions_schema.py`):**
   ```bash
   LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/python -m pytest -v test_postgres_identity_sessions_schema.py
   ```
   Result: **`3 passed in 0.45s`**:
   - `test_alembic_revision_chain_includes_0003` — **PASSED**
   - `test_0003_offline_upgrade_and_downgrade_sql` — **PASSED**
   - `test_live_0003_catalog_uniqueness_and_fk_cascade` — **PASSED** (verified `token_hash` uniqueness `IntegrityError`, `token=NULL` insertion, `ON DELETE CASCADE`, and cleaned up synthetic rows).
4. **Downgrade & Re-Upgrade:**
   - `alembic downgrade 0002_core_schema` -> `\d user_sessions` confirmed exact restoration of `0002` schema (`5` columns, `pk_user_sessions (token)`).
   - `alembic upgrade head` -> `0003_identity_sessions (head)`, `users = 0`, `user_sessions = 0`.

---

## 4. Limitations & Next Steps

- Auth service (`backend/app/services/auth.py`), routers (`auth.py`, `users.py`), and SQLite remain untouched in Task 10A.
- Next step (when authorized): implement PostgreSQL `UserRepository` and `SessionRepository` using `user_sessions(id, user_id, token_hash, ...)` and cut over opaque-token authentication.
