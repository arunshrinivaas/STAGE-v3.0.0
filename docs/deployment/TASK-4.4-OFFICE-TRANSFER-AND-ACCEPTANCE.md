# TASK 4.4 — OFFICE TRANSFER & ACCEPTANCE PREPARATION

**Date:** 2026-12-14
**Release Archive:** `$HOME/STAGE-v3.0.0-macos-arm64-office-poc.tar.gz`
**Checksum File:** `$HOME/STAGE-v3.0.0-macos-arm64-office-poc.tar.gz.sha256`
**SHA-256:** `8d21cd8693763050686a4aec80f4c7a3eb7a6720d916d6d97a41075343ccfadf`
**Target Platform:** macOS (`arm64` Apple Silicon, verified on `macOS 26.3`)
**Root `q` Integrity:** `0` bytes (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)

---

## 1. Package Inventory & Size

- **Archive Size:** `165 MB` compressed (`347 MB` uncompressed across `471` files).
- **Source Package:** `deployment/office-poc/` (`RELEASE_MANIFEST.json`, `backend/`, `frontend/`, `scripts/`, `docs/`).
- **Included Assets:**
  - `backend/`: FastAPI app, Alembic migrations (`0001`–`0023_sec_pairing_consent_ttl`), `data/civic_guidelines/`, `data/chroma_db/`, `requirements.txt`, `.env.office.example`, `seed_office_demo.py`.
  - `frontend/`: Next.js app, `public/` (including 3D assets & local SVGs), `package.json`, `package-lock.json`, `postcss.config.mjs`, `tailwind-postcss-plugin.cjs`, `.env.office.example`.
  - `scripts/`: `start_office_poc.sh` (`-rwxr-xr-x`, configurable `BACKEND_PORT` / `FRONTEND_PORT`, protected-DB guard, duplicate-start guard, loopback `127.0.0.1` binding) and `stop_office_poc.sh` (`-rwxr-xr-x`).
  - `docs/`: `TASK-4.0-OFFICE-PORTABILITY-AUDIT.md`, `OFFICE-DEPLOYMENT-RUNBOOK.md`.
- **Excluded:** `.env`, `*.db`, `*.sqlite*`, `.venv`, `node_modules`, `.next*`, `__pycache__`, `.git`, API keys, OAuth secrets, and personal-machine paths.

---

## 2. Runtime Prerequisites (Office Mac)

| Prerequisite | Requirement | Admin / IT / Internet Notes |
|---|---|---|
| macOS & CPU | macOS (Apple Silicon `arm64`) | Pre-installed |
| Python | `>= 3.12` | May require IT/admin if not installed |
| Node.js & npm | Node `>= 20`, npm `>= 10` | May require IT/admin if not installed |
| PostgreSQL | `>= 16` | Local or user-space PostgreSQL (`initdb`/`pg_ctl`) |
| Python & npm packages | `requirements.txt` + `package-lock.json` | Requires internal mirror, internet, or pre-transferred wheelhouse/`npm` cache |
| Embedding Model | `sentence-transformers/all-MiniLM-L6-v2` (`87 MB`) | Pre-transfer to `$HF_HOME/hub/` for offline RAG |

---

## 3. Security & Integrity Verification

- **SHA-256 Checksum:** `shasum -a 256 -c STAGE-v3.0.0-macos-arm64-office-poc.tar.gz.sha256` → `OK`.
- **Fresh Extraction Diff:** Extracted to `/tmp/stage-office-extract-check` and compared via `diff -rq deployment/office-poc /tmp/stage-office-extract-check/office-poc` → `0` differences; executable permissions preserved on `scripts/*.sh`.
- **Secret & Personal-Path Scan:** `grep -rnE "(/Users/arun|AIzaSy|GOCSPX-)"` → `ARCHIVE_HYGIENE_CLEAN`.
- **Protected Databases & Ports:** `start_office_poc.sh` blocks `stage_v3`, `stage_v3_mig_test`, and `stage_v3_ops_demo`; binds strictly to `127.0.0.1`; original ports `3000`/`8000` and databases remained untouched.

---

## 4. Offline Capability & Automated Checks

- **Offline CivicAssist RAG** (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1` inside network-disabled sandbox): `chromadb_semantic`, `insufficient=False`, `count=4`.
- **TypeScript (`./node_modules/.bin/tsc --noEmit`)**: `0` errors.
- **Frontend Unit Tests (`node --test tests/*.test.mjs`)**: `78 passed, 0 failed`.
- **Production CSS Build (`next build --webpack`)**: Verified in Task 4.3 (`94 KB` compiled CSS, HTTP `200` on `next start`).
- **Git Whitespace (`git diff --check`)**: Clean (`exit 0`).

---

## 5. Office Mac Acceptance Procedure (16-Step Checklist)

1. **Transfer archive & checksum** (`STAGE-v3.0.0-macos-arm64-office-poc.tar.gz` + `.sha256`, plus `models--sentence-transformers--all-MiniLM-L6-v2` if offline). *(No admin)*
2. **Verify SHA-256:** `shasum -a 256 -c STAGE-v3.0.0-macos-arm64-office-poc.tar.gz.sha256`. *(No admin)*
3. **Extract into user-owned directory:** `mkdir -p "$HOME/STAGE-office-poc" && tar -xzf STAGE-v3.0.0-macos-arm64-office-poc.tar.gz -C "$HOME/STAGE-office-poc"`. *(No admin)*
4. **Check macOS & CPU:** `sw_vers && uname -m` (`arm64`). *(No admin)*
5. **Check runtimes:** `python3 --version`, `node --version`, `npm --version`, `postgres --version`. *(IT/admin if missing)*
6. **Create dedicated PostgreSQL database:** `createdb -h 127.0.0.1 -p 5432 stage_v3_office_demo`. *(No admin if Postgres running)*
7. **Configure local env files:** Copy `backend/.env.office.example` → `backend/.env` and `frontend/.env.office.example` → `frontend/.env.local`; set `DATABASE_URL` (`<pg_user>`) and `HF_HOME` if using bundled model cache. *(No admin)*
8. **Install dependencies:** Create `backend/.venv` and install `requirements.txt` (offline wheelhouse or internal mirror); run `npm ci` and `npm run build` in `frontend/`. *(Internet/mirror/wheelhouse)*
9. **Apply migrations:** `DATABASE_URL=... .venv/bin/alembic upgrade head` (reaches `0023_sec_pairing_consent_ttl`). *(Offline)*
10. **Seed synthetic demo data:** `DATABASE_URL=... .venv/bin/python seed_office_demo.py`. *(Offline)*
11. **Verify offline RAG:** Run `retrieve_civic_guidance_rag(...)` with `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1` (`chromadb_semantic`, `4` results). *(Offline)*
12. **Start STAGE:** `./scripts/start_office_poc.sh` (verify `127.0.0.1:8001/docs` and `127.0.0.1:3001/login` return `200`). *(Offline)*
13. **Sign in & run readiness:** Open `http://127.0.0.1:3001/login`, sign in as `ops-demo-org@stage.demo` / `demo_pass_2026`, open `/dashboard/operations`, select `evt-ops-demo-01`, and run **Start Readiness Assessment**. *(Offline)*
14. **Execute permitted action:** Click **Prepare Recommended Actions**, execute `create_performer_info_request`, verify `COMPLETED` + postcondition banner. *(Offline)*
15. **Verify approval gates & refresh recovery:** Confirm approval-gated actions remain `AWAITING_APPROVAL`, reload browser (`Cmd+R`), and confirm state recovers. *(Offline)*
16. **Shut down cleanly:** `./scripts/stop_office_poc.sh`. *(Offline)*

---

## 6. Known Limitations & Rollback / Cleanup

- **Limitations:** Office Mac acceptance has not yet been executed on the physical office machine; `pip`/`npm` installation requires either an internal mirror or a matching `arm64` wheelhouse/`npm` cache if air-gapped.
- **Rollback / Cleanup:** Run `./scripts/stop_office_poc.sh`, remove `$HOME/STAGE-office-poc`, and drop only the dedicated `stage_v3_office_demo` database if decommissioning.
