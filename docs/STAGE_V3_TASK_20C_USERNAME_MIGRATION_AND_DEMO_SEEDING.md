# STAGE v3.0.0 — Task 20C: Username Migration & Demo Identity Seeding

## 1. Migration Revision & Database Verification

- **Verified Target Database:** Programmatically asserted `DATABASE_URL` path and PostgreSQL `SELECT current_database()` == `stage_v3_mig_test` prior to running Alembic and seeding.
- **Alembic Revision Applied:** `0003_identity_sessions` -> `0004_users_username` (`backend/alembic/versions/20261203_0004_users_username.py`).
- **Schema Changes:**
  - Added nullable `username` (`TEXT`) column to `public.users`.
  - Verified zero existing case-insensitive collisions prior to index creation.
  - Created partial case-insensitive unique index `uq_users_username_ci` on `LOWER(username) WHERE username IS NOT NULL`.
  - Reversible `downgrade()` drops `uq_users_username_ci` and `users.username`.

## 2. Backend Integration Changes

| File | Change |
| :--- | :--- |
| `backend/alembic/versions/20261203_0004_users_username.py` | Additive Alembic migration adding `users.username` + `uq_users_username_ci` |
| `backend/app/repositories/users.py` | Added `username` to `UserRecord`, `_PUBLIC_COLS`, `_AUTH_COLS`, `normalize_username`, `get_by_username`, `exists_by_username`, `create`, and `update_profile` (translating unique violations to `DuplicateEntityError`) |
| `backend/app/schemas/user.py` | Added `username: Optional[str] = None` to `UserResponse` |
| `backend/app/services/pg_auth.py` | Included `username=auth_user.username` in `PostgresAuthService.login_user` |
| `backend/app/routers/v3_auth.py` | Included `username=user.username` in `_to_user_response` (`/api/v3/auth/login`, `/register`, `/me`, `/users/me/profile`) |
| `backend/test_postgres_demo_identity_seeding.py` | Acceptance test suite for all 5 demo accounts, avatars, auth/logout/revocation, and username uniqueness |

## 3. Seeded Demo Accounts & Local Avatar Assets (`stage_v3_mig_test`)

Seeded idempotently in a single transaction using the original demo password from `backend/app/services/seed_data.py` (`bcrypt` hash) and initialized `user_settings` defaults:

| User ID | Email | Username | Display Name | Role | Avatar Asset Path |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `usr-aarav` | `aarav@stage.live` | `aarav` | `Aarav Mehta` | `performer` | `/avatars/aarav.svg` |
| `usr-heritage` | `priya@heritagestages.live` | `priya` | `Priya Sanghavi` | `provider` | `/avatars/priya.svg` |
| `usr-rhea` | `rhea.sen@example.com` | `rhea.sen` | `Rhea Sen` | `audience` | `/avatars/rhea.svg` |
| `usr-delta` | `organizer@deltamelody.org` | `delta.melody` | `Delta Melody Foundation` | `organiser` | `/avatars/delta-melody.svg` |
| `usr-admin` | `admin@stage.live` | `admin` | `STAGE Admin` | `admin` | `/avatars/stage-admin.svg` |

Local static SVG assets created in `frontend/public/avatars/` (consistent `128x128` square illustrated portraits and brand emblems, zero external dependencies).

## 4. Exact Test Commands & Results

Executed against `stage_v3_mig_test` (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`):

1. `pytest backend/test_postgres_demo_identity_seeding.py -v -W ignore --tb=short`
   - **Result:** `1 passed in 8.43s`
   - Verified all 5 accounts: user existence, ID/email/username/role/display name, local avatar SVG file existence, original password login (`200`), wrong password rejection (`401`), `/api/v3/auth/me` identity, logout revocation, revoked token rejection (`401`), fresh re-login (`200`), case-insensitive username uniqueness (`DuplicateEntityError`), and backward-compatible `username=None` user creation.
2. Regression suite (`test_postgres_demo_identity_seeding.py`, `test_postgres_auth_service.py`, `test_postgres_identity_repositories.py`, `test_postgres_discovery_api.py`, `test_postgres_venue_management_api.py`, `test_postgres_cause_management_api.py`, `test_postgres_event_management_api.py`, `test_postgres_talent_runtime_api.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`):
   - **Result:** `22 passed in 27.87s`

## 5. Limitations & Notes

- Only `stage_v3_mig_test` was migrated and seeded; production/other databases were untouched.
- No legacy SQLite databases or session tokens were modified or migrated.

**Final Verdict:** **PASS**
