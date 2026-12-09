# STAGE v3.0.0 — Database Reference

PostgreSQL 16 (with `pgvector`) is the authoritative persistence layer for STAGE v3.0.0, managed via Alembic migrations (`backend/alembic/versions/`).

---

## 1. Alembic Migration History (`0001` – `0022_principal_delegations`)

| Revision | Summary |
|---|---|
| `0001_enable_pgvector` | Enables `pgvector` extension (`vector(384)`). |
| `0002_core_schema` | Core application schema: `users`, `user_sessions`, `user_settings`, `user_reminders`, `stage_venues`, `performer_profiles`, `causes`, `events` (with `ck_events_canonical_matrix`), `bookings`, `digital_passes`, `pass_checkins`, `contributions`, `financial_settlements`, `settlement_allocations`, `settlement_ledger`, `outbox_events`, `kafka_processed_events`, `dead_letters`, `notifications`, `performer_talent_applications`, `municipal_intimation_documents`, etc. |
| `0003_identity_sessions` – `0004_users_username` | Hashed opaque bearer tokens & nullable unique `username`. |
| `0005_agentic_operating_core` – `0006_agentic_leases` | `agentic_tasks`, `agentic_steps`, `agentic_approvals`, `agentic_policies`, durable worker leases. |
| `0007_autonomous_scheduling` | Scheduling objectives & calendar sync items. |
| `0008_autonomous_communications` – `0009_gmail_history_sync` | `communication_accounts`, `communication_threads`, `communication_messages`, `communication_oauth_states`, Gmail `history_cursor`. |
| `0010_civic_permission_cases` | `civic_permission_cases`, `civic_permission_case_activities` (Task 21D). |
| `0011_venueview_foundation` – `0012_venueview_seat_holds` | VenueView 3D layouts & concurrency-safe temporary seat/GA holds. |
| `0013_autonomous_journeys` | `autonomous_journeys`, `journey_actions`, `journey_audit_logs` (Task 25). |
| `0014_travel_intelligence` | Travel provenance columns & `user_travel_origins` (Task 25.6). |
| `0015_gmail_hardening` – `0016_journey_unknown_outcome` | Encrypted OAuth tokens, sending locks, `UNKNOWN_OUTCOME` status (Task 25.7). |
| `0017_comms_attachments` | `communication_attachments` for owner-isolated Gmail MIME attachments (Task 26.3). |
| `0018_user_timezone` | `timezone` IANA preference column on `user_settings` (Task 26.4). |
| `0019_civic_lifecycle` | `civic_authorities` registry + 9 lifecycle columns on `civic_permission_cases` (Task 27.1). |
| `0020_provider_ops` | `venue_operations_profiles`, `venue_recurring_availability`, `venue_availability_slots`, `venue_booking_requests`, `venue_compliance_documents`, `venue_preparation_checklists`, `venue_staff_tasks` (Task 27.2). |
| `0021_performer_ops` | `performer_operations_profiles`, `performer_portfolio_assets`, `performer_opportunity_matches`, `performer_application_workflows`, `performer_calendar_commitments` (Task 27.3). |
| `0022_principal_delegations` | `principal_delegations` table (`PENDING`/`ACTIVE`/`REVOKED`/`EXPIRED`, consent evidence, revocation history) and `agentic_task_steps.delegation_id` FK (Task 27.10). |

---

## 2. Key Constraints & Consistency Guarantees

- **Event Model & Ticketing Matrix (`events.ck_events_canonical_matrix`):** Enforces valid `(event_model, ticketing_type)` combinations (`model_1_commercial` -> `paid_pass`; `model_2_open_talent` -> `free_rsvp | open_walkin`; `model_3_cause_driven` -> `free_rsvp | open_walkin | paid_pass`).
- **Financial Integrity (`financial_settlements`, `settlement_allocations`, `settlement_ledger`):** Deterministic `Decimal` accounting with `is_simulated = true`.
- **Venue Slot Concurrency (`venue_availability_slots`):** `ProviderOperationsRepository.create_slot_atomic` locks the parent `stage_venues` row (`FOR UPDATE`) and rejects overlapping active slots including setup/teardown buffers.
- **Duplicate Application Prevention (`uq_perf_app_wf_event`):** Unique index on `(user_id, event_id)` in `performer_application_workflows` plus `FOR UPDATE` event locking in `PostgresTalentService.submit_application`.
- **Transactional Outbox (`outbox_events`):** Written inside the same PostgreSQL transaction as domain mutations; optionally relayed to Kafka.

---

## 3. Legacy SQLite Status

SQLite (`stage.db`) is **not** removed from the codebase; it remains initialized in `main.py` lifespan for legacy router compatibility and UCG/help endpoints, while all active frontend business operations target PostgreSQL `/api/v3/*`.
