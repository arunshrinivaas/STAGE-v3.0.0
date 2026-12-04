# STAGE v3.0.0 — Task 10B: PostgreSQL Identity Repositories

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Target Isolated Database:** `stage_v3_mig_test` (`127.0.0.1:5432`, revision `0003_identity_sessions`)

---

## 1. Repository Interfaces & Typed Models

### 1.1 Exceptions (`backend/app/repositories/exceptions.py`)
- Added `DuplicateEntityError(RepositoryError)` (unique constraint violations, preserving original `IntegrityError` via `__cause__`).
- Added `RepositoryIntegrityError(RepositoryError)` (FK/check constraint violations, preserving original `IntegrityError` via `__cause__`).

### 1.2 User Repository (`backend/app/repositories/users.py`)
- **Typed Models:**
  - `UserRecord`: `id`, `name`, `email`, `role`, `avatar_url`, `bio`, `created_at` (excludes `password_hash`).
  - `UserAuthRecord(UserRecord)`: adds `password_hash: Optional[str]` strictly for `get_auth_by_email()`.
- **Methods on `UserRepository(BaseAsyncRepository)`:**
  - `get_by_id(user_id: str) -> Optional[UserRecord]`
  - `get_by_email(email: str) -> Optional[UserRecord]` (case-insensitive via `normalize_email()` + `LOWER(email)`)
  - `get_auth_by_email(email: str) -> Optional[UserAuthRecord]`
  - `exists_by_email(email: str) -> bool`
  - `create(*, user_id, name, email, role, password_hash=None, avatar_url=None, bio=None) -> UserRecord`
  - `update_profile(user_id, *, name=None, bio=None, avatar_url=None) -> Optional[UserRecord]` (restricted to permitted profile fields)

### 1.3 User Session Repository (`backend/app/repositories/user_sessions.py`)
- **Typed Model:** `UserSessionRecord`: `id`, `user_id`, `token_hash`, `role`, `created_at`, `expires_at`, `last_used_at`, `revoked_at`, `revoked_reason` (excludes legacy `token` column).
- **Methods on `UserSessionRepository(BaseAsyncRepository)`:**
  - `create_session(*, session_id, user_id, token_hash, role, expires_at) -> UserSessionRecord` (always inserts `token = NULL`)
  - `get_by_id(session_id: str) -> Optional[UserSessionRecord]`
  - `get_by_token_hash(token_hash: str, *, active_only: bool = True) -> Optional[UserSessionRecord]` (enforces `revoked_at IS NULL AND expires_at > NOW()` when `active_only=True`)
  - `update_last_used(session_id: str, timestamp: Optional[datetime] = None) -> Optional[UserSessionRecord]`
  - `revoke_session(session_id: str, reason: Optional[str] = None) -> Optional[UserSessionRecord]`
  - `revoke_all_for_user(user_id: str, reason: Optional[str] = None) -> int`
  - `get_active_sessions_for_user(user_id: str) -> List[UserSessionRecord]`

---

## 2. Schema Mapping, Transaction Ownership & Security Guarantees

- **Schema Mapping:** Directly targets PostgreSQL `users` (`0002_core_schema`) and `user_sessions` (`0003_identity_sessions`).
- **Transaction Ownership:** Neither repository creates an engine/session or calls `commit()` / `rollback()`. Transaction boundaries belong exclusively to `app.postgres.get_async_db()` or explicit service `async with factory() as session:`.
- **Security Guarantees:**
  - No plaintext bearer tokens are written (`user_sessions.token` is always `NULL` on insert).
  - No password hashing or token generation occurs inside repositories.
  - `UserRecord` never exposes `password_hash`; `UserSessionRecord` never exposes `token`.
  - All queries are parameterized (`sqlalchemy.text` with bound `:param` dicts).

---

## 3. Test Results (`stage_v3_mig_test`)

Command executed in `backend/`:
```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/python -m pytest -v test_postgres_identity_repositories.py test_postgres_identity_sessions_schema.py test_postgres_repository_foundation.py test_postgres_foundation.py test_postgres_core_schema.py
```

Result: **`25 passed in 1.18s`** (`0` failed, `0` skipped)
- `test_postgres_identity_repositories.py`: **3 passed** (unit exception propagation & no-commit, `DuplicateEntityError` cause preservation, and full live lifecycle on `stage_v3_mig_test`: user CRUD, normalized email lookup, duplicate identity rejection, profile update, rollback isolation, session creation with `token=NULL`, `token_hash` lookup, expired/revoked rejection, `last_used_at`, single & bulk revocation, FK integrity, and clean teardown).
- `test_postgres_identity_sessions_schema.py`: **3 passed**
- `test_postgres_repository_foundation.py`: **6 passed**
- `test_postgres_foundation.py`: **7 passed**
- `test_postgres_core_schema.py`: **6 passed**

---

## 4. Remaining Limitations

- Persistence-only: `backend/app/services/auth.py`, `backend/app/routers/auth.py`, `backend/app/routers/users.py`, and frontend remain on SQLite until the controlled identity service integration task.
- `UserRepository` does not yet include `update_password_hash` (can be added cleanly when `POST /api/users/me/change-password` is migrated).
