# STAGE v3.0.0 — Gmail OAuth Activation Guide

This guide covers manual Google Cloud Console setup and local environment configuration for STAGE's Gmail OAuth2 integration. **Never commit `backend/.env` or expose real credentials.**

---

## 1. Google Cloud Console Navigation & Project Setup

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select or create your project.
2. In the left navigation menu, go to **APIs & Services -> Library**.
3. Search for **Gmail API** and click **Enable**.

---

## 2. OAuth Consent Screen Configuration

1. Go to **APIs & Services -> OAuth consent screen** (or **Google Auth Platform -> Overview / Audience**).
2. **User Type / Audience:**
   - Choose **External** if you are using personal `@gmail.com` accounts or connecting performers/organisers/providers across different Google accounts (recommended for STAGE).
   - Choose **Internal** *only* if all users belong to a single Google Workspace organization.
3. **App Information:**
   - App name: `STAGE`
   - User support email & Developer contact email: your email address.
4. **Scopes (Least-Privilege — Exact Repo Values from `GMAIL_SCOPES` in `backend/app/services/pg_comms_engine.py`):**
   - `https://www.googleapis.com/auth/gmail.readonly` — read-only incremental inbox reply synchronization (`sync_incoming_gmail`).
   - `https://www.googleapis.com/auth/userinfo.email` — verify connected Gmail address (`get_profile`).
   - *Note:* `gmail.send`, `gmail.compose`, and `https://mail.google.com/` are **not** requested. Drafts in STAGE are persisted locally in PostgreSQL (`communication_messages`), not in Gmail, and outbound Gmail sending is blocked (`HTTP 403`) under this read-only scope profile.
5. **Test Users (Required in Testing Mode):**
   - While Publishing status is **Testing**, add every Gmail address you will connect under **Audience -> Test users** (otherwise Google blocks authorization with `Access blocked: 403 access_denied`).

---

## 3. Create OAuth 2.0 Client Credentials

1. Go to **APIs & Services -> Credentials -> + Create Credentials -> OAuth client ID**.
2. Application type: **Web application** (Name: `STAGE Local Web`).
3. **Authorized JavaScript origins:**
   - `http://localhost:3000`
   - `http://127.0.0.1:3000`
4. **Authorized redirect URIs (Exact Repo Values from `frontend/src/lib/gmailOAuth.ts` & `backend/.env.example`):**
   - `http://localhost:3000/auth/gmail/callback`
   - `http://127.0.0.1:3000/auth/gmail/callback`
5. Click **Create** and copy the generated **Client ID** and **Client Secret** (these come from Google Cloud; do not share or commit them).

---

## 4. Local `backend/.env` Configuration

Copy `backend/.env.example` to `backend/.env` (`.env` is gitignored by `.gitignore`) and configure:

```env
# Obtained from Google Cloud Console -> Credentials:
GOOGLE_OAUTH_CLIENT_ID=<your-google-cloud-client-id>
GOOGLE_OAUTH_CLIENT_SECRET=<your-google-cloud-client-secret>

# Generated locally (>= 16 chars, high-entropy random secret for Fernet token encryption at rest):
STAGE_TOKEN_ENCRYPTION_KEY=<generate-via-python-secrets-token-urlsafe-32>

# Defined by STAGE repository (canonical frontend callback URIs):
ALLOWED_OAUTH_REDIRECT_URIS=http://localhost:3000/auth/gmail/callback,http://127.0.0.1:3000/auth/gmail/callback
```

To generate a local `STAGE_TOKEN_ENCRYPTION_KEY`:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## 5. Local Verification Procedure

1. Ensure PostgreSQL is running (`DATABASE_URL` configured in `backend/.env` and `alembic upgrade head` applied).
2. Start backend (`uvicorn app.main:app --host 127.0.0.1 --port 8000`) and frontend (`npm run dev` in `frontend/`).
3. Sign in to STAGE and open **`/dashboard/command`** -> **Communications** (or **`/dashboard/audience`** -> `AutonomousJourneyPanel`).
4. Click **Connect Gmail** (`initiateGmailOAuth` -> `POST /api/v3/agentic/comms/oauth/gmail/start`).
5. Complete Google consent; Google redirects to `/auth/gmail/callback`, which posts `code`, `state`, and `redirectUri` to `POST /api/v3/agentic/comms/oauth/gmail/callback`.
6. Confirm the account displays **`CONNECTED`** with your Gmail email address (no tokens are returned in API responses or frontend state).
7. Optional read-only check: click **Sync Inbox** (`POST /api/v3/agentic/comms/accounts/{account_id}/sync-inbox`) to initialize `history_cursor` without sending any email.

---

## 6. Disconnect & Troubleshooting

- **Disconnect / Revoke:** Click **Disconnect Gmail** in the UI (`DELETE /api/v3/agentic/comms/accounts/{account_id}`). STAGE attempts remote token revocation at `https://oauth2.googleapis.com/revoke` and marks the local account `REVOKED`.
- **`HTTP 503` on Start:** `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, or `STAGE_TOKEN_ENCRYPTION_KEY` is missing or still set to a template placeholder (`your_*`, `replace_with_*`).
- **`HTTP 400` Untrusted `redirect_uri`:** Ensure the browser origin matches `ALLOWED_OAUTH_REDIRECT_URIS` and Google Cloud's Authorized redirect URIs (`/auth/gmail/callback`).
- **`HTTP 403` Missing `gmail.send` or `gmail.readonly` Scope:** Outbound sending (`dispatch_message`) is intentionally disabled (`403`) under the read-only OAuth profile (`gmail.readonly` + `userinfo.email`).
- **`403 access_denied` on Google Consent Screen:** Your Gmail address is not listed under **Test users** in Google Cloud Console while the app is in **Testing** mode.
- **`invalid_grant` / `401` on Refresh or Sync:** The refresh token was revoked or expired in Google; disconnect and reconnect Gmail.
