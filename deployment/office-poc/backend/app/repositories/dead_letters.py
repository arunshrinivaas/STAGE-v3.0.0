"""PostgreSQL repository for ``consumer_dead_letter_events``."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    EntityNotFoundError,
    RepositoryQueryError,
)

DeadLetterStatus = Literal["unresolved", "resolved", "ignored"]
DeadLetterResolutionAction = Literal["resolved", "ignored"]


class ConsumerDeadLetterRecord(BaseModel):
    """Typed representation of a row in ``consumer_dead_letter_events``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    consumer_group: str
    event_id: str
    event_type: str | None = None
    aggregate_type: str | None = None
    aggregate_id: str | None = None
    failure_category: str
    error_message: str
    payload: dict[str, Any] | list[Any] | None = None
    attempts: int = 1
    first_seen_at: datetime
    last_seen_at: datetime
    status: DeadLetterStatus = "unresolved"
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    resolution_note: str | None = None

    @field_validator("payload", mode="before")
    @classmethod
    def _coerce_payload(cls, value: Any) -> dict[str, Any] | list[Any] | None:
        if value is None:
            return None
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, (dict, list)):
                raise ValueError("DLQ payload JSON must decode to an object or array")
            return parsed
        if isinstance(value, (dict, list)):
            return value
        raise TypeError(f"Unsupported DLQ payload type: {type(value).__name__}")


_DLQ_COLUMNS = """
    id,
    consumer_group,
    event_id,
    event_type,
    aggregate_type,
    aggregate_id,
    failure_category,
    error_message,
    payload,
    attempts,
    first_seen_at,
    last_seen_at,
    status,
    resolved_by,
    resolved_at,
    resolution_note
"""


class DeadLetterRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``consumer_dead_letter_events``.

    Strictly transaction-neutral: all methods use the caller-provided
    ``AsyncSession`` and never call ``commit()`` or ``rollback()``.
    """

    async def record_failure(
        self,
        *,
        consumer_group: str,
        event_id: str,
        failure_category: str,
        error_message: str,
        event_type: str | None = None,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        payload: dict[str, Any] | list[Any] | None = None,
        failure_id: str | None = None,
        upsert_on_conflict: bool = True,
    ) -> ConsumerDeadLetterRecord:
        """Record or atomically update a consumer failure keyed by ``(consumer_group, event_id, failure_category)``."""
        fid = failure_id or f"cdl-{uuid.uuid4().hex[:10]}"
        payload_json = json.dumps(payload, default=str) if payload is not None else None
        conflict_clause = (
            """
            ON CONFLICT (consumer_group, event_id, failure_category) DO UPDATE
            SET attempts = consumer_dead_letter_events.attempts + 1,
                last_seen_at = NOW(),
                error_message = EXCLUDED.error_message,
                payload = COALESCE(EXCLUDED.payload, consumer_dead_letter_events.payload)
            """
            if upsert_on_conflict
            else ""
        )
        stmt = text(
            f"""
            INSERT INTO consumer_dead_letter_events (
                id,
                consumer_group,
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                failure_category,
                error_message,
                payload,
                attempts,
                first_seen_at,
                last_seen_at,
                status
            )
            VALUES (
                :id,
                :consumer_group,
                :event_id,
                :event_type,
                :aggregate_type,
                :aggregate_id,
                :failure_category,
                :error_message,
                CAST(:payload AS jsonb),
                1,
                NOW(),
                NOW(),
                'unresolved'
            )
            {conflict_clause}
            RETURNING {_DLQ_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": fid,
                    "consumer_group": consumer_group,
                    "event_id": event_id,
                    "event_type": event_type,
                    "aggregate_type": aggregate_type,
                    "aggregate_id": aggregate_id,
                    "failure_category": failure_category,
                    "error_message": error_message,
                    "payload": payload_json,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise DuplicateEntityError(
                "ConsumerDeadLetterEvent",
                f"consumer_group={consumer_group}, event_id={event_id}, failure_category={failure_category}",
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("record_consumer_failure", type(exc).__name__) from exc

        if row is None:
            raise RepositoryQueryError("record_consumer_failure", "DLQ insert/upsert did not return a row")
        return ConsumerDeadLetterRecord.model_validate(row)

    async def get_by_id(self, failure_id: str) -> ConsumerDeadLetterRecord | None:
        """Retrieve a DLQ record by primary key ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_DLQ_COLUMNS}
            FROM consumer_dead_letter_events
            WHERE id = :failure_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"failure_id": failure_id},
            operation="get_consumer_dlq_by_id",
        )
        return ConsumerDeadLetterRecord.model_validate(row) if row is not None else None

    async def get_by_key(
        self,
        *,
        consumer_group: str,
        event_id: str,
        failure_category: str,
    ) -> ConsumerDeadLetterRecord | None:
        """Retrieve a DLQ record by composite unique key ``(consumer_group, event_id, failure_category)``."""
        stmt = text(
            f"""
            SELECT {_DLQ_COLUMNS}
            FROM consumer_dead_letter_events
            WHERE consumer_group = :consumer_group
              AND event_id = :event_id
              AND failure_category = :failure_category
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "consumer_group": consumer_group,
                "event_id": event_id,
                "failure_category": failure_category,
            },
            operation="get_consumer_dlq_by_key",
        )
        return ConsumerDeadLetterRecord.model_validate(row) if row is not None else None

    async def list_failures(
        self,
        *,
        consumer_group: str | None = None,
        event_id: str | None = None,
        failure_category: str | None = None,
        status: DeadLetterStatus | None = "unresolved",
        limit: int = 50,
        offset: int = 0,
    ) -> list[ConsumerDeadLetterRecord]:
        """List DLQ records filtered by consumer group, event ID, failure category, and status."""
        stmt = text(
            f"""
            SELECT {_DLQ_COLUMNS}
            FROM consumer_dead_letter_events
            WHERE (CAST(:consumer_group AS text) IS NULL OR consumer_group = CAST(:consumer_group AS text))
              AND (CAST(:event_id AS text) IS NULL OR event_id = CAST(:event_id AS text))
              AND (CAST(:failure_category AS text) IS NULL OR failure_category = CAST(:failure_category AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
            ORDER BY last_seen_at DESC, id DESC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "consumer_group": consumer_group,
                "event_id": event_id,
                "failure_category": failure_category,
                "status": status,
                "limit": limit,
                "offset": offset,
            },
            operation="list_consumer_dlq_failures",
        )
        return [ConsumerDeadLetterRecord.model_validate(row) for row in rows]

    async def count_failures(
        self,
        *,
        consumer_group: str | None = None,
        failure_category: str | None = None,
        status: DeadLetterStatus | None = "unresolved",
    ) -> int:
        """Count DLQ records matching optional filters (defaults to ``status='unresolved'``)."""
        stmt = text(
            """
            SELECT COUNT(*) AS total
            FROM consumer_dead_letter_events
            WHERE (CAST(:consumer_group AS text) IS NULL OR consumer_group = CAST(:consumer_group AS text))
              AND (CAST(:failure_category AS text) IS NULL OR failure_category = CAST(:failure_category AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "consumer_group": consumer_group,
                "failure_category": failure_category,
                "status": status,
            },
            operation="count_consumer_dlq_failures",
        )
        return int(row["total"]) if row is not None else 0

    async def resolve_failure(
        self,
        *,
        failure_id: str,
        resolved_by: str,
        action: DeadLetterResolutionAction = "resolved",
        note: str | None = None,
    ) -> ConsumerDeadLetterRecord:
        """Administratively mark a DLQ record as ``resolved`` or ``ignored``."""
        if action not in ("resolved", "ignored"):
            raise ValueError(f"Invalid resolution action '{action}'. Must be 'resolved' or 'ignored'.")

        stmt = text(
            f"""
            UPDATE consumer_dead_letter_events
            SET status = :action,
                resolved_by = :resolved_by,
                resolved_at = NOW(),
                resolution_note = :note
            WHERE id = :failure_id
            RETURNING {_DLQ_COLUMNS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "failure_id": failure_id,
                "action": action,
                "resolved_by": resolved_by,
                "note": note,
            },
            operation="resolve_consumer_dlq_failure",
        )
        if row is None:
            raise EntityNotFoundError("ConsumerDeadLetterEvent", failure_id)
        return ConsumerDeadLetterRecord.model_validate(row)
