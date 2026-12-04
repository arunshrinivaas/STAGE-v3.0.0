"""PostgreSQL-native Venue Management API router under ``/api/v3/venues`` (Task 19B2).

Exposes authenticated provider/admin venue creation, provider-scoped listing,
updates, availability management, and publish/unpublish lifecycle endpoints.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRecord
from app.schemas.venue import (
    VenueAvailabilityUpdate,
    VenueCreate,
    VenueResponse,
    VenueStatusActionRequest,
)
from app.services.pg_auth import get_pg_db_required, require_pg_role
from app.services.pg_venue_management import (
    PostgresVenueManagementService,
    VenueUpdate,
)

router = APIRouter(prefix="/api/v3/venues", tags=["v3-venues"])


@router.get("/my", response_model=List[VenueResponse])
async def list_my_venues_v3(
    include_unpublished: bool = Query(True),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[VenueResponse]:
    """List venues owned by the authenticated venue provider (including unpublished)."""
    service = PostgresVenueManagementService(session)
    return await service.list_my_venues(
        current_user=current_user,
        include_unpublished=include_unpublished,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=VenueResponse, status_code=201)
async def create_venue_v3(
    payload: VenueCreate,
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueResponse:
    """Create a new stage venue owned by the authenticated provider."""
    service = PostgresVenueManagementService(session)
    return await service.create_venue(payload=payload, current_user=current_user)


@router.put("/{venue_id}", response_model=VenueResponse)
async def update_venue_v3(
    venue_id: str,
    payload: VenueUpdate,
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueResponse:
    """Update an owned stage venue (full or partial payload)."""
    service = PostgresVenueManagementService(session)
    return await service.update_venue(
        venue_id=venue_id,
        payload=payload,
        current_user=current_user,
    )


@router.patch("/{venue_id}/availability", response_model=VenueResponse)
async def update_venue_availability_v3(
    venue_id: str,
    payload: VenueAvailabilityUpdate,
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueResponse:
    """Update venue availability status, notice, and check blocked-date event conflicts."""
    service = PostgresVenueManagementService(session)
    return await service.update_availability(
        venue_id=venue_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{venue_id}/publish", response_model=VenueResponse)
async def publish_venue_v3(
    venue_id: str,
    payload: Optional[VenueStatusActionRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueResponse:
    """Publish or resume an unpublished venue space (idempotent)."""
    service = PostgresVenueManagementService(session)
    return await service.publish_venue(
        venue_id=venue_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/{venue_id}/unpublish", response_model=VenueResponse)
async def unpublish_venue_v3(
    venue_id: str,
    payload: Optional[VenueStatusActionRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueResponse:
    """Unpublish a venue space (idempotent, preserves existing confirmed events)."""
    service = PostgresVenueManagementService(session)
    return await service.unpublish_venue(
        venue_id=venue_id,
        payload=payload,
        current_user=current_user,
    )
