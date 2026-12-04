"""PostgreSQL-backed v3 Discovery Router for Events, Venues & Causes (Task 19B1).

Exposed strictly under `/api/v3` using camelCase response contracts without
modifying legacy SQLite routers.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import (
    CauseStatus,
    EventModelType,
    EventStatus,
    TicketingType,
    UserRecord,
    VenueStatus,
)
from app.repositories.exceptions import RepositoryError
from app.schemas.cause import CauseResponse
from app.schemas.event import EventResponse
from app.schemas.venue import VenueResponse
from app.services.pg_auth import get_pg_db_required, get_pg_optional_user
from app.services.pg_discovery import PostgresDiscoveryService

router = APIRouter(prefix="/api/v3", tags=["Discovery v3 (PostgreSQL)"])


def _get_discovery_service(
    session: AsyncSession = Depends(get_pg_db_required),
) -> PostgresDiscoveryService:
    return PostgresDiscoveryService(session)


@router.get("/events", response_model=List[EventResponse])
async def v3_list_events(
    status: Optional[EventStatus] = Query(None),
    event_model: Optional[EventModelType] = Query(None),
    ticketing_type: Optional[TicketingType] = Query(None),
    city: Optional[str] = Query(None),
    featured: Optional[bool] = Query(None),
    search: Optional[str] = Query(None),
    organiser_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.list_events(
            current_user=current_user,
            status=status,
            event_model=event_model,
            ticketing_type=ticketing_type,
            city=city,
            featured=featured,
            search=search,
            organiser_id=organiser_id,
            limit=limit,
            offset=offset,
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL event discovery service is unavailable."
        )


@router.get("/events/{event_id}", response_model=EventResponse)
async def v3_get_event(
    event_id: str,
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.get_event(event_id=event_id, current_user=current_user)
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL event discovery service is unavailable."
        )


@router.get("/venues", response_model=List[VenueResponse])
async def v3_list_venues(
    status: Optional[VenueStatus] = Query(None),
    city: Optional[str] = Query(None),
    availability_status: Optional[str] = Query(None),
    provider_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.list_venues(
            current_user=current_user,
            status=status,
            city=city,
            availability_status=availability_status,
            provider_id=provider_id,
            search=search,
            limit=limit,
            offset=offset,
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL venue discovery service is unavailable."
        )


@router.get("/venues/{venue_id}", response_model=VenueResponse)
async def v3_get_venue(
    venue_id: str,
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.get_venue(venue_id=venue_id, current_user=current_user)
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL venue discovery service is unavailable."
        )


@router.get("/causes", response_model=List[CauseResponse])
async def v3_list_causes(
    status: Optional[CauseStatus] = Query(None),
    focus_area: Optional[str] = Query(None),
    verified_only: bool = Query(False),
    organizer_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.list_causes(
            current_user=current_user,
            status=status,
            focus_area=focus_area,
            verified_only=verified_only,
            organizer_id=organizer_id,
            search=search,
            limit=limit,
            offset=offset,
        )
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL cause discovery service is unavailable."
        )


@router.get("/causes/{cause_id}", response_model=CauseResponse)
async def v3_get_cause(
    cause_id: str,
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    service: PostgresDiscoveryService = Depends(_get_discovery_service),
):
    try:
        return await service.get_cause(cause_id=cause_id, current_user=current_user)
    except RepositoryError:
        raise HTTPException(
            status_code=503, detail="PostgreSQL cause discovery service is unavailable."
        )
