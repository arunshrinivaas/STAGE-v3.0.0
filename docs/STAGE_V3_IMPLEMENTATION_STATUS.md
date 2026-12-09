# STAGE v3.0.0 — Implementation Status Matrix

Honest classification of every major STAGE subsystem based on verified codebase, migration, and local test evidence.

## Status Definitions

- **Implemented and locally tested:** Source implementation and relevant local test evidence exist.
- **Implemented, external configuration required:** Code exists, but credentials, user consent, device pairing, or external setup are missing/unconfigured.
- **Simulated:** Deliberately simulated behavior, not a live external transaction.
- **Partially implemented:** Some workflow stages exist, while others remain incomplete or optional.
- **Not implemented:** No verified implementation exists in the codebase.
- **Not independently verified:** Implementation or tests exist/are reported, but have not been independently rerun or verified against a live environment.

---

| Subsystem | Status | Evidence & Notes |
|---|---|---|
| PostgreSQL v3 Schema & Migrations (`0001`–`0022_principal_delegations`) | **Implemented and locally tested** *(live user DB: **Not independently verified**)* | Verified via `alembic upgrade head` on fresh disposable PostgreSQL 16 DBs through `0022_principal_delegations`. Whether migrations `0018`–`0022` are applied on a user's persistent `stage_v3` DB is not verified in docs-only audits. |
| Legacy SQLite Coexistence (`stage.db` & `/api/*`) | **Partially implemented** | Legacy SQLite routers remain mounted in `backend/app/main.py` and `init_db()` runs at startup for compatibility (`events_stats`, `users` `.ics`, `auth` phone OTP, `civic_documents`, `ucg` fallback), while active business workflows use `/api/v3/*`. |
| Identity, Sessions, RBAC & IANA Timezones (Task 26.4) | **Implemented and locally tested** | `v3_auth.py`, `user_sessions`, `timezone_service.py`, `SettingsModal.tsx`. |
| Frontend PostgreSQL v3 Cutover (Tasks 26.1–26.2) | **Implemented and locally tested** | Active business workflows route to `/api/v3/*` via `frontend/src/services/api.ts`; `api.ts` still retains specific compatibility/legacy helper methods (see [API Reference](STAGE_V3_API_REFERENCE.md)). |
| VenueView 3D Digital Twin & Seat/GA Holds | **Implemented and locally tested** | `v3_venueview.py`, `pg_venueview_holds.py`, Three.js viewer & frontend tests. |
| Payment Gateways, Refunds, Payouts & Donations (Model 1/2/3) | **Simulated** | Deterministic `Decimal` PostgreSQL ledger (`is_simulated = true`, `payment.simulated_transaction`, `payment.refund_simulated`); no live payment gateway, refund processor, or bank payout integration. |
| Google ADK Tool Wiring, Multi-Principal Delegation & Deterministic Execution | **Implemented and locally tested** | Tasks 27.6, 27.8, and 27.10 wired all 7 specialists (`38` PostgreSQL `FunctionTool`s) with `ctx_provider`, fail-closed `_unauthenticated_ctx_provider`, `_SPECIALIST_ALLOWED_ROLES`, and `principal_delegations` (`0022`), verified against disposable PostgreSQL 16. Legacy SQLite MCP (`venue_server.py`) remains isolated from PostgreSQL orchestration. |
| Gemini / ADK Live LLM Execution | **Implemented, external configuration required** | `google-adk==2.15.0` & `google-genai==2.34.0` configured with `20_000 ms` timeout; `GEMINI_API_KEY` / `GOOGLE_API_KEY` is absent in `backend/.env.example` (no `.env` present). Falls back to deterministic `_decompose_objective`; live Gemini `Runner` turns were **not** executed. |
| Gmail OAuth & Actual Email Delivery (Tasks 25.7, 26.3) | **Implemented, external configuration required** | OAuth CSRF state, Fernet preflight (`STAGE_TOKEN_ENCRYPTION_KEY`), OOXML attachment validation (`attachment_validator.py`), sending locks & `UNKNOWN_OUTCOME` tested with mocks; live sending requires `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `STAGE_TOKEN_ENCRYPTION_KEY`. |
| Apple Calendar, Reminders, Notes & UCG Daemon | **Implemented, external configuration required** | `backend/daemon/stage_daemon.py`, `macos_calendar.py`, `macos_reminders.py`, `macos_notes.py`, and `ucg_gateway` require a paired local macOS/Linux daemon and OS permissions. |
| Apple Maps & Coordinate-Based Travel Routing (OSRM / Google Routes) | **Implemented and locally tested** | `travel_intelligence.py` (`OSRMProvider`, optional `GoogleMapsRoutesProvider`) + `AppleMapsAdapter.build_route_urls`. Live routing requires network/`OSRM_BASE_URL`; OSRM public routing has no live traffic or transit support. |
| Free-Text Address Geocoding (Task 26.5) | **Not implemented** | Only numeric coordinate validation (`_is_valid_lat_lng`) is implemented in `travel_intelligence.py`. |
| CivicAssist RAG (`DOC-CIVIC-001`–`DOC-CIVIC-004`) | **Implemented and locally tested** | Local ChromaDB (`backend/data/chroma_db`) + `sentence-transformers/all-MiniLM-L6-v2` with disclosed keyword fallback; 4 sample JSON demonstration documents only (0 Markdown files ingested). |
| Civic Authority Submissions & Government Portal Integrations (Task 27.1) | **Partially implemented** *(external portals: **Implemented, external configuration required**)* | Internal assessment, `civic_authorities`, case lifecycle, and document generation are implemented and locally tested; `VerifiedPortalSubmissionChannel` and `OfficialApiSubmissionChannel` fail closed at `MANUAL_ACTION_REQUIRED` / `official_api_not_configured` for CAPTCHA/OTP/payment/login or unconfigured portal APIs. |
| Autonomous Stage Provider Operations (Task 27.2) | **Implemented and locally tested** | `0020_provider_ops`, `ProviderOperationsService`, `stage_provider_ops`, `v3_provider_ops.py`, Provider UI. |
| Autonomous Performer Operations (Task 27.3) | **Implemented and locally tested** | `0021_performer_ops`, `PerformerOperationsService`, `performer_ops`, `v3_performer_ops.py`, Performer UI. |
| Redis & Apache Kafka Runtime Dependencies | **Partially implemented** | `outbox_events` is active in PostgreSQL; `KAFKA_ENABLED=true` (`confluent-kafka`) and `REDIS_URL` (`redis`) are optional runtime infrastructure (`kafka_required=False`, `redis_required=False`) with graceful degradation when unavailable. |
| CrewAI | **Not implemented** | Absent from `backend/app/` and `backend/requirements.txt`. |
