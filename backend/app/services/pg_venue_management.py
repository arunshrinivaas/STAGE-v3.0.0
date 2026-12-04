"""PostgreSQL-backed Venue Management service for STAGE v3 (Task 19B2).

Provides transactional venue creation, provider-scoped listing, updates,
availability management, and publish/unpublish lifecycle operations backed by
``StageVenuesRepository``, ``EventsRepository``, ``OutboxRepository``,
``NotificationsRepository``, and ``CacheMetadataRepository``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import List, Optional

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.exceptions import RepositoryIntegrityError
from app.repositories.cache_metadata import CacheMetadataRepository
from app.repositories.events import EventsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.stage_venues import (
    StageVenueRecord,
    StageVenueUpdate,
    StageVenuesRepository,
)
from app.repositories.users import UserRecord
from app.schemas.venue import (
    VenueAvailabilityUpdate,
    VenueCapacity,
    VenueCreate,
    VenueHost,
    VenueLocation,
    VenueResponse,
    VenueStatusActionRequest,
)
from app.services.pg_discovery import _serialize_venue


class VenueUpdate(BaseModel):
    """Update payload for ``PUT /api/v3/venues/{venue_id}`` (full or partial)."""

    name: Optional[str] = None
    venueType: Optional[str] = None
    location: Optional[VenueLocation] = None
    capacity: Optional[VenueCapacity] = None
    suitableCategories: Optional[List[str]] = None
    amenities: Optional[List[str]] = None
    availabilityNotice: Optional[str] = None
    availabilityStatus: Optional[str] = None
    host: Optional[VenueHost] = None
    imageUrl: Optional[str] = None


def resolve_venue_image_url(
    image_url: Optional[str],
    venue_type: str,
    venue_id: str = "",
) -> str:
    """Resolve category-matched imagery when ``image_url`` is missing or blank."""
    if image_url and image_url.strip():
        return image_url.strip()

    t = (venue_type or "").lower()
    if "amphitheater" in t or "outdoor" in t or "seaside" in t:
        return "https://images.unsplash.com/photo-1524368535928-5b5e00ddc76b?w=900&auto=format&fit=crop&q=85"
    if "loft" in t or "warehouse" in t or "industrial" in t:
        return "https://images.unsplash.com/photo-1519750157634-b6d493a0f77c?w=900&auto=format&fit=crop&q=85"
    if "garden" in t or "courtyard" in t:
        return "https://images.unsplash.com/photo-1540039155733-5bb30b53aa14?w=900&auto=format&fit=crop&q=85"
    if "cellar" in t or "listening" in t or "underground" in t:
        return "https://images.unsplash.com/photo-1517457373958-b7bdd4587205?w=900&auto=format&fit=crop&q=85"
    if "pavilion" in t or "mandapam" in t or "heritage" in t:
        return "https://images.unsplash.com/photo-1514525253161-7a46d19cd819?w=900&auto=format&fit=crop&q=85"

    return "https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900&auto=format&fit=crop&q=85"


def _slugify_venue_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"venue-{slug or 'space'}"


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _authorize_venue_owner(venue: StageVenueRecord, current_user: UserRecord) -> None:
    """Enforce provider ownership or admin override on venue mutations."""
    if current_user.role == "admin":
        return
    if current_user.role != "provider":
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Role '{current_user.role}' is not authorized to manage venue spaces.",
        )
    if not venue.provider_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Unassigned legacy venue spaces can only be modified by an authorized administrator.",
        )
    if venue.provider_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: You do not have ownership rights to manage this venue space.",
        )


class PostgresVenueManagementService:
    """Orchestrates PostgreSQL venue management within the caller's ``AsyncSession``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.venues_repo = StageVenuesRepository(session)
        self.events_repo = EventsRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.cache_repo = CacheMetadataRepository(session)

    async def create_venue(
        self,
        *,
        payload: VenueCreate,
        current_user: UserRecord,
    ) -> VenueResponse:
        if current_user.role not in ("provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Role '{current_user.role}' is not authorized to create venue spaces.",
            )

        existing = await self.venues_repo.get_by_name_ci(payload.name)
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail="A venue with this name already exists.",
            )

        venue_id = _slugify_venue_id(payload.name)
        if await self.venues_repo.get_by_id(venue_id) is not None:
            venue_id = f"{venue_id}-{int(datetime.now(timezone.utc).timestamp() * 1000)}"

        final_image_url = resolve_venue_image_url(
            payload.imageUrl,
            payload.venueType,
            venue_id,
        )

        try:
            created = await self.venues_repo.create_venue(
                venue_id=venue_id,
                name=payload.name,
                venue_type=payload.venueType,
                address=payload.location.address,
                neighborhood=payload.location.neighborhood,
                city=payload.location.city,
                seated_capacity=payload.capacity.seated,
                standing_capacity=payload.capacity.standing,
                formatted_capacity=payload.capacity.formatted,
                suitable_categories=payload.suitableCategories,
                amenities=payload.amenities,
                availability_notice=payload.availabilityNotice or "Open for Weekend Dusk & Evening slots",
                availability_status=payload.availabilityStatus or "open_slots",
                host_name=payload.host.name,
                host_role=payload.host.role,
                host_policy=payload.host.policy,
                image_url=final_image_url,
                is_demonstration=True,
                provider_id=current_user.id,
                is_published=True,
                status="published",
            )
        except RepositoryIntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="A venue with this identifier or name already exists.",
            ) from exc

        if created is None:
            raise HTTPException(status_code=409, detail="Venue could not be created.")

        await self.notifications_repo.create_notification(
            role="provider",
            recipient_id=current_user.id,
            title="Venue Listed Successfully",
            message=f"'{created.name}' is now active for performer discovery.",
            notif_type="system",
            source_entity_id=created.id,
            source_entity_type="venue",
            dedup_key=f"venue.created:{current_user.id}:{created.id}",
            on_conflict_ignore=True,
        )

        await self.cache_repo.increment_generation(namespace="venues")

        await self.outbox_repo.record_event(
            event_type="venue.created",
            aggregate_type="venue",
            aggregate_id=created.id,
            payload={
                "id": created.id,
                "name": created.name,
                "venue_type": created.venue_type,
                "city": created.city,
                "neighborhood": created.neighborhood,
                "seated_capacity": created.seated_capacity,
                "standing_capacity": created.standing_capacity,
                "suitable_categories": created.suitable_categories,
                "amenities": created.amenities,
                "host_name": created.host_name,
                "provider_id": current_user.id,
            },
        )

        return _serialize_venue(created)

    async def list_my_venues(
        self,
        *,
        current_user: UserRecord,
        include_unpublished: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[VenueResponse]:
        if current_user.role not in ("provider", "admin"):
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Role '{current_user.role}' is not authorized to list provider venues.",
            )
        venues = await self.venues_repo.list_by_provider(
            provider_id=current_user.id,
            status=None if include_unpublished else "published",
            limit=limit,
            offset=offset,
        )
        return [_serialize_venue(v) for v in venues]

    async def update_venue(
        self,
        *,
        venue_id: str,
        payload: VenueUpdate,
        current_user: UserRecord,
    ) -> VenueResponse:
        existing = await self.venues_repo.get_by_id(venue_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        _authorize_venue_owner(existing, current_user)

        if payload.name is not None and payload.name.strip().lower() != existing.name.strip().lower():
            duplicate = await self.venues_repo.get_by_name_ci(payload.name)
            if duplicate is not None and duplicate.id != venue_id:
                raise HTTPException(
                    status_code=409,
                    detail="A venue with this name already exists.",
                )

        update_kwargs: dict = {}
        if payload.name is not None:
            update_kwargs["name"] = payload.name
        if payload.venueType is not None:
            update_kwargs["venue_type"] = payload.venueType
        if payload.location is not None:
            update_kwargs["address"] = payload.location.address
            update_kwargs["neighborhood"] = payload.location.neighborhood
            update_kwargs["city"] = payload.location.city
        if payload.capacity is not None:
            update_kwargs["seated_capacity"] = payload.capacity.seated
            update_kwargs["standing_capacity"] = payload.capacity.standing
            update_kwargs["formatted_capacity"] = payload.capacity.formatted
        if payload.suitableCategories is not None:
            update_kwargs["suitable_categories"] = payload.suitableCategories
        if payload.amenities is not None:
            update_kwargs["amenities"] = payload.amenities
        if payload.availabilityNotice is not None:
            update_kwargs["availability_notice"] = payload.availabilityNotice
        if payload.availabilityStatus is not None:
            update_kwargs["availability_status"] = payload.availabilityStatus
        if payload.host is not None:
            update_kwargs["host_name"] = payload.host.name
            update_kwargs["host_role"] = payload.host.role
            update_kwargs["host_policy"] = payload.host.policy
        if payload.imageUrl is not None:
            target_type = payload.venueType or existing.venue_type
            update_kwargs["image_url"] = resolve_venue_image_url(
                payload.imageUrl,
                target_type,
                venue_id,
            )

        owner_filter = None if current_user.role == "admin" else current_user.id
        try:
            updated = await self.venues_repo.update_venue(
                venue_id=venue_id,
                updates=StageVenueUpdate(**update_kwargs),
                provider_id=owner_filter,
            )
        except RepositoryIntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="Venue update conflicts with an existing record.",
            ) from exc

        if updated is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        await self.cache_repo.increment_generation(namespace="venues")
        await self.outbox_repo.record_event(
            event_type="venue.modified",
            aggregate_type="venue",
            aggregate_id=venue_id,
            payload={
                "venue_id": venue_id,
                "name": updated.name,
                "actor_id": current_user.id,
            },
        )
        return _serialize_venue(updated)

    async def update_availability(
        self,
        *,
        venue_id: str,
        payload: VenueAvailabilityUpdate,
        current_user: UserRecord,
    ) -> VenueResponse:
        existing = await self.venues_repo.get_by_id(venue_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        _authorize_venue_owner(existing, current_user)

        if payload.blockedDates:
            for b_date in payload.blockedDates:
                events_on_date = await self.events_repo.list_events(
                    venue_id=venue_id,
                    date_from=b_date,
                    date_to=b_date,
                    limit=20,
                )
                active_conflict = next(
                    (ev for ev in events_on_date if ev.status not in ("cancelled", "withdrawn")),
                    None,
                )
                if active_conflict is not None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"Cannot block date '{b_date}': Confirmed event "
                            f"'{active_conflict.title}' is already scheduled on this date."
                        ),
                    )

        new_status = payload.availabilityStatus or existing.availability_status
        new_notice = payload.availabilityNotice
        now_iso = _utc_iso_now()

        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.venues_repo.update_availability(
            venue_id=venue_id,
            availability_status=new_status,
            availability_notice=new_notice,
            provider_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        await self.cache_repo.increment_generation(namespace="venues")
        await self.outbox_repo.record_event(
            event_type="venue.availability_updated",
            aggregate_type="venue",
            aggregate_id=venue_id,
            payload={
                "id": venue_id,
                "name": updated.name,
                "availability_status": updated.availability_status,
                "availability_notice": updated.availability_notice,
                "blocked_dates": payload.blockedDates,
                "actor_id": current_user.id,
                "timestamp": now_iso,
            },
        )
        return _serialize_venue(updated)

    async def publish_venue(
        self,
        *,
        venue_id: str,
        payload: Optional[VenueStatusActionRequest],
        current_user: UserRecord,
    ) -> VenueResponse:
        existing = await self.venues_repo.get_by_id(venue_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        _authorize_venue_owner(existing, current_user)

        if existing.status == "published" and existing.is_published:
            return _serialize_venue(existing)

        now_iso = _utc_iso_now()
        reason = payload.reason if payload and payload.reason else "Venue published by host"
        history_entry = {
            "timestamp": now_iso,
            "action": "publish",
            "fromStatus": existing.status,
            "toStatus": "published",
            "actorId": current_user.id,
            "actorName": current_user.name,
            "actorRole": current_user.role,
            "reason": reason,
        }

        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.venues_repo.transition_status(
            venue_id=venue_id,
            status="published",
            is_published=True,
            status_reason=reason,
            status_history_entry=history_entry,
            provider_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        await self.cache_repo.increment_generation(namespace="venues")
        await self.outbox_repo.record_event(
            event_type="venue.published",
            aggregate_type="venue",
            aggregate_id=venue_id,
            payload={
                "id": venue_id,
                "name": updated.name,
                "status": "published",
                "reason": reason,
                "actor_id": current_user.id,
                "timestamp": now_iso,
            },
        )
        return _serialize_venue(updated)

    async def unpublish_venue(
        self,
        *,
        venue_id: str,
        payload: Optional[VenueStatusActionRequest],
        current_user: UserRecord,
    ) -> VenueResponse:
        existing = await self.venues_repo.get_by_id(venue_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        _authorize_venue_owner(existing, current_user)

        if existing.status == "unpublished" and not existing.is_published:
            return _serialize_venue(existing)

        now_iso = _utc_iso_now()
        reason = payload.reason if payload and payload.reason else "Venue unpublished by host"
        history_entry = {
            "timestamp": now_iso,
            "action": "unpublish",
            "fromStatus": existing.status,
            "toStatus": "unpublished",
            "actorId": current_user.id,
            "actorName": current_user.name,
            "actorRole": current_user.role,
            "reason": reason,
        }

        owner_filter = None if current_user.role == "admin" else current_user.id
        updated = await self.venues_repo.transition_status(
            venue_id=venue_id,
            status="unpublished",
            is_published=False,
            status_reason=reason,
            status_history_entry=history_entry,
            provider_id=owner_filter,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Venue '{venue_id}' not found.")

        await self.notifications_repo.create_notification(
            role="provider",
            recipient_id=current_user.id,
            title="Venue Space Unpublished",
            message=(
                f"'{updated.name}' has been unpublished. Existing confirmed bookings "
                "are preserved; new pitches and events are closed."
            ),
            notif_type="alert",
            source_entity_id=venue_id,
            source_entity_type="venue",
            dedup_key=f"venue.unpublished:{current_user.id}:{venue_id}",
            on_conflict_ignore=True,
        )

        await self.cache_repo.increment_generation(namespace="venues")
        await self.outbox_repo.record_event(
            event_type="venue.unpublished",
            aggregate_type="venue",
            aggregate_id=venue_id,
            payload={
                "id": venue_id,
                "name": updated.name,
                "status": "unpublished",
                "reason": reason,
                "actor_id": current_user.id,
                "timestamp": now_iso,
            },
        )
        return _serialize_venue(updated)
