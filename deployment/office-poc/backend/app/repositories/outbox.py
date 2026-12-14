"""PostgreSQL repository for the transactional event outbox and redrive history."""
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

OutboxStatus = Literal["pending", "claimed", "published", "dead_letter"]


class OutboxEventRecord(BaseModel):
    """Typed representation of a row in ``event_outbox``."""

    model_config = ConfigDict(from_attributes=True)

    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    payload: dict[str, Any]
    created_at: datetime
    published_at: datetime | None = None
    attempts: int = 0
    last_error: str | None = None
    status: OutboxStatus = "pending"
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    claim_expires_at: datetime | None = None
    first_failed_at: datetime | None = None
    last_failed_at: datetime | None = None
    dead_lettered_at: datetime | None = None

    @field_validator("payload", mode="before")
    @classmethod
    def _coerce_payload(cls, value: Any) -> dict[str, Any]:
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, dict):
                raise ValueError("Outbox payload JSON must decode to an object")
            return parsed
        if isinstance(value, dict):
            return value
        raise TypeError(f"Unsupported outbox payload type: {type(value).__name__}")


class OutboxRedriveRecord(BaseModel):
    """Typed representation of a row in ``outbox_redrive_history``."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    redriven_by: str
    redriven_at: datetime
    previous_attempts: int
    previous_last_error: str | None = None
    reason: str | None = None


class OutboxMetricsRecord(BaseModel):
    """Aggregated operational metrics for ``event_outbox``."""

    pending_count: int = 0
    claimed_count: int = 0
    published_count: int = 0
    dead_letter_count: int = 0
    failed_count: int = 0
    retry_count: int = 0
    oldest_pending_age_seconds: float | None = None
    last_published_at: datetime | None = None
    total_count: int = 0


_OUTBOX_COLUMNS = """
    event_id,
    event_type,
    aggregate_type,
    aggregate_id,
    payload,
    created_at,
    published_at,
    attempts,
    last_error,
    status,
    claimed_by,
    claimed_at,
    claim_expires_at,
    first_failed_at,
    last_failed_at,
    dead_lettered_at
"""

_REDRIVE_COLUMNS = """
    id,
    event_id,
    redriven_by,
    redriven_at,
    previous_attempts,
    previous_last_error,
    reason
"""


class OutboxRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``event_outbox`` and ``outbox_redrive_history``.

    Transaction ownership belongs strictly to the caller; none of the methods
    call ``commit()`` or ``rollback()`` on ``self.session``.
    """

    async def record_event(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any],
        event_id: str | None = None,
    ) -> OutboxEventRecord:
        """Insert a new pending outbox event and return the created record."""
        eid = event_id or f"evt_{uuid.uuid4().hex}"
        payload_json = json.dumps(payload, default=str)
        stmt = text(
            f"""
            INSERT INTO event_outbox (
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload,
                status
            )
            VALUES (
                :event_id,
                :event_type,
                :aggregate_type,
                :aggregate_id,
                CAST(:payload AS jsonb),
                'pending'
            )
            RETURNING {_OUTBOX_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "event_id": eid,
                    "event_type": event_type,
                    "aggregate_type": aggregate_type,
                    "aggregate_id": aggregate_id,
                    "payload": payload_json,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise DuplicateEntityError("OutboxEvent", f"event_id={eid}") from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("record_outbox_event", type(exc).__name__) from exc

        if row is None:
            raise RepositoryQueryError("record_outbox_event", "Outbox insert did not return a row")
        return OutboxEventRecord.model_validate(row)

    async def get_by_id(self, event_id: str) -> OutboxEventRecord | None:
        """Fetch a single outbox event by ``event_id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_OUTBOX_COLUMNS}
            FROM event_outbox
            WHERE event_id = :event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id},
            operation="get_outbox_event_by_id",
        )
        return OutboxEventRecord.model_validate(row) if row is not None else None

    async def list_events(
        self,
        *,
        status: OutboxStatus | None = None,
        event_type: str | None = None,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        limit: int = 50,
    ) -> list[OutboxEventRecord]:
        """List outbox events filtered by optional status, event type, or aggregate."""
        stmt = text(
            f"""
            SELECT {_OUTBOX_COLUMNS}
            FROM event_outbox
            WHERE (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:event_type AS text) IS NULL OR event_type = CAST(:event_type AS text))
              AND (CAST(:aggregate_type AS text) IS NULL OR aggregate_type = CAST(:aggregate_type AS text))
              AND (CAST(:aggregate_id AS text) IS NULL OR aggregate_id = CAST(:aggregate_id AS text))
            ORDER BY created_at ASC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "status": status,
                "event_type": event_type,
                "aggregate_type": aggregate_type,
                "aggregate_id": aggregate_id,
                "limit": limit,
            },
            operation="list_outbox_events",
        )
        return [OutboxEventRecord.model_validate(row) for row in rows]

    async def get_pending_events(
        self,
        *,
        limit: int = 50,
        max_attempts: int = 10,
    ) -> list[OutboxEventRecord]:
        """Return claimable pending or expired-claim events ordered by ``created_at``."""
        stmt = text(
            f"""
            SELECT {_OUTBOX_COLUMNS}
            FROM event_outbox
            WHERE (
                status = 'pending'
                OR (status = 'claimed' AND (claim_expires_at IS NULL OR claim_expires_at < NOW()))
            )
              AND published_at IS NULL
              AND status NOT IN ('published', 'dead_letter')
              AND attempts < :max_attempts
            ORDER BY created_at ASC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"limit": limit, "max_attempts": max_attempts},
            operation="get_pending_outbox_events",
        )
        return [OutboxEventRecord.model_validate(row) for row in rows]

    async def claim_pending_batch(
        self,
        *,
        publisher_id: str,
        limit: int = 50,
        claim_timeout_seconds: int = 30,
        max_attempts: int = 10,
    ) -> list[OutboxEventRecord]:
        """Atomically claim up to ``limit`` eligible events using ``FOR UPDATE SKIP LOCKED``."""
        stmt = text(
            f"""
            WITH candidates AS (
                SELECT event_id
                FROM event_outbox
                WHERE (
                    status = 'pending'
                    OR (status = 'claimed' AND (claim_expires_at IS NULL OR claim_expires_at < NOW()))
                )
                  AND published_at IS NULL
                  AND status NOT IN ('published', 'dead_letter')
                  AND attempts < :max_attempts
                ORDER BY created_at ASC
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE event_outbox AS e
            SET status = 'claimed',
                claimed_by = :publisher_id,
                claimed_at = NOW(),
                claim_expires_at = NOW() + (:claim_timeout_seconds * INTERVAL '1 second')
            FROM candidates AS c
            WHERE e.event_id = c.event_id
            RETURNING
                e.event_id,
                e.event_type,
                e.aggregate_type,
                e.aggregate_id,
                e.payload,
                e.created_at,
                e.published_at,
                e.attempts,
                e.last_error,
                e.status,
                e.claimed_by,
                e.claimed_at,
                e.claim_expires_at,
                e.first_failed_at,
                e.last_failed_at,
                e.dead_lettered_at
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "publisher_id": publisher_id,
                "limit": limit,
                "claim_timeout_seconds": claim_timeout_seconds,
                "max_attempts": max_attempts,
            },
            operation="claim_pending_outbox_batch",
        )
        records = [OutboxEventRecord.model_validate(row) for row in rows]
        records.sort(key=lambda item: item.created_at)
        return records

    async def mark_published(
        self,
        *,
        event_id: str,
        publisher_id: str | None = None,
    ) -> bool:
        """Mark an outbox event as published. Returns ``True`` if a row was updated."""
        stmt = text(
            """
            UPDATE event_outbox
            SET status = 'published',
                published_at = NOW(),
                claimed_by = COALESCE(CAST(:publisher_id AS text), claimed_by)
            WHERE event_id = :event_id
              AND status != 'published'
              AND (
                  CAST(:publisher_id AS text) IS NULL
                  OR claimed_by = CAST(:publisher_id AS text)
                  OR claimed_by IS NULL
              )
            RETURNING event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id, "publisher_id": publisher_id},
            operation="mark_outbox_event_published",
        )
        return row is not None

    async def record_failure(
        self,
        *,
        event_id: str,
        error_message: str,
        max_attempts: int = 10,
        publisher_id: str | None = None,
    ) -> bool:
        """Record a publish failure, releasing the claim or dead-lettering at ``max_attempts``."""
        truncated_error = (error_message or "")[:500]
        stmt = text(
            """
            UPDATE event_outbox
            SET attempts = attempts + 1,
                last_error = :error_message,
                first_failed_at = COALESCE(first_failed_at, NOW()),
                last_failed_at = NOW(),
                status = CASE
                    WHEN attempts + 1 >= :max_attempts THEN 'dead_letter'
                    ELSE 'pending'
                END,
                dead_lettered_at = CASE
                    WHEN attempts + 1 >= :max_attempts THEN NOW()
                    ELSE dead_lettered_at
                END,
                claimed_by = NULL,
                claimed_at = NULL,
                claim_expires_at = NULL
            WHERE event_id = :event_id
              AND status NOT IN ('published', 'dead_letter')
              AND (
                  CAST(:publisher_id AS text) IS NULL
                  OR claimed_by = CAST(:publisher_id AS text)
                  OR claimed_by IS NULL
              )
            RETURNING event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "event_id": event_id,
                "error_message": truncated_error,
                "max_attempts": max_attempts,
                "publisher_id": publisher_id,
            },
            operation="record_outbox_publish_failure",
        )
        return row is not None

    async def redrive_event(
        self,
        *,
        event_id: str,
        redriven_by: str,
        reason: str | None = None,
    ) -> OutboxEventRecord:
        """Reset a non-published event to pending and append an audit row to ``outbox_redrive_history``."""
        select_stmt = text(
            f"""
            SELECT {_OUTBOX_COLUMNS}
            FROM event_outbox
            WHERE event_id = :event_id
            FOR UPDATE
            """
        )
        current_row = await self._fetch_one_mapping(
            select_stmt,
            {"event_id": event_id},
            operation="lock_outbox_event_for_redrive",
        )
        if current_row is None:
            raise EntityNotFoundError("OutboxEvent", event_id)

        current = OutboxEventRecord.model_validate(current_row)
        if current.status == "published" or current.published_at is not None:
            raise ValueError(f"Outbox event '{event_id}' is already published")

        history_stmt = text(
            f"""
            INSERT INTO outbox_redrive_history (
                event_id,
                redriven_by,
                previous_attempts,
                previous_last_error,
                reason
            )
            VALUES (
                :event_id,
                :redriven_by,
                :previous_attempts,
                :previous_last_error,
                :reason
            )
            RETURNING {_REDRIVE_COLUMNS}
            """
        )
        await self._fetch_one_mapping(
            history_stmt,
            {
                "event_id": event_id,
                "redriven_by": redriven_by,
                "previous_attempts": current.attempts,
                "previous_last_error": current.last_error,
                "reason": reason,
            },
            operation="insert_outbox_redrive_history",
        )

        reset_stmt = text(
            f"""
            UPDATE event_outbox
            SET status = 'pending',
                attempts = 0,
                claimed_by = NULL,
                claimed_at = NULL,
                claim_expires_at = NULL,
                dead_lettered_at = NULL,
                last_error = NULL,
                first_failed_at = NULL,
                last_failed_at = NULL
            WHERE event_id = :event_id
            RETURNING {_OUTBOX_COLUMNS}
            """
        )
        updated_row = await self._fetch_one_mapping(
            reset_stmt,
            {"event_id": event_id},
            operation="reset_outbox_event_on_redrive",
        )
        if updated_row is None:
            raise RepositoryQueryError(
                "reset_outbox_event_on_redrive",
                f"Failed to reset outbox event '{event_id}'",
            )
        return OutboxEventRecord.model_validate(updated_row)

    async def get_redrive_history(
        self,
        *,
        event_id: str,
        limit: int = 50,
    ) -> list[OutboxRedriveRecord]:
        """Return redrive audit history rows for ``event_id`` ordered newest first."""
        stmt = text(
            f"""
            SELECT {_REDRIVE_COLUMNS}
            FROM outbox_redrive_history
            WHERE event_id = :event_id
            ORDER BY redriven_at DESC, id DESC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"event_id": event_id, "limit": limit},
            operation="get_outbox_redrive_history",
        )
        return [OutboxRedriveRecord.model_validate(row) for row in rows]

    async def get_dead_letter_events(self, *, limit: int = 50) -> list[OutboxEventRecord]:
        """Return dead-lettered events ordered by ``dead_lettered_at`` descending."""
        stmt = text(
            f"""
            SELECT {_OUTBOX_COLUMNS}
            FROM event_outbox
            WHERE status = 'dead_letter'
            ORDER BY dead_lettered_at DESC NULLS LAST, created_at DESC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"limit": limit},
            operation="get_dead_letter_outbox_events",
        )
        return [OutboxEventRecord.model_validate(row) for row in rows]

    async def get_metrics(self) -> OutboxMetricsRecord:
        """Compute aggregate counts and latency metrics for ``event_outbox``."""
        stmt = text(
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'pending') AS pending_count,
                COUNT(*) FILTER (WHERE status = 'claimed') AS claimed_count,
                COUNT(*) FILTER (WHERE status = 'published') AS published_count,
                COUNT(*) FILTER (WHERE status = 'dead_letter') AS dead_letter_count,
                COUNT(*) FILTER (WHERE attempts > 0 AND status != 'published') AS failed_count,
                COUNT(*) FILTER (WHERE attempts > 0 AND status = 'pending') AS retry_count,
                EXTRACT(EPOCH FROM (NOW() - MIN(created_at) FILTER (WHERE status = 'pending')))::double precision AS oldest_pending_age_seconds,
                MAX(published_at) AS last_published_at,
                COUNT(*) AS total_count
            FROM event_outbox
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {},
            operation="get_outbox_metrics",
        )
        if row is None:
            return OutboxMetricsRecord()
        return OutboxMetricsRecord.model_validate(row)
