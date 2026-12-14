"""PostgreSQL-native Discovery Service & CamelCase Serializers (Task 19B1).

Uses EventsRepository, StageVenuesRepository, and CausesRepository exclusively
(zero SQLite queries) with explicit visibility rules and EventResponse / VenueResponse /
CauseResponse camelCase compatibility.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import (
    CauseRecord,
    CausesRepository,
    CauseStatus,
    EventModelType,
    EventRecord,
    EventsRepository,
    EventStatus,
    StageVenueRecord,
    StageVenuesRepository,
    TicketingType,
    UserRecord,
    VenueStatus,
)
from app.schemas.cause import CauseOrganizer, CauseResponse
from app.schemas.event import (
    EventLinkedCause,
    EventLocation,
    EventPerformer,
    EventResponse,
    EventSeats,
)
from app.schemas.venue import (
    VenueCapacity,
    VenueHost,
    VenueLocation,
    VenueResponse,
)
from app.services.event_metadata import extract_and_sanitize_event_metadata
from app.services.financial_settlement import resolve_model_1_allocation_state


def _serialize_event(ev: EventRecord) -> EventResponse:
    meta, clean_desc = extract_and_sanitize_event_metadata(ev.description)
    c_pct = float(ev.cause_percentage) if ev.cause_percentage is not None else None
    p_pct = meta.get("performer_percentage")
    v_pct = meta.get("venue_percentage")

    alloc_summary: Optional[str] = None
    alloc_complete: Optional[bool] = None
    alloc_source: Optional[str] = None
    is_legacy: Optional[bool] = None

    if ev.event_model == "model_1_commercial":
        alloc = resolve_model_1_allocation_state(
            cause_pct=c_pct,
            performer_pct=float(p_pct) if p_pct is not None else None,
            venue_pct=float(v_pct) if v_pct is not None else None,
        )
        c_pct = alloc["cause_percentage"]
        p_pct = alloc["performer_percentage"]
        v_pct = alloc["venue_percentage"]
        alloc_summary = alloc["summary_statement"]
        alloc_complete = alloc["allocation_complete"]
        alloc_source = alloc["allocation_source"]
        is_legacy = alloc["is_legacy_allocation"]

    linked_cause = (
        EventLinkedCause(
            id=ev.cause_id,
            name=ev.cause_name or "Social Impact Initiative",
            percentageContribution=float(c_pct or 0.0),
        )
        if ev.cause_id
        else None
    )

    return EventResponse(
        id=ev.id,
        title=ev.title,
        performer=EventPerformer(
            name=ev.performer_name,
            handle=ev.performer_handle,
            avatarUrl=ev.performer_avatar_url or "",
            bio=ev.performer_bio or "",
        ),
        artForm=ev.art_form,
        subGenre=ev.sub_genre,
        date=ev.date,
        time=ev.time,
        dateTimeISO=ev.date_time_iso,
        location=EventLocation(
            venueName=ev.venue_name,
            neighborhood=ev.neighborhood,
            city=ev.city,
            isIndoor=ev.is_indoor,
        ),
        seats=EventSeats(
            total=ev.total_seats,
            available=ev.available_seats,
            priceLabel=ev.price_label,
            status=ev.seat_status,
        ),
        imageUrl=ev.image_url,
        description=clean_desc,
        linkedCause=linked_cause,
        isDemonstration=ev.is_demonstration,
        featured=ev.featured,
        eventModel=ev.event_model,
        ticketingType=ev.ticketing_type,
        allocationSummary=alloc_summary,
        verificationTier=meta.get("verification_tier"),
        allocationComplete=alloc_complete,
        causePercentage=c_pct,
        performerPercentage=float(p_pct) if p_pct is not None else None,
        venuePercentage=float(v_pct) if v_pct is not None else None,
        allocationSource=alloc_source,
        isLegacyAllocation=is_legacy,
        attendanceMode=meta.get("attendance_mode"),
        seatedAttendance=meta.get("seated_attendance"),
        standingAttendance=meta.get("standing_attendance"),
        mixedCapacityLimit=meta.get("mixed_capacity_limit"),
        organiserId=ev.organiser_id,
        status=ev.status,
    )


def _serialize_venue(v: StageVenueRecord) -> VenueResponse:
    return VenueResponse(
        id=v.id,
        name=v.name,
        venueType=v.venue_type,
        location=VenueLocation(
            address=v.address,
            neighborhood=v.neighborhood,
            city=v.city,
        ),
        capacity=VenueCapacity(
            seated=v.seated_capacity,
            standing=v.standing_capacity,
            formatted=v.formatted_capacity,
        ),
        suitableCategories=list(v.suitable_categories),
        amenities=list(v.amenities),
        availabilityNotice=v.availability_notice,
        availabilityStatus=v.availability_status,
        host=VenueHost(
            name=v.host_name,
            role=v.host_role,
            policy=v.host_policy,
        ),
        imageUrl=v.image_url,
        isDemonstration=v.is_demonstration,
        providerId=v.provider_id,
        isPublished=v.is_published,
        status=v.status,
        statusReason=v.status_reason,
        updatedAt=v.updated_at.isoformat() if v.updated_at else None,
    )


def _serialize_cause(c: CauseRecord) -> CauseResponse:
    return CauseResponse(
        id=c.id,
        title=c.title,
        tagline=c.tagline,
        description=c.description,
        targetAmount=float(c.target_amount),
        currentAmount=float(c.current_amount),
        currency=c.currency,
        linkedPerformancesCount=c.linked_performances_count,
        organizer=CauseOrganizer(
            name=c.organizer_name,
            type=c.organizer_type,
            verified=c.organizer_verified,
        ),
        focusArea=c.focus_area,
        imageUrl=c.image_url,
        isDemonstration=c.is_demonstration,
        organizerId=c.organizer_id,
        status=c.status,
        updatedAt=c.updated_at.isoformat() if c.updated_at else None,
        pausedAt=c.paused_at.isoformat() if c.paused_at else None,
        withdrawnAt=c.withdrawn_at.isoformat() if c.withdrawn_at else None,
        statusReason=c.status_reason,
    )


class PostgresDiscoveryService:
    """PostgreSQL-backed discovery read service for events, venues, and causes."""

    def __init__(self, session: AsyncSession) -> None:
        self.events = EventsRepository(session)
        self.venues = StageVenuesRepository(session)
        self.causes = CausesRepository(session)

    async def list_events(
        self,
        *,
        current_user: Optional[UserRecord],
        status: Optional[EventStatus] = None,
        event_model: Optional[EventModelType] = None,
        ticketing_type: Optional[TicketingType] = None,
        city: Optional[str] = None,
        featured: Optional[bool] = None,
        search: Optional[str] = None,
        organiser_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[EventResponse]:
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner_query = (
            current_user is not None
            and organiser_id is not None
            and organiser_id == current_user.id
        )

        # Public discovery never exposes cancelled events unless admin or owning organiser queries their own
        if status == "cancelled" and not (is_admin or is_owner_query):
            return []

        rows = await self.events.list_events(
            organiser_id=organiser_id,
            status=status,
            event_model=event_model,
            ticketing_type=ticketing_type,
            city=city,
            featured=featured,
            search=search,
            limit=limit,
            offset=offset,
        )
        if not is_admin:
            rows = [
                r
                for r in rows
                if (
                    r.status != "cancelled"
                    and extract_and_sanitize_event_metadata(r.description)[0].get("opportunity_status")
                    not in ("unpublished", "draft")
                )
                or (current_user is not None and r.organiser_id == current_user.id)
            ]
        return [_serialize_event(r) for r in rows]

    async def get_event(
        self,
        *,
        event_id: str,
        current_user: Optional[UserRecord],
    ) -> EventResponse:
        ev = await self.events.get_by_id(event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found")
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner = current_user is not None and ev.organiser_id == current_user.id
        opp_status = extract_and_sanitize_event_metadata(ev.description)[0].get("opportunity_status")
        if (ev.status == "cancelled" or opp_status in ("unpublished", "draft")) and not (is_admin or is_owner):
            raise HTTPException(status_code=404, detail="Event not found")
        return _serialize_event(ev)

    async def list_venues(
        self,
        *,
        current_user: Optional[UserRecord],
        status: Optional[VenueStatus] = None,
        city: Optional[str] = None,
        availability_status: Optional[str] = None,
        provider_id: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[VenueResponse]:
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner_query = (
            current_user is not None
            and provider_id is not None
            and provider_id == current_user.id
        )

        effective_status: Optional[VenueStatus] = status
        if not (is_admin or is_owner_query):
            if status == "unpublished":
                return []
            effective_status = "published"

        rows = await self.venues.list_venues(
            status=effective_status,
            city=city,
            availability_status=availability_status,
            provider_id=provider_id,
            search=search,
            limit=limit,
            offset=offset,
        )
        if not is_admin:
            rows = [
                r
                for r in rows
                if (r.status == "published" and r.is_published)
                or (current_user is not None and r.provider_id == current_user.id)
            ]
        return [_serialize_venue(r) for r in rows]

    async def get_venue(
        self,
        *,
        venue_id: str,
        current_user: Optional[UserRecord],
    ) -> VenueResponse:
        v = await self.venues.get_by_id(venue_id)
        if v is None:
            raise HTTPException(status_code=404, detail="Venue not found")
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner = current_user is not None and v.provider_id == current_user.id
        if (v.status != "published" or not v.is_published) and not (
            is_admin or is_owner
        ):
            raise HTTPException(status_code=404, detail="Venue not found")
        return _serialize_venue(v)

    async def list_causes(
        self,
        *,
        current_user: Optional[UserRecord],
        status: Optional[CauseStatus] = None,
        focus_area: Optional[str] = None,
        verified_only: bool = False,
        organizer_id: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[CauseResponse]:
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner_query = (
            current_user is not None
            and organizer_id is not None
            and organizer_id == current_user.id
        )

        if status in ("paused", "withdrawn") and not (is_admin or is_owner_query):
            return []

        rows = await self.causes.list_causes(
            status=status,
            focus_area=focus_area,
            organizer_verified=True if verified_only else None,
            organizer_id=organizer_id,
            search=search,
            limit=limit,
            offset=offset,
        )
        if not is_admin:
            rows = [
                r
                for r in rows
                if r.status not in ("paused", "withdrawn")
                or (current_user is not None and r.organizer_id == current_user.id)
            ]
        return [_serialize_cause(r) for r in rows]

    async def get_cause(
        self,
        *,
        cause_id: str,
        current_user: Optional[UserRecord],
    ) -> CauseResponse:
        c = await self.causes.get_by_id(cause_id)
        if c is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        is_admin = current_user is not None and current_user.role == "admin"
        is_owner = current_user is not None and c.organizer_id == current_user.id
        if c.status in ("paused", "withdrawn") and not (is_admin or is_owner):
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _serialize_cause(c)
