"""PostgreSQL repository for the append-only ``event_analytics`` ledger."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import DuplicateEntityError, RepositoryQueryError


class EventAnalyticsRecord(BaseModel):
    """Typed representation of a row in ``event_analytics``."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    payload: dict[str, Any]
    recorded_at: datetime

    @field_validator("payload", mode="before")
    @classmethod
    def _coerce_payload(cls, value: Any) -> dict[str, Any]:
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, dict):
                raise ValueError("Analytics payload JSON must decode to an object")
            return parsed
        if isinstance(value, dict):
            return value
        raise TypeError(f"Unsupported analytics payload type: {type(value).__name__}")


class AnalyticsSummaryRecord(BaseModel):
    """Aggregated analytics summary matching ``get_analytics_summary`` semantics."""

    total_events: int = 0
    unique_aggregates: int = 0
    events_by_type: dict[str, int] = Field(default_factory=dict)
    events_by_aggregate_type: dict[str, int] = Field(default_factory=dict)


_ANALYTICS_COLUMNS = """
    id,
    event_id,
    event_type,
    aggregate_type,
    aggregate_id,
    payload,
    recorded_at
"""


class AnalyticsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``event_analytics``.

    Preserves append-only semantics and caller-owned transactions (never calls
    ``commit()`` or ``rollback()``) so ``stage-analytics`` can insert analytics
    rows and ``processed_events`` records atomically.
    """

    async def record_event(
        self,
        *,
        event_id: str,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any],
        on_conflict_ignore: bool = True,
    ) -> EventAnalyticsRecord | None:
        """Append an analytics event, optionally ignoring duplicate ``event_id``."""
        payload_json = json.dumps(payload, default=str)
        conflict_clause = "ON CONFLICT (event_id) DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO event_analytics (
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload
            )
            VALUES (
                :event_id,
                :event_type,
                :aggregate_type,
                :aggregate_id,
                CAST(:payload AS jsonb)
            )
            {conflict_clause}
            RETURNING {_ANALYTICS_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "event_id": event_id,
                    "event_type": event_type,
                    "aggregate_type": aggregate_type,
                    "aggregate_id": aggregate_id,
                    "payload": payload_json,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise DuplicateEntityError("EventAnalytics", f"event_id={event_id}") from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("record_analytics_event", type(exc).__name__) from exc

        return EventAnalyticsRecord.model_validate(row) if row is not None else None

    async def get_by_event_id(self, event_id: str) -> EventAnalyticsRecord | None:
        """Fetch an analytics record by its unique ``event_id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_ANALYTICS_COLUMNS}
            FROM event_analytics
            WHERE event_id = :event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id},
            operation="get_analytics_event_by_id",
        )
        return EventAnalyticsRecord.model_validate(row) if row is not None else None

    async def list_events(
        self,
        *,
        event_type: str | None = None,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        recorded_after: datetime | None = None,
        recorded_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EventAnalyticsRecord]:
        """List analytics events with optional type, aggregate, and time-range filters."""
        stmt = text(
            f"""
            SELECT {_ANALYTICS_COLUMNS}
            FROM event_analytics
            WHERE (CAST(:event_type AS text) IS NULL OR event_type = CAST(:event_type AS text))
              AND (CAST(:aggregate_type AS text) IS NULL OR aggregate_type = CAST(:aggregate_type AS text))
              AND (CAST(:aggregate_id AS text) IS NULL OR aggregate_id = CAST(:aggregate_id AS text))
              AND (CAST(:recorded_after AS timestamptz) IS NULL OR recorded_at >= CAST(:recorded_after AS timestamptz))
              AND (CAST(:recorded_before AS timestamptz) IS NULL OR recorded_at <= CAST(:recorded_before AS timestamptz))
            ORDER BY recorded_at DESC, id DESC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "event_type": event_type,
                "aggregate_type": aggregate_type,
                "aggregate_id": aggregate_id,
                "recorded_after": recorded_after,
                "recorded_before": recorded_before,
                "limit": limit,
                "offset": offset,
            },
            operation="list_analytics_events",
        )
        return [EventAnalyticsRecord.model_validate(row) for row in rows]

    async def get_summary(
        self,
        *,
        event_type: str | None = None,
        recorded_after: datetime | None = None,
        recorded_before: datetime | None = None,
    ) -> AnalyticsSummaryRecord:
        """Compute total events, unique aggregates, and breakdowns by event/aggregate type."""
        where_clause = """
            WHERE (CAST(:event_type AS text) IS NULL OR event_type = CAST(:event_type AS text))
              AND (CAST(:recorded_after AS timestamptz) IS NULL OR recorded_at >= CAST(:recorded_after AS timestamptz))
              AND (CAST(:recorded_before AS timestamptz) IS NULL OR recorded_at <= CAST(:recorded_before AS timestamptz))
        """
        params = {
            "event_type": event_type,
            "recorded_after": recorded_after,
            "recorded_before": recorded_before,
        }

        totals_stmt = text(
            f"""
            SELECT
                COUNT(*) AS total_events,
                COUNT(DISTINCT aggregate_id) AS unique_aggregates
            FROM event_analytics
            {where_clause}
            """
        )
        totals_row = await self._fetch_one_mapping(
            totals_stmt,
            params,
            operation="get_analytics_summary_totals",
        )

        by_type_stmt = text(
            f"""
            SELECT event_type, COUNT(*) AS count
            FROM event_analytics
            {where_clause}
            GROUP BY event_type
            ORDER BY count DESC, event_type ASC
            """
        )
        by_type_rows = await self._fetch_all_mappings(
            by_type_stmt,
            params,
            operation="get_analytics_summary_by_type",
        )

        by_agg_stmt = text(
            f"""
            SELECT aggregate_type, COUNT(*) AS count
            FROM event_analytics
            {where_clause}
            GROUP BY aggregate_type
            ORDER BY count DESC, aggregate_type ASC
            """
        )
        by_agg_rows = await self._fetch_all_mappings(
            by_agg_stmt,
            params,
            operation="get_analytics_summary_by_aggregate",
        )

        return AnalyticsSummaryRecord(
            total_events=int(totals_row["total_events"]) if totals_row else 0,
            unique_aggregates=int(totals_row["unique_aggregates"]) if totals_row else 0,
            events_by_type={str(r["event_type"]): int(r["count"]) for r in by_type_rows},
            events_by_aggregate_type={str(r["aggregate_type"]): int(r["count"]) for r in by_agg_rows},
        )
