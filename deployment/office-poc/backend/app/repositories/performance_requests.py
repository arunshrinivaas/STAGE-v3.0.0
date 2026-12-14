"""PostgreSQL repository for ``performance_requests``."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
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

PerformanceRequestStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "returned",
    "withdrawn",
]
_VALID_STATUSES = frozenset({"pending", "approved", "rejected", "returned", "withdrawn"})


class PerformanceRequestRecord(BaseModel):
    """Typed representation of a row in ``performance_requests``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    performer_id: str
    performer_name: str
    performer_handle: str
    title: str
    art_form: str
    preferred_location: str
    venue_id: str | None = None
    venue_name: str | None = None
    date: str
    time: str | None = None
    expected_audience_size: int
    budget: Decimal
    currency: str = "₹"
    description: str
    status: PerformanceRequestStatus = "pending"
    review_note: str | None = None
    created_at: str
    technical_rider: str | None = None
    duration_minutes: int | None = 60
    notes: str | None = None
    updated_at: datetime | None = None
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    withdrawn_at: datetime | None = None
    withdrawal_reason: str | None = None

    @field_validator("status_history", mode="before")
    @classmethod
    def _coerce_status_history(cls, value: Any) -> list[dict[str, Any]]:
        if value is None:
            return []
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, list):
                raise ValueError("status_history must decode to a JSON list")
            return [dict(x) for x in parsed]
        if isinstance(value, list):
            return [dict(x) for x in value]
        raise TypeError(f"Unsupported status_history type: {type(value).__name__}")


class PerformanceRequestUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    title: str | None = None
    art_form: str | None = None
    preferred_location: str | None = None
    venue_id: str | None = None
    venue_name: str | None = None
    date: str | None = None
    time: str | None = None
    expected_audience_size: int | None = None
    budget: Decimal | None = None
    currency: str | None = None
    description: str | None = None
    review_note: str | None = None
    technical_rider: str | None = None
    duration_minutes: int | None = None
    notes: str | None = None


_REQUEST_COLUMNS = """
    id,
    performer_id,
    performer_name,
    performer_handle,
    title,
    art_form,
    preferred_location,
    venue_id,
    venue_name,
    date,
    time,
    expected_audience_size,
    budget,
    currency,
    description,
    status,
    review_note,
    created_at,
    technical_rider,
    duration_minutes,
    notes,
    updated_at,
    status_history,
    withdrawn_at,
    withdrawal_reason
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _quantize_budget(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


class PerformanceRequestsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``performance_requests``.

    Strictly transaction-neutral and side-effect-free: never calls ``commit()``,
    ``rollback()``, outbox writes, or notifications. Callers coordinate
    ``OutboxRepository.record_event()`` and notifications in the same
    ``AsyncSession`` transaction.
    """

    async def create_request(
        self,
        *,
        performer_id: str,
        performer_name: str,
        performer_handle: str,
        title: str,
        art_form: str,
        preferred_location: str,
        date: str,
        expected_audience_size: int,
        budget: Decimal | int | float | str,
        description: str,
        venue_id: str | None = None,
        venue_name: str | None = None,
        time_str: str | None = None,
        currency: str = "₹",
        status: PerformanceRequestStatus = "pending",
        review_note: str | None = None,
        created_at: str | None = None,
        technical_rider: str | None = None,
        duration_minutes: int | None = 60,
        notes: str | None = None,
        status_history: list[dict[str, Any]] | None = None,
        request_id: str | None = None,
        on_conflict_ignore: bool = False,
    ) -> PerformanceRequestRecord | None:
        """Create a performance request in ``performance_requests``."""
        if status not in _VALID_STATUSES:
            raise ValueError(f"Invalid performance request status '{status}'")

        rid = request_id or f"req-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        created_ts = created_at or datetime.now(timezone.utc).isoformat()
        budget_dec = _quantize_budget(budget)
        conflict_clause = "ON CONFLICT (id) DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO performance_requests (
                id,
                performer_id,
                performer_name,
                performer_handle,
                title,
                art_form,
                preferred_location,
                venue_id,
                venue_name,
                date,
                time,
                expected_audience_size,
                budget,
                currency,
                description,
                status,
                review_note,
                created_at,
                technical_rider,
                duration_minutes,
                notes,
                status_history
            )
            VALUES (
                :id,
                :performer_id,
                :performer_name,
                :performer_handle,
                :title,
                :art_form,
                :preferred_location,
                :venue_id,
                :venue_name,
                :date,
                :time,
                :expected_audience_size,
                :budget,
                :currency,
                :description,
                :status,
                :review_note,
                :created_at,
                :technical_rider,
                :duration_minutes,
                :notes,
                CAST(:status_history AS jsonb)
            )
            {conflict_clause}
            RETURNING {_REQUEST_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": rid,
                    "performer_id": performer_id,
                    "performer_name": performer_name,
                    "performer_handle": performer_handle,
                    "title": title,
                    "art_form": art_form,
                    "preferred_location": preferred_location,
                    "venue_id": venue_id,
                    "venue_name": venue_name,
                    "date": date,
                    "time": time_str,
                    "expected_audience_size": expected_audience_size,
                    "budget": budget_dec,
                    "currency": currency,
                    "description": description,
                    "status": status,
                    "review_note": review_note,
                    "created_at": created_ts,
                    "technical_rider": technical_rider,
                    "duration_minutes": duration_minutes,
                    "notes": notes,
                    "status_history": json.dumps(status_history or [], default=str),
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("PerformanceRequest", f"id={rid}") from exc
            raise RepositoryIntegrityError("create_performance_request", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_performance_request", type(exc).__name__) from exc

        return PerformanceRequestRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, request_id: str) -> PerformanceRequestRecord | None:
        """Retrieve a performance request by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_REQUEST_COLUMNS}
            FROM performance_requests
            WHERE id = :request_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"request_id": request_id},
            operation="get_performance_request_by_id",
        )
        return PerformanceRequestRecord.model_validate(row) if row is not None else None

    async def get_for_performer(
        self,
        *,
        request_id: str,
        performer_id: str,
    ) -> PerformanceRequestRecord | None:
        """Retrieve a performance request only if owned by ``performer_id``."""
        stmt = text(
            f"""
            SELECT {_REQUEST_COLUMNS}
            FROM performance_requests
            WHERE id = :request_id
              AND performer_id = :performer_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"request_id": request_id, "performer_id": performer_id},
            operation="get_performance_request_for_performer",
        )
        return PerformanceRequestRecord.model_validate(row) if row is not None else None

    async def list_requests(
        self,
        *,
        performer_id: str | None = None,
        venue_id: str | None = None,
        status: PerformanceRequestStatus | None = None,
        art_form: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PerformanceRequestRecord]:
        """List performance requests with optional performer, venue, status, and date filters."""
        stmt = text(
            f"""
            SELECT {_REQUEST_COLUMNS}
            FROM performance_requests
            WHERE (CAST(:performer_id AS text) IS NULL OR performer_id = CAST(:performer_id AS text))
              AND (CAST(:venue_id AS text) IS NULL OR venue_id = CAST(:venue_id AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:art_form AS text) IS NULL OR art_form = CAST(:art_form AS text))
              AND (CAST(:date_from AS text) IS NULL OR date >= CAST(:date_from AS text))
              AND (CAST(:date_to AS text) IS NULL OR date <= CAST(:date_to AS text))
            ORDER BY created_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "performer_id": performer_id,
                "venue_id": venue_id,
                "status": status,
                "art_form": art_form,
                "date_from": date_from,
                "date_to": date_to,
                "limit": limit,
                "offset": offset,
            },
            operation="list_performance_requests",
        )
        return [PerformanceRequestRecord.model_validate(row) for row in rows]

    async def list_for_venue_provider(
        self,
        *,
        provider_id: str,
        status: PerformanceRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PerformanceRequestRecord]:
        """List performance requests targeting venues owned by ``provider_id``."""
        stmt = text(
            f"""
            SELECT
                r.id,
                r.performer_id,
                r.performer_name,
                r.performer_handle,
                r.title,
                r.art_form,
                r.preferred_location,
                r.venue_id,
                r.venue_name,
                r.date,
                r.time,
                r.expected_audience_size,
                r.budget,
                r.currency,
                r.description,
                r.status,
                r.review_note,
                r.created_at,
                r.technical_rider,
                r.duration_minutes,
                r.notes,
                r.updated_at,
                r.status_history,
                r.withdrawn_at,
                r.withdrawal_reason
            FROM performance_requests AS r
            INNER JOIN stage_venues AS v
                ON r.venue_id = v.id
            WHERE v.provider_id = :provider_id
              AND (CAST(:status AS text) IS NULL OR r.status = CAST(:status AS text))
            ORDER BY r.created_at DESC, r.id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "provider_id": provider_id,
                "status": status,
                "limit": limit,
                "offset": offset,
            },
            operation="list_performance_requests_for_provider",
        )
        return [PerformanceRequestRecord.model_validate(row) for row in rows]

    async def update_request(
        self,
        *,
        request_id: str,
        updates: PerformanceRequestUpdate,
        performer_id: str | None = None,
    ) -> PerformanceRequestRecord | None:
        """Apply partial updates, preserving omitted fields and allowing explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set:
            if performer_id is None:
                return await self.get_by_id(request_id)
            return await self.get_for_performer(request_id=request_id, performer_id=performer_id)

        set_clauses: list[str] = []
        params: dict[str, Any] = {"request_id": request_id}
        scalar_fields = (
            "title",
            "art_form",
            "preferred_location",
            "venue_id",
            "venue_name",
            "date",
            "time",
            "expected_audience_size",
            "currency",
            "description",
            "review_note",
            "technical_rider",
            "duration_minutes",
            "notes",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        if "budget" in fields_set:
            if updates.budget is None:
                raise ValueError("budget is NOT NULL and cannot be cleared to None")
            set_clauses.append("budget = :budget")
            params["budget"] = _quantize_budget(updates.budget)

        set_clauses.append("updated_at = NOW()")
        owner_clause = ""
        if performer_id is not None:
            owner_clause = "AND performer_id = :performer_id"
            params["performer_id"] = performer_id

        stmt = text(
            f"""
            UPDATE performance_requests
            SET {', '.join(set_clauses)}
            WHERE id = :request_id
              {owner_clause}
            RETURNING {_REQUEST_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_performance_request", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_performance_request", type(exc).__name__) from exc

        return PerformanceRequestRecord.model_validate(row) if row is not None else None

    async def transition_status(
        self,
        *,
        request_id: str,
        status: PerformanceRequestStatus,
        review_note: str | None = None,
        status_history_entry: dict[str, Any] | None = None,
        performer_id: str | None = None,
        withdrawn_at: datetime | None = None,
        withdrawal_reason: str | None = None,
    ) -> PerformanceRequestRecord | None:
        """Transition request status and atomically append ``status_history_entry``."""
        if status not in _VALID_STATUSES:
            raise ValueError(f"Invalid performance request status '{status}'")

        entry_json = (
            json.dumps([status_history_entry], default=str)
            if status_history_entry is not None
            else "[]"
        )
        effective_withdrawn_at = (
            withdrawn_at
            if withdrawn_at is not None
            else (datetime.now(timezone.utc) if status == "withdrawn" else None)
        )
        owner_clause = "AND performer_id = :performer_id" if performer_id is not None else ""
        params: dict[str, Any] = {
            "request_id": request_id,
            "status": status,
            "review_note": review_note,
            "entry_json": entry_json,
            "withdrawn_at": effective_withdrawn_at,
            "withdrawal_reason": withdrawal_reason,
        }
        if performer_id is not None:
            params["performer_id"] = performer_id

        stmt = text(
            f"""
            UPDATE performance_requests
            SET status = :status,
                review_note = COALESCE(CAST(:review_note AS text), review_note),
                status_history = status_history || CAST(:entry_json AS jsonb),
                withdrawn_at = COALESCE(CAST(:withdrawn_at AS timestamptz), withdrawn_at),
                withdrawal_reason = COALESCE(CAST(:withdrawal_reason AS text), withdrawal_reason),
                updated_at = NOW()
            WHERE id = :request_id
              {owner_clause}
            RETURNING {_REQUEST_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("transition_performance_request_status", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("transition_performance_request_status", type(exc).__name__) from exc

        return PerformanceRequestRecord.model_validate(row) if row is not None else None
