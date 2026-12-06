# STAGE v3.0.0 — Task 24B: Security Hardening & Agentic Orchestration Correctness

---

## 1. Summary of All Four Fixes

1. **FIX 1 (`v3_agentic.py`):** Restricted all `/api/v3/agentic/*` endpoints to authenticated `organiser` and `admin` roles via `_require_agentic_operator = require_pg_role(["organiser", "admin"])`, while preserving existing user ownership isolation.
2. **FIX 2 (`pg_agentic_orchestrator.py`):** Corrected dependency promotion so only `COMPLETED` satisfies `depends_on_step_ids`. Rejected (`SKIPPED`), `FAILED`, or `CANCELLED` prerequisites propagate `CANCELLED` (`step.blocked_by_dependency`) across multi-level chains, independent steps continue safely, and tasks with dependency-blocked steps transition to `REQUIRES_INPUT` instead of `COMPLETED`.
3. **FIX 3 (`pg_comms_engine.py`, `pg_agentic_orchestrator.py`):** Bound outbound communication approvals to a deterministic SHA-256 `content_hash` (`recipient_email`, `subject`, `body_text`, `attachments`), stored full reviewable previews in `agentic_approvals.proposed_payload` (without secrets), verified `content_hash` before dispatch, removed blanket `auto_approved_by_step=True` batch dispatch in `pg_dispatch_approved_communications`, and propagated approval/rejection to `communication_messages.status`.
4. **FIX 4 (`pg_agentic_policy.py`):** Enforced mandatory server-side `REQUIRE_APPROVAL` for `external_email_send` and `civic_authority_correspondence` (`_MANDATORY_APPROVAL_CATEGORIES`) and extended `_ALWAYS_APPROVAL_KEYWORDS`, ensuring `AUTO_ALLOW` cannot bypass them while `DENY` continues to block.

---

## 2. Root Cause of Each Original Defect

- **F-01:** `v3_agentic.py` used `Depends(get_pg_current_user)` instead of `require_pg_role(["organiser", "admin"])`, allowing `audience` and `performer` tokens to invoke agentic endpoints.
- **F-02:** `pg_agentic_orchestrator.py` checked `step_map[d].status in ("COMPLETED", "SKIPPED")`, treating rejected steps as satisfied prerequisites.
- **F-03:** `pg_comms_engine.py` stored only `message_id` and `recipient_email` in `proposed_payload`, and `pg_dispatch_approved_communications` iterated all outbound drafts with `auto_approved_by_step=True`. (Also fixed `v.owner_id` -> `v.provider_id` in `discover_verified_contacts()` for `StageVenueRecord`.)
- **F-05:** `_ALWAYS_APPROVAL_KEYWORDS` omitted `external_email_send` and `civic_authority_correspondence`, and `PolicyEngineService.evaluate_action()` permitted `AUTO_ALLOW` policies to bypass approval for those categories.

---

## 3. Exact Files and Functions Modified

- [`backend/app/routers/v3_agentic.py`](../backend/app/routers/v3_agentic.py): Added `_require_agentic_operator = require_pg_role(["organiser", "admin"])` across all 30 route handlers.
- [`backend/app/services/pg_agentic_orchestrator.py`](../backend/app/services/pg_agentic_orchestrator.py): Updated `_run_task_cycle_inner()`, `pg_dispatch_approved_communications` branch in `_execute_step_tool()`, and `decide_approval()`.
- [`backend/app/services/pg_comms_engine.py`](../backend/app/services/pg_comms_engine.py): Added `compute_message_content_hash()`, updated `prepare_draft()`, `dispatch_message()`, and `discover_verified_contacts()` (`v.provider_id`).
- [`backend/app/services/pg_agentic_policy.py`](../backend/app/services/pg_agentic_policy.py): Added `_MANDATORY_APPROVAL_CATEGORIES`, extended `_ALWAYS_APPROVAL_KEYWORDS`, and updated `evaluate_action()` evaluation order (`DENY` > mandatory approval > keyword overrides > policy rules).
- [`backend/test_postgres_task24b_security_orchestration.py`](../backend/test_postgres_task24b_security_orchestration.py): Added comprehensive Task 24B PostgreSQL integration test suite.

---

## 4. Authorization Design and Endpoint Coverage

All `/api/v3/agentic/*` routes (tasks, approvals, policies, schedules, schedule-items, comms OAuth/messages/accounts/threads, civic-cases) now depend on `_require_agentic_operator = require_pg_role(["organiser", "admin"])`, returning `403 Forbidden` for `audience` and `performer` roles while preserving `user_id` ownership checks (`403` across different organisers, `admin` override per `pg_auth.py` convention).

---

## 5. Dependency-State Handling and Transition Semantics

- `COMPLETED` is the sole state satisfying `depends_on_step_ids`.
- `SKIPPED`, `FAILED`, and `CANCELLED` prerequisites propagate `CANCELLED` (`output_payload={"blocked_by_step_ids": ...}`) across multi-level `PENDING` chains with `step.blocked_by_dependency` audit entries.
- Policy-denied leaf steps (`step.denied`, no `blocked_by_step_ids`) preserve `COMPLETED` task semantics when no dependent work was blocked; dependency-blocked tasks transition to `REQUIRES_INPUT` (`task.blocked_dependencies`).

---

## 6. Email Approval and Content-Integrity Mechanism

- `prepare_draft()` computes `compute_message_content_hash(recipient_email, subject, body_text, attachments)` and stores the full preview + `content_hash` in `agentic_approvals.proposed_payload` (no tokens/secrets).
- `decide_approval()` propagates `APPROVED` / `REJECTED` to the linked `communication_messages.status`.
- `dispatch_message()` verifies `appr.status == "APPROVED"` and recomputes `content_hash`, returning `409 Conflict` if content changed after approval.
- `pg_dispatch_approved_communications` dispatches only `status == "APPROVED"` messages (`auto_approved_by_step=False`).

---

## 7. Mandatory Policy Enforcement Logic

In `PolicyEngineService.evaluate_action()`:
1. Enabled `DENY` policies block immediately (`allowed=False`).
2. `_MANDATORY_APPROVAL_CATEGORIES` (`external_email_send`, `civic_authority_correspondence`) enforce `REQUIRE_APPROVAL` regardless of `AUTO_ALLOW` rules.
3. `_ALWAYS_APPROVAL_KEYWORDS` enforce `REQUIRE_APPROVAL` when instruction keywords match.
4. Safe read-only categories (`discovery_read`, `compliance_research`, `impact_analysis`, `reminder_scheduling`, `internal_notification`, `contact_discovery`) retain `AUTO_ALLOW`.

---

## 8. Database / Schema Impact

- **No database migrations required.** All approval previews and content hashes use the existing `agentic_approvals.proposed_payload` JSONB column and `communication_messages.approval_id` foreign key.

---

## 9. Tests Added or Modified

- Added [`backend/test_postgres_task24b_security_orchestration.py`](../backend/test_postgres_task24b_security_orchestration.py) (`test_task24b_authorization_dependency_email_integrity_and_policies`), covering Scenarios A–F against `stage_v3_mig_test` (with controlled `_StubEmailProvider` test double at the Gmail API boundary).

---

## 10. Exact Test Commands and Observed Results

- **Command:**
  `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task24b_security_orchestration.py test_postgres_agentic_operating_core.py test_postgres_agentic_durability_acceptance.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py test_postgres_civic_permission_management.py -v`
- **Result:** **15 passed in 10.76s** (all Task 24B scenarios + all 5 existing agentic/comms/scheduling/civic PostgreSQL suites).

---

## 11. Unverified External Integrations

- **Live Gmail API:** Tested via controlled `_StubEmailProvider` test double; live Google Gmail OAuth/SMTP credentials were not exercised in this suite.

---

## 12. Remaining Limitations and Recommended Next Task

- **Frontend Command Centre (`command/page.tsx`):** Backend-only features identified in Task 24A (Gmail OAuth connect UI, schedule item cancel/recalculate, policy `autonomyLevel` editor, approval payload preview & custom note, `runAsync: true`, `try/catch` error banners) remain for **Task 24C / 24D**.

---

## 13. Task 24B.1 — Gmail OAuth Token Refresh Regression: Root Cause & Repair

### 13.1 Exact Root Cause

1. During `pg_prepare_communications_drafts` (Step 4) and `pg_dispatch_approved_communications` (Step 5) inside a single transaction, `prepare_draft()` creates per-message `agentic_approvals` rows on Step 4 (`proposed_payload.message_id` set) and `run_task_cycle()` creates the dispatch-gate approval on Step 5 (`"Dispatch approved external correspondence"`, `proposed_payload.message_id` absent).
2. `AgenticRepository.list_approvals_for_user()` orders by `ORDER BY created_at DESC, id DESC`. Because all approvals created within the same PostgreSQL transaction share an identical `created_at` timestamp, their relative order is governed by random UUID `id DESC`.
3. Whenever Step 5's approval sorted ahead of one or more valid-recipient draft approvals (such as `civic_authority` `permits.chennai@gov.example.org`), `test_e2e_comms_oauth_approval_dispatch_reply_and_followup_cancel` called `decide_approval()` on Step 5 **before** those drafts were approved:
   - Step 5 (`pg_dispatch_approved_communications`) skipped unapproved drafts, marked Step 5 `COMPLETED`, and transitioned the task to `COMPLETED` (with `provider.refresh_calls == 0` when no already-approved draft had a valid recipient email).
   - Subsequent `decide_approval()` calls on the remaining draft approvals updated `communication_messages.status = "APPROVED"`, reset Step 4 (`pg_prepare_communications_drafts`) instead of dispatching, and `run_task_cycle()` returned immediately because the task was already `COMPLETED`.

### 13.2 Repair Implemented

- **File modified:** [`backend/app/services/pg_agentic_orchestrator.py`](../backend/app/services/pg_agentic_orchestrator.py) (`AgenticOrchestratorService.decide_approval()`).
- **Behaviour:**
  - When `approval.proposed_payload` contains `message_id` (a per-message draft approval):
    - `communication_messages.status` is still updated to `"APPROVED"` or `"REJECTED"`.
    - Step 4 (`pg_prepare_communications_drafts`) is no longer reset to `READY` or `SKIPPED`.
    - If `approved=True` and the task's `pg_dispatch_approved_communications` step is already `COMPLETED` (meaning the user already approved the dispatch gate earlier), `decide_approval()` dispatches **only that newly-approved `message_id`** via `AutonomousCommsService.dispatch_message(..., auto_approved_by_step=False)`.
  - Step-level approvals (`message_id` absent) retain the exact Task 24B step-transition and dependency-propagation semantics.

### 13.3 Task 24B Security Guarantees Preserved

- No implicit batch approval (`auto_approved_by_step=False` remains enforced; unapproved drafts stay `AWAITING_APPROVAL`).
- `content_hash` verification, OAuth token refresh & encryption, ownership checks, and mandatory `external_email_send` / `civic_authority_correspondence` policy gates remain unchanged.

### 13.4 Post-Repair Verification

- **Standalone test (3 consecutive runs):** `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_autonomous_comms.py::test_e2e_comms_oauth_approval_dispatch_reply_and_followup_cancel -q` -> **1 passed** on all 3 runs.
- **Full 15-test regression suite:** `cd backend && LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@localhost:5432/stage_v3_mig_test" .venv/bin/pytest test_postgres_task24b_security_orchestration.py test_postgres_agentic_operating_core.py test_postgres_agentic_durability_acceptance.py test_postgres_autonomous_comms.py test_postgres_autonomous_scheduling.py test_postgres_civic_permission_management.py -v` -> **15 passed in 11.93s**.
