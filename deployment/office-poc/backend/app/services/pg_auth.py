"""PostgreSQL-backed opaque bearer-token authentication service (Task 10C).

Security guarantees:
- Strictly requires PostgreSQL (`app.postgres.get_async_db`); never falls back to SQLite.
- Rejects `X-STAGE-Role` and `ADMIN_DEV_SECRET` bypasses completely.
- Stores only SHA-256 hashes of opaque `stg_tok_...` bearer tokens (`user_sessions.token_hash`).
- Preserves bcrypt (rounds=12) and legacy salted SHA-256 password verification.
- Rejects self-registration for privileged `admin` role.
- Never logs credentials, bearer tokens, or password hashes.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator, Dict, List, Optional

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.postgres import get_session_factory
from app.repositories.exceptions import DuplicateEntityError, RepositoryError
from app.repositories.user_sessions import UserSessionRecord, UserSessionRepository
from app.repositories.users import UserRecord, UserRepository
from app.services.auth import hash_password, verify_password

SESSION_TTL_DAYS = 14
ALLOWED_SELF_REGISTER_ROLES = {"performer", "provider", "audience", "organiser"}
DEFAULT_AVATAR_URL = (
    "https://images.unsplash.com/photo-1535713875002-d1d0cf377fde"
    "?w=160&auto=format&fit=crop&q=80"
)


def generate_opaque_token() -> str:
    """Generate a high-entropy opaque bearer token matching the `stg_tok_` contract."""
    return f"stg_tok_{secrets.token_urlsafe(32)}"


def hash_bearer_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque bearer token for `user_sessions.token_hash`."""
    if not raw_token or not raw_token.strip():
        raise ValueError("Bearer token must not be empty.")
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


async def get_pg_db_required() -> AsyncGenerator[AsyncSession, None]:
    """Yield an AsyncSession or fail closed with HTTP 503 if PostgreSQL is unavailable."""
    factory = get_session_factory()
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL identity service is unavailable.",
        )
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except HTTPException:
            await session.rollback()
            raise
        except Exception:
            await session.rollback()
            raise


class PostgresAuthService:
    """Service coordinating PostgreSQL `users` and `user_sessions` repositories."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.sessions = UserSessionRepository(session)

    async def register_user(
        self,
        *,
        name: str,
        email: str,
        password: str,
        role: str = "performer",
        avatar_url: Optional[str] = None,
        bio: Optional[str] = None,
    ) -> tuple[str, UserRecord]:
        if role not in ALLOWED_SELF_REGISTER_ROLES:
            raise HTTPException(
                status_code=403,
                detail=f"Self-registration for role '{role}' is not permitted.",
            )
        if not password or len(password) < 6:
            raise HTTPException(
                status_code=400,
                detail="Password must be at least 6 characters.",
            )

        if await self.users.exists_by_email(email):
            raise HTTPException(
                status_code=400,
                detail="An account with this email address already exists.",
            )

        user_id = f"usr-{secrets.token_hex(8)}"
        pw_hash = hash_password(password)
        try:
            user = await self.users.create(
                user_id=user_id,
                name=name,
                email=email,
                role=role,
                password_hash=pw_hash,
                avatar_url=avatar_url or DEFAULT_AVATAR_URL,
                bio=bio or f"Active {role.title()} on STAGE.",
            )
        except DuplicateEntityError:
            raise HTTPException(
                status_code=400,
                detail="An account with this email address already exists.",
            )

        raw_token = await self._issue_session(user.id, user.role)
        return raw_token, user

    async def login_user(self, *, email: str, password: str) -> tuple[str, UserRecord]:
        if not email or not password:
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        auth_user = await self.users.get_auth_by_email(email)
        if auth_user is None or not verify_password(password, auth_user.password_hash or ""):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        raw_token = await self._issue_session(auth_user.id, auth_user.role)
        public_user = UserRecord(
            id=auth_user.id,
            name=auth_user.name,
            email=auth_user.email,
            username=auth_user.username,
            role=auth_user.role,
            avatar_url=auth_user.avatar_url,
            bio=auth_user.bio,
            created_at=auth_user.created_at,
        )
        return raw_token, public_user

    async def authenticate_token(self, raw_token: str) -> tuple[UserRecord, UserSessionRecord]:
        try:
            token_hash = hash_bearer_token(raw_token)
        except ValueError:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired session token. Please re-authenticate.",
            )

        sess = await self.sessions.get_by_token_hash(token_hash, active_only=True)
        if sess is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired session token. Please re-authenticate.",
            )

        user = await self.users.get_by_id(sess.user_id)
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired session token. Please re-authenticate.",
            )

        await self.sessions.update_last_used(sess.id)
        return user, sess

    async def logout_token(self, raw_token: str) -> bool:
        try:
            token_hash = hash_bearer_token(raw_token)
        except ValueError:
            return False

        sess = await self.sessions.get_by_token_hash(token_hash, active_only=True)
        if sess is None:
            return False
        revoked = await self.sessions.revoke_session(sess.id, reason="logout")
        return revoked is not None

    async def update_profile(
        self,
        *,
        authenticated_user_id: str,
        name: Optional[str] = None,
        bio: Optional[str] = None,
        avatar_url: Optional[str] = None,
    ) -> UserRecord:
        updated = await self.users.update_profile(
            authenticated_user_id,
            name=name,
            bio=bio,
            avatar_url=avatar_url,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="User not found.")
        return updated

    async def change_password(
        self,
        *,
        authenticated_user: UserRecord,
        current_password: str,
        new_password: str,
    ) -> int:
        if not new_password or len(new_password) < 6:
            raise HTTPException(
                status_code=400,
                detail="New password must be at least 6 characters.",
            )

        auth_user = await self.users.get_auth_by_email(authenticated_user.email)
        if auth_user is None:
            raise HTTPException(status_code=404, detail="User not found.")

        if not verify_password(current_password, auth_user.password_hash or ""):
            raise HTTPException(status_code=400, detail="Current password is incorrect.")

        new_hash = hash_password(new_password)
        updated = await self.users.update_password_hash(authenticated_user.id, new_hash)
        if not updated:
            raise HTTPException(status_code=404, detail="User not found.")

        # Security policy: revoke all active sessions for this user upon password change
        return await self.sessions.revoke_all_for_user(
            authenticated_user.id,
            reason="password_change",
        )

    async def _issue_session(self, user_id: str, role: str) -> str:
        raw_token = generate_opaque_token()
        token_hash = hash_bearer_token(raw_token)
        session_id = f"sess_{secrets.token_hex(12)}"
        expires_at = datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)
        await self.sessions.create_session(
            session_id=session_id,
            user_id=user_id,
            token_hash=token_hash,
            role=role,
            expires_at=expires_at,
        )
        return raw_token


def get_pg_auth_service(
    session: AsyncSession = Depends(get_pg_db_required),
) -> PostgresAuthService:
    return PostgresAuthService(session)


async def get_pg_current_user(
    authorization: Optional[str] = Header(None),
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
) -> UserRecord:
    """Strictly authenticate Bearer token against PostgreSQL; never honors X-STAGE-Role."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please provide a valid Bearer token.",
        )
    token = authorization[7:].strip()
    try:
        user, _ = await auth_service.authenticate_token(token)
        return user
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL identity service is unavailable.",
        )


async def get_pg_optional_user(
    authorization: Optional[str] = Header(None),
    auth_service: PostgresAuthService = Depends(get_pg_auth_service),
) -> Optional[UserRecord]:
    """Authenticate Bearer token if provided; return None for anonymous public discovery."""
    if authorization is None:
        return None
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please provide a valid Bearer token.",
        )
    token = authorization[7:].strip()
    try:
        user, _ = await auth_service.authenticate_token(token)
        return user
    except RepositoryError:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL identity service is unavailable.",
        )


def require_pg_role(allowed_roles: List[str]):
    """Role enforcement dependency deriving role strictly from validated server-side records."""

    async def _role_checker(
        current_user: UserRecord = Depends(get_pg_current_user),
    ) -> UserRecord:
        if current_user.role not in allowed_roles and current_user.role != "admin":
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Forbidden: Role '{current_user.role}' cannot perform this action. "
                    f"Required: {', '.join(allowed_roles)}"
                ),
            )
        return current_user

    return _role_checker
