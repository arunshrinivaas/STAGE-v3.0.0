"""PostgreSQL repository for ``user_saved_events``."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.events import EventRecord
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)


class UserSavedEventRecord(BaseModel):
    """Typed representation of a row in ``user_saved_events``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    event_id: str
    created_at: datetime


class SavedEventWithDetails(BaseModel):
    """Saved event join record pairing ``user_saved_events`` metadata with ``EventRecord``."""

    model_config = ConfigDict(from_attributes=True)

    saved_id: str
    user_id: str
    event_id: str
    saved_at: datetime
    event: EventRecord


_SAVED_COLUMNS = "id, user_id, event_id, created_at"

_EVENT_JOIN_COLUMNS = """
    e.id,
    e.title,
    e.performer_id,
    e.performer_name,
    e.performer_handle,
    e.performer_avatar_url,
    e.performer_bio,
    e.art_form,
    e.sub_genre,
    e.date,
    e.time,
    e.date_time_iso,
    e.venue_id,
    e.venue_name,
    e.neighborhood,
    e.city,
    e.is_indoor,
    e.total_seats,
    e.available_seats,
    e.price_label,
    e.seat_status,
    e.image_url,
    e.description,
    e.cause_id,
    e.cause_name,
    e.cause_percentage,
    e.featured,
    e.is_demonstration,
    e.organiser_id,
    e.status,
    e.event_model,
    e.ticketing_type,
    e.created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _validate_non_empty(value: str, field_name: str) -> str:
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


class UserSavedEventsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``user_saved_events``.

    Enforces user isolation, idempotent ``ON CONFLICT (user_id, event_id) DO NOTHING``
    saves, and caller-owned transactions (never calls ``commit()`` or ``rollback()``).
    """

    async def save_event(
        self,
        *,
        user_id: str,
        event_id: str,
        save_id: str | None = None,
    ) -> UserSavedEventRecord:
        uid = _validate_non_empty(user_id, "user_id")
        eid = _validate_non_empty(event_id, "event_id")
        sid = save_id or f"save-{uuid.uuid4().hex[:16]}"

        insert_stmt = text(
            f"""
            INSERT INTO user_saved_events (id, user_id, event_id)
            VALUES (:id, :user_id, :event_id)
            ON CONFLICT (user_id, event_id) DO NOTHING
            RETURNING {_SAVED_COLUMNS}
            """
        )
        select_stmt = text(
            f"""
            SELECT {_SAVED_COLUMNS}
            FROM user_saved_events
            WHERE user_id = :user_id AND event_id = :event_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                insert_stmt,
                {"id": sid, "user_id": uid, "event_id": eid},
            )
            mapped = result.mappings().first()
            if mapped is not None:
                return UserSavedEventRecord.model_validate(dict(mapped))

            existing = await self.session.execute(
                select_stmt,
                {"user_id": uid, "event_id": eid},
            )
            existing_row = existing.mappings().first()
            if existing_row is None:
                raise RepositoryQueryError(
                    "save_event",
                    "Saved event missing after ON CONFLICT DO NOTHING",
                )
            return UserSavedEventRecord.model_validate(dict(existing_row))
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("UserSavedEvent", f"id={sid}") from exc
            raise RepositoryIntegrityError("save_event", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("save_event", type(exc).__name__) from exc

    async def unsave_event(self, *, user_id: str, event_id: str) -> bool:
        uid = _validate_non_empty(user_id, "user_id")
        eid = _validate_non_empty(event_id, "event_id")

        stmt = text(
            """
            DELETE FROM user_saved_events
            WHERE user_id = :user_id AND event_id = :event_id
            RETURNING id
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"user_id": uid, "event_id": eid},
            )
            return result.scalar_one_or_none() is not None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("unsave_event", type(exc).__name__) from exc

    async def is_saved(self, *, user_id: str, event_id: str) -> bool:
        uid = _validate_non_empty(user_id, "user_id")
        eid = _validate_non_empty(event_id, "event_id")

        stmt = text(
            """
            SELECT 1
            FROM user_saved_events
            WHERE user_id = :user_id AND event_id = :event_id
            LIMIT 1
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"user_id": uid, "event_id": eid},
            )
            return result.scalar_one_or_none() is not None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("is_saved", type(exc).__name__) from exc

    async def list_saved_event_ids(
        self,
        *,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[str]:
        uid = _validate_non_empty(user_id, "user_id")
        safe_limit = max(1, min(limit, 500))
        safe_offset = max(0, offset)

        stmt = text(
            """
            SELECT event_id
            FROM user_saved_events
            WHERE user_id = :user_id
            ORDER BY created_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"user_id": uid, "limit": safe_limit, "offset": safe_offset},
            )
            return [str(row[0]) for row in result.all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_saved_event_ids", type(exc).__name__) from exc

    async def list_saved_events(
        self,
        *,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SavedEventWithDetails]:
        uid = _validate_non_empty(user_id, "user_id")
        safe_limit = max(1, min(limit, 500))
        safe_offset = max(0, offset)

        stmt = text(
            f"""
            SELECT
                se.id AS saved_id,
                se.user_id AS saved_user_id,
                se.event_id AS saved_event_id,
                se.created_at AS saved_at,
                {_EVENT_JOIN_COLUMNS}
            FROM user_saved_events se
            JOIN events e ON se.event_id = e.id
            WHERE se.user_id = :user_id
            ORDER BY se.created_at DESC, se.id DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"user_id": uid, "limit": safe_limit, "offset": safe_offset},
            )
            rows: list[SavedEventWithDetails] = []
            for mapped in result.mappings().all():
                data: dict[str, Any] = dict(mapped)
                saved_id = data.pop("saved_id")
                saved_user_id = data.pop("saved_user_id")
                saved_event_id = data.pop("saved_event_id")
                saved_at = data.pop("saved_at")
                rows.append(
                    SavedEventWithDetails(
                        saved_id=saved_id,
                        user_id=saved_user_id,
                        event_id=saved_event_id,
                        saved_at=saved_at,
                        event=EventRecord.model_validate(data),
                    )
                )
            return rows
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("list_saved_events", type(exc).__name__) from exc
