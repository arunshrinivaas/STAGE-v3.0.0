"""PostgreSQL-native Performer Opportunities & Applications routers (Task 19B5).

Exposes routes under ``/api/v3/talent`` (matching frontend ``api.ts`` conventions)
as well as ``/api/v3/opportunities`` and ``/api/v3/applications`` REST endpoints.
Static routes (``/my``, ``/incoming``) are declared before dynamic ``/{id}``
routes so FastAPI never shadows them.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRecord
from app.schemas.event import EventCancelRequest, EventCreate, EventResponse, EventUpdate
from app.schemas.request import (
    TalentApplicationCreate,
    TalentApplicationResponse,
    TalentApplicationStatusUpdate,
    TalentApplicationWithdrawRequest,
)
from app.services.pg_auth import (
    get_pg_current_user,
    get_pg_db_required,
    get_pg_optional_user,
    require_pg_role,
)
from app.services.pg_talent import PostgresTalentService

router = APIRouter(prefix="/api/v3/talent", tags=["v3-talent"])
opportunities_router = APIRouter(prefix="/api/v3/opportunities", tags=["v3-opportunities"])
applications_router = APIRouter(prefix="/api/v3/applications", tags=["v3-applications"])


# ----------------------------------------------------------------------
# Opportunity Endpoints (shared handlers registered on both prefixes)
# ----------------------------------------------------------------------


@opportunities_router.get("", response_model=List[EventResponse])
@router.get("/opportunities", response_model=List[EventResponse])
async def list_opportunities_v3(
    venue_id: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    date: Optional[str] = Query(None),
    city: Optional[str] = Query(None),
    availability: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[EventResponse]:
    service = PostgresTalentService(session)
    return await service.list_public_opportunities(
        current_user=current_user,
        venue_id=venue_id,
        category=category,
        date=date,
        city=city,
        availability=availability,
        limit=limit,
        offset=offset,
    )


@opportunities_router.get("/my", response_model=List[EventResponse])
@router.get("/opportunities/my", response_model=List[EventResponse])
async def list_my_opportunities_v3(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[EventResponse]:
    service = PostgresTalentService(session)
    return await service.list_my_opportunities(
        current_user=current_user,
        limit=limit,
        offset=offset,
    )


@opportunities_router.post("", response_model=EventResponse, status_code=201)
@router.post("/opportunities", response_model=EventResponse, status_code=201)
async def create_opportunity_v3(
    payload: EventCreate,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.create_opportunity(payload=payload, current_user=current_user)


@opportunities_router.get("/{event_id}", response_model=EventResponse)
@router.get("/opportunities/{event_id}", response_model=EventResponse)
async def get_opportunity_v3(
    event_id: str,
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.get_opportunity(event_id=event_id, current_user=current_user)


@opportunities_router.put("/{event_id}", response_model=EventResponse)
@router.put("/opportunities/{event_id}", response_model=EventResponse)
async def update_opportunity_v3(
    event_id: str,
    payload: EventUpdate,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.update_opportunity(
        event_id=event_id,
        payload=payload,
        current_user=current_user,
    )


@opportunities_router.post("/{event_id}/publish", response_model=EventResponse)
@router.post("/opportunities/{event_id}/publish", response_model=EventResponse)
async def publish_opportunity_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.set_opportunity_publish_state(
        event_id=event_id,
        publish=True,
        reason=payload.reason if payload else None,
        current_user=current_user,
    )


@opportunities_router.post("/{event_id}/unpublish", response_model=EventResponse)
@router.post("/opportunities/{event_id}/unpublish", response_model=EventResponse)
async def unpublish_opportunity_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.set_opportunity_publish_state(
        event_id=event_id,
        publish=False,
        reason=payload.reason if payload else None,
        current_user=current_user,
    )


@opportunities_router.post("/{event_id}/close", response_model=EventResponse)
@router.post("/opportunities/{event_id}/close", response_model=EventResponse)
async def close_opportunity_v3(
    event_id: str,
    payload: Optional[EventCancelRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> EventResponse:
    service = PostgresTalentService(session)
    return await service.close_opportunity(
        event_id=event_id,
        payload=payload,
        current_user=current_user,
    )


# ----------------------------------------------------------------------
# Application Endpoints
# ----------------------------------------------------------------------


@opportunities_router.post("/{event_id}/apply", response_model=TalentApplicationResponse, status_code=201)
@router.post("/opportunities/{event_id}/apply", response_model=TalentApplicationResponse, status_code=201)
async def apply_to_opportunity_v3(
    event_id: str,
    payload: TalentApplicationCreate,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> TalentApplicationResponse:
    service = PostgresTalentService(session)
    return await service.submit_application(
        event_id=event_id,
        payload=payload,
        current_user=current_user,
    )


@opportunities_router.get("/{event_id}/applications", response_model=List[TalentApplicationResponse])
@router.get("/opportunities/{event_id}/applications", response_model=List[TalentApplicationResponse])
async def list_opportunity_applications_v3(
    event_id: str,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[TalentApplicationResponse]:
    service = PostgresTalentService(session)
    return await service.list_opportunity_applications(
        event_id=event_id,
        current_user=current_user,
        limit=limit,
        offset=offset,
    )


@applications_router.get("/my", response_model=List[TalentApplicationResponse])
@router.get("/applications/my", response_model=List[TalentApplicationResponse])
async def list_my_applications_v3(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[TalentApplicationResponse]:
    service = PostgresTalentService(session)
    return await service.list_my_applications(
        current_user=current_user,
        limit=limit,
        offset=offset,
    )


@applications_router.get("/incoming", response_model=List[TalentApplicationResponse])
@router.get("/applications/incoming", response_model=List[TalentApplicationResponse])
async def list_incoming_applications_v3(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[TalentApplicationResponse]:
    service = PostgresTalentService(session)
    return await service.list_incoming_applications(
        current_user=current_user,
        limit=limit,
        offset=offset,
    )


@applications_router.get("/{application_id}", response_model=TalentApplicationResponse)
@router.get("/applications/{application_id}", response_model=TalentApplicationResponse)
async def get_application_v3(
    application_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> TalentApplicationResponse:
    service = PostgresTalentService(session)
    return await service.get_application(
        application_id=application_id,
        current_user=current_user,
    )


@applications_router.post("/{application_id}/withdraw", response_model=TalentApplicationResponse)
@router.post("/applications/{application_id}/withdraw", response_model=TalentApplicationResponse)
async def withdraw_application_v3(
    application_id: str,
    payload: Optional[TalentApplicationWithdrawRequest] = None,
    current_user: UserRecord = Depends(require_pg_role(["performer"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> TalentApplicationResponse:
    service = PostgresTalentService(session)
    return await service.withdraw_application(
        application_id=application_id,
        payload=payload,
        current_user=current_user,
    )


@applications_router.patch("/{application_id}/status", response_model=TalentApplicationResponse)
@router.patch("/applications/{application_id}/status", response_model=TalentApplicationResponse)
async def update_application_status_v3(
    application_id: str,
    payload: TalentApplicationStatusUpdate,
    current_user: UserRecord = Depends(require_pg_role(["organiser", "provider"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> TalentApplicationResponse:
    service = PostgresTalentService(session)
    return await service.update_application_status(
        application_id=application_id,
        payload=payload,
        current_user=current_user,
    )
