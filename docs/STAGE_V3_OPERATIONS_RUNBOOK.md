# STAGE v3.0.0 — Operations Runbook

> **Security Note:** Never commit `.env` files, database passwords, OAuth client secrets, or Fernet keys. Use placeholders (`<VALUE>`) in configuration examples.

---

## 1. Prerequisites

- Python 3.12+ with `backend/.venv`
- Node.js 20+ (`frontend/`)
- PostgreSQL 16+ with `pgvector` extension enabled
- Optional: Redis (`127.0.0.1:6379`), Apache Kafka (`127.0.0.1:9092`), Google Gemini API key, Google OAuth credentials + Fernet key, macOS UCG daemon (`backend/daemon/`).

---

## 2. Environment Variables (`backend/.env.example`)

| Variable | Purpose | Example / Placeholder |
|---|---|---|
| `DATABASE_URL` | Authoritative PostgreSQL async URL | `postgresql+asyncpg://<user>@localhost:5432/stage_v3` |
| `GEMINI_API_KEY` | Enables live Google ADK Gemini mode (optional; deterministic fallback if unset) | `<GEMINI_API_KEY>` |
| `REDIS_URL` | Optional Redis cache | `redis://127.0.0.1:6379/0` |
| `KAFKA_ENABLED`, `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_TOPIC` | Optional Kafka outbox streaming | `true`, `127.0.0.1:9092`, `stage.events` |
| `OSRM_BASE_URL` | Coordinate-based routing endpoint | `https://router.project-osrm.org` |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` | Required for live Gmail OAuth | `<GOOGLE_CLIENT_ID>`, `<GOOGLE_CLIENT_SECRET>`, `http://localhost:3000/auth/gmail/callback` |
| `STAGE_TOKEN_ENCRYPTION_KEY` | Fernet base64 key required for encrypting stored Gmail OAuth tokens (preflighted in `start_gmail_oauth`) | `<FERNET_BASE64_KEY>` |

---

## 3. Database Migrations

Run Alembic migrations from `backend/`:
```bash
cd backend
DATABASE_URL="postgresql+asyncpg://<user>@localhost:5432/stage_v3" .venv/bin/alembic -c alembic.ini upgrade head
```
*(Current head: `0021_performer_ops`.)*

---

## 4. Startup & Health Checks

- **Backend:**
  ```bash
  cd backend
  .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
  ```
- **Frontend:**
  ```bash
  cd frontend
  npm run dev
  ```
- **Health Check:** `GET http://localhost:8000/health`

---

## 5. Verification & Test Commands

- **Backend PostgreSQL Suites (use a disposable DB — never drop `stage_v3`):**
  ```bash
  createdb -h localhost -U <user> stage_v3_verify_tmp
  cd backend
  DATABASE_URL="postgresql+asyncpg://<user>@localhost:5432/stage_v3_verify_tmp" .venv/bin/alembic -c alembic.ini upgrade head
  LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://<user>@localhost:5432/stage_v3_verify_tmp" \
  DATABASE_URL="postgresql+asyncpg://<user>@localhost:5432/stage_v3_verify_tmp" \
  .venv/bin/pytest test_postgres_task27_6_adk_tool_wiring.py test_postgres_task27_1_civic_lifecycle.py test_postgres_task27_2_provider_ops.py test_postgres_task27_3_performer_ops.py test_postgres_task24d2_specialist_toolsets.py -v
  dropdb -h localhost -U <user> stage_v3_verify_tmp
  ```
- **Frontend Tests, TypeScript & Production Build:**
  ```bash
  cd frontend
  node --test tests/*.test.mjs
  npx tsc --noEmit
  npm run build
  ```

---

## 6. Troubleshooting

- **Gmail OAuth fails before redirect:** Verify `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `STAGE_TOKEN_ENCRYPTION_KEY` are configured (`start_gmail_oauth` preflights encryption config before generating OAuth state).
- **ChromaDB / MiniLM-L6-v2 offline:** CivicAssist automatically falls back to disclosed keyword retrieval over `DOC-CIVIC-001`–`DOC-CIVIC-004` without fabricating external regulations.
- **UCG Calendar unavailable:** Start the local daemon in `backend/daemon/` and pair the device; otherwise UCG actions remain pending/manual.
