"""Task 2.5 regression tests for settings API reliability, pre-0018 schema fallback, and ownership."""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.repositories.exceptions import RepositoryQueryError
from app.repositories.user_settings import UserSettingsRepository, UserSettingsUpdate
from app.repositories.users import UserRecord
from app.routers.v3_auth import v3_get_my_settings


def _make_user(user_id: str = "usr-rhea", role: str = "audience") -> UserRecord:
    return UserRecord(
        id=user_id,
        name="Rhea Sen",
        email="rhea.sen@example.com",
        role=role,
        password_hash="x",
        avatar_url=None,
        bio=None,
        timezone="Asia/Kolkata",
        created_at=datetime.now(timezone.utc),
        is_active=True,
    )


@pytest.mark.asyncio
async def test_user_settings_repository_handles_pre_0018_schema_without_timezone_column():
    session = MagicMock()
    session.execute = AsyncMock(return_value=MagicMock())
    repo = UserSettingsRepository(session)

    base_row = {
        "user_id": "usr-rhea",
        "theme": "system",
        "layout_density": "comfortable",
        "email_notifications": True,
        "booking_confirmations": True,
        "request_status_updates": True,
        "cause_updates": True,
        "ai_recommendations": True,
        "proactive_ai_assistance": True,
        "ai_notification_preferences": "all",
        "preferred_recommendation_categories": ["Music", "Theatre"],
        "calendar_sync_enabled": False,
        "calendar_provider": "download_ics",
        "reminder_advance_hours": 24,
        "updated_at": datetime.now(timezone.utc),
    }

    async def fake_fetch_one(stmt, params, operation=""):
        sql = str(stmt)
        if "information_schema.columns" in sql:
            return None  # Simulate pre-0018 schema without timezone column
        assert "timezone" not in sql.split("FROM")[0]
        return base_row

    repo._fetch_one_mapping = AsyncMock(side_effect=fake_fetch_one)
    rec = await repo.get_or_create_defaults("usr-rhea")
    assert rec.user_id == "usr-rhea"
    assert rec.timezone == "Asia/Kolkata"

    updated = await repo.update_settings("usr-rhea", UserSettingsUpdate(theme="dark"))
    assert updated.user_id == "usr-rhea"
    assert updated.timezone == "Asia/Kolkata"


@pytest.mark.asyncio
async def test_user_settings_repository_queries_timezone_when_column_present():
    session = MagicMock()
    repo = UserSettingsRepository(session)
    full_row = {
        "user_id": "usr-rhea",
        "theme": "dark",
        "layout_density": "comfortable",
        "email_notifications": True,
        "booking_confirmations": True,
        "request_status_updates": True,
        "cause_updates": True,
        "ai_recommendations": True,
        "proactive_ai_assistance": True,
        "ai_notification_preferences": "all",
        "preferred_recommendation_categories": ["Music"],
        "calendar_sync_enabled": False,
        "calendar_provider": "download_ics",
        "reminder_advance_hours": 24,
        "timezone": "America/New_York",
        "updated_at": datetime.now(timezone.utc),
    }

    async def fake_fetch_one(stmt, params, operation=""):
        sql = str(stmt)
        if "information_schema.columns" in sql:
            return {"present": 1}
        assert "timezone" in sql
        return full_row

    repo._fetch_one_mapping = AsyncMock(side_effect=fake_fetch_one)
    rec = await repo.get_or_create_defaults("usr-rhea")
    assert rec.timezone == "America/New_York"


@pytest.mark.asyncio
async def test_v3_get_my_settings_returns_503_on_real_db_failure_without_fabrication(monkeypatch):
    from app.routers import v3_auth

    class FailingRepo:
        def __init__(self, session):
            pass

        async def get_or_create_defaults(self, user_id: str):
            raise RepositoryQueryError("get_user_settings", "OperationalError")

    monkeypatch.setattr(v3_auth, "UserSettingsRepository", FailingRepo)
    with pytest.raises(HTTPException) as exc_info:
        await v3_get_my_settings(current_user=_make_user(), session=MagicMock())
    assert exc_info.value.status_code == 503
