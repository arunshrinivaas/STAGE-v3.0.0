"""PostgreSQL repository for ``performer_talent_applications``."""
from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

TalentApplicationStatus = Literal[
    "submitted",
    "under_review",
    "accepted",
    "rejected",
    "withdrawn",
]
_VALID_STATUSES = frozenset({"submitted", "under_review", "accepted", "rejected", "withdrawn"})


class TalentApplicationRecord(BaseModel):
    """Typed representation of a row in ``performer_talent_applications``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    performer_id: str
    performer_name: str
    performer_handle: str | None = None
    art_form: str
    sample_work_url: str | None = None
    statement: str | None = None
    technical_requirements: str | None = None
    status: TalentApplicationStatus = "submitted"
    status_reason: str | None = None
    applied_at: datetime
    updated_at: datetime | None = None
    withdrawn_at: datetime | None = None
    event_title: str | None = None


class TalentApplicationUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    performer_name: str | None = None
    performer_handle: str | None = None
    art_form: str | None = None
    sample_work_url: str | None = None
    statement: str | None = None
    technical_requirements: str | None = None
    status_reason: str | None = None


_APP_COLUMNS = """
    id,
    event_id,
    performer_id,
    performer_name,
    performer_handle,
    art_form,
    sample_work_url,
    statement,
    technical_requirements,
    status,
    status_reason,
    applied_at,
    updated_at,
    withdrawn_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


class TalentApplicationsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``performer_talent_applications``.

    Enforces ``UNIQUE(event_id, performer_id)`` and caller-owned ``AsyncSession``
    transactions without internal commits, rollbacks, outbox writes, or
    notifications.
    """

    async def create_application(
        self,
        *,
        event_id: str,
        performer_id: str,
        performer_name: str,
        art_form: str,
        performer_handle: str | None = None,
        sample_work_url: str | None = None,
        statement: str | None = None,
        technical_requirements: str | None = None,
        status: TalentApplicationStatus = "submitted",
        status_reason: str | None = None,
        application_id: str | None = None,
    ) -> TalentApplicationRecord:
        """Create a talent application, raising ``DuplicateEntityError`` on duplicate ``(event_id, performer_id)``."""
        if status not in _VALID_STATUSES:
            raise ValueError(f"Invalid talent application status '{status}'")

        aid = application_id or f"tapp-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        stmt = text(
            f"""
            INSERT INTO performer_talent_applications (
                id,
                event_id,
                performer_id,
                performer_name,
                performer_handle,
                art_form,
                sample_work_url,
                statement,
                technical_requirements,
                status,
                status_reason
            )
            VALUES (
                :id,
                :event_id,
                :performer_id,
                :performer_name,
                :performer_handle,
                :art_form,
                :sample_work_url,
                :statement,
                :technical_requirements,
                :status,
                :status_reason
            )
            RETURNING {_APP_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": aid,
                    "event_id": event_id,
                    "performer_id": performer_id,
                    "performer_name": performer_name,
                    "performer_handle": performer_handle,
                    "art_form": art_form,
                    "sample_work_url": sample_work_url,
                    "statement": statement,
                    "technical_requirements": technical_requirements,
                    "status": status,
                    "status_reason": status_reason,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "TalentApplication",
                    f"event_id={event_id}, performer_id={performer_id}",
                ) from exc
            raise RepositoryIntegrityError("create_talent_application", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_talent_application", type(exc).__name__) from exc

        if row is None:
            raise RepositoryQueryError("create_talent_application", "Insert did not return a row")
        return TalentApplicationRecord.model_validate(row)

    async def get_by_id(self, application_id: str) -> TalentApplicationRecord | None:
        """Retrieve a talent application by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_APP_COLUMNS}
            FROM performer_talent_applications
            WHERE id = :application_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"application_id": application_id},
            operation="get_talent_application_by_id",
        )
        return TalentApplicationRecord.model_validate(row) if row is not None else None

    async def get_by_event_and_performer(
        self,
        *,
        event_id: str,
        performer_id: str,
    ) -> TalentApplicationRecord | None:
        """Retrieve an application by its unique ``(event_id, performer_id)`` key."""
        stmt = text(
            f"""
            SELECT {_APP_COLUMNS}
            FROM performer_talent_applications
            WHERE event_id = :event_id
              AND performer_id = :performer_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id, "performer_id": performer_id},
            operation="get_talent_application_by_event_and_performer",
        )
        return TalentApplicationRecord.model_validate(row) if row is not None else None

    async def get_for_performer(
        self,
        *,
        application_id: str,
        performer_id: str,
    ) -> TalentApplicationRecord | None:
        """Retrieve an application only if owned by ``performer_id``."""
        stmt = text(
            f"""
            SELECT {_APP_COLUMNS}
            FROM performer_talent_applications
            WHERE id = :application_id
              AND performer_id = :performer_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"application_id": application_id, "performer_id": performer_id},
            operation="get_talent_application_for_performer",
        )
        return TalentApplicationRecord.model_validate(row) if row is not None else None

    async def list_for_event(
        self,
        *,
        event_id: str,
        status: TalentApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TalentApplicationRecord]:
        """List applications for ``event_id`` ordered newest first."""
        stmt = text(
            f"""
            SELECT {_APP_COLUMNS}
            FROM performer_talent_applications
            WHERE event_id = :event_id
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
            ORDER BY applied_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"event_id": event_id, "status": status, "limit": limit, "offset": offset},
            operation="list_talent_applications_for_event",
        )
        return [TalentApplicationRecord.model_validate(row) for row in rows]

    async def list_for_performer(
        self,
        *,
        performer_id: str,
        status: TalentApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TalentApplicationRecord]:
        """List applications submitted by ``performer_id`` (with ``event_title``)."""
        stmt = text(
            """
            SELECT
                pta.id,
                pta.event_id,
                pta.performer_id,
                pta.performer_name,
                pta.performer_handle,
                pta.art_form,
                pta.sample_work_url,
                pta.statement,
                pta.technical_requirements,
                pta.status,
                pta.status_reason,
                pta.applied_at,
                pta.updated_at,
                pta.withdrawn_at,
                e.title AS event_title
            FROM performer_talent_applications AS pta
            INNER JOIN events AS e
                ON pta.event_id = e.id
            WHERE pta.performer_id = :performer_id
              AND (CAST(:status AS text) IS NULL OR pta.status = CAST(:status AS text))
            ORDER BY pta.applied_at DESC, pta.id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"performer_id": performer_id, "status": status, "limit": limit, "offset": offset},
            operation="list_talent_applications_for_performer",
        )
        return [TalentApplicationRecord.model_validate(row) for row in rows]

    async def list_for_organiser_or_provider(
        self,
        *,
        user_id: str,
        status: TalentApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TalentApplicationRecord]:
        """List incoming applications for events owned by ``user_id`` (organiser or Model 2 venue provider)."""
        stmt = text(
            """
            SELECT DISTINCT
                pta.id,
                pta.event_id,
                pta.performer_id,
                pta.performer_name,
                pta.performer_handle,
                pta.art_form,
                pta.sample_work_url,
                pta.statement,
                pta.technical_requirements,
                pta.status,
                pta.status_reason,
                pta.applied_at,
                pta.updated_at,
                pta.withdrawn_at,
                e.title AS event_title
            FROM performer_talent_applications AS pta
            INNER JOIN events AS e
                ON pta.event_id = e.id
            LEFT JOIN stage_venues AS v
                ON e.venue_id = v.id
            WHERE (
                e.organiser_id = :user_id
                OR (e.event_model = 'model_2_open_talent' AND v.provider_id = :user_id)
            )
              AND (CAST(:status AS text) IS NULL OR pta.status = CAST(:status AS text))
            ORDER BY pta.applied_at DESC, pta.id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"user_id": user_id, "status": status, "limit": limit, "offset": offset},
            operation="list_talent_applications_for_organiser",
        )
        return [TalentApplicationRecord.model_validate(row) for row in rows]

    async def update_application(
        self,
        *,
        application_id: str,
        updates: TalentApplicationUpdate,
        performer_id: str | None = None,
    ) -> TalentApplicationRecord | None:
        """Apply partial updates, preserving omitted fields and allowing explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set:
            if performer_id is None:
                return await self.get_by_id(application_id)
            return await self.get_for_performer(application_id=application_id, performer_id=performer_id)

        set_clauses: list[str] = []
        params: dict[str, Any] = {"application_id": application_id}
        scalar_fields = (
            "performer_name",
            "performer_handle",
            "art_form",
            "sample_work_url",
            "statement",
            "technical_requirements",
            "status_reason",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        set_clauses.append("updated_at = NOW()")
        owner_clause = ""
        if performer_id is not None:
            owner_clause = "AND performer_id = :performer_id"
            params["performer_id"] = performer_id

        stmt = text(
            f"""
            UPDATE performer_talent_applications
            SET {', '.join(set_clauses)}
            WHERE id = :application_id
              {owner_clause}
            RETURNING {_APP_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_talent_application", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_talent_application", type(exc).__name__) from exc

        return TalentApplicationRecord.model_validate(row) if row is not None else None

    async def transition_status(
        self,
        *,
        application_id: str,
        status: TalentApplicationStatus,
        status_reason: str | None = None,
        performer_id: str | None = None,
    ) -> TalentApplicationRecord | None:
        """Transition application status, preserving withdrawn immutability."""
        if status not in _VALID_STATUSES:
            raise ValueError(f"Invalid talent application status '{status}'")

        current = (
            await self.get_for_performer(application_id=application_id, performer_id=performer_id)
            if performer_id is not None
            else await self.get_by_id(application_id)
        )
        if current is None:
            return None
        if current.status == "withdrawn" and status != "withdrawn":
            raise ValueError("Cannot update status: application has already been withdrawn")
        if current.status == "withdrawn" and status == "withdrawn":
            return current

        owner_clause = "AND performer_id = :performer_id" if performer_id is not None else ""
        params: dict[str, Any] = {
            "application_id": application_id,
            "status": status,
            "status_reason": status_reason,
        }
        if performer_id is not None:
            params["performer_id"] = performer_id

        stmt = text(
            f"""
            UPDATE performer_talent_applications
            SET status = :status,
                status_reason = COALESCE(CAST(:status_reason AS text), status_reason),
                withdrawn_at = CASE
                    WHEN :status = 'withdrawn' THEN COALESCE(withdrawn_at, NOW())
                    ELSE withdrawn_at
                END,
                updated_at = NOW()
            WHERE id = :application_id
              {owner_clause}
            RETURNING {_APP_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("transition_talent_application_status", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("transition_talent_application_status", type(exc).__name__) from exc

        return TalentApplicationRecord.model_validate(row) if row is not None else None
