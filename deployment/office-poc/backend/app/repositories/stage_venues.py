"""PostgreSQL repository for ``stage_venues``."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

VenueStatus = Literal["published", "unpublished", "archived"]


def _coerce_json_list(value: Any, *, field_name: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value)
        if not isinstance(parsed, list):
            raise ValueError(f"{field_name} must decode to a JSON list")
        return parsed
    if isinstance(value, list):
        return value
    raise TypeError(f"Unsupported {field_name} type: {type(value).__name__}")


class StageVenueRecord(BaseModel):
    """Typed representation of a row in ``stage_venues``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    venue_type: str
    address: str
    neighborhood: str
    city: str
    seated_capacity: int
    standing_capacity: int
    formatted_capacity: str
    suitable_categories: list[str] = Field(default_factory=list)
    amenities: list[str] = Field(default_factory=list)
    availability_notice: str
    availability_status: str = "open_slots"
    host_name: str
    host_role: str
    host_policy: str
    image_url: str
    is_demonstration: bool = True
    provider_id: str | None = None
    is_published: bool = True
    status: VenueStatus = "published"
    status_reason: str | None = None
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: datetime | None = None
    created_at: datetime

    @field_validator("suitable_categories", mode="before")
    @classmethod
    def _coerce_categories(cls, value: Any) -> list[str]:
        return [str(x) for x in _coerce_json_list(value, field_name="suitable_categories")]

    @field_validator("amenities", mode="before")
    @classmethod
    def _coerce_amenities(cls, value: Any) -> list[str]:
        return [str(x) for x in _coerce_json_list(value, field_name="amenities")]

    @field_validator("status_history", mode="before")
    @classmethod
    def _coerce_status_history(cls, value: Any) -> list[dict[str, Any]]:
        items = _coerce_json_list(value, field_name="status_history")
        return [dict(x) for x in items]


class StageVenueUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    name: str | None = None
    venue_type: str | None = None
    address: str | None = None
    neighborhood: str | None = None
    city: str | None = None
    seated_capacity: int | None = None
    standing_capacity: int | None = None
    formatted_capacity: str | None = None
    suitable_categories: list[str] | None = None
    amenities: list[str] | None = None
    availability_notice: str | None = None
    availability_status: str | None = None
    host_name: str | None = None
    host_role: str | None = None
    host_policy: str | None = None
    image_url: str | None = None
    is_demonstration: bool | None = None
    provider_id: str | None = None
    is_published: bool | None = None
    status: VenueStatus | None = None
    status_reason: str | None = None


_VENUE_COLUMNS = """
    id,
    name,
    venue_type,
    address,
    neighborhood,
    city,
    seated_capacity,
    standing_capacity,
    formatted_capacity,
    suitable_categories,
    amenities,
    availability_notice,
    availability_status,
    host_name,
    host_role,
    host_policy,
    image_url,
    is_demonstration,
    provider_id,
    is_published,
    status,
    status_reason,
    status_history,
    updated_at,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


class StageVenuesRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``stage_venues``.

    Strictly transaction-neutral and cache-free: never calls ``commit()``,
    ``rollback()``, or Redis operations. Callers coordinate ``CacheMetadataRepository``
    and ``OutboxRepository`` in the same ``AsyncSession`` transaction.
    """

    async def create_venue(
        self,
        *,
        name: str,
        venue_type: str,
        address: str,
        neighborhood: str,
        city: str,
        seated_capacity: int,
        standing_capacity: int,
        formatted_capacity: str,
        suitable_categories: list[str],
        amenities: list[str],
        availability_notice: str = "Open for Weekend Dusk & Evening slots",
        availability_status: str = "open_slots",
        host_name: str,
        host_role: str,
        host_policy: str,
        image_url: str,
        is_demonstration: bool = True,
        provider_id: str | None = None,
        is_published: bool = True,
        status: VenueStatus = "published",
        status_reason: str | None = None,
        status_history: list[dict[str, Any]] | None = None,
        venue_id: str | None = None,
        on_conflict_ignore: bool = False,
    ) -> StageVenueRecord | None:
        """Create a venue record in ``stage_venues``."""
        vid = venue_id or f"venue-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        conflict_clause = "ON CONFLICT (id) DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO stage_venues (
                id,
                name,
                venue_type,
                address,
                neighborhood,
                city,
                seated_capacity,
                standing_capacity,
                formatted_capacity,
                suitable_categories,
                amenities,
                availability_notice,
                availability_status,
                host_name,
                host_role,
                host_policy,
                image_url,
                is_demonstration,
                provider_id,
                is_published,
                status,
                status_reason,
                status_history
            )
            VALUES (
                :id,
                :name,
                :venue_type,
                :address,
                :neighborhood,
                :city,
                :seated_capacity,
                :standing_capacity,
                :formatted_capacity,
                CAST(:suitable_categories AS jsonb),
                CAST(:amenities AS jsonb),
                :availability_notice,
                :availability_status,
                :host_name,
                :host_role,
                :host_policy,
                :image_url,
                :is_demonstration,
                :provider_id,
                :is_published,
                :status,
                :status_reason,
                CAST(:status_history AS jsonb)
            )
            {conflict_clause}
            RETURNING {_VENUE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": vid,
                    "name": name,
                    "venue_type": venue_type,
                    "address": address,
                    "neighborhood": neighborhood,
                    "city": city,
                    "seated_capacity": seated_capacity,
                    "standing_capacity": standing_capacity,
                    "formatted_capacity": formatted_capacity,
                    "suitable_categories": json.dumps(suitable_categories),
                    "amenities": json.dumps(amenities),
                    "availability_notice": availability_notice,
                    "availability_status": availability_status,
                    "host_name": host_name,
                    "host_role": host_role,
                    "host_policy": host_policy,
                    "image_url": image_url,
                    "is_demonstration": is_demonstration,
                    "provider_id": provider_id,
                    "is_published": is_published,
                    "status": status,
                    "status_reason": status_reason,
                    "status_history": json.dumps(status_history or [], default=str),
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("StageVenue", f"id={vid}") from exc
            raise RepositoryIntegrityError("create_stage_venue", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_stage_venue", type(exc).__name__) from exc

        return StageVenueRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, venue_id: str) -> StageVenueRecord | None:
        """Retrieve a venue by ``id``, or ``None`` if missing."""
        clean_id = (venue_id or "").strip()
        if not clean_id:
            return None
        stmt = text(
            f"""
            SELECT {_VENUE_COLUMNS}
            FROM stage_venues
            WHERE id = :venue_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"venue_id": clean_id},
            operation="get_stage_venue_by_id",
        )
        return StageVenueRecord.model_validate(row) if row is not None else None

    async def get_by_name_ci(self, name: str) -> StageVenueRecord | None:
        """Case-insensitive lookup by venue ``name``."""
        stmt = text(
            f"""
            SELECT {_VENUE_COLUMNS}
            FROM stage_venues
            WHERE LOWER(name) = LOWER(:name)
            LIMIT 1
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"name": name.strip()},
            operation="get_stage_venue_by_name_ci",
        )
        return StageVenueRecord.model_validate(row) if row is not None else None

    async def list_venues(
        self,
        *,
        provider_id: str | None = None,
        city: str | None = None,
        is_published: bool | None = None,
        status: VenueStatus | None = None,
        availability_status: str | None = None,
        min_capacity: int | None = None,
        max_capacity: int | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StageVenueRecord]:
        """List venues with optional provider, city, status, capacity, and text filters."""
        search_pattern = f"%{search.strip()}%" if search and search.strip() else None
        stmt = text(
            f"""
            SELECT {_VENUE_COLUMNS}
            FROM stage_venues
            WHERE (CAST(:provider_id AS text) IS NULL OR provider_id = CAST(:provider_id AS text))
              AND (CAST(:city AS text) IS NULL OR LOWER(city) = LOWER(CAST(:city AS text)))
              AND (CAST(:is_published AS boolean) IS NULL OR is_published = CAST(:is_published AS boolean))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:availability_status AS text) IS NULL OR availability_status = CAST(:availability_status AS text))
              AND (CAST(:min_capacity AS integer) IS NULL OR GREATEST(seated_capacity, standing_capacity) >= CAST(:min_capacity AS integer))
              AND (CAST(:max_capacity AS integer) IS NULL OR LEAST(seated_capacity, standing_capacity) <= CAST(:max_capacity AS integer))
              AND (
                  CAST(:search_pattern AS text) IS NULL
                  OR name ILIKE CAST(:search_pattern AS text)
                  OR venue_type ILIKE CAST(:search_pattern AS text)
                  OR neighborhood ILIKE CAST(:search_pattern AS text)
                  OR city ILIKE CAST(:search_pattern AS text)
              )
            ORDER BY created_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "provider_id": provider_id,
                "city": city,
                "is_published": is_published,
                "status": status,
                "availability_status": availability_status,
                "min_capacity": min_capacity,
                "max_capacity": max_capacity,
                "search_pattern": search_pattern,
                "limit": limit,
                "offset": offset,
            },
            operation="list_stage_venues",
        )
        return [StageVenueRecord.model_validate(row) for row in rows]

    async def list_by_provider(
        self,
        *,
        provider_id: str,
        status: VenueStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StageVenueRecord]:
        """List venues owned by ``provider_id``."""
        return await self.list_venues(
            provider_id=provider_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def update_venue(
        self,
        *,
        venue_id: str,
        updates: StageVenueUpdate,
        provider_id: str | None = None,
    ) -> StageVenueRecord | None:
        """Apply partial updates to ``stage_venues`` (owner-scoped when ``provider_id`` is given)."""
        fields_set = updates.model_fields_set
        if not fields_set:
            if provider_id is None:
                return await self.get_by_id(venue_id)
            stmt_check = text(
                f"""
                SELECT {_VENUE_COLUMNS}
                FROM stage_venues
                WHERE id = :venue_id
                  AND provider_id = :provider_id
                """
            )
            row = await self._fetch_one_mapping(
                stmt_check,
                {"venue_id": venue_id, "provider_id": provider_id},
                operation="get_owned_stage_venue",
            )
            return StageVenueRecord.model_validate(row) if row is not None else None

        set_clauses: list[str] = []
        params: dict[str, Any] = {"venue_id": venue_id}

        scalar_fields = (
            "name",
            "venue_type",
            "address",
            "neighborhood",
            "city",
            "seated_capacity",
            "standing_capacity",
            "formatted_capacity",
            "availability_notice",
            "availability_status",
            "host_name",
            "host_role",
            "host_policy",
            "image_url",
            "is_demonstration",
            "provider_id",
            "is_published",
            "status",
            "status_reason",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        if "suitable_categories" in fields_set:
            set_clauses.append("suitable_categories = CAST(:suitable_categories AS jsonb)")
            params["suitable_categories"] = json.dumps(updates.suitable_categories or [])
        if "amenities" in fields_set:
            set_clauses.append("amenities = CAST(:amenities AS jsonb)")
            params["amenities"] = json.dumps(updates.amenities or [])

        set_clauses.append("updated_at = NOW()")
        owner_clause = ""
        if provider_id is not None:
            owner_clause = "AND provider_id = :owner_provider_id"
            params["owner_provider_id"] = provider_id

        stmt = text(
            f"""
            UPDATE stage_venues
            SET {', '.join(set_clauses)}
            WHERE id = :venue_id
              {owner_clause}
            RETURNING {_VENUE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_stage_venue", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_stage_venue", type(exc).__name__) from exc

        return StageVenueRecord.model_validate(row) if row is not None else None

    async def update_availability(
        self,
        *,
        venue_id: str,
        availability_status: str,
        availability_notice: str | None = None,
        provider_id: str | None = None,
    ) -> StageVenueRecord | None:
        """Update venue availability status and optional notice."""
        upd = (
            StageVenueUpdate(
                availability_status=availability_status,
                availability_notice=availability_notice,
            )
            if availability_notice is not None
            else StageVenueUpdate(availability_status=availability_status)
        )
        return await self.update_venue(
            venue_id=venue_id,
            updates=upd,
            provider_id=provider_id,
        )

    async def transition_status(
        self,
        *,
        venue_id: str,
        status: VenueStatus,
        is_published: bool,
        status_reason: str | None = None,
        status_history_entry: dict[str, Any] | None = None,
        provider_id: str | None = None,
    ) -> StageVenueRecord | None:
        """Transition venue publish/archive status and atomically append ``status_history``."""
        entry_json = (
            json.dumps([status_history_entry], default=str)
            if status_history_entry is not None
            else "[]"
        )
        owner_clause = "AND provider_id = :provider_id" if provider_id is not None else ""
        params: dict[str, Any] = {
            "venue_id": venue_id,
            "status": status,
            "is_published": is_published,
            "status_reason": status_reason,
            "entry_json": entry_json,
        }
        if provider_id is not None:
            params["provider_id"] = provider_id

        stmt = text(
            f"""
            UPDATE stage_venues
            SET status = :status,
                is_published = :is_published,
                status_reason = :status_reason,
                status_history = status_history || CAST(:entry_json AS jsonb),
                updated_at = NOW()
            WHERE id = :venue_id
              {owner_clause}
            RETURNING {_VENUE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("transition_stage_venue_status", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("transition_stage_venue_status", type(exc).__name__) from exc

        return StageVenueRecord.model_validate(row) if row is not None else None
