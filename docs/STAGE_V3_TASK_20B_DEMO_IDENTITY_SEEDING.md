# STAGE v3.0.0 — Task 20B: Demo Identity Seeding & Profile Initialization

## 1. Pre-Write Schema Inspection (`stage_v3_mig_test`)

Before writing any rows to `stage_v3_mig_test`, `users`, `performer_profiles`, and `user_settings` were inspected via `information_schema.columns` and `pg_constraint`:

- **`public.users` (`ROW COUNT: 0`):**
  - Columns: `id` (`text`, PK), `name` (`text`, NOT NULL), `email` (`text`, NOT NULL, `uq_users_email`), `role` (`text`, NOT NULL, `ck_users_role`), `password_hash` (`text`, nullable), `avatar_url` (`text`, nullable), `bio` (`text`, nullable), `created_at` (`timestamptz`, NOT NULL).
  - **Missing column:** **`username` does NOT exist** on `public.users`.
  - **Schema/API mismatch:** `UserRecord` (`backend/app/repositories/users.py`) and `UserResponse` (`backend/app/schemas/user.py`) also do not have a `username` field.
- **`public.performer_profiles` (`ROW COUNT: 0`):**
  - Columns: `id`, `user_id` (FK -> `users.id`), `name`, `handle` (`UNIQUE`), `avatar_url`, `bio`, `art_form`, `sub_genre`, `verified`, `created_at`.
  - `performer_profiles` only applies to performers and stores `handle` (e.g. `@mehta.dubois`), not a platform-wide `users.username`.
- **`public.user_settings` (`ROW COUNT: 0`):**
  - Stores theme, layout density, notification preferences, AI preferences, and calendar sync settings keyed by `user_id`.
- **Avatar Storage:**
  - `users.avatar_url` and `performer_profiles.avatar_url` already exist (`text`, nullable) and do not require a schema migration.

## 2. Exact Blocker

Per Task 20B Section 4:
> *"If the username or avatar fields require a schema migration, stop and report the exact blocker before modifying the schema."*

**Blocker:**
- Task 20B requires assigning and verifying unique `username` values (`aarav`, `priya`, `rhea.sen`, `delta.melody`, `admin`) across all five demo accounts (`performer`, `provider`, `audience`, `organiser`, `admin`), enforcing username uniqueness, and asserting that `username` matches the mapping on `/api/v3/auth/me` and database rows.
- `public.users` in `stage_v3_mig_test` has **no `username` column** and **no unique constraint on `username`**.
- Implementing `username` requires:
  1. An Alembic migration adding `username text` (with a unique index/constraint, e.g., `uq_users_username`) to `public.users`.
  2. Updating `UserRepository` (`users.py`), `UserRecord`, `UserAuthRecord`, `UserResponse`, and `_to_user_response` (`v3_auth.py`) to read/write/return `username`.

## 3. Database State

- **No writes were performed on `stage_v3_mig_test`.**
- `users`: `0` rows
- `performer_profiles`: `0` rows
- `user_settings`: `0` rows
- No Alembic files, backend code, or frontend assets were modified.

## 4. Final Verdict

**FAIL** (Blocked on required schema migration: `public.users` has no `username` column. Stopped before modifying the schema or writing to `stage_v3_mig_test`.)
