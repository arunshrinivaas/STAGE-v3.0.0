# STAGE v3.0.0 — Controlled Gemini Activation Readiness Report

**Date:** 2026-12-09  
**Workspace:** `/Users/arun/Documents/STAGE/STAGE v3.0.0`  
**Root `q` Integrity:** Untouched (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)

---

## 1. Model Lifecycle Alignment & SDK Compatibility Evidence

- **Installed SDK Versions:**
  - `google-adk`: `2.15.0`
  - `google-genai`: `2.34.0`
- **SDK Compatibility Verified:**
  - `Gemini.supported_models()` matches `['gemini-.*', ...]`.
  - Both `Gemini(model="gemini-3.8-flash")` and `Gemini(model="gemini-3.5-flash-lite")` instantiate cleanly in `google.adk.models.google_llm.Gemini`.
- **Selected Model IDs ([config.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/config.py), [backend/.env.example](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/.env.example)):**
  - **Preferred Default (`DEFAULT_GEMINI_MODEL`):** `gemini-3.8-flash`
  - **Supported Allowlist (`SUPPORTED_GEMINI_MODELS`):** `("gemini-3.8-flash", "gemini-3.5-flash-lite")`
  - **Retired Models Removed:** `gemini-2.5-flash` and `gemini-2.5-pro` have been removed from `SUPPORTED_GEMINI_MODELS` and are rejected by `validate_gemini_model_name()`.

---

## 2. Configuration & Security Findings

- **Environment Loading ([config.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/config.py)):**
  - Loads `backend/.env` via `load_dotenv(env_path)` if present.
  - **Required Credential Variable:** `GEMINI_API_KEY` (or fallback `GOOGLE_API_KEY`).
  - **Model Selection Variable:** `STAGE_AI_MODEL` (defaults to `gemini-3.8-flash`).
- **Fail-Closed Validation:**
  - `is_valid_gemini_api_key()` rejects `None`, empty/whitespace, short (<12 chars), and template-placeholder keys (`your_gemini_api_key_here`, `replace_with_*`, `changeme`, `placeholder`) without exposing secret material.
  - `validate_gemini_model_name()` and `build_gemini_model()` ([orchestrator.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/agents/orchestrator.py)) reject blank, unknown, and retired (`gemini-2.5-flash`, `gemini-2.5-pro`) model IDs with a clear non-sensitive `ValueError`.
  - `pg_agentic_orchestrator.py` uses `is_valid_gemini_api_key()` so placeholder keys safely fall back to deterministic planning.
- **Auth Context & Safety Boundaries:**
  - `StageAgentService._build_live_ctx_provider()` binds a request-scoped `TrustedToolContext` to the authenticated `UserRecord` and fails closed with `PermissionError` if unauthenticated.
  - `create_stage_orchestrator(..., planning_only=True)` restricts sub-agent tools to `PLANNING_SAFE_READ_ONLY_TOOLS` (15 read-only tools); `execute_specialist_tool()` blocks mutating tools in planning mode and requires `verify_persisted_approval()` for consequential tools.
  - Gmail OAuth, macOS UCG daemon, payments, and civic submissions remain unactivated/fail-closed.

---

## 3. Local Setup Guide (Controlled Gemini-Only Activation)

1. **Create `backend/.env` (never commit this file):**
   Copy [backend/.env.example](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/.env.example) to `backend/.env` and set only:
   - `GEMINI_API_KEY=<your-google-ai-studio-key>`
   - `STAGE_AI_MODEL=gemini-3.8-flash` (or `gemini-3.5-flash-lite`)
   - `DATABASE_URL=postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3`
   *(Leave `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `STAGE_TOKEN_ENCRYPTION_KEY` unset/placeholder so Gmail remains fail-closed.)*

2. **Start the Backend Locally:**
   ```bash
   cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend"
   .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

3. **Verify a Non-Mutating Authenticated ADK Request:**
   - Authenticate via `POST /api/v3/auth/login` (or `/api/v3/auth/demo-login`) to obtain a Bearer token `<TOKEN>` and `<USER_ID>`.
   - Send a read-only discovery command with `force_mock: false`:
     ```bash
     curl -s -X POST http://127.0.0.1:8000/api/ai/command \
       -H "Authorization: Bearer <TOKEN>" \
       -H "Content-Type: application/json" \
       -d '{"user_id":"<USER_ID>","message":"Find an acoustic stage in Chennai","force_mock":false}'
     ```
   - Confirm `"execution_mode": "live_gemini"`, `"execution_status": "completed"`, and `"selected_specialist_agents": ["stage_match"]`.

---

## 4. Tests Executed (Mocked — Zero Live Gemini Calls)

- **Command:**
  ```bash
  PYTHONPATH=backend DATABASE_PATH=/tmp/stage_gemini_ready.db backend/.venv/bin/pytest \
    backend/test_postgres_gemini_activation_readiness.py \
    backend/test_postgres_batch1_core_agentic_engine.py \
    backend/test_ai_performance.py -W ignore -q
  ```
- **Exit Code:** `0`
- **Result:** **17 passed, 0 failed, 0 skipped** in `14.20s`.
- **Coverage:** `gemini-3.8-flash` default & `gemini-3.5-flash-lite` selection, retired (`gemini-2.5-flash`, `gemini-2.5-pro`) and invalid model rejection, missing/placeholder key rejection without secret leakage, mocked live ADK `ctx_provider` propagation, mocked `TimeoutError` safe fallback, and `planning_only=True` mutation blocking.

---

## 5. Remaining Manual Steps

1. Set your real `GEMINI_API_KEY` in `backend/.env` with `STAGE_AI_MODEL=gemini-3.8-flash`.
2. Start `uvicorn` and run the single non-mutating `curl` check above.
3. Keep Gmail OAuth, macOS UCG daemon, payments, and civic portals disabled until their dedicated activation steps.
