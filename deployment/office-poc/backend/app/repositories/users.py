"""PostgreSQL repository for `users` (Task 10B — persistence only)."""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)


class UserRecord(BaseModel):
    """Typed public user record (never includes password_hash)."""

    id: str
    name: str
    email: str
    username: Optional[str] = None
    role: str
    avatar_url: Optional[str] = None
    bio: Optional[str] = None
    created_at: datetime


class UserAuthRecord(UserRecord):
    """Typed user record including password_hash strictly for auth verification."""

    password_hash: Optional[str] = None


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def normalize_username(username: Optional[str]) -> Optional[str]:
    clean = (username or "").strip().lower()
    return clean or None


_PUBLIC_COLS = "id, name, email, username, role, avatar_url, bio, created_at"
_AUTH_COLS = "id, name, email, username, role, password_hash, avatar_url, bio, created_at"


class UserRepository(BaseAsyncRepository):
    """Asynchronous PostgreSQL repository for `users`."""

    async def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        clean_id = (user_id or "").strip()
        if not clean_id:
            return None
        row = await self._fetch_one_mapping(
            text(f"SELECT {_PUBLIC_COLS} FROM users WHERE id = :user_id LIMIT 1"),
            params={"user_id": clean_id},
            operation="users.get_by_id",
        )
        return UserRecord.model_validate(row) if row is not None else None

    async def get_by_email(self, email: str) -> Optional[UserRecord]:
        norm = normalize_email(email)
        if not norm:
            return None
        row = await self._fetch_one_mapping(
            text(f"SELECT {_PUBLIC_COLS} FROM users WHERE LOWER(email) = :email LIMIT 1"),
            params={"email": norm},
            operation="users.get_by_email",
        )
        return UserRecord.model_validate(row) if row is not None else None

    async def get_auth_by_email(self, email: str) -> Optional[UserAuthRecord]:
        """Retrieve user with password_hash strictly for credential verification."""
        norm = normalize_email(email)
        if not norm:
            return None
        row = await self._fetch_one_mapping(
            text(f"SELECT {_AUTH_COLS} FROM users WHERE LOWER(email) = :email LIMIT 1"),
            params={"email": norm},
            operation="users.get_auth_by_email",
        )
        return UserAuthRecord.model_validate(row) if row is not None else None

    async def exists_by_email(self, email: str) -> bool:
        norm = normalize_email(email)
        if not norm:
            return False
        row = await self._fetch_one_mapping(
            text("SELECT 1 AS found FROM users WHERE LOWER(email) = :email LIMIT 1"),
            params={"email": norm},
            operation="users.exists_by_email",
        )
        return row is not None

    async def get_by_username(self, username: str) -> Optional[UserRecord]:
        norm = normalize_username(username)
        if not norm:
            return None
        row = await self._fetch_one_mapping(
            text(f"SELECT {_PUBLIC_COLS} FROM users WHERE LOWER(username) = :username LIMIT 1"),
            params={"username": norm},
            operation="users.get_by_username",
        )
        return UserRecord.model_validate(row) if row is not None else None

    async def exists_by_username(self, username: str) -> bool:
        norm = normalize_username(username)
        if not norm:
            return False
        row = await self._fetch_one_mapping(
            text("SELECT 1 AS found FROM users WHERE LOWER(username) = :username LIMIT 1"),
            params={"username": norm},
            operation="users.exists_by_username",
        )
        return row is not None

    async def create(
        self,
        *,
        user_id: str,
        name: str,
        email: str,
        role: str,
        username: Optional[str] = None,
        password_hash: Optional[str] = None,
        avatar_url: Optional[str] = None,
        bio: Optional[str] = None,
    ) -> UserRecord:
        norm_email = normalize_email(email)
        norm_username = normalize_username(username)
        clean_id = (user_id or "").strip()
        clean_name = (name or "").strip()
        if not clean_id or not clean_name or not norm_email:
            raise ValueError("user_id, name, and email must not be empty.")

        stmt = text(
            f"""
            INSERT INTO users (id, name, email, username, role, password_hash, avatar_url, bio)
            VALUES (:id, :name, :email, :username, :role, :password_hash, :avatar_url, :bio)
            RETURNING {_PUBLIC_COLS}
            """
        )
        params = {
            "id": clean_id,
            "name": clean_name,
            "email": norm_email,
            "username": norm_username,
            "role": role,
            "password_hash": password_hash,
            "avatar_url": avatar_url,
            "bio": bio,
        }
        try:
            result = await self.session.execute(stmt, params)
            row = result.mappings().first()
            if row is None:
                raise RepositoryQueryError("users.create", "INSERT returned no row")
            return UserRecord.model_validate(dict(row))
        except IntegrityError as exc:
            err_lower = str(exc.orig).lower() if getattr(exc, "orig", None) else str(exc).lower()
            if "unique" in err_lower or "duplicate" in err_lower:
                raise DuplicateEntityError("user", type(exc).__name__) from exc
            raise RepositoryIntegrityError("users.create", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("users.create", type(exc).__name__) from exc

    async def update_profile(
        self,
        user_id: str,
        *,
        name: Optional[str] = None,
        username: Optional[str] = None,
        bio: Optional[str] = None,
        avatar_url: Optional[str] = None,
    ) -> Optional[UserRecord]:
        """Update permitted profile fields (`name`, `username`, `bio`, `avatar_url`) for `user_id`."""
        clean_id = (user_id or "").strip()
        if not clean_id:
            return None

        set_clauses = []
        params: dict[str, object] = {"user_id": clean_id}
        if name is not None:
            set_clauses.append("name = :name")
            params["name"] = name.strip()
        if username is not None:
            set_clauses.append("username = :username")
            params["username"] = normalize_username(username)
        if bio is not None:
            set_clauses.append("bio = :bio")
            params["bio"] = bio.strip()
        if avatar_url is not None:
            set_clauses.append("avatar_url = :avatar_url")
            params["avatar_url"] = avatar_url.strip()

        if not set_clauses:
            return await self.get_by_id(clean_id)

        stmt = text(
            f"""
            UPDATE users
            SET {", ".join(set_clauses)}
            WHERE id = :user_id
            RETURNING {_PUBLIC_COLS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            row = result.mappings().first()
            return UserRecord.model_validate(dict(row)) if row is not None else None
        except IntegrityError as exc:
            err_lower = str(exc.orig).lower() if getattr(exc, "orig", None) else str(exc).lower()
            if "unique" in err_lower or "duplicate" in err_lower:
                raise DuplicateEntityError("user", type(exc).__name__) from exc
            raise RepositoryIntegrityError("users.update_profile", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("users.update_profile", type(exc).__name__) from exc

    async def update_password_hash(self, user_id: str, password_hash: str) -> bool:
        """Update password_hash for `user_id` without returning hashes or committing."""
        clean_id = (user_id or "").strip()
        if not clean_id or not password_hash:
            raise ValueError("user_id and password_hash must not be empty.")
        stmt = text(
            """
            UPDATE users
            SET password_hash = :password_hash
            WHERE id = :user_id
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {"user_id": clean_id, "password_hash": password_hash},
            )
            return bool(result.rowcount and result.rowcount > 0)
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("users.update_password_hash", type(exc).__name__) from exc
