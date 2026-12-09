# STAGE v3.0.0 — Security & Autonomy Boundaries

---

## 1. Authentication, Authorization & Ownership Isolation

- **Bearer Sessions:** `v3_auth.py` issues hashed opaque bearer tokens persisted in `user_sessions` (`stage_v3_auth_token` on the frontend).
- **Role Enforcement:** `require_pg_role([...])` enforces role boundaries (`audience`, `organiser`, `provider`, `performer`, `admin`).
- **Ownership Isolation:** All v3 services verify `resource.user_id == current_user.id` or `venue.provider_id == current_user.id` (unless `admin`), returning HTTP `403` on cross-user access across bookings, civic cases, venue operational profiles, compliance docs, staff tasks, performer portfolio assets, and application workflows.
- **Multi-Principal Delegation & Consent (Task 27.10):** Cross-principal orchestration (`principal_delegations`, migration `0022_principal_delegations`) requires explicit target-principal consent (`PENDING` -> `ACTIVE`), enforces tool/resource/expiry bounds, fails closed on `PENDING`/`REVOKED`/`EXPIRED` delegations, routes delegated step approvals to `target_user_id`, verifies post-approval `_bound_tool`/`_bound_agent`/`_bound_delegation_id` integrity, and logs `requesting_user_id`, `executing_user_id`, `target_user_id`, `delegation_id`, and `approval_reference` in `agentic_audit_logs`.
- **MCP Bridge Authorization:** `backend/app/mcp_server/device_bridge.py` enforces `Depends(verify_bridge_token)` (`X-STAGE-Bridge-Token`) and `user_consent_granted=True` on all `/tools/*` routes.

---

## 2. Gmail OAuth, Token Encryption & Attachment Security

- **Preflight Encryption Check (Task 25.7.4.2):** `start_gmail_oauth()` validates both OAuth client configuration and Fernet encryption (`_get_fernet()`) before creating OAuth state (`communication_oauth_states`) or redirecting to Google.
- **CSRF & Replay Protection:** OAuth callbacks validate single-use state tokens; outbound messages use approval content hashes, sending locks, idempotency keys, and `UNKNOWN_OUTCOME` recovery (never silently re-sending uncertain dispatches).
- **MIME Attachment Validation (Tasks 26.3 & 26.3.1):** `attachment_validator.py` validates OOXML packages (`DOCX`, `XLSX`, `PPTX`) in memory (inspecting package entries & relationships rather than trusting ZIP magic bytes alone), rejects malformed ZIPs and extension/content mismatches, and enforces attachment ownership on message association and deletion.

---

## 3. Approval Workflows, Autonomy Policies & Consequential Actions

- **Default-to-Approval:** Consequential actions — external emails, civic permission submissions (`application_submission`), commercial venue booking confirmations, Model 2 performer application submissions (unless explicitly enabled under bounded autonomy), and journey actions — require explicit `approval_id` and return HTTP `409` if unapproved.
- **Legal & Compliance Guardrails:**
  - Civic cases cannot be marked `APPROVED` without verifiable `approval_evidence.reference_id`.
  - Portal submissions encountering CAPTCHA, OTP, payment, or signature gates halt at `MANUAL_ACTION_REQUIRED`.
  - Uploaded venue compliance documents default to `UNVERIFIED`; venue compliance alone never grants event-level legal clearance.
  - Performer calendars are never blocked merely because an application is `SUBMITTED`.
  - AI agents (`stage_orchestrator` and all 7 specialists) invoke deterministic backend services and cannot bypass ownership, policy, or approval checks.
