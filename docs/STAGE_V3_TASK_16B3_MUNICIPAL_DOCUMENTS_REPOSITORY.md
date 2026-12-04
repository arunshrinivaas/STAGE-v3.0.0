# STAGE v3.0.0 — Task 16B3: PostgreSQL `MunicipalDocumentsRepository`

**Status:** Complete (Repository-layer implementation and tests only; SQLite remains the active runtime database)  
**Target Table:** `municipal_intimation_documents` (Alembic revision `20261203_0002_core_application_schema.py`)  
**Scope:** PostgreSQL async repository implementation, package export, unit & live PostgreSQL verification.

---

## 1. Summary of Implementation

Implemented `MunicipalDocumentsRepository` in [`backend/app/repositories/municipal_documents.py`](../backend/app/repositories/municipal_documents.py) and exported its public symbols from [`backend/app/repositories/__init__.py`](../backend/app/repositories/__init__.py):

- `MunicipalDocumentStatus` (`"Draft" | "Reviewed by organiser" | "Submitted" | "Acknowledged" | "Approved" | "Rejected"`)
- `MunicipalDocumentRecord` (Pydantic model mirroring `municipal_intimation_documents` columns)
- `MunicipalDocumentUpdate` (partial-update model using `model_fields_set` so omitted fields are preserved and explicit `None` clears nullable columns while guarding NOT NULL `JSONB` / `version` columns)
- `MunicipalDocumentsRepository(BaseAsyncRepository)`:
  - `create_document(...) -> MunicipalDocumentRecord`
  - `get_by_id(document_id: str) -> MunicipalDocumentRecord | None`
  - `get_for_organiser(*, document_id: str, organiser_id: str) -> MunicipalDocumentRecord | None`
  - `list_documents(*, organiser_id=None, event_id=None, cause_id=None, venue_id=None, status=None, generation_mode=None, limit=50, offset=0) -> list[MunicipalDocumentRecord]`
  - `update_document(*, document_id: str, updates: MunicipalDocumentUpdate, organiser_id=None, bump_version=False, history_entry=None) -> MunicipalDocumentRecord | None`
  - `transition_status(*, document_id: str, status: MunicipalDocumentStatus, reviewed_by=None, reviewed_at=None, submitted_at=None, history_entry=None, organiser_id=None) -> MunicipalDocumentRecord | None`

### Key Design & Contract Fidelity

- **No binary/object storage:** All structured JSONB payloads (`structured_data_json`, `validation_report_json`, `rag_sources_json`, `status_history_json`) and `rendered_text` are persisted directly in PostgreSQL, matching the existing `municipal_letter_service.py` contract.
- **No outbox/notification side effects:** Matches `civic_documents.py` and `municipal_letter_service.py`, which emit no outbox or notification records.
- **Caller-owned transactions:** The repository never calls `commit()` or `rollback()`, allowing atomic multi-repository transactions (e.g., alongside `EventsRepository` and `OutboxRepository`).
- **Exception translation:** Maps unique violations (`23505`) to `DuplicateEntityError`, foreign-key/check violations to `RepositoryIntegrityError`, and operational/driver failures to `RepositoryQueryError`.

---

## 2. Verification Results

Test file: [`backend/test_postgres_municipal_documents_repository.py`](../backend/test_postgres_municipal_documents_repository.py)

Executed against `LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"`:

```bash
cd "/Users/arun/Documents/STAGE/STAGE v3.0.0/backend" && \
LIVE_POSTGRES_TEST_URL="postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test" \
.venv/bin/python -m pytest -v \
  test_postgres_municipal_documents_repository.py \
  test_postgres_events_repository.py \
  test_postgres_outbox_repository.py \
  test_postgres_notification_repository.py \
  test_postgres_repository_foundation.py \
  test_postgres_core_schema.py
```

**Result:** `37 passed in 1.60s`

- **Unit tests (4 passed):**
  - Caller-owned transaction guarantee (no `commit`/`rollback`)
  - Exception translation (`DuplicateEntityError`, `RepositoryIntegrityError`, `RepositoryQueryError`)
  - Status validation and non-nullable `JSONB`/`version` `None` guards
- **Live `stage_v3_mig_test` tests (3 passed):**
  - CRUD, foreign-key constraints (`organiser_id`, `cause_id`, `event_id`, `venue_id`), duplicate ID handling, `JSONB` & `rendered_text` round-trip, and organiser ownership isolation
  - Partial updates, explicit `None` clearing, `bump_version`, `status_history_json` append, status lifecycle transitions (`Draft` → `Reviewed by organiser` → `Submitted` → `Approved`), and filtered/paginated listing
  - Rollback verification, concurrent atomic version increments (`1 → 3`), and shared transaction with `EventsRepository` and `OutboxRepository`
- **Regression suites (30 passed):**
  - `test_postgres_events_repository.py`, `test_postgres_outbox_repository.py`, `test_postgres_notification_repository.py`, `test_postgres_repository_foundation.py`, `test_postgres_core_schema.py`

---

## 3. Runtime Boundary Check

- SQLite (`stage.db`) remains the active runtime database.
- No routers (`app/routers/civic_documents.py`), services (`app/services/municipal_letter_service.py`), or Alembic migrations were modified.
