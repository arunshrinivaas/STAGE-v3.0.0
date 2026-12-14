"""PostgreSQL repository for durable Kafka consumer idempotency (``processed_events``)."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import DuplicateEntityError, RepositoryQueryError


class ProcessedEventRecord(BaseModel):
    """Typed representation of a row in ``processed_events``."""

    model_config = ConfigDict(from_attributes=True)

    consumer_group: str
    event_id: str
    processed_at: datetime


class RecordProcessedResult(BaseModel):
    """Result of an idempotent ``record_event_processed`` call."""

    inserted: bool
    record: ProcessedEventRecord | None = None


_PROCESSED_COLUMNS = """
    consumer_group,
    event_id,
    processed_at
"""


class KafkaConsumerRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``processed_events``.

    Preserves the composite ``(consumer_group, event_id)`` idempotency contract
    and caller-owned transaction boundaries (never calls ``commit()`` or
    ``rollback()``) so consumers can commit database state before committing
    Kafka offsets.
    """

    async def is_event_processed(
        self,
        *,
        consumer_group: str,
        event_id: str,
    ) -> bool:
        """Return ``True`` if ``(consumer_group, event_id)`` is already recorded."""
        stmt = text(
            """
            SELECT 1 AS present
            FROM processed_events
            WHERE consumer_group = :consumer_group
              AND event_id = :event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"consumer_group": consumer_group, "event_id": event_id},
            operation="is_event_processed",
        )
        return row is not None

    async def record_event_processed(
        self,
        *,
        consumer_group: str,
        event_id: str,
        on_conflict_ignore: bool = True,
    ) -> RecordProcessedResult:
        """Atomically record a processed event for ``consumer_group``.

        When ``on_conflict_ignore=True`` (default), uses ``ON CONFLICT
        (consumer_group, event_id) DO NOTHING`` so duplicate or concurrent
        deliveries return ``inserted=False`` without failing the caller's
        transaction. When ``on_conflict_ignore=False``, a duplicate raises
        ``DuplicateEntityError``.
        """
        conflict_clause = (
            "ON CONFLICT (consumer_group, event_id) DO NOTHING"
            if on_conflict_ignore
            else ""
        )
        stmt = text(
            f"""
            INSERT INTO processed_events (
                consumer_group,
                event_id
            )
            VALUES (
                :consumer_group,
                :event_id
            )
            {conflict_clause}
            RETURNING {_PROCESSED_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"consumer_group": consumer_group, "event_id": event_id},
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise DuplicateEntityError(
                "ProcessedEvent",
                f"consumer_group={consumer_group}, event_id={event_id}",
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(
                "record_event_processed",
                type(exc).__name__,
            ) from exc

        if row is None:
            return RecordProcessedResult(inserted=False, record=None)
        return RecordProcessedResult(
            inserted=True,
            record=ProcessedEventRecord.model_validate(row),
        )

    async def get_processed_event(
        self,
        *,
        consumer_group: str,
        event_id: str,
    ) -> ProcessedEventRecord | None:
        """Fetch a single ``processed_events`` row by composite key, or ``None``."""
        stmt = text(
            f"""
            SELECT {_PROCESSED_COLUMNS}
            FROM processed_events
            WHERE consumer_group = :consumer_group
              AND event_id = :event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"consumer_group": consumer_group, "event_id": event_id},
            operation="get_processed_event",
        )
        return ProcessedEventRecord.model_validate(row) if row is not None else None

    async def list_processed_events(
        self,
        *,
        consumer_group: str | None = None,
        event_id: str | None = None,
        limit: int = 50,
    ) -> list[ProcessedEventRecord]:
        """List processed event records optionally filtered by group or event ID."""
        stmt = text(
            f"""
            SELECT {_PROCESSED_COLUMNS}
            FROM processed_events
            WHERE (CAST(:consumer_group AS text) IS NULL OR consumer_group = CAST(:consumer_group AS text))
              AND (CAST(:event_id AS text) IS NULL OR event_id = CAST(:event_id AS text))
            ORDER BY processed_at DESC, consumer_group ASC, event_id ASC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "consumer_group": consumer_group,
                "event_id": event_id,
                "limit": limit,
            },
            operation="list_processed_events",
        )
        return [ProcessedEventRecord.model_validate(row) for row in rows]

    async def count_processed_events(
        self,
        *,
        consumer_group: str | None = None,
    ) -> int:
        """Return total processed events, optionally scoped to ``consumer_group``."""
        stmt = text(
            """
            SELECT COUNT(*) AS total
            FROM processed_events
            WHERE (CAST(:consumer_group AS text) IS NULL OR consumer_group = CAST(:consumer_group AS text))
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"consumer_group": consumer_group},
            operation="count_processed_events",
        )
        return int(row["total"]) if row is not None else 0
