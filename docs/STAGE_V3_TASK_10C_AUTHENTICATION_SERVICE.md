# STAGE v3.0.0 — Task 10C: PostgreSQL Authentication Service Integration

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Target Isolated Database:** `stage_v3_mig_test` (`127.0.0.1:5432`, revision `0003_identity_sessions`)

---

## 1. Architecture Before & After

- **Before (Legacy SQLite):** `backend/app/services/auth.py` and `routers/{auth,users}.py` stored plaintext `stg_tok_...` tokens in SQLite `user_sessions`, allowed `X-STAGE-Role` header bypasses and hardcoded `ADMIN_DEV_SECRET`, and coupled registration with SQLite `performer_profiles` writes.
- **After (PostgreSQL v3 Identity Path):**
  - `backend/app/repositories/users.py`: Added `update_password_hash(user_id, password_hash)` (no independent commit, never returns hashes).
  - `backend/app/services/pg_auth.py`: `PostgresAuthService`, `get_pg_db_required`, `get_pg_auth_service`, `get_pg_current_user`, `require_pg_role`.
  - `backend/app/routers/v3_auth.py`: Exposes `/api/v3/auth/{register,login,me,logout}` and `/api/v3/users/me/{profile,change-password}` wired into `backend/app/main.py` using existing `AuthResponse`, `LoginRequest`, `RegisterRequest`, `UpdateProfileRequest`, `ChangePasswordRequest`, and `UserResponse` schemas.

---

## 2. Authentication Flow, Token Lifecycle & Security Changes

- **Registration (`/api/v3/auth/register`):**
  - Rejects `role == "admin"` self-registration with `HTTP 403` (privilege escalation prevention).
  - Normalizes email (`strip().lower()`), rejects duplicates (`HTTP 400`), hashes password with `bcrypt` (`rounds=12`), persists user in PostgreSQL, and issues a 14-day opaque `stg_tok_<urlsafe(32)>` token.
- **Login (`/api/v3/auth/login`):**
  - Looks up `UserAuthRecord` via `UserRepository.get_auth_by_email()`, verifies password (`bcrypt` or legacy salted SHA-256 `"stage_live_platform_salt_2026"`), issues `stg_tok_...`, and stores **only** `sha256(token)` in `user_sessions.token_hash` with `user_sessions.token = NULL`.
- **Session Validation (`get_pg_current_user` / `require_pg_role`):**
  - Strictly requires `Authorization: Bearer <token>`.
  - **Eliminated:** `X-STAGE-Role` header bypass, `ADMIN_DEV_SECRET`, hardcoded fallback secrets, and SQLite fallback (fails closed with `HTTP 503` if PostgreSQL is unavailable).
  - Enforces `revoked_at IS NULL AND expires_at > NOW()`, updates `last_used_at`, and derives `role` strictly from server-side records.
- **Logout & Password Change:**
  - `/api/v3/auth/logout` revokes the active session (`revoked_reason = "logout"`).
  - `/api/v3/users/me/change-password` verifies `current_password`, updates `password_hash` via `update_password_hash()`, and revokes **all** active sessions for the user (`revoked_reason = "password_change"`).
- **Profile Update (`/api/v3/users/me/profile`):**
  - Ownership derived strictly from `current_user.id`; only `name`, `bio`, and `avatar_url` may be updated.

---

## 3. Remaining SQLite Dependencies & Limitations

- Legacy routes (`/api/auth/*`, `/api/users/*`, `/api/ai/*`, and all non-identity domain routers) remain on SQLite (`app.database.get_db()`) until their dedicated cutover tasks.
- `/api/v3/auth/register` does not auto-create a SQLite `performer_profiles` row (no dual writes across PostgreSQL and SQLite).
- Frontend (`command/page.tsx`, `api.ts`) and `/api/ai/*` auth remediation remain deferred to their dedicated security task.

---

## 4. Test Results (`stage_v3_mig_test`)

Command executed in `backend/`:
```bash
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" .venv/bin/python -m pytest -v test_postgres_auth_service.py test_postgres_identity_repositories.py test_postgres_identity_sessions_schema.py test_postgres_repository_foundation.py test_postgres_foundation.py test_postgres_core_schema.py
```

Result: **`28 passed in 5.66s`** (`0` failed, `0` skipped)
- `test_postgres_auth_service.py` (**3 test functions covering all Task 10C scenarios**):
  - `test_pg_unavailable_fails_closed_without_sqlite_fallback` — **PASSED** (`503` when PG unavailable)
  - `test_role_header_spoofing_rejected_401` — **PASSED** (`X-STAGE-Role` + `ADMIN_DEV_SECRET` rejected `401`)
  - `test_live_pg_auth_end_to_end_and_security` — **PASSED** (admin self-reg `403`, register + duplicate `400`, SHA-256 `token_hash` & `token=NULL` & 14-day TTL, `/me` + role enforcement `403`, profile ownership update, wrong/bcrypt login, logout & subsequent `401`, password change + all-session revocation, legacy SHA-256 login compatibility, expired session `401`, `update_password_hash` rollback, and clean teardown).
- `test_postgres_identity_repositories.py`: **3 passed**
- `test_postgres_identity_sessions_schema.py`: **3 passed**
- `test_postgres_repository_foundation.py`: **6 passed**
- `test_postgres_foundation.py`: **7 passed**
- `test_postgres_core_schema.py`: **6 passed**
