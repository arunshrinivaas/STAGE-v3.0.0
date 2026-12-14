# STAGE v3.0.0 — OFFICE DEPLOYMENT RUNBOOK (Agent Operations POC)

**Target:** Isolated local Agent Operations Center demonstration (`deterministic_data_mode`, offline-capable)
**Default Isolated Ports:** Frontend `localhost:3001`, Backend `127.0.0.1:8001`, PostgreSQL `127.0.0.1:5432`

---

## 1. Pre-Transfer Checklist

On the source machine:
1. Verify `backend/.env` is **NOT** copied (create a fresh `.env` from `.env.office.example` on the office machine).
2. Verify no OAuth client secrets, Fernet keys, or `GEMINI_API_KEY` are included in the package.
3. Verify the HuggingFace model cache (`models--sentence-transformers--all-MiniLM-L6-v2`, `87 MB`) is either pre-cached on the office machine or copied into `hf_cache/hub/` (`HF_HOME`).
4. Confirm target OS & CPU architecture (macOS `arm64` vs Windows/Linux `x86_64`): `.venv` and native wheels (`torch`, `asyncpg`, `pydantic-core`, `chromadb`) are OS/arch-specific.

---

## 2. Required Files (`deployment/office-poc/`)

- `backend/` (FastAPI app, Alembic migrations `0001`–`0023`, `data/civic_guidelines/`, `data/chroma_db/`, `requirements.txt`, `.env.office.example`)
- `frontend/` (Next.js app, `package.json`, `package-lock.json`, `public/`, `.env.office.example`)
- `scripts/start_office_poc.sh` & `scripts/stop_office_poc.sh`
- `docs/` (`TASK-4.0-OFFICE-PORTABILITY-AUDIT.md`, `OFFICE-DEPLOYMENT-RUNBOOK.md`)

---

## 3. Installation Sequence (Office Laptop)

1. **Prerequisites**:
   - Python `3.12+`
   - Node.js `20+` (verified on `24.20.0`) and npm `10+`
   - PostgreSQL `16+` (user-space or local service)
2. **Backend Virtual Environment**:
   ```bash
   cd deployment/office-poc/backend
   python3 -m venv .venv
   .venv/bin/pip install --no-index --find-links ../wheelhouse -r requirements.txt  # offline
   # OR, if internal PyPI mirror is available:
   # .venv/bin/pip install -r requirements.txt
   ```
3. **Frontend Dependencies & Production Build**:
   ```bash
   cd deployment/office-poc/frontend
   npm ci --offline   # or npm ci
   NEXT_PUBLIC_API_URL=http://127.0.0.1:8001 npm run build
   ```
4. **Offline Embedding Model Cache**:
   - Place `models--sentence-transformers--all-MiniLM-L6-v2` under `$HF_HOME/hub/` (default `~/.cache/huggingface/hub/`).

---

## 4. Environment Configuration

Copy templates (do NOT add real API keys or OAuth secrets):
```bash
cp deployment/office-poc/backend/.env.office.example deployment/office-poc/backend/.env
cp deployment/office-poc/frontend/.env.office.example deployment/office-poc/frontend/.env.local
```
Verify `DATABASE_URL` in `backend/.env` points to your dedicated demo database (e.g., `stage_v3_ops_demo`), `KAFKA_ENABLED=false`, `REDIS_REQUIRED=false`, `HF_HUB_OFFLINE=1`, and `TRANSFORMERS_OFFLINE=1`.

---

## 5. Database Initialization

1. Create a dedicated PostgreSQL database (`stage_v3_ops_demo`):
   ```bash
   createdb -h 127.0.0.1 -p 5432 stage_v3_ops_demo
   ```
2. Run Alembic migrations to head (`0023_sec_pairing_consent_ttl`):
   ```bash
   cd deployment/office-poc/backend
   DATABASE_URL="postgresql+asyncpg://<user>@127.0.0.1:5432/stage_v3_ops_demo" .venv/bin/alembic upgrade head
   ```
3. Load synthetic demo event/applications (if starting from a blank DB, run your synthetic demo seed script; never import production or personal DB dumps).

---

## 6. Application Startup & Health Checks

Using the provided script (or manually in two terminals):
```bash
./deployment/office-poc/scripts/start_office_poc.sh
```
Verify health:
```bash
curl -s http://127.0.0.1:8001/docs | head -n 5
curl -s http://localhost:3001/login -o /dev/null -w "%{http_code}\n"
```

---

## 7. Browser Access & Demo Flow

1. Open `http://localhost:3001/login`
2. Sign in with the synthetic organiser account (`ops-demo-org@stage.demo` / `demo_pass_2026`).
3. Navigate to `http://localhost:3001/dashboard/operations`.
4. Confirm `Mode: deterministic_data_mode`, `PostgreSQL + ChromaDB RAG: Ready`, and `macOS UCG: Optional / Portable Mode`.
5. Select `[DEMO] Monsoon Raga & Strings Showcase` (`evt-ops-demo-01`) and run **Start Readiness Assessment**.
6. Click **Generate Corrective Plan**, execute safe corrective actions, inspect verification banners & **Updated Readiness Reassessment**, and confirm approval-gated actions remain `AWAITING_APPROVAL`.

---

## 8. Shutdown

```bash
./deployment/office-poc/scripts/stop_office_poc.sh
```

---

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `503` on `/api/v3/operations/*` | `DATABASE_URL` unset or Postgres not running | Start Postgres and verify `DATABASE_URL` in `backend/.env` |
| `409 SCHEMA_MIGRATION_REQUIRED` | Database not at `0023_sec_pairing_consent_ttl` | Run `.venv/bin/alembic upgrade head` |
| `Could not load local SentenceTransformer` | Missing `all-MiniLM-L6-v2` cache | Copy `models--sentence-transformers--all-MiniLM-L6-v2` to `$HF_HOME/hub/` |
| `rdkafka` broker connection spam | `KAFKA_ENABLED` left `true` | Set `KAFKA_ENABLED=false` in `backend/.env` |
| Port `3001` or `8001` in use | Corporate/local conflict | Override `PORT=3002` / `8002` consistently in `CORS_ORIGINS` and `NEXT_PUBLIC_API_URL` |
