"""PostgreSQL-backed v3 identity & authentication router (Task 10C).

Preserves existing opaque bearer-token response contracts under `/api/v3/auth`
and `/api/v3/users` without altering legacy SQLite routes or dual-writing.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.repositories.exceptions import RepositoryError
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.user_settings import UserSettingsRepository, UserSettingsUpdate
from app.repositories.users import UserRecord
from app.schemas.settings import UserSettingsModel, UserSettingsUpdateRequest
from app.schemas.auth import AuthResponse, DemoLoginRequest, LoginRequest, RegisterRequest
from app.schemas.settings import ChangePasswordRequest, UpdateProfileRequest
from app.schemas.user import UserResponse
from app.services.pg_auth import (
    PostgresAuthService,
    get_pg_auth_service,
    get_pg_current_user,
    get_pg_db_required,
)
from app.services.pg_seed_data import is_synthetic_seeding_allowed

router = APIRouter(prefix="/api/v3", tags=["Identity v3 (PostgreSQL)"])


def _to_user_response(user: UserRecord) -> UserResponse:
    return UserResponse(
        id=user.id,
        name=user.name,
        email=user.email,
        username=user.username,
        role=user.role,
        avatarUrl=user.avatar_url,
        bio=user.bio,
        createdAt=user.created_at.isoformat(),
    )


@router.post("/auth/register", response_model=AuthResponse, status_code=201)
async def v3_register(
    payload: RegisterRequest,
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    try:
        token, user = await auth_service.register_user(
            name=payload.name,
            email=payload.email,
            password=payload.password or "",
            role=payload.role,
            avatar_url=payload.avatarUrl,
            bio=payload.bio,
        )
        return AuthResponse(token=token, user=_to_user_response(user))
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")


@router.post("/auth/login", response_model=AuthResponse)
async def v3_login(
    payload: LoginRequest,
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    try:
        token, user = await auth_service.login_user(
            email=payload.email,
            password=payload.password or "",
        )
        return AuthResponse(token=token, user=_to_user_response(user))
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")


@router.get("/auth/me", response_model=UserResponse)
async def v3_get_me(current_user: UserRecord = Depends(get_pg_current_user)):
    return _to_user_response(current_user)


@router.post("/auth/logout")
async def v3_logout(
    authorization: Optional[str] = Header(None),
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
        try:
            await auth_service.logout_token(token)
        except RepositoryError:
            raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")
    return {"status": "logged_out", "message": "Successfully signed out."}


@router.put("/users/me/profile", response_model=UserResponse)
async def v3_update_my_profile(
    payload: UpdateProfileRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    try:
        updated = await auth_service.update_profile(
            authenticated_user_id=current_user.id,
            name=payload.name,
            bio=payload.bio,
            avatar_url=payload.avatar_url,
        )
        return _to_user_response(updated)
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")


@router.post("/users/me/change-password")
async def v3_change_my_password(
    payload: ChangePasswordRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    try:
        revoked_count = await auth_service.change_password(
            authenticated_user=current_user,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
        return {
            "status": "success",
            "message": "Password updated successfully.",
            "revoked_sessions": revoked_count,
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")


@router.get("/users/me/settings", response_model=UserSettingsModel)
async def v3_get_my_settings(
    current_user: UserRecord = Depends(get_pg_current_user),
    session=Depends(get_pg_db_required),
) -> UserSettingsModel:
    try:
        rec = await UserSettingsRepository(session).get_or_create_defaults(current_user.id)
        return UserSettingsModel(
            user_id=rec.user_id,
            theme=rec.theme,
            layout_density=rec.layout_density,
            email_notifications=rec.email_notifications,
            booking_confirmations=rec.booking_confirmations,
            request_status_updates=rec.request_status_updates,
            cause_updates=rec.cause_updates,
            ai_recommendations=rec.ai_recommendations,
            proactive_ai_assistance=rec.proactive_ai_assistance,
            ai_notification_preferences=rec.ai_notification_preferences,
            preferred_recommendation_categories=list(rec.preferred_recommendation_categories),
            calendar_sync_enabled=rec.calendar_sync_enabled,
            calendar_provider=rec.calendar_provider,
            reminder_advance_hours=rec.reminder_advance_hours,
            timezone=rec.timezone,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL settings service is unavailable.")


_DEMO_ROLE_TO_USER = {
    "performer": "usr-aarav",
    "provider": "usr-heritage",
    "audience": "usr-rhea",
    "organiser": "usr-delta",
    "admin": "usr-admin",
}


@router.post("/auth/demo-login", response_model=AuthResponse)
async def v3_demo_login(
    payload: DemoLoginRequest,
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
):
    if not is_synthetic_seeding_allowed():
        raise HTTPException(
            status_code=403,
            detail="Demo login is disabled outside development/test environments.",
        )
    try:
        target_user_id = payload.userId or _DEMO_ROLE_TO_USER.get(payload.role, "usr-aarav")
        user = await auth_service.users.get_by_id(target_user_id)
        if user is None:
            row = (
                await auth_service.session.execute(
                    text("SELECT id FROM users WHERE role = :role ORDER BY id ASC LIMIT 1"),
                    {"role": payload.role},
                )
            ).mappings().first()
            if row is not None:
                user = await auth_service.users.get_by_id(row["id"])
        if user is None:
            raise HTTPException(
                status_code=404,
                detail=f"Demo user for role '{payload.role}' not found.",
            )
        raw_token = await auth_service._issue_session(user.id, user.role)
        return AuthResponse(token=raw_token, user=_to_user_response(user))
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL identity service is unavailable.")


@router.get("/users/me/reminders")
async def v3_get_my_reminders(
    current_user: UserRecord = Depends(get_pg_current_user),
    session=Depends(get_pg_db_required),
) -> Dict[str, Any]:
    try:
        rows = await UserRemindersRepository(session).list_for_user(
            user_id=current_user.id,
            include_cancelled=False,
            limit=200,
        )
        items = [
            {
                "id": r.id,
                "title": r.title,
                "date": r.target_date,
                "time": r.target_time or "",
                "venue": r.venue or "",
                "status": r.status,
                "type": r.category,
                "note": None,
            }
            for r in rows
        ]
        return {"reminders": items, "total": len(items)}
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL reminders service is unavailable.")


@router.put("/users/me/settings", response_model=UserSettingsModel)
async def v3_update_my_settings(
    payload: UserSettingsUpdateRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session=Depends(get_pg_db_required),
) -> UserSettingsModel:
    try:
        rec = await UserSettingsRepository(session).update_settings(
            current_user.id,
            UserSettingsUpdate(**payload.model_dump(exclude_unset=True)),
        )
        return UserSettingsModel(
            user_id=rec.user_id,
            theme=rec.theme,
            layout_density=rec.layout_density,
            email_notifications=rec.email_notifications,
            booking_confirmations=rec.booking_confirmations,
            request_status_updates=rec.request_status_updates,
            cause_updates=rec.cause_updates,
            ai_recommendations=rec.ai_recommendations,
            proactive_ai_assistance=rec.proactive_ai_assistance,
            ai_notification_preferences=rec.ai_notification_preferences,
            preferred_recommendation_categories=list(rec.preferred_recommendation_categories),
            calendar_sync_enabled=rec.calendar_sync_enabled,
            calendar_provider=rec.calendar_provider,
            reminder_advance_hours=rec.reminder_advance_hours,
            timezone=rec.timezone,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL settings service is unavailable.")
