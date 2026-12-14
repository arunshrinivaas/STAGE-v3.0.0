"""PostgreSQL repository for ``user_settings``."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import RepositoryIntegrityError, RepositoryQueryError
from app.services.timezone_service import DEFAULT_TIMEZONE, normalize_iana_timezone

DEFAULT_RECOMMENDATION_CATEGORIES = ["Music", "Theatre", "Dance", "Spoken Word"]


class UserSettingsRecord(BaseModel):
    """Typed representation of a row in ``user_settings``."""

    model_config = ConfigDict(from_attributes=True)

    user_id: str
    theme: str = "system"
    layout_density: str = "comfortable"
    email_notifications: bool = True
    booking_confirmations: bool = True
    request_status_updates: bool = True
    cause_updates: bool = True
    ai_recommendations: bool = True
    proactive_ai_assistance: bool = True
    ai_notification_preferences: str = "all"
    preferred_recommendation_categories: list[str] = Field(
        default_factory=lambda: list(DEFAULT_RECOMMENDATION_CATEGORIES)
    )
    calendar_sync_enabled: bool = False
    calendar_provider: str = "download_ics"
    reminder_advance_hours: int = 24
    timezone: str = DEFAULT_TIMEZONE
    updated_at: datetime

    @field_validator("preferred_recommendation_categories", mode="before")
    @classmethod
    def _coerce_categories(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, list):
                raise ValueError("preferred_recommendation_categories must decode to a list")
            return [str(item) for item in parsed]
        if isinstance(value, list):
            return [str(item) for item in value]
        raise TypeError(f"Unsupported categories type: {type(value).__name__}")


class UserSettingsUpdate(BaseModel):
    """Partial update payload for ``user_settings``; ``None`` fields are preserved."""

    theme: str | None = None
    layout_density: str | None = None
    email_notifications: bool | None = None
    booking_confirmations: bool | None = None
    request_status_updates: bool | None = None
    cause_updates: bool | None = None
    ai_recommendations: bool | None = None
    proactive_ai_assistance: bool | None = None
    ai_notification_preferences: str | None = None
    preferred_recommendation_categories: list[str] | None = None
    calendar_sync_enabled: bool | None = None
    calendar_provider: str | None = None
    reminder_advance_hours: int | None = None
    timezone: str | None = None

    @field_validator("timezone", mode="before")
    @classmethod
    def _validate_tz(cls, value: Any) -> str | None:
        if value is None:
            return None
        return normalize_iana_timezone(str(value))


_USER_SETTINGS_BASE_COLUMNS = """
    user_id,
    theme,
    layout_density,
    email_notifications,
    booking_confirmations,
    request_status_updates,
    cause_updates,
    ai_recommendations,
    proactive_ai_assistance,
    ai_notification_preferences,
    preferred_recommendation_categories,
    calendar_sync_enabled,
    calendar_provider,
    reminder_advance_hours,
    updated_at
"""

_USER_SETTINGS_COLUMNS = f"""
    {_USER_SETTINGS_BASE_COLUMNS},
    timezone
"""


class UserSettingsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``user_settings``.

    Uses caller-owned ``AsyncSession`` transactions and never calls
    ``commit()`` or ``rollback()``.
    """

    async def _has_timezone_column(self) -> bool:
        """Check whether ``user_settings.timezone`` exists (migration 0018+)."""
        stmt = text(
            """
            SELECT 1 AS present
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'user_settings'
              AND column_name = 'timezone'
            LIMIT 1
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {},
            operation="check_user_settings_timezone_column",
        )
        return row is not None

    async def get_by_user_id(self, user_id: str) -> UserSettingsRecord | None:
        """Retrieve settings for ``user_id``, or ``None`` if not yet initialized."""
        has_tz = await self._has_timezone_column()
        cols = _USER_SETTINGS_COLUMNS if has_tz else _USER_SETTINGS_BASE_COLUMNS
        stmt = text(
            f"""
            SELECT {cols}
            FROM user_settings
            WHERE user_id = :user_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"user_id": user_id},
            operation="get_user_settings",
        )
        return UserSettingsRecord.model_validate(row) if row is not None else None

    async def get_or_create_defaults(self, user_id: str) -> UserSettingsRecord:
        """Return settings for ``user_id``, safely initializing defaults if absent."""
        existing = await self.get_by_user_id(user_id)
        if existing is not None:
            return existing

        insert_stmt = text(
            """
            INSERT INTO user_settings (user_id)
            VALUES (:user_id)
            ON CONFLICT (user_id) DO NOTHING
            """
        )
        try:
            await self.session.execute(insert_stmt, {"user_id": user_id})
        except IntegrityError as exc:
            raise RepositoryIntegrityError("init_user_settings", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("init_user_settings", type(exc).__name__) from exc

        record = await self.get_by_user_id(user_id)
        if record is None:
            raise RepositoryQueryError(
                "init_user_settings",
                f"Failed to retrieve initialized settings for user '{user_id}'",
            )
        return record

    async def update_settings(
        self,
        user_id: str,
        updates: UserSettingsUpdate,
    ) -> UserSettingsRecord:
        """Apply partial updates to ``user_settings`` without overwriting unspecified fields."""
        await self.get_or_create_defaults(user_id)

        categories_json = (
            json.dumps(updates.preferred_recommendation_categories)
            if updates.preferred_recommendation_categories is not None
            else None
        )
        has_tz = await self._has_timezone_column()
        cols = _USER_SETTINGS_COLUMNS if has_tz else _USER_SETTINGS_BASE_COLUMNS
        tz_set = "timezone = COALESCE(CAST(:timezone AS text), timezone)," if has_tz else ""
        stmt = text(
            f"""
            UPDATE user_settings
            SET theme = COALESCE(CAST(:theme AS text), theme),
                layout_density = COALESCE(CAST(:layout_density AS text), layout_density),
                email_notifications = COALESCE(CAST(:email_notifications AS boolean), email_notifications),
                booking_confirmations = COALESCE(CAST(:booking_confirmations AS boolean), booking_confirmations),
                request_status_updates = COALESCE(CAST(:request_status_updates AS boolean), request_status_updates),
                cause_updates = COALESCE(CAST(:cause_updates AS boolean), cause_updates),
                ai_recommendations = COALESCE(CAST(:ai_recommendations AS boolean), ai_recommendations),
                proactive_ai_assistance = COALESCE(CAST(:proactive_ai_assistance AS boolean), proactive_ai_assistance),
                ai_notification_preferences = COALESCE(CAST(:ai_notification_preferences AS text), ai_notification_preferences),
                preferred_recommendation_categories = COALESCE(
                    CAST(:preferred_recommendation_categories AS jsonb),
                    preferred_recommendation_categories
                ),
                calendar_sync_enabled = COALESCE(CAST(:calendar_sync_enabled AS boolean), calendar_sync_enabled),
                calendar_provider = COALESCE(CAST(:calendar_provider AS text), calendar_provider),
                reminder_advance_hours = COALESCE(CAST(:reminder_advance_hours AS integer), reminder_advance_hours),
                {tz_set}
                updated_at = NOW()
            WHERE user_id = :user_id
            RETURNING {cols}
            """
        )
        params: dict[str, Any] = {
            "user_id": user_id,
            "theme": updates.theme,
            "layout_density": updates.layout_density,
            "email_notifications": updates.email_notifications,
            "booking_confirmations": updates.booking_confirmations,
            "request_status_updates": updates.request_status_updates,
            "cause_updates": updates.cause_updates,
            "ai_recommendations": updates.ai_recommendations,
            "proactive_ai_assistance": updates.proactive_ai_assistance,
            "ai_notification_preferences": updates.ai_notification_preferences,
            "preferred_recommendation_categories": categories_json,
            "calendar_sync_enabled": updates.calendar_sync_enabled,
            "calendar_provider": updates.calendar_provider,
            "reminder_advance_hours": updates.reminder_advance_hours,
        }
        if has_tz:
            params["timezone"] = updates.timezone
        row = await self._fetch_one_mapping(
            stmt,
            params,
            operation="update_user_settings",
        )
        if row is None:
            raise RepositoryQueryError("update_user_settings", f"Settings row missing for user '{user_id}'")
        return UserSettingsRecord.model_validate(row)
