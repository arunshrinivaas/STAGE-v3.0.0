"""PostgreSQL repository for ``municipal_intimation_documents``."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

MunicipalDocumentStatus = Literal[
    "Draft",
    "Reviewed by organiser",
    "Submitted",
    "Acknowledged",
    "Approved",
    "Rejected",
]
_VALID_DOC_STATUSES = frozenset(
    {"Draft", "Reviewed by organiser", "Submitted", "Acknowledged", "Approved", "Rejected"}
)


def _coerce_json_dict(value: Any, *, field_name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError(f"{field_name} must decode to a JSON object")
        return parsed
    if isinstance(value, dict):
        return value
    raise TypeError(f"Unsupported {field_name} type: {type(value).__name__}")


def _coerce_json_list(value: Any, *, field_name: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value)
        if not isinstance(parsed, list):
            raise ValueError(f"{field_name} must decode to a JSON list")
        return parsed
    if isinstance(value, list):
        return value
    raise TypeError(f"Unsupported {field_name} type: {type(value).__name__}")


class MunicipalDocumentRecord(BaseModel):
    """Typed representation of a row in ``municipal_intimation_documents``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    cause_id: str | None = None
    event_id: str | None = None
    venue_id: str | None = None
    organiser_id: str
    title: str
    status: MunicipalDocumentStatus = "Draft"
    version: int = 1
    structured_data_json: dict[str, Any] = Field(default_factory=dict)
    rendered_text: str
    validation_report_json: dict[str, Any] = Field(default_factory=dict)
    rag_sources_json: list[Any] = Field(default_factory=list)
    generation_mode: str = "deterministic_template"
    model_used: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    submitted_at: datetime | None = None
    status_history_json: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @field_validator("structured_data_json", mode="before")
    @classmethod
    def _coerce_structured(cls, value: Any) -> dict[str, Any]:
        return _coerce_json_dict(value, field_name="structured_data_json")

    @field_validator("validation_report_json", mode="before")
    @classmethod
    def _coerce_validation(cls, value: Any) -> dict[str, Any]:
        return _coerce_json_dict(value, field_name="validation_report_json")

    @field_validator("rag_sources_json", mode="before")
    @classmethod
    def _coerce_rag(cls, value: Any) -> list[Any]:
        return _coerce_json_list(value, field_name="rag_sources_json")

    @field_validator("status_history_json", mode="before")
    @classmethod
    def _coerce_history(cls, value: Any) -> list[dict[str, Any]]:
        return [dict(x) for x in _coerce_json_list(value, field_name="status_history_json")]


class MunicipalDocumentUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    cause_id: str | None = None
    event_id: str | None = None
    venue_id: str | None = None
    title: str | None = None
    status: MunicipalDocumentStatus | None = None
    version: int | None = None
    structured_data_json: dict[str, Any] | None = None
    rendered_text: str | None = None
    validation_report_json: dict[str, Any] | None = None
    rag_sources_json: list[Any] | None = None
    generation_mode: str | None = None
    model_used: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    submitted_at: datetime | None = None


_DOC_COLUMNS = """
    id,
    cause_id,
    event_id,
    venue_id,
    organiser_id,
    title,
    status,
    version,
    structured_data_json,
    rendered_text,
    validation_report_json,
    rag_sources_json,
    generation_mode,
    model_used,
    reviewed_by,
    reviewed_at,
    submitted_at,
    status_history_json,
    created_at,
    updated_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


class MunicipalDocumentsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``municipal_intimation_documents``.

    Stores structured JSONB payloads and ``rendered_text`` directly in
    PostgreSQL without binary object storage or internal commits/rollbacks.
    """

    async def create_document(
        self,
        *,
        organiser_id: str,
        title: str,
        structured_data_json: dict[str, Any],
        rendered_text: str,
        validation_report_json: dict[str, Any],
        rag_sources_json: list[Any],
        cause_id: str | None = None,
        event_id: str | None = None,
        venue_id: str | None = None,
        status: MunicipalDocumentStatus = "Draft",
        version: int = 1,
        generation_mode: str = "deterministic_template",
        model_used: str | None = None,
        status_history_json: list[dict[str, Any]] | None = None,
        document_id: str | None = None,
    ) -> MunicipalDocumentRecord:
        """Insert a municipal intimation document record."""
        if status not in _VALID_DOC_STATUSES:
            raise ValueError(f"Invalid municipal document status '{status}'")

        did = document_id or f"mdoc-{uuid.uuid4().hex[:12]}"
        stmt = text(
            f"""
            INSERT INTO municipal_intimation_documents (
                id,
                cause_id,
                event_id,
                venue_id,
                organiser_id,
                title,
                status,
                version,
                structured_data_json,
                rendered_text,
                validation_report_json,
                rag_sources_json,
                generation_mode,
                model_used,
                status_history_json
            )
            VALUES (
                :id,
                :cause_id,
                :event_id,
                :venue_id,
                :organiser_id,
                :title,
                :status,
                :version,
                CAST(:structured_data_json AS jsonb),
                :rendered_text,
                CAST(:validation_report_json AS jsonb),
                CAST(:rag_sources_json AS jsonb),
                :generation_mode,
                :model_used,
                CAST(:status_history_json AS jsonb)
            )
            RETURNING {_DOC_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": did,
                    "cause_id": cause_id,
                    "event_id": event_id,
                    "venue_id": venue_id,
                    "organiser_id": organiser_id,
                    "title": title,
                    "status": status,
                    "version": version,
                    "structured_data_json": json.dumps(structured_data_json, default=str),
                    "rendered_text": rendered_text,
                    "validation_report_json": json.dumps(validation_report_json, default=str),
                    "rag_sources_json": json.dumps(rag_sources_json, default=str),
                    "generation_mode": generation_mode,
                    "model_used": model_used,
                    "status_history_json": json.dumps(status_history_json or [], default=str),
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("MunicipalDocument", f"id={did}") from exc
            raise RepositoryIntegrityError("create_municipal_document", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_municipal_document", type(exc).__name__) from exc

        if row is None:
            raise RepositoryQueryError("create_municipal_document", "Insert did not return a row")
        return MunicipalDocumentRecord.model_validate(row)

    async def get_by_id(self, document_id: str) -> MunicipalDocumentRecord | None:
        """Retrieve a municipal document by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_DOC_COLUMNS}
            FROM municipal_intimation_documents
            WHERE id = :document_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"document_id": document_id},
            operation="get_municipal_document_by_id",
        )
        return MunicipalDocumentRecord.model_validate(row) if row is not None else None

    async def get_for_organiser(
        self,
        *,
        document_id: str,
        organiser_id: str,
    ) -> MunicipalDocumentRecord | None:
        """Retrieve a municipal document only if owned by ``organiser_id``."""
        stmt = text(
            f"""
            SELECT {_DOC_COLUMNS}
            FROM municipal_intimation_documents
            WHERE id = :document_id
              AND organiser_id = :organiser_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"document_id": document_id, "organiser_id": organiser_id},
            operation="get_municipal_document_for_organiser",
        )
        return MunicipalDocumentRecord.model_validate(row) if row is not None else None

    async def list_documents(
        self,
        *,
        organiser_id: str | None = None,
        event_id: str | None = None,
        cause_id: str | None = None,
        venue_id: str | None = None,
        status: MunicipalDocumentStatus | None = None,
        generation_mode: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MunicipalDocumentRecord]:
        """List municipal documents with optional organiser, event, cause, venue, and status filters."""
        stmt = text(
            f"""
            SELECT {_DOC_COLUMNS}
            FROM municipal_intimation_documents
            WHERE (CAST(:organiser_id AS text) IS NULL OR organiser_id = CAST(:organiser_id AS text))
              AND (CAST(:event_id AS text) IS NULL OR event_id = CAST(:event_id AS text))
              AND (CAST(:cause_id AS text) IS NULL OR cause_id = CAST(:cause_id AS text))
              AND (CAST(:venue_id AS text) IS NULL OR venue_id = CAST(:venue_id AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:generation_mode AS text) IS NULL OR generation_mode = CAST(:generation_mode AS text))
            ORDER BY updated_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "organiser_id": organiser_id,
                "event_id": event_id,
                "cause_id": cause_id,
                "venue_id": venue_id,
                "status": status,
                "generation_mode": generation_mode,
                "limit": limit,
                "offset": offset,
            },
            operation="list_municipal_documents",
        )
        return [MunicipalDocumentRecord.model_validate(row) for row in rows]

    async def update_document(
        self,
        *,
        document_id: str,
        updates: MunicipalDocumentUpdate,
        organiser_id: str | None = None,
        bump_version: bool = False,
        history_entry: dict[str, Any] | None = None,
    ) -> MunicipalDocumentRecord | None:
        """Apply partial updates, preserving omitted fields and allowing explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set and not bump_version and history_entry is None:
            if organiser_id is None:
                return await self.get_by_id(document_id)
            return await self.get_for_organiser(document_id=document_id, organiser_id=organiser_id)

        set_clauses: list[str] = []
        params: dict[str, Any] = {"document_id": document_id}

        scalar_fields = (
            "cause_id",
            "event_id",
            "venue_id",
            "title",
            "status",
            "rendered_text",
            "generation_mode",
            "model_used",
            "reviewed_by",
            "reviewed_at",
            "submitted_at",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        for json_field in ("structured_data_json", "validation_report_json", "rag_sources_json"):
            if json_field in fields_set:
                val = getattr(updates, json_field)
                if val is None:
                    raise ValueError(f"{json_field} is NOT NULL and cannot be cleared to None")
                set_clauses.append(f"{json_field} = CAST(:{json_field} AS jsonb)")
                params[json_field] = json.dumps(val, default=str)

        if "version" in fields_set:
            if updates.version is None:
                raise ValueError("version is NOT NULL and cannot be cleared to None")
            set_clauses.append("version = :version")
            params["version"] = updates.version
        elif bump_version:
            set_clauses.append("version = version + 1")

        if history_entry is not None:
            set_clauses.append("status_history_json = status_history_json || CAST(:history_entry AS jsonb)")
            params["history_entry"] = json.dumps([history_entry], default=str)

        set_clauses.append("updated_at = NOW()")
        owner_clause = ""
        if organiser_id is not None:
            owner_clause = "AND organiser_id = :organiser_id"
            params["organiser_id"] = organiser_id

        stmt = text(
            f"""
            UPDATE municipal_intimation_documents
            SET {', '.join(set_clauses)}
            WHERE id = :document_id
              {owner_clause}
            RETURNING {_DOC_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_municipal_document", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_municipal_document", type(exc).__name__) from exc

        return MunicipalDocumentRecord.model_validate(row) if row is not None else None

    async def transition_status(
        self,
        *,
        document_id: str,
        status: MunicipalDocumentStatus,
        reviewed_by: str | None = None,
        reviewed_at: datetime | None = None,
        submitted_at: datetime | None = None,
        history_entry: dict[str, Any] | None = None,
        organiser_id: str | None = None,
    ) -> MunicipalDocumentRecord | None:
        """Transition document status and optionally update review/submission timestamps and history."""
        if status not in _VALID_DOC_STATUSES:
            raise ValueError(f"Invalid municipal document status '{status}'")

        upd_kwargs: dict[str, Any] = {"status": status}
        if reviewed_by is not None:
            upd_kwargs["reviewed_by"] = reviewed_by
        if reviewed_at is not None:
            upd_kwargs["reviewed_at"] = reviewed_at
        if submitted_at is not None:
            upd_kwargs["submitted_at"] = submitted_at

        return await self.update_document(
            document_id=document_id,
            updates=MunicipalDocumentUpdate(**upd_kwargs),
            organiser_id=organiser_id,
            history_entry=history_entry,
        )
