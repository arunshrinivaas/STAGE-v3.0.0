# TASK 4.0 — OFFICE PORTABILITY AUDIT

**Date:** 2026-12-13
**Baseline:** STAGE v3.0.0 (`main`, Task 3.7 completed)
**Target:** Reproducible Agent Operations Center POC on a restricted office laptop (limited internet, no admin privileges, no Gemini/OAuth/macOS integrations)

---

## 1. Executive Summary

The core **STAGE Agent Operations Center** (Login, Event Selection, Event Operations Assessment, Performer Curation with StageMatch, Civic Compliance with local ChromaDB RAG, Persisted Operations DAG, Corrective-Action Planning/Execution/Verification, Readiness Reassessment, Approval Gates, and Browser Refresh Recovery) **works without Gemini API keys, without Gmail OAuth, without macOS UCG/AppleScript adapters, without Redis, and without Kafka**.

Verified in a network-disabled sandbox:
- **Offline Frontend Production Build**: `next build --webpack` (`Next.js 16.4.6`, `17/17` routes) succeeded with zero internet access.
- **Offline CivicAssist RAG**: `retrieve_civic_guidance_rag` returned `chromadb_semantic`, `insufficient_evidence=False`, `4` evidence chunks using `HF_HUB_OFFLINE=1` + `TRANSFORMERS_OFFLINE=1` + cached `sentence-transformers/all-MiniLM-L6-v2`.

---

## 2. Dependency Inventory & Classification Matrix

Classifications: `REQUIRED` | `OPTIONAL` | `OFFLINE-CACHED` | `INTERNET-DEPENDENT` | `ADMIN-PRIVILEGE-DEPENDENT` | `MACOS-ONLY`

| Component / Dependency | Purpose | Version | Classification | Portable Alternative / Notes | Core POC Depends? |
|---|---|---|---|---|---|
| **Python Runtime** | Backend API & orchestration | `3.12.6` | `REQUIRED` (`ADMIN-PRIVILEGE-DEPENDENT` if missing) | User-space `.venv` once Python 3.12+ is present | Yes |
| **Node.js & npm** | Frontend Next.js build & runtime | Node `v24.20.0`, npm `11.19.0` | `REQUIRED` (`ADMIN-PRIVILEGE-DEPENDENT` if missing) | Pre-built `.next` + portable Node tarball if no admin | Yes |
| **FastAPI / Uvicorn / Pydantic** | ASGI server & validation | `0.165.0` / `0.54.0` / `2.14.4` | `REQUIRED` | Bundled via wheelhouse or `.venv` | Yes |
| **SQLAlchemy + asyncpg + Alembic** | Async PostgreSQL ORM & migrations | `2.0.52` / `0.30.0` / `1.19.1` | `REQUIRED` | Required for `/api/v3/operations/*` | Yes |
| **PostgreSQL** | Authoritative v3 & Operations state | `16.15` (migrations up to `0023`) | `REQUIRED` (`ADMIN-PRIVILEGE-DEPENDENT` if system install) | Portable user-space `initdb`/`pg_ctl` or pre-installed local Postgres | Yes |
| **pgvector** | Python client (`0.5.0`) / PG ext | `0.5.0` | `OPTIONAL` | Only needed if vector-column migrations/features are used | No |
| **aiosqlite / SQLite (`stage.db`)** | Legacy v1 & StageMatch-v1 store | `0.22.1` | `REQUIRED` (init at startup) | Created automatically in `backend/stage.db` at startup | Yes (startup `init_db`) |
| **ChromaDB** | Local persistent civic vector store | `1.5.9` | `REQUIRED` / `OFFLINE-CACHED` | Uses `backend/data/chroma_db` (`~752 KB`) + `backend/data/civic_guidelines/` | Yes |
| **sentence-transformers + torch** | Local embeddings (`all-MiniLM-L6-v2`) | `6.3.0` / `2.15.0` | `REQUIRED` / `OFFLINE-CACHED` | `87 MB` model in `~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2` | Yes |
| **google-adk / google-genai** | ADK agent registry & Gemini client | `2.15.0` / `2.34.0` | `REQUIRED` (import) / `OPTIONAL` (LLM calls) | Runs in `deterministic_data_mode` without `GEMINI_API_KEY` | Import only |
| **GEMINI_API_KEY** | Live Gemini LLM inference | N/A | `OPTIONAL` / `INTERNET-DEPENDENT` | Automatically falls back to `deterministic_data_mode` | No |
| **Redis (`redis==5.2.1`)** | Venue search cache | `5.2.1` | `OPTIONAL` | Set `REDIS_REQUIRED=false`; graceful fallback | No |
| **Apache Kafka (`confluent-kafka`)** | Event outbox & consumer groups | `2.16.2` | `OPTIONAL` | Set `KAFKA_ENABLED=false`, `KAFKA_REQUIRED=false` | No |
| **Gmail OAuth2 (`GOOGLE_OAUTH_*`)** | Read-only inbox sync & drafts | N/A | `OPTIONAL` / `INTERNET-DEPENDENT` | Disabled cleanly when env vars unset | No |
| **OSRM / Google Maps Routes** | Travel routing intelligence | N/A | `OPTIONAL` / `INTERNET-DEPENDENT` | Not invoked by Agent Operations Center | No |
| **Apple Calendar / Reminders / Notes (UCG)** | Local macOS AppleScript adapters | N/A | `OPTIONAL` / `MACOS-ONLY` | Reported as `Optional / Portable Mode` in UI | No |
| **External Unsplash / Pexels Images** | Discovery thumbnails | N/A | `OPTIONAL` / `INTERNET-DEPENDENT` | `next.config.ts` sets `unoptimized: true`; `VenueImage` falls back to bundled SVGs | No |

---

## 3. Environment-Variable Matrix (Office POC)

| Variable | Side | Required? | Recommended Office POC Value | Purpose |
|---|---|---|---|---|
| `DATABASE_URL` | Backend | **Yes** | `postgresql+asyncpg://<user>@127.0.0.1:5432/stage_v3_ops_demo` | Authoritative PostgreSQL connection (never point to `stage_v3_mig_test`) |
| `STAGE_SKIP_STARTUP_SEED` | Backend | Recommended | `1` (after DB initialized) | Prevents re-seeding demo DB on every restart |
| `CORS_ORIGINS` | Backend | **Yes** | `http://localhost:3001,http://127.0.0.1:3001` | Allows isolated frontend origin |
| `FRONTEND_URL` | Backend | Recommended | `http://localhost:3001` | Base URL for generated links |
| `KAFKA_ENABLED` | Backend | **Yes (set false)** | `false` | Disables Kafka outbox/consumer loops cleanly |
| `KAFKA_REQUIRED` | Backend | Recommended | `false` | Prevents startup failure without Kafka |
| `REDIS_REQUIRED` | Backend | Recommended | `false` | Prevents startup failure without Redis |
| `HF_HUB_OFFLINE` | Backend | **Yes (offline)** | `1` | Forces HuggingFace offline cache usage |
| `TRANSFORMERS_OFFLINE` | Backend | **Yes (offline)** | `1` | Forces Transformers offline cache usage |
| `HF_HOME` | Backend | Optional | Path to bundled `hf_cache` | Overrides `~/.cache/huggingface` for portable cache |
| `GEMINI_API_KEY` | Backend | **No** | *(unset)* | Keeps `deterministic_data_mode` active |
| `NEXT_PUBLIC_API_URL` | Frontend | **Yes** | `http://127.0.0.1:8001` | Points Next.js client to isolated backend |
| `NEXT_DIST_DIR` | Frontend | Optional | `.next_office` | Isolates Next.js build artifacts |

---

## 4. Platform-Specific Limitations & Known Blockers

1. **PostgreSQL Requirement**: The v3 Operations Center (`v3_operations.py` / `pg_agent_operations.py`) uses PostgreSQL-specific SQL (`CAST(... AS text)`, `jsonb`, `clock_timestamp()`, `FOR UPDATE SKIP LOCKED`, Alembic `0001`–`0023`). SQLite cannot replace PostgreSQL for the Operations Center without rewriting `AgenticRepository`.
2. **Wheelhouse / Offline Package Install**: `pip install -r backend/requirements.txt` and `npm ci` require internet unless a pre-built Python wheelhouse + `node_modules` (matching the target OS/architecture, e.g., macOS arm64 vs Windows/Linux x64) is transferred.
3. **HuggingFace Model Cache**: `sentence-transformers/all-MiniLM-L6-v2` (`87 MB`) must be pre-cached in `HF_HOME` / `~/.cache/huggingface/hub` for offline RAG.
4. **macOS-Only UCG**: Apple Calendar/Reminders/Notes adapters are unavailable on Windows/Linux; Operations Center degrades cleanly to `Optional / Portable Mode`.
5. **Corporate Proxy / Firewall**: Bind strictly to `127.0.0.1` / `localhost` on non-privileged ports (`3001`, `8001`, `5432` or custom Postgres port).

---

## 5. Minimum Viable Portable Architecture

- **Frontend (`localhost:3001`)**: Next.js 16 (`next start -p 3001` or `next dev -p 3001`) with `NEXT_PUBLIC_API_URL=http://127.0.0.1:8001`.
- **Backend (`127.0.0.1:8001`)**: Uvicorn running `app.main:app` with `KAFKA_ENABLED=false`, `REDIS_REQUIRED=false`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `GEMINI_API_KEY` unset (`deterministic_data_mode`).
- **Database (`127.0.0.1:5432/stage_v3_ops_demo`)**: Local PostgreSQL 16+ migrated to `0023_sec_pairing_consent_ttl` with synthetic demo data (`ops-demo-org@stage.demo` / `evt-ops-demo-01`).
- **Storage**: `~150 MB` for code + `data/chroma_db` (`~752 KB`) + `HF_HOME` model (`87 MB`), plus `~600 MB`–`1.2 GB` if bundling `.venv` / `node_modules` for matching OS/arch.
