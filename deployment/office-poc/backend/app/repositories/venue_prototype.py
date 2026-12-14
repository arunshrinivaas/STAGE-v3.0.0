"""PROTOTYPE — Read-only venue repository demonstrating STAGE v3.0.0 PostgreSQL pattern.

NOTE: This module is an isolated infrastructure prototype for Task 9.
Production venue endpoints (`app/routers/venues.py`) still use SQLite and
have NOT been migrated.
"""
from typing import Any, List, Optional

from pydantic import BaseModel, Field
from sqlalchemy import text

from app.repositories.base import BaseAsyncRepository


class VenueRecord(BaseModel):
    """Typed read model representing a row from PostgreSQL `stage_venues`."""

    id: str
    name: str
    venue_type: str
    address: str
    neighborhood: str
    city: str
    seated_capacity: int
    standing_capacity: int
    formatted_capacity: str
    suitable_categories: List[str] = Field(default_factory=list)
    amenities: List[str] = Field(default_factory=list)
    availability_notice: str
    availability_status: str
    host_name: str
    host_role: str
    host_policy: str
    image_url: str
    is_demonstration: bool
    provider_id: Optional[str] = None
    is_published: bool
    status: str


_GET_VENUE_BY_ID_SQL = text(
    """
    SELECT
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
        status
    FROM stage_venues
    WHERE id = :venue_id
    LIMIT 1
    """
)


class VenueReadPrototypeRepository(BaseAsyncRepository):
    """PROTOTYPE read-only repository for PostgreSQL `stage_venues`."""

    async def get_by_id(self, venue_id: str) -> Optional[VenueRecord]:
        """Retrieve a single venue by ID using a parameterized query, or None if missing."""
        clean_id = (venue_id or "").strip()
        if not clean_id:
            return None

        row: Optional[dict[str, Any]] = await self._fetch_one_mapping(
            _GET_VENUE_BY_ID_SQL,
            params={"venue_id": clean_id},
            operation="venue_prototype.get_by_id",
        )
        if row is None:
            return None
        return VenueRecord.model_validate(row)
