# STAGE v3.0.0 — Task 20A: Identity Source Discovery and Safe User Migration Audit

## 1. Source Discovery & Search Locations

A strictly read-only search was performed across `/Users/arun/Documents/STAGE/STAGE v3.0.0`:

- **SQLite / Dump Search:**
  - `find . -maxdepth 5 \( -name "*.db" -o -name "*.sqlite" -o -name "*.sqlite3" \) -not -path "*/.venv/*" -not -path "*/node_modules/*"` -> **0 files found**.
  - `find . -maxdepth 4 \( -name "*.sql" -o -name "*backup*" -o -name "*dump*" \)` -> **0 dump/backup files found**.
  - `backend/.env*` -> Only `backend/.env.example` exists; no `.env` overriding `DATABASE_PATH`.
- **Configuration Inspection:**
  - `backend/app/config.py` defaults `database_path` to `backend/stage.db`.
  - `backend/app/database.py` blocks test fallback to `backend/stage.db`.
  - `backend/app/main.py` calls `seed_database()` (`backend/app/services/seed_data.py`) on legacy startup.
- **PostgreSQL Target State (Read-Only):**
  - `stage_v3_mig_test`: `users = 0`, `user_sessions = 0` (Alembic schema present).
  - `stage_v3_test`: `users = 0` (Alembic schema present).
  - `stage_v3`: `users` table does not exist.

### Discovery Finding

1. **No populated SQLite `stage.db` exists inside `/Users/arun/Documents/STAGE/STAGE v3.0.0`.** Any historical runtime `stage.db` containing ad-hoc registered users is outside this workspace and was **not** accessed per strict workspace isolation rules.
2. **Authoritative In-Workspace Source for the 5 Original Demo Accounts:** `backend/app/services/seed_data.py` (`seed_database()`, lines 14–24) and `backend/app/routers/auth.py` (`ROLE_TO_DEMO_USER`, lines 19–23) define the exact five original STAGE demo accounts.

## 2. Source Verification (`backend/app/services/seed_data.py`)

| User ID | Name | Email | Role | Hash Algorithm |
| :--- | :--- | :--- | :--- | :--- |
| `usr-aarav` | `Aarav Mehta` | `aarav@stage.live` | `performer` | `bcrypt` (`$2b$`, rounds=12) |
| `usr-heritage` | `Priya Sanghavi` | `priya@heritagestages.live` | `provider` | `bcrypt` (`$2b$`, rounds=12) |
| `usr-rhea` | `Rhea Sen` | `rhea.sen@example.com` | `audience` | `bcrypt` (`$2b$`, rounds=12) |
| `usr-delta` | `Delta Melody Foundation` | `organizer@deltamelody.org` | `organiser` | `bcrypt` (`$2b$`, rounds=12) |
| `usr-admin` | `STAGE Admin & Demo Lead` | `admin@stage.live` | `admin` | `bcrypt` (`$2b$`, rounds=12) |

- **Total Authoritative Demo Users:** `5` (`1` performer, `1` provider, `1` audience, `1` organiser, `1` admin).
- **Password Hash Compatibility:** PostgreSQL `PostgresAuthService` (`verify_password`) natively supports both `bcrypt` (`$2a$`, `$2b$`, `$2y$`) and legacy salted SHA-256 hashes.
- **Related Foreign-Key Dependencies in `seed_data.py`:**
  - `performer_profiles.user_id` -> `usr-aarav` (`perf-mehta`)
  - `user_settings.user_id` -> default settings row per migrated user (initialized on demand or during migration)
  - `stage_venues.provider_id` -> `usr-heritage`
  - `causes.organizer_id` -> `usr-delta`
  - `events.performer_id`, `events.organiser_id` -> `usr-aarav`, `usr-delta`
  - `user_sessions` -> **Must NOT be migrated** (users authenticate fresh to receive SHA-256-hashed opaque PostgreSQL sessions).

## 3. SQLite-to-PostgreSQL Identity Migration Design

- **Target Table:** `public.users` (`id`, `name`, `email`, `role`, `password_hash`, `avatar_url`, `bio`, `created_at`).
- **Preservation Guarantees:**
  - Preserve exact `id`, `name`, `email`, `role`, `avatar_url`, `bio`.
  - If migrating from an external SQLite `stage.db` (if authorized/provided), copy `password_hash` verbatim without rehashing. If seeding the 5 demo accounts from `seed_data.py`, use `hash_password(...)` (`bcrypt`) so no passwords are exposed.
  - Do **not** migrate `user_sessions` or legacy session tokens.
- **Idempotency & Conflict Handling:**
  - Use `INSERT INTO users (...) VALUES (...) ON CONFLICT (id) DO NOTHING` (and check `email` uniqueness before insert so existing PostgreSQL users are never overwritten).
  - Run all inserts inside a single PostgreSQL transaction.
- **Rollback Procedure:**
  - Wrap the migration in a single `AsyncSession` transaction; any error triggers `ROLLBACK`.
  - Post-commit rollback (if ever needed): delete only the specific `id`s inserted by the migration batch (never `TRUNCATE` or `DROP`).

## 4. Execution Authorization Gate (Migration Preview)

- **Source:** `backend/app/services/seed_data.py` (5 demo accounts) — *or* an external `stage.db` if explicitly provided/authorized by the user.
- **Source User Count:** `5` (demo accounts).
- **Destination Database:** `stage_v3_mig_test` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test`).
- **Destination User Count (Current):** `0`.
- **Users Requiring Migration:** `usr-aarav` (`performer`), `usr-heritage` (`provider`), `usr-rhea` (`audience`), `usr-delta` (`organiser`), `usr-admin` (`admin`).
- **Foreign-Key Dependencies:** `user_settings` (optional defaults), `performer_profiles`, `stage_venues`, `causes`, `events`.
- **Conflict Handling:** `ON CONFLICT DO NOTHING` — existing users are never overwritten.
- **Session Migration:** None (legacy sessions excluded).

## 5. Final Verdict

**SOURCE FOUND — MIGRATION DESIGN READY**

- The 5 original demo accounts are authoritatively defined in `backend/app/services/seed_data.py` (`backend/app/routers/auth.py` `ROLE_TO_DEMO_USER`), and the idempotent PostgreSQL migration plan is ready for `stage_v3_mig_test`.
- **No SQLite `.db` file exists inside `STAGE v3.0.0`.** If an older workspace `stage.db` containing additional non-demo registered users also needs to be migrated, explicit user authorization and path confirmation are required before reading it or writing to PostgreSQL.
- **Awaiting explicit user approval before executing any migration.**
