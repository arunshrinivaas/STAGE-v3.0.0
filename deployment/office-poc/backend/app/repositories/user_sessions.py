"""PostgreSQL repository for `user_sessions` (Task 10B — persistence only)."""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)


class UserSessionRecord(BaseModel):
    """Typed session record (never exposes legacy plaintext `token` column)."""

    id: str
    user_id: str
    token_hash: str
    role: str
    created_at: datetime
    expires_at: datetime
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    revoked_reason: Optional[str] = None


_SESSION_COLS = (
    "id, user_id, token_hash, role, created_at, expires_at, "
    "last_used_at, revoked_at, revoked_reason"
)


class UserSessionRepository(BaseAsyncRepository):
    """Asynchronous PostgreSQL repository for `user_sessions`."""

    async def create_session(
        self,
        *,
        session_id: str,
        user_id: str,
        token_hash: str,
        role: str,
        expires_at: datetime,
    ) -> UserSessionRecord:
        """Persist a new hashed opaque-token session with `token = NULL`."""
        clean_sid = (session_id or "").strip()
        clean_uid = (user_id or "").strip()
        clean_hash = (token_hash or "").strip()
        if not clean_sid or not clean_uid or not clean_hash:
            raise ValueError("session_id, user_id, and token_hash must not be empty.")

        stmt = text(
            f"""
            INSERT INTO user_sessions (id, token, user_id, token_hash, role, expires_at)
            VALUES (:id, NULL, :user_id, :token_hash, :role, :expires_at)
            RETURNING {_SESSION_COLS}
            """
        )
        params = {
            "id": clean_sid,
            "user_id": clean_uid,
            "token_hash": clean_hash,
            "role": role,
            "expires_at": expires_at,
        }
        try:
            result = await self.session.execute(stmt, params)
            row = result.mappings().first()
            if row is None:
                raise RepositoryQueryError("user_sessions.create_session", "INSERT returned no row")
            return UserSessionRecord.model_validate(dict(row))
        except IntegrityError as exc:
            err_lower = str(exc.orig).lower() if getattr(exc, "orig", None) else str(exc).lower()
            if "unique" in err_lower or "duplicate" in err_lower:
                raise DuplicateEntityError("user_session", type(exc).__name__) from exc
            raise RepositoryIntegrityError("user_sessions.create_session", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("user_sessions.create_session", type(exc).__name__) from exc

    async def get_by_id(self, session_id: str) -> Optional[UserSessionRecord]:
        clean_sid = (session_id or "").strip()
        if not clean_sid:
            return None
        row = await self._fetch_one_mapping(
            text(f"SELECT {_SESSION_COLS} FROM user_sessions WHERE id = :id LIMIT 1"),
            params={"id": clean_sid},
            operation="user_sessions.get_by_id",
        )
        return UserSessionRecord.model_validate(row) if row is not None else None

    async def get_by_token_hash(
        self,
        token_hash: str,
        *,
        active_only: bool = True,
    ) -> Optional[UserSessionRecord]:
        """Look up a session by SHA-256 token hash, enforcing expiry and revocation by default."""
        clean_hash = (token_hash or "").strip()
        if not clean_hash:
            return None

        where_extra = " AND revoked_at IS NULL AND expires_at > NOW()" if active_only else ""
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_SESSION_COLS} FROM user_sessions "
                f"WHERE token_hash = :token_hash{where_extra} LIMIT 1"
            ),
            params={"token_hash": clean_hash},
            operation="user_sessions.get_by_token_hash",
        )
        return UserSessionRecord.model_validate(row) if row is not None else None

    async def update_last_used(
        self,
        session_id: str,
        timestamp: Optional[datetime] = None,
    ) -> Optional[UserSessionRecord]:
        clean_sid = (session_id or "").strip()
        if not clean_sid:
            return None
        stmt = text(
            f"""
            UPDATE user_sessions
            SET last_used_at = COALESCE(:ts, NOW())
            WHERE id = :id AND revoked_at IS NULL
            RETURNING {_SESSION_COLS}
            """
        )
        try:
            result = await self.session.execute(stmt, {"id": clean_sid, "ts": timestamp})
            row = result.mappings().first()
            return UserSessionRecord.model_validate(dict(row)) if row is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("user_sessions.update_last_used", type(exc).__name__) from exc

    async def revoke_session(
        self,
        session_id: str,
        reason: Optional[str] = None,
    ) -> Optional[UserSessionRecord]:
        clean_sid = (session_id or "").strip()
        if not clean_sid:
            return None
        stmt = text(
            f"""
            UPDATE user_sessions
            SET revoked_at = COALESCE(revoked_at, NOW()),
                revoked_reason = COALESCE(revoked_reason, :reason)
            WHERE id = :id
            RETURNING {_SESSION_COLS}
            """
        )
        try:
            result = await self.session.execute(stmt, {"id": clean_sid, "reason": reason})
            row = result.mappings().first()
            return UserSessionRecord.model_validate(dict(row)) if row is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("user_sessions.revoke_session", type(exc).__name__) from exc

    async def revoke_all_for_user(
        self,
        user_id: str,
        reason: Optional[str] = None,
    ) -> int:
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            return 0
        stmt = text(
            """
            UPDATE user_sessions
            SET revoked_at = NOW(),
                revoked_reason = :reason
            WHERE user_id = :user_id AND revoked_at IS NULL
            """
        )
        try:
            result = await self.session.execute(stmt, {"user_id": clean_uid, "reason": reason})
            return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("user_sessions.revoke_all_for_user", type(exc).__name__) from exc

    async def get_active_sessions_for_user(self, user_id: str) -> List[UserSessionRecord]:
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            return []
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_SESSION_COLS}
                FROM user_sessions
                WHERE user_id = :user_id
                  AND revoked_at IS NULL
                  AND expires_at > NOW()
                ORDER BY created_at DESC
                """
            ),
            params={"user_id": clean_uid},
            operation="user_sessions.get_active_sessions_for_user",
        )
        return [UserSessionRecord.model_validate(r) for r in rows]
