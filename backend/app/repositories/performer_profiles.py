"""PostgreSQL repository for ``performer_profiles``."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)


class PerformerProfileRecord(BaseModel):
    """Typed representation of a row in ``performer_profiles``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None = None
    name: str
    handle: str
    avatar_url: str | None = None
    bio: str | None = None
    art_form: str
    sub_genre: str | None = None
    verified: bool = True
    created_at: datetime


class PerformerProfileUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    name: str | None = None
    handle: str | None = None
    avatar_url: str | None = None
    bio: str | None = None
    art_form: str | None = None
    sub_genre: str | None = None
    verified: bool | None = None


_PERFORMER_COLUMNS = """
    id,
    user_id,
    name,
    handle,
    avatar_url,
    bio,
    art_form,
    sub_genre,
    verified,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


class PerformerProfilesRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``performer_profiles``.

    Enforces ``user_id`` ownership on user-scoped updates and never calls
    ``commit()`` or ``rollback()``.
    """

    async def create_profile(
        self,
        *,
        name: str,
        handle: str,
        art_form: str,
        user_id: str | None = None,
        avatar_url: str | None = None,
        bio: str | None = None,
        sub_genre: str | None = None,
        verified: bool = True,
        profile_id: str | None = None,
        on_conflict_ignore: bool = False,
    ) -> PerformerProfileRecord | None:
        """Create a performer profile, translating unique ``handle``/``id`` vs. FK errors."""
        pid = profile_id or f"perf-{uuid.uuid4().hex[:12]}"
        conflict_clause = "ON CONFLICT DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO performer_profiles (
                id,
                user_id,
                name,
                handle,
                avatar_url,
                bio,
                art_form,
                sub_genre,
                verified
            )
            VALUES (
                :id,
                :user_id,
                :name,
                :handle,
                :avatar_url,
                :bio,
                :art_form,
                :sub_genre,
                :verified
            )
            {conflict_clause}
            RETURNING {_PERFORMER_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": pid,
                    "user_id": user_id,
                    "name": name,
                    "handle": handle,
                    "avatar_url": avatar_url,
                    "bio": bio,
                    "art_form": art_form,
                    "sub_genre": sub_genre,
                    "verified": verified,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "PerformerProfile",
                    f"id={pid}, handle={handle}",
                ) from exc
            raise RepositoryIntegrityError("create_performer_profile", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_performer_profile", type(exc).__name__) from exc

        return PerformerProfileRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, profile_id: str) -> PerformerProfileRecord | None:
        """Retrieve a performer profile by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_PERFORMER_COLUMNS}
            FROM performer_profiles
            WHERE id = :profile_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"profile_id": profile_id},
            operation="get_performer_profile_by_id",
        )
        return PerformerProfileRecord.model_validate(row) if row is not None else None

    async def get_by_user_id(self, user_id: str) -> PerformerProfileRecord | None:
        """Retrieve the performer profile associated with ``user_id``."""
        stmt = text(
            f"""
            SELECT {_PERFORMER_COLUMNS}
            FROM performer_profiles
            WHERE user_id = :user_id
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"user_id": user_id},
            operation="get_performer_profile_by_user_id",
        )
        return PerformerProfileRecord.model_validate(row) if row is not None else None

    async def get_by_handle(self, handle: str) -> PerformerProfileRecord | None:
        """Retrieve a performer profile by unique ``handle``."""
        stmt = text(
            f"""
            SELECT {_PERFORMER_COLUMNS}
            FROM performer_profiles
            WHERE handle = :handle
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"handle": handle},
            operation="get_performer_profile_by_handle",
        )
        return PerformerProfileRecord.model_validate(row) if row is not None else None

    async def list_profiles(
        self,
        *,
        art_form: str | None = None,
        verified: bool | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PerformerProfileRecord]:
        """List performer profiles with optional ``art_form``, ``verified``, and text filters."""
        search_pattern = f"%{search.strip()}%" if search and search.strip() else None
        stmt = text(
            f"""
            SELECT {_PERFORMER_COLUMNS}
            FROM performer_profiles
            WHERE (CAST(:art_form AS text) IS NULL OR art_form = CAST(:art_form AS text))
              AND (CAST(:verified AS boolean) IS NULL OR verified = CAST(:verified AS boolean))
              AND (
                  CAST(:search_pattern AS text) IS NULL
                  OR name ILIKE CAST(:search_pattern AS text)
                  OR handle ILIKE CAST(:search_pattern AS text)
                  OR art_form ILIKE CAST(:search_pattern AS text)
              )
            ORDER BY created_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "art_form": art_form,
                "verified": verified,
                "search_pattern": search_pattern,
                "limit": limit,
                "offset": offset,
            },
            operation="list_performer_profiles",
        )
        return [PerformerProfileRecord.model_validate(row) for row in rows]

    async def update_profile(
        self,
        *,
        profile_id: str,
        user_id: str,
        updates: PerformerProfileUpdate,
    ) -> PerformerProfileRecord | None:
        """Update an owned performer profile, preserving omitted fields and allowing explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set:
            stmt_check = text(
                f"""
                SELECT {_PERFORMER_COLUMNS}
                FROM performer_profiles
                WHERE id = :profile_id
                  AND user_id = :user_id
                """
            )
            row = await self._fetch_one_mapping(
                stmt_check,
                {"profile_id": profile_id, "user_id": user_id},
                operation="get_owned_performer_profile",
            )
            return PerformerProfileRecord.model_validate(row) if row is not None else None

        set_clauses: list[str] = []
        params: dict[str, Any] = {"profile_id": profile_id, "user_id": user_id}
        allowed_fields = ("name", "handle", "avatar_url", "bio", "art_form", "sub_genre", "verified")
        for field_name in allowed_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        stmt = text(
            f"""
            UPDATE performer_profiles
            SET {', '.join(set_clauses)}
            WHERE id = :profile_id
              AND user_id = :user_id
            RETURNING {_PERFORMER_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "PerformerProfile",
                    f"handle={updates.handle}",
                ) from exc
            raise RepositoryIntegrityError("update_performer_profile", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_performer_profile", type(exc).__name__) from exc

        return PerformerProfileRecord.model_validate(row) if row is not None else None
