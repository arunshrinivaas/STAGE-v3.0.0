# TASK 4.1 — CLEAN-ROOM macOS DEPLOYMENT VALIDATION

**Date:** 2026-12-13
**Clean-Room Directory:** `$HOME/STAGE-office-poc-validation/` (copied from `deployment/office-poc/`)
**Isolated Database:** `stage_v3_office_validation` (`postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_office_validation`)
**Mode:** `deterministic_data_mode` (`gemini_configured = false`)
**Root `q` Integrity:** `0` bytes (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)

---

## 1. Platform & Runtime Versions

- **macOS**: `26.3` (`Build 25D125`)
- **Architecture / CPU**: `arm64` (`Apple M2`, Apple Silicon)
- **Available Disk Space**: `39 Gi` free on `/System/Volumes/Data` (`228 Gi` total)
- **Python**: `3.12.6` (isolated user-space `.venv` inside `$HOME/STAGE-office-poc-validation/backend/.venv`)
- **Node.js / npm**: `v24.20.0` / `11.19.0`
- **PostgreSQL**: `16.15` (Homebrew)

---

## 2. Isolated Directory & Hygiene Verification

- Copied `deployment/office-poc/` to `$HOME/STAGE-office-poc-validation/`.
- Symlinks check (`find "$HOME/STAGE-office-poc-validation" -type l`): `0` symlinks.
- Original workspace path check (`grep -rn "/Users/arun/Documents/STAGE"`): `NO_ORIGINAL_PATH_REFS`.
- Isolated `.venv`, `node_modules`, `.next_office`, `.env`, and `.env.local` all created strictly inside `$HOME/STAGE-office-poc-validation/`.

---

## 3. Database Isolation & Migration Evidence

- **Protected DB Startup Guards**:
  - `start_office_poc.sh` refused to start when `DATABASE_URL` pointed to `stage_v3_ops_demo` (`ERROR: Refusing to start against protected development/demo database 'stage_v3_ops_demo'`) and `stage_v3_mig_test` (`ERROR: Refusing to start against protected development/demo database 'stage_v3_mig_test'`).
- **Migrations**: `alembic upgrade head` on `stage_v3_office_validation` applied `0001_enable_pgvector` through `0023_sec_pairing_consent_ttl (head)`.
- **Synthetic Seed**: Seeded only synthetic demo organiser/performers (`ops-demo-org@stage.demo`), venue (`venue-demo-kolkata`), layout (`vlay-demo-kolkata`), events (`evt-ops-demo-01`, `evt-ops-demo-conflict`), and 3 applications (`app-demo-1..3`).
- **Post-Validation Database Counts**:
  - `stage_v3_office_validation`: `events=2`, `agentic_tasks=1`, `agentic_approvals=2`, `agentic_audit_logs=14`
  - `stage_v3_ops_demo` (untouched): `events=2`, `agentic_tasks=6`, `agentic_approvals=7`, `agentic_audit_logs=68`
  - `stage_v3_mig_test` (untouched): `events=15`, `agentic_tasks=61`, `agentic_approvals=84`, `agentic_audit_logs=549`

---

## 4. Offline Dependencies & RAG Verification

- Executed from `$HOME/STAGE-office-poc-validation/backend` with `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`:
  - `CLEANROOM_RAG_MODE: chromadb_semantic COUNT: 4` (using packaged `data/chroma_db/` + local `sentence-transformers/all-MiniLM-L6-v2` cache).
  - Redis (`REDIS_REQUIRED=false`), Kafka (`KAFKA_ENABLED=false`), Gemini (`GEMINI_API_KEY` unset), Gmail OAuth, and macOS UCG remained disabled/optional.

---

## 5. Startup & Shutdown Script Results

- `scripts/start_office_poc.sh`:
  - Bound Backend PID `53151` strictly to `127.0.0.1:8001` (`HEALTH_8001=200`).
  - Bound Frontend PID `53152` strictly to `127.0.0.1:3001` (`HEALTH_3001=200`).
  - Repeated invocation of `start_office_poc.sh` was cleanly blocked (`ERROR: backend is already running (PID 53151)`), creating zero duplicate processes.
- `scripts/stop_office_poc.sh`:
  - Cleanly stopped PIDs `53151` and `53152` (`CLEANROOM_STOPPED_OK`).
  - Original services on `127.0.0.1:8000` (PIDs `39927`, `49560`) and `*:3000` (PID `41115`) remained running and untouched.

---

## 6. Clean-Room Browser Workflow & Timings (`http://127.0.0.1:3001`)

Executed against the clean-room `127.0.0.1:3001` → `127.0.0.1:8001` → `stage_v3_office_validation` stack (`atask-0a5a19393677`):
- **Time to First `task_id`**: `1,514.17 ms`
- **Time to Final Result**: `11,569.37 ms` (`GO · 98/100`)
- **Corrective Plan & Safe Execution**:
  - `create_performer_info_request` (`[DEMO] Rohan Das Acoustic`): `COMPLETED`, verified artifact `astep-efcfe91ee661`, candidate preserved as `NEEDS_MORE_INFO`.
  - `[DEMO] Kabir Folk Collective`: schedule conflict preserved as unresolved.
  - Approval-gated actions (`update_event_cause_allocation`, `shortlist_performer_candidate`): remained `AWAITING_APPROVAL` (zero approvals executed).
  - **Readiness Reassessment**: `Updated Readiness Reassessment GO · 98/100`.
  - **Refresh Recovery**: `Page.reload()` restored `runId = "atask-0a5a19393677"`, `statusA = "COMPLETED"`, `statusGatedCause = "AWAITING_APPROVAL"`, and `hasReassessment = true`.
  - `CONSOLE_ERRORS = []`.
- **Screenshots (`docs/acceptance/task-4.1/`)**:
  - `01-cleanroom-assessment-complete.png`
  - `02-cleanroom-corrective-actions.png`
  - `03-cleanroom-after-refresh.png`

---

## 7. Observed Limitations

- **Production Build Styling (`next build --webpack` + `next start`)**: In the clean-room `next start` capture (`docs/acceptance/task-4.1/`), all DOM elements, states, and API flows rendered and functioned properly, but Tailwind CSS styling did not apply in `next build --webpack` output (resulting in unstyled layout in `next start`, whereas `next dev` renders full styling). This should be resolved or `next dev` used for visual demos until production CSS bundling is aligned.
- **Offline `pip` / `npm` Transfer**: Clean-room `.venv` and `node_modules` were installed using local caches/package registries; on an air-gapped office Mac, transfer a matching `arm64` Python wheelhouse + `npm` cache alongside `models--sentence-transformers--all-MiniLM-L6-v2`.

---

## 8. Exact Transfer Instructions for Office Mac

1. Copy `deployment/office-poc/` (`347 MB`) and `~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2` (`87 MB`) to the office Mac.
2. Create `backend/.venv` and install `requirements.txt`; run `npm ci` in `frontend/`.
3. Copy `.env.office.example` → `backend/.env` and `frontend/.env.local`, setting `DATABASE_URL` to a dedicated PostgreSQL 16+ database (e.g., `stage_v3_office_demo`).
4. Run `alembic upgrade head` (`0023_sec_pairing_consent_ttl`) and seed synthetic demo records.
5. Start with `./scripts/start_office_poc.sh`, open `http://localhost:3001/dashboard/operations`, and stop with `./scripts/stop_office_poc.sh`.
