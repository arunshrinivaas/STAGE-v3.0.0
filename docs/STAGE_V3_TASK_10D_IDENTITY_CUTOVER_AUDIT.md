# STAGE v3.0.0 — Task 10D: Identity Cutover Readiness Audit

**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Baseline Commit:** `3a20f100ca7db64dd3edca47cf00819b50e14d25` (`3a20f10`)  
**Mode:** Strictly read-only audit (no source modifications, no database changes, no data migration).

---

## 1. SQLite-to-PostgreSQL Field Mapping

### 1.1 `users`
| SQLite (`backend/app/database.py:75-84`) | PostgreSQL (`0002_core_schema`) | Notes / Transformation |
| :--- | :--- | :--- |
| `id TEXT PRIMARY KEY` | `id TEXT PRIMARY KEY` | Preserve exact IDs (`usr-aarav`, `usr-...`). |
| `name TEXT NOT NULL` | `name TEXT NOT NULL` | `strip()` on write. |
| `email TEXT UNIQUE NOT NULL` | `email TEXT UNIQUE NOT NULL` | Normalize `strip().lower()` before insert to prevent case-duplicate collisions. |
| `role TEXT NOT NULL CHECK(...)` | `role TEXT NOT NULL` (`ck_users_role`) | Identical 5 roles: `performer`, `provider`, `audience`, `organiser`, `admin`. |
| `password_hash TEXT` | `password_hash TEXT` | Preserved (`bcrypt` `$2a$`/`$2b$`/`$2y$` or legacy salted SHA-256). |
| `avatar_url TEXT` | `avatar_url TEXT` | Direct copy. |
| `bio TEXT` | `bio TEXT` | Direct copy. |
| `created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP` | `created_at TIMESTAMPTZ DEFAULT NOW() NOT NULL` | Parse naive SQLite UTC string -> UTC `TIMESTAMPTZ`. |

### 1.2 `user_sessions`
| SQLite (`backend/app/database.py:121-127`) | PostgreSQL (`0003_identity_sessions`) | Notes / Transformation |
| :--- | :--- | :--- |
| `token TEXT PRIMARY KEY` | `token TEXT NULL` | Legacy column kept nullable; **never** written by v3. |
| *(absent)* | `id TEXT PRIMARY KEY` (`pk_user_sessions`) | Generated as `'sess_' || sha256(token)` during ETL or `sess_<hex>` at runtime. |
| *(absent)* | `token_hash TEXT NOT NULL UNIQUE` | `sha256(token)` hex digest. |
| `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE` | `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE` | Identical FK & cascade. |
| `role TEXT NOT NULL` | `role TEXT NOT NULL` | Preserved role snapshot (`session_role`). |
| `created_at TIMESTAMP` | `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` | Convert naive UTC -> `TIMESTAMPTZ`. |
| `expires_at TIMESTAMP NOT NULL` | `expires_at TIMESTAMPTZ NOT NULL` | Convert naive UTC -> `TIMESTAMPTZ`. |
| *(absent)* | `last_used_at`, `revoked_at` (`TIMESTAMPTZ NULL`), `revoked_reason` (`TEXT NULL`) | New lifecycle/revocation fields. |

### 1.3 `performer_profiles`
| SQLite (`backend/app/database.py:154-165`) | PostgreSQL (`0002_core_schema`) | Notes |
| :--- | :--- | :--- |
| `id`, `user_id` (FK `users.id ON DELETE SET NULL`), `name`, `handle` (`UNIQUE`), `avatar_url`, `bio`, `art_form`, `sub_genre`, `verified INTEGER DEFAULT 1`, `created_at` | Same columns; `verified BOOLEAN DEFAULT true NOT NULL`, `created_at TIMESTAMPTZ` | `POST /api/auth/register` currently inserts into `performer_profiles` when `role == 'performer'`. |

---

## 2. Password-Hash Compatibility

- `verify_password()` (`backend/app/services/auth.py:20-35`) supports:
  1. **bcrypt** (`$2a$`, `$2b$`, `$2y$`, `rounds=12`) via `bcrypt.checkpw()`.
  2. **Legacy salted SHA-256** (`sha256("stage_live_platform_salt_2026_" + plain)`) via `secrets.compare_digest()`.
- `PostgresAuthService` (`backend/app/services/pg_auth.py`) reuses `hash_password()` and `verify_password()` directly, guaranteeing **100% backward compatibility** for all migrated SQLite users without forcing password resets.

---

## 3. User & Active-Session Migration Strategy

### 3.1 User Migration (`sqlite -> postgres`)
- Idempotent ETL script reading `users` from `stage.db` in batches:
  - Normalize `email = email.strip().lower()` (fail/report any pre-existing case-insensitive duplicates before insert).
  - Convert `created_at` to UTC `TIMESTAMPTZ`.
  - `INSERT INTO users (...) VALUES (...) ON CONFLICT (id) DO NOTHING`.
  - Verify `COUNT(*)` and spot-check `password_hash` preservation.

### 3.2 Active-Session Migration
- Migrate **only non-expired** sessions (`WHERE expires_at > CURRENT_TIMESTAMP`):
  - Compute `token_hash = sha256(token)` and `id = 'sess_' || sha256(token)` in Python/SQL; set `token = NULL` so **no plaintext bearer tokens** enter PostgreSQL.
  - Existing logged-in users with valid `stg_tok_...` in `localStorage` remain seamlessly authenticated after cutover.
  - Expired SQLite sessions are excluded (`0` dead rows migrated).

---

## 4. Cross-Domain & Performer Profile Dependencies (Critical Cutover Blocker)

Inspection of `backend/app/database.py` shows **18 foreign key constraints** across **18 tables** referencing `users(id)` (`PRAGMA foreign_keys = ON` in SQLite):
- `user_sessions`, `user_settings`, `performer_profiles`, `stage_venues` (`provider_id`), `causes` (`organizer_id`), `events` (`organiser_id`), `bookings` (`user_id`), `notifications` (`recipient_id`), `user_reminders`, `digital_passes`, `user_devices`, `ucg_approval_tokens`, `ucg_audit_ledger`, `user_saved_events`, `user_notification_reads`, `cause_change_history`, `performer_talent_applications`, `municipal_intimation_documents`.

**Critical Finding:**
- If `/api/auth/register` cuts over to PostgreSQL *before* those 18 tables (especially `user_settings`, `performer_profiles`, `bookings`, `stage_venues`, `causes`, `events`, `performer_talent_applications`), any **newly registered** PostgreSQL user attempting to update settings, submit a talent application, book a pass, or list a venue will trigger a **SQLite `FOREIGN KEY constraint failed`** error!
- **Therefore, full production cutover of `POST /api/auth/register` must happen only after all `users(id)`-referencing domain tables are migrated to PostgreSQL** (or after ETL seeds baseline users and new registrations are gated until domain migration completes).

---

## 5. Frontend Compatibility & Endpoint Transition Plan

### 5.1 Frontend Auth Flow (`frontend/src/`)
- `frontend/src/services/api.ts:43` reads `localStorage.getItem("stage_auth_token")` and sends `Authorization: Bearer <token>`.
- `StageStoreContext.tsx` & `login/page.tsx` call:
  - `POST /api/auth/login` (supports `demoRole` shortcut in legacy mode)
  - `POST /api/auth/demo-login`
  - `POST /api/auth/register` (passes `artForm`, `handle` for performers)
  - `GET /api/auth/me`, `POST /api/auth/logout`
  - `PUT /api/users/me/profile`, `POST /api/users/me/change-password`
  - `GET /api/auth/oauth/providers`, `POST /api/auth/phone/{send-otp,verify-otp}`
- **Contract Parity:** `/api/v3/auth/{register,login,me,logout}` and `/api/v3/users/me/{profile,change-password}` preserve the exact `AuthResponse { token, user: UserResponse }` and `UserResponse` JSON shapes, so `api.ts` requires **zero token-format changes** for opaque bearer tokens.
- **Deferred Frontend Items:** `OrganiserImpactFlowCopilot.tsx` / `command/page.tsx` (`user_id: "usr-aarav"` hardcoding) and `/api/auth/demo-login` / `phone/verify-otp` gating.

### 5.2 Router Auth Dependencies Across Backend
- **11 routers** import `app.services.auth` (`require_role`, `get_current_user`, `get_user_by_token`): `auth.py`, `users.py`, `events.py`, `venues.py`, `causes.py`, `requests.py`, `talent.py`, `passes.py`, `settlements.py`, `civic_documents.py`, `notifications.py`, `ucg.py`, `events_stats.py` (13 files total).
- Note: `routers/ai.py` has **no** auth dependency (`get_current_user` absent).
- **Transition Plan:**
  1. Complete PostgreSQL repositories/services for `user_settings`, `performer_profiles`, and remaining domain tables referencing `users(id)`.
  2. Switch `app.services.auth` dependencies (`get_current_user`, `require_role`) in all 13 routers to `get_pg_current_user` / `require_pg_role` (or a unified async dependency) once `users` + domain FKs live in PostgreSQL.
  3. Mount v3 handlers at `/api/auth/*` and `/api/users/*` (or update `frontend/src/services/api.ts` base paths), gating `demo-login` behind `STAGE_ENV=local_demo`.
  4. Secure `/api/ai/*` and remove `X-STAGE-Role` / `ADMIN_DEV_SECRET` from production.

---

## 6. Rollback Strategy

- Because `stage.db` is **never modified or dropped** during ETL, pre-cutover rollback is a configuration/routing revert to SQLite `app.services.auth` + `/api/auth/*`.
- **Post-cutover caveat:** Once new users or password changes are written solely to PostgreSQL (no dual writes), rolling back to SQLite would lose those new registrations/password changes unless a reverse-sync export is run. Take a snapshot of `stage.db` immediately before cutover.

---

## 7. Security Risks & Acceptance Tests

### Key Security Risks During Transition
1. **Split-Brain Auth:** Running `/api/auth/*` (SQLite) and `/api/v3/auth/*` (PostgreSQL) simultaneously in production without cutover allows `X-STAGE-Role` bypass on legacy routes. *Mitigation:* Do not expose `/api/v3/auth/*` publicly until legacy `X-STAGE-Role` is disabled or gated.
2. **Admin Self-Registration:** Legacy `RegisterRequest` allows `role="admin"` (`schemas/auth.py:24`); v3 (`pg_auth.py`) already blocks this with `HTTP 403`.
3. **Unauthenticated `/api/ai/*`:** Still open until dedicated AI security task.

### Cutover Acceptance Tests (Required Before Production Cutover)
1. ETL dry-run + reconciliation: `COUNT(pg.users) == COUNT(sqlite.users)`, all `bcrypt` and legacy SHA-256 hashes verify, all active SQLite sessions authenticate via `token_hash` with `token IS NULL`.
2. Zero `FOREIGN KEY` failures when a newly registered PostgreSQL user creates `user_settings`, `performer_profiles`, `bookings`, `performance_requests`, and `venues`.
3. `X-STAGE-Role` and `ADMIN_DEV_SECRET` return `401` on all endpoints.
4. `test_postgres_auth_service.py` + full Playwright E2E suite pass against PostgreSQL-backed FastAPI.
