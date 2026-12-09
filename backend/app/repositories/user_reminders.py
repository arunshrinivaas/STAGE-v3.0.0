"""PostgreSQL repository for ``user_reminders``."""
from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

ReminderCategory = Literal[
    "booking",
    "schedule",
    "request_deadline",
    "civic_deadline",
    "campaign_milestone",
    "settlement",
    "custom",
]
ReminderStatus = Literal["pending", "completed", "missed", "cancelled"]


class UserReminderRecord(BaseModel):
    """Typed representation of a row in ``user_reminders``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str
    category: ReminderCategory
    target_date: str
    target_time: str | None = None
    target_timestamp: str | None = None
    venue: str | None = None
    status: ReminderStatus = "pending"
    advance_hours: int = 24
    dedup_key: str | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _coerce_metadata(cls, value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                return {}
            parsed = json.loads(value)
            if not isinstance(parsed, dict):
                raise ValueError("metadata_json must decode to a JSON object")
            return parsed
        if isinstance(value, dict):
            return value
        raise TypeError(f"Unsupported metadata_json type: {type(value).__name__}")


class UserReminderUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    title: str | None = None
    category: ReminderCategory | None = None
    target_date: str | None = None
    target_time: str | None = None
    target_timestamp: str | None = None
    venue: str | None = None
    status: ReminderStatus | None = None
    advance_hours: int | None = None
    metadata_json: dict[str, Any] | None = None


_REMINDER_COLUMNS = """
    id,
    user_id,
    title,
    category,
    target_date,
    target_time,
    target_timestamp,
    venue,
    status,
    advance_hours,
    dedup_key,
    metadata_json,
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


class UserRemindersRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``user_reminders``.

    Enforces ``user_id`` ownership on all user-scoped queries/mutations and
    never calls ``commit()`` or ``rollback()``.
    """

    async def create_reminder(
        self,
        *,
        user_id: str,
        title: str,
        category: ReminderCategory = "custom",
        target_date: str,
        target_time: str | None = "19:00",
        target_timestamp: str | None = None,
        venue: str | None = None,
        status: ReminderStatus = "pending",
        advance_hours: int = 24,
        dedup_key: str | None = None,
        metadata_json: dict[str, Any] | None = None,
        reminder_id: str | None = None,
        on_conflict_ignore: bool = True,
    ) -> UserReminderRecord | None:
        """Create a reminder, optionally suppressing duplicate ``id``/``dedup_key`` conflicts."""
        rid = reminder_id or f"rem-{secrets.token_hex(6)}"
        metadata_str = json.dumps(metadata_json, default=str) if metadata_json is not None else None
        conflict_clause = "ON CONFLICT DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO user_reminders (
                id,
                user_id,
                title,
                category,
                target_date,
                target_time,
                target_timestamp,
                venue,
                status,
                advance_hours,
                dedup_key,
                metadata_json
            )
            VALUES (
                :id,
                :user_id,
                :title,
                :category,
                :target_date,
                :target_time,
                :target_timestamp,
                :venue,
                :status,
                :advance_hours,
                :dedup_key,
                CAST(:metadata_json AS jsonb)
            )
            {conflict_clause}
            RETURNING {_REMINDER_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": rid,
                    "user_id": user_id,
                    "title": title,
                    "category": category,
                    "target_date": target_date,
                    "target_time": target_time,
                    "target_timestamp": target_timestamp,
                    "venue": venue,
                    "status": status,
                    "advance_hours": advance_hours,
                    "dedup_key": dedup_key,
                    "metadata_json": metadata_str,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "UserReminder",
                    f"id={rid}, dedup_key={dedup_key}",
                ) from exc
            raise RepositoryIntegrityError("create_user_reminder", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_user_reminder", type(exc).__name__) from exc

        return UserReminderRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, reminder_id: str) -> UserReminderRecord | None:
        """Retrieve a reminder by primary key ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_REMINDER_COLUMNS}
            FROM user_reminders
            WHERE id = :reminder_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"reminder_id": reminder_id},
            operation="get_user_reminder_by_id",
        )
        return UserReminderRecord.model_validate(row) if row is not None else None

    async def get_for_user(
        self,
        *,
        reminder_id: str,
        user_id: str,
    ) -> UserReminderRecord | None:
        """Retrieve a reminder only if owned by ``user_id``."""
        stmt = text(
            f"""
            SELECT {_REMINDER_COLUMNS}
            FROM user_reminders
            WHERE id = :reminder_id
              AND user_id = :user_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"reminder_id": reminder_id, "user_id": user_id},
            operation="get_user_reminder_for_user",
        )
        return UserReminderRecord.model_validate(row) if row is not None else None

    async def list_for_user(
        self,
        *,
        user_id: str,
        status: ReminderStatus | None = None,
        category: ReminderCategory | None = None,
        target_date_from: str | None = None,
        target_date_to: str | None = None,
        include_cancelled: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[UserReminderRecord]:
        """List reminders for ``user_id`` ordered by ``target_date ASC, target_time ASC``."""
        stmt = text(
            f"""
            SELECT {_REMINDER_COLUMNS}
            FROM user_reminders
            WHERE user_id = :user_id
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:category AS text) IS NULL OR category = CAST(:category AS text))
              AND (CAST(:target_date_from AS text) IS NULL OR target_date >= CAST(:target_date_from AS text))
              AND (CAST(:target_date_to AS text) IS NULL OR target_date <= CAST(:target_date_to AS text))
              AND (:include_cancelled OR status != 'cancelled')
            ORDER BY target_date ASC, target_time ASC NULLS LAST, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "user_id": user_id,
                "status": status,
                "category": category,
                "target_date_from": target_date_from,
                "target_date_to": target_date_to,
                "include_cancelled": include_cancelled,
                "limit": limit,
                "offset": offset,
            },
            operation="list_user_reminders",
        )
        return [UserReminderRecord.model_validate(row) for row in rows]

    async def update_reminder(
        self,
        *,
        reminder_id: str,
        user_id: str,
        updates: UserReminderUpdate,
    ) -> UserReminderRecord | None:
        """Apply partial updates for ``(reminder_id, user_id)``, preserving omitted fields and explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set:
            return await self.get_for_user(reminder_id=reminder_id, user_id=user_id)

        set_clauses: list[str] = []
        params: dict[str, Any] = {"reminder_id": reminder_id, "user_id": user_id}

        allowed_scalar_fields = (
            "title",
            "category",
            "target_date",
            "target_time",
            "target_timestamp",
            "venue",
            "status",
            "advance_hours",
        )
        for field_name in allowed_scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        if "metadata_json" in fields_set:
            set_clauses.append("metadata_json = CAST(:metadata_json AS jsonb)")
            params["metadata_json"] = (
                json.dumps(updates.metadata_json, default=str)
                if updates.metadata_json is not None
                else None
            )

        set_clauses.append("updated_at = NOW()")
        stmt = text(
            f"""
            UPDATE user_reminders
            SET {', '.join(set_clauses)}
            WHERE id = :reminder_id
              AND user_id = :user_id
            RETURNING {_REMINDER_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_user_reminder", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_user_reminder", type(exc).__name__) from exc

        return UserReminderRecord.model_validate(row) if row is not None else None

    async def reschedule_reminder(
        self,
        *,
        reminder_id: str,
        user_id: str,
        new_date: str,
        new_time: str | None = None,
        target_timestamp: str | None = None,
        timezone_name: str = "Asia/Kolkata",
    ) -> UserReminderRecord | None:
        """Reschedule an existing owned reminder and reset status to ``pending``."""
        from app.services.timezone_service import parse_local_date_time_to_utc

        time_val = new_time or "19:00"
        if target_timestamp:
            iso_ts = target_timestamp
        else:
            iso_ts = parse_local_date_time_to_utc(
                new_date, time_val, timezone_name, dst_policy="earliest"
            ).isoformat()
        return await self.update_reminder(
            reminder_id=reminder_id,
            user_id=user_id,
            updates=UserReminderUpdate(
                target_date=new_date,
                target_time=time_val,
                target_timestamp=iso_ts,
                status="pending",
            ),
        )

    async def update_status(
        self,
        *,
        reminder_id: str,
        user_id: str,
        status: ReminderStatus,
    ) -> UserReminderRecord | None:
        """Update status of an owned reminder (``pending``, ``completed``, ``missed``, or ``cancelled``)."""
        return await self.update_reminder(
            reminder_id=reminder_id,
            user_id=user_id,
            updates=UserReminderUpdate(status=status),
        )

    async def mark_completed(
        self,
        *,
        reminder_id: str,
        user_id: str,
    ) -> UserReminderRecord | None:
        """Mark an owned reminder as ``completed``."""
        return await self.update_status(
            reminder_id=reminder_id,
            user_id=user_id,
            status="completed",
        )
