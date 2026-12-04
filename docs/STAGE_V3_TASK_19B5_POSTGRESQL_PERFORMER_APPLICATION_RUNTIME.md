# STAGE v3.0.0 — Task 19B5: PostgreSQL-Native Performer Opportunities & Applications Runtime

## 1. Existing Repository & Schema Capabilities

- `TalentApplicationsRepository` (`backend/app/repositories/talent_applications.py`): `create_application`, `get_by_id`, `get_by_event_and_performer`, `get_for_performer`, `list_for_event`, `list_for_performer`, `list_for_organiser_or_provider`, `update_application`, `transition_status`.
- PostgreSQL `performer_talent_applications` table enforces `UNIQUE(event_id, performer_id)` (`uq_talent_apps_event_performer`) and `status IN ('submitted', 'under_review', 'accepted', 'rejected', 'withdrawn')`.
- `EventsRepository`, `StageVenuesRepository`, `PerformerProfilesRepository`, `NotificationRepository`, `OutboxRepository`, and `CacheMetadataRepository` provide all remaining persistence, lookup, and side-effect primitives without any schema or Alembic changes.

## 2. Exact Files Created & Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| `backend/app/services/pg_talent.py` | Created | `PostgresTalentService` for Model 2 Open Talent opportunity lifecycle, performer applications, concurrency-safe capacity/selection enforcement, and atomic event-performer association |
| `backend/app/routers/v3_talent.py` | Created | FastAPI routers exposing `/api/v3/talent/*`, `/api/v3/opportunities/*`, and `/api/v3/applications/*` |
| `backend/app/main.py` | Modified | Registered `v3_talent_router`, `v3_opportunities_router`, and `v3_applications_router` |
| `backend/test_postgres_talent_runtime_api.py` | Created | Route registration, fail-closed `503`, opportunity CRUD/filters/lifecycle, application submission/duplicate/withdraw/review, concurrent acceptance, capacity limit, outbox, notification, and rollback tests |
| `docs/STAGE_V3_TASK_19B5_POSTGRESQL_PERFORMER_APPLICATION_RUNTIME.md` | Created | Task 19B5 completion report |

## 3. Endpoint Inventory & Request/Response Contracts

All handlers are exposed on both `/api/v3/talent/...` (matching frontend `api.ts`) and `/api/v3/opportunities/...` / `/api/v3/applications/...`:

| Method | Paths | Auth / Role | Contract |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v3/talent/opportunities`, `/api/v3/opportunities` | Optional Bearer | `List[EventResponse]` (filters: `venue_id`, `category`, `date`, `city`, `availability`, `limit`, `offset`) |
| `GET` | `/api/v3/talent/opportunities/my`, `/api/v3/opportunities/my` | Bearer (`organiser`, `provider`, `admin`) | `List[EventResponse]` |
| `POST` | `/api/v3/talent/opportunities`, `/api/v3/opportunities` | Bearer (`organiser`, `provider`, `admin`) | `EventCreate` (`model_2_open_talent`, valid `venueId`) -> `EventResponse` (`201`) |
| `GET` | `/api/v3/talent/opportunities/{event_id}`, `/api/v3/opportunities/{event_id}` | Optional Bearer | `EventResponse` (`404` if inactive/unpublished for non-owner) |
| `PUT` | `/api/v3/talent/opportunities/{event_id}`, `/api/v3/opportunities/{event_id}` | Bearer (owner or `admin`) | `EventUpdate` -> `EventResponse` |
| `POST` | `/api/v3/talent/opportunities/{event_id}/publish`, `/api/v3/opportunities/{event_id}/publish` | Bearer (owner or `admin`) | Optional `EventCancelRequest` -> `EventResponse` |
| `POST` | `/api/v3/talent/opportunities/{event_id}/unpublish`, `/api/v3/opportunities/{event_id}/unpublish` | Bearer (owner or `admin`) | Optional `EventCancelRequest` -> `EventResponse` |
| `POST` | `/api/v3/talent/opportunities/{event_id}/close`, `/api/v3/opportunities/{event_id}/close` | Bearer (owner or `admin`) | Optional `EventCancelRequest` -> `EventResponse` |
| `POST` | `/api/v3/talent/opportunities/{event_id}/apply`, `/api/v3/opportunities/{event_id}/apply` | Bearer (`performer`, `admin`) | `TalentApplicationCreate` -> `TalentApplicationResponse` (`201`) |
| `GET` | `/api/v3/talent/opportunities/{event_id}/applications`, `/api/v3/opportunities/{event_id}/applications` | Bearer (owner or `admin`) | `List[TalentApplicationResponse]` |
| `GET` | `/api/v3/talent/applications/my`, `/api/v3/applications/my` | Bearer (`performer`, `admin`) | `List[TalentApplicationResponse]` |
| `GET` | `/api/v3/talent/applications/incoming`, `/api/v3/applications/incoming` | Bearer (`organiser`, `provider`, `admin`) | `List[TalentApplicationResponse]` |
| `GET` | `/api/v3/talent/applications/{application_id}`, `/api/v3/applications/{application_id}` | Bearer (applicant, owner, or `admin`) | `TalentApplicationResponse` |
| `POST` | `/api/v3/talent/applications/{application_id}/withdraw`, `/api/v3/applications/{application_id}/withdraw` | Bearer (applicant or `admin`) | Optional `TalentApplicationWithdrawRequest` -> `TalentApplicationResponse` |
| `PATCH` | `/api/v3/talent/applications/{application_id}/status`, `/api/v3/applications/{application_id}/status` | Bearer (owner or `admin`) | `TalentApplicationStatusUpdate` (`under_review`, `accepted`, `rejected`) -> `TalentApplicationResponse` |

## 4. Opportunity Lifecycle

- **Create (`POST`):** Requires `event_model = 'model_2_open_talent'` and a valid, published, available `venueId` (providers must own the venue). Delegates to `PostgresEventManagementService.create_event`, preserving Model 2 free-entry defaults (`free_rsvp` / `open_walkin`).
- **Publish / Unpublish:** Toggles `opportunity_status` (`published` / `unpublished`) in `STAGE_MODEL` metadata; unpublished opportunities are hidden from public discovery and reject new applications (`400`).
- **Close (`POST /close`):** Transitions `events.status` to `completed` and `opportunity_status` to `closed` (idempotent), increments `events` and `talent` cache generations, and records `opportunity.closed` in `event_outbox`.

## 5. Application Lifecycle & Transition Rules

- **Submit:** Starts in `submitted`. Rejects non-Model-2 events (`400`), inactive/unpublished/closed opportunities (`400`), duplicate `(event_id, performer_id)` applications (`409`), and submissions beyond `MAX_APPLICATIONS_PER_SHOWCASE = 10` (`400`).
- **Withdraw:** Allowed for the applying performer (or `admin`). Idempotent if already `withdrawn`. Once `withdrawn`, subsequent status reviews are rejected (`400`).
- **Review (`under_review`, `accepted`, `rejected`):** Allowed only for the opportunity owner or `admin`. Idempotent when target status equals current status (no duplicate outbox or notifications).

## 6. Authorization & Ownership Matrix

| Action | `performer` | `provider` | `organiser` | `audience` | `admin` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Public opportunity discovery | Yes | Yes | Yes | Yes | Yes |
| Create/update/publish/close opportunity | No (`403`) | Own venue (`403` otherwise) | Own event (`403` otherwise) | No (`403`) | Yes |
| Submit / list own / withdraw application | Own only (`403` otherwise) | No (`403`) | No (`403`) | No (`403`) | Yes |
| List incoming / event applications / review | No (`403`) | Own Model 2 venue/event | Own event | No (`403`) | Yes |
| Inspect single application | Own application | Own opportunity | Own opportunity | No (`403`) | Yes |

- PostgreSQL unavailability fails closed with HTTP `503` via `get_pg_db_required()`.

## 7. Concurrency & Capacity Enforcement

- Both `submit_application` and `update_application_status` acquire a row-level lock on the parent `events` row (`SELECT id FROM events WHERE id = :eid FOR UPDATE`) inside the transaction.
- `submit_application` enforces `MAX_APPLICATIONS_PER_SHOWCASE = 10` across `('submitted', 'under_review', 'accepted')` applications plus `UNIQUE(event_id, performer_id)`.
- `update_application_status` enforces `MAX_ACCEPTED_PERFORMERS_PER_SHOWCASE = 1` on `accepted` transitions; concurrent acceptances serialize cleanly so one succeeds (`200`) and the competing acceptance receives `409`.

## 8. Event Integration Behavior

- On `accepted`, `PostgresTalentService.update_application_status` atomically updates `events.performer_id`, `events.performer_name`, and `events.performer_handle` within the same transaction, associating the accepted performer with the Model 2 showcase for audience discovery.
- Model 1 (`paid_pass`, 70/15/15) and Model 3 (100% cause donation) rules remain completely untouched.

## 9. Transaction, Outbox & Notification Consistency

- All operations share the request `AsyncSession` transaction (zero repository commits/rollbacks).
- Outbox events: `opportunity.closed`, `talent_application.submitted`, `talent_application.withdrawn`, `talent_application.status_changed`.
- Notifications: deduplicated provider notification on submission (`talent_application.submitted:{recipient}:{app_id}`) and performer notification on review (`talent_application.{status}:{performer}:{app_id}`).
- Cache metadata: increments `talent` (and `events` on acceptance/close) in `platform_cache_metadata`.

## 10. Frontend Compatibility Findings

- `frontend/src/services/api.ts` calls `/api/talent/opportunities*` and `/api/talent/applications*` using `TalentApplicationCreate`, `TalentApplicationStatusUpdate`, `TalentApplicationWithdrawRequest`, `TalentApplicationResponse`, and `EventResponse`. All `/api/v3/talent/*` routes match these exact paths and camelCase contracts.

## 11. Exact Test Commands & Results

Executed against isolated PostgreSQL database `stage_v3_mig_test` (`LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`):

1. `pytest backend/test_postgres_talent_runtime_api.py -v -W ignore --tb=short`
   - **Result:** `2 passed in 3.20s`
2. Regression suite (`test_postgres_talent_runtime_api.py`, `test_postgres_talent_applications_repository.py`, `test_postgres_event_management_api.py`, `test_postgres_cause_management_api.py`, `test_postgres_venue_management_api.py`, `test_postgres_discovery_api.py`, `test_postgres_booking_workflow.py`, `test_postgres_financial_workflow.py`, `test_postgres_auth_service.py`):
   - **Result:** `22 passed in 12.87s`

## 12. Deferred Items & Limitations

- Frontend `api.ts` cutover from `/api/talent/*` to `/api/v3/talent/*` is deferred to the frontend migration task.
- Legacy SQLite router (`backend/app/routers/talent.py`) remains untouched.

**Final Verdict:** **PASS**
