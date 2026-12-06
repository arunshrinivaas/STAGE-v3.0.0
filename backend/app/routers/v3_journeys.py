"""Milestone 25: Autonomous Event Journey Coordination API Router."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.postgres import get_async_db
from app.repositories import UserRecord
from app.services.pg_auth import get_pg_current_user
from app.services.pg_journey_coordinator import JourneyCoordinator

router = APIRouter(prefix="/api/v3/journeys", tags=["Autonomous Event Journeys"])


class PrepareJourneyRequest(BaseModel):
    origin_label: Optional[str] = None
    origin_lat: Optional[float] = None
    origin_lng: Optional[float] = None


class ApproveJourneyRequest(BaseModel):
    decision: str = "approved_all"  # approved_all | approved_selected | deferred
    selected_action_ids: Optional[List[str]] = None


class UpdatePolicyRequest(BaseModel):
    auto_calendar: Optional[bool] = None
    auto_reminders: Optional[bool] = None
    auto_notes: Optional[bool] = None
    auto_maps: Optional[bool] = None
    require_email_approval: Optional[bool] = None
    auto_update_on_change: Optional[bool] = None
    ask_before_delete: Optional[bool] = None
    preserve_notes_on_cancel: Optional[bool] = None
    default_arrival_buffer_min: Optional[int] = None
    default_travel_mode: Optional[str] = None


class SaveOriginRequest(BaseModel):
    id: Optional[str] = None
    origin_type: str = "home"  # home | work | custom
    label: str
    address: str
    lat: Optional[float] = None
    lng: Optional[float] = None
    is_default: bool = True
    consent_granted: bool = False


class RefreshTravelRequest(BaseModel):
    origin_id: Optional[str] = None
    origin_label: Optional[str] = None
    origin_lat: Optional[float] = None
    origin_lng: Optional[float] = None
    arrival_buffer_min: Optional[int] = None
    travel_mode: Optional[str] = None


@router.get("")
async def list_my_journeys(
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> List[Dict[str, Any]]:
    coord = JourneyCoordinator(session)
    journeys = await coord.repo.list_for_user(current_user.id)
    results = []
    for j in journeys:
        results.append(await coord.get_journey_detail(j["id"], current_user.id))
    return results


@router.get("/policies/me")
async def get_my_journey_policy(
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    return await JourneyCoordinator(session).repo.get_policy(current_user.id)


@router.put("/policies/me")
async def update_my_journey_policy(
    payload: UpdatePolicyRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    res = await JourneyCoordinator(session).repo.upsert_policy(
        current_user.id, payload.model_dump(exclude_none=True)
    )
    await session.commit()
    return res


@router.get("/origins/me")
async def list_my_origins(
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> List[Dict[str, Any]]:
    return await JourneyCoordinator(session).repo.list_origins(current_user.id)


@router.put("/origins/me")
async def save_my_origin(
    payload: SaveOriginRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    if not payload.consent_granted:
        raise HTTPException(
            status_code=400,
            detail="Explicit consent (consent_granted=True) is required before storing an origin location.",
        )
    if payload.origin_type not in ("home", "work", "custom"):
        raise HTTPException(status_code=400, detail="origin_type must be 'home', 'work', or 'custom'.")
    res = await JourneyCoordinator(session).repo.upsert_origin(
        current_user.id, payload.model_dump()
    )
    await session.commit()
    return res


@router.delete("/origins/me/{origin_id}")
async def delete_my_origin(
    origin_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    deleted = await JourneyCoordinator(session).repo.delete_origin(origin_id, current_user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Origin not found.")
    await session.commit()
    return {"deleted": True, "id": origin_id}


@router.get("/{journey_or_booking_id}")
async def get_journey_detail(
    journey_or_booking_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    return await JourneyCoordinator(session).get_journey_detail(journey_or_booking_id, current_user.id)


@router.post("/prepare/{booking_id}")
async def prepare_journey(
    booking_id: str,
    payload: Optional[PrepareJourneyRequest] = None,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    coord = JourneyCoordinator(session)
    detail = await coord.prepare_journey_for_booking(
        booking_id=booking_id,
        origin_label=payload.origin_label if payload else None,
        origin_lat=payload.origin_lat if payload else None,
        origin_lng=payload.origin_lng if payload else None,
    )
    if detail["journey"]["user_id"] != current_user.id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Forbidden")
    await session.commit()
    return detail


@router.post("/{journey_id}/approve")
async def approve_and_execute_journey(
    journey_id: str,
    payload: ApproveJourneyRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    res = await JourneyCoordinator(session).approve_and_execute_journey(
        journey_id=journey_id,
        user_id=current_user.id,
        decision=payload.decision,
        selected_action_ids=payload.selected_action_ids,
    )
    await session.commit()
    return res


@router.post("/{journey_id}/retry")
async def retry_journey_actions(
    journey_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    res = await JourneyCoordinator(session).retry_failed_actions(
        journey_id=journey_id,
        user_id=current_user.id,
    )
    await session.commit()
    return res


@router.post("/{journey_id}/revoke")
async def revoke_journey_consent(
    journey_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    res = await JourneyCoordinator(session).revoke_consent(
        journey_id=journey_id,
        user_id=current_user.id,
    )
    await session.commit()
    return res


@router.post("/{journey_id}/travel/refresh")
async def refresh_journey_travel(
    journey_id: str,
    payload: RefreshTravelRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    res = await JourneyCoordinator(session).refresh_travel_estimate(
        journey_id=journey_id,
        user_id=current_user.id,
        origin_id=payload.origin_id,
        origin_label=payload.origin_label,
        origin_lat=payload.origin_lat,
        origin_lng=payload.origin_lng,
        arrival_buffer_min=payload.arrival_buffer_min,
        travel_mode=payload.travel_mode,
    )
    await session.commit()
    return res
