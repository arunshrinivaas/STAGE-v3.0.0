"""PostgreSQL repository for ``events``."""
from __future__ import annotations

import time
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

EventStatus = Literal["scheduled", "rescheduled", "completed", "cancelled"]
EventModelType = Literal[
    "model_1_commercial",
    "model_2_open_talent",
    "model_3_cause_driven",
]
TicketingType = Literal["paid_pass", "free_rsvp", "open_walkin"]


class EventRecord(BaseModel):
    """Typed representation of a row in ``events``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    performer_id: str | None = None
    performer_name: str
    performer_handle: str
    performer_avatar_url: str | None = None
    performer_bio: str | None = None
    art_form: str
    sub_genre: str
    date: str
    time: str
    date_time_iso: str
    venue_id: str | None = None
    venue_name: str
    neighborhood: str
    city: str
    is_indoor: bool = True
    total_seats: int
    available_seats: int
    price_label: str
    seat_status: str = "available"
    image_url: str
    description: str
    cause_id: str | None = None
    cause_name: str | None = None
    cause_percentage: Decimal | None = Decimal("0.00")
    featured: bool = False
    is_demonstration: bool = True
    organiser_id: str | None = None
    status: EventStatus = "scheduled"
    event_model: EventModelType
    ticketing_type: TicketingType
    created_at: datetime


class EventUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    title: str | None = None
    performer_id: str | None = None
    performer_name: str | None = None
    performer_handle: str | None = None
    performer_avatar_url: str | None = None
    performer_bio: str | None = None
    art_form: str | None = None
    sub_genre: str | None = None
    date: str | None = None
    time: str | None = None
    date_time_iso: str | None = None
    venue_id: str | None = None
    venue_name: str | None = None
    neighborhood: str | None = None
    city: str | None = None
    is_indoor: bool | None = None
    total_seats: int | None = None
    available_seats: int | None = None
    price_label: str | None = None
    seat_status: str | None = None
    image_url: str | None = None
    description: str | None = None
    cause_id: str | None = None
    cause_name: str | None = None
    cause_percentage: Decimal | None = None
    featured: bool | None = None
    organiser_id: str | None = None
    status: EventStatus | None = None
    event_model: EventModelType | None = None
    ticketing_type: TicketingType | None = None


_EVENT_COLUMNS = """
    id,
    title,
    performer_id,
    performer_name,
    performer_handle,
    performer_avatar_url,
    performer_bio,
    art_form,
    sub_genre,
    date,
    time,
    date_time_iso,
    venue_id,
    venue_name,
    neighborhood,
    city,
    is_indoor,
    total_seats,
    available_seats,
    price_label,
    seat_status,
    image_url,
    description,
    cause_id,
    cause_name,
    cause_percentage,
    featured,
    is_demonstration,
    organiser_id,
    status,
    event_model,
    ticketing_type,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _quantize_pct(value: Decimal | int | float | str | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal("0.01"))


class EventsRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``events``.

    Relies on PostgreSQL's authoritative ``canonical_matrix``, ``status``,
    ``model``, and ``ticketing_type`` CHECK constraints rather than duplicating
    compatibility logic in Python. Never calls ``commit()``, ``rollback()``,
    or Redis/outbox side effects.
    """

    async def create_event(
        self,
        *,
        title: str,
        performer_name: str,
        performer_handle: str,
        art_form: str,
        sub_genre: str,
        date: str,
        time_str: str,
        date_time_iso: str,
        venue_name: str,
        neighborhood: str,
        city: str,
        total_seats: int,
        available_seats: int | None = None,
        price_label: str,
        image_url: str,
        description: str,
        event_model: EventModelType,
        ticketing_type: TicketingType,
        performer_id: str | None = None,
        performer_avatar_url: str | None = None,
        performer_bio: str | None = None,
        venue_id: str | None = None,
        is_indoor: bool = True,
        seat_status: str = "available",
        cause_id: str | None = None,
        cause_name: str | None = None,
        cause_percentage: Decimal | int | float | str | None = Decimal("0.00"),
        featured: bool = False,
        is_demonstration: bool = True,
        organiser_id: str | None = None,
        status: EventStatus = "scheduled",
        event_id: str | None = None,
        on_conflict_ignore: bool = False,
    ) -> EventRecord | None:
        """Create an event record, enforcing PostgreSQL ``canonical_matrix`` and FKs."""
        eid = event_id or f"evt-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        avail = total_seats if available_seats is None else available_seats
        conflict_clause = "ON CONFLICT (id) DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO events (
                id,
                title,
                performer_id,
                performer_name,
                performer_handle,
                performer_avatar_url,
                performer_bio,
                art_form,
                sub_genre,
                date,
                time,
                date_time_iso,
                venue_id,
                venue_name,
                neighborhood,
                city,
                is_indoor,
                total_seats,
                available_seats,
                price_label,
                seat_status,
                image_url,
                description,
                cause_id,
                cause_name,
                cause_percentage,
                featured,
                is_demonstration,
                organiser_id,
                status,
                event_model,
                ticketing_type
            )
            VALUES (
                :id,
                :title,
                :performer_id,
                :performer_name,
                :performer_handle,
                :performer_avatar_url,
                :performer_bio,
                :art_form,
                :sub_genre,
                :date,
                :time,
                :date_time_iso,
                :venue_id,
                :venue_name,
                :neighborhood,
                :city,
                :is_indoor,
                :total_seats,
                :available_seats,
                :price_label,
                :seat_status,
                :image_url,
                :description,
                :cause_id,
                :cause_name,
                :cause_percentage,
                :featured,
                :is_demonstration,
                :organiser_id,
                :status,
                :event_model,
                :ticketing_type
            )
            {conflict_clause}
            RETURNING {_EVENT_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": eid,
                    "title": title,
                    "performer_id": performer_id,
                    "performer_name": performer_name,
                    "performer_handle": performer_handle,
                    "performer_avatar_url": performer_avatar_url,
                    "performer_bio": performer_bio,
                    "art_form": art_form,
                    "sub_genre": sub_genre,
                    "date": date,
                    "time": time_str,
                    "date_time_iso": date_time_iso,
                    "venue_id": venue_id,
                    "venue_name": venue_name,
                    "neighborhood": neighborhood,
                    "city": city,
                    "is_indoor": is_indoor,
                    "total_seats": total_seats,
                    "available_seats": avail,
                    "price_label": price_label,
                    "seat_status": seat_status,
                    "image_url": image_url,
                    "description": description,
                    "cause_id": cause_id,
                    "cause_name": cause_name,
                    "cause_percentage": _quantize_pct(cause_percentage),
                    "featured": featured,
                    "is_demonstration": is_demonstration,
                    "organiser_id": organiser_id,
                    "status": status,
                    "event_model": event_model,
                    "ticketing_type": ticketing_type,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("Event", f"id={eid}") from exc
            raise RepositoryIntegrityError("create_event", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_event", type(exc).__name__) from exc

        return EventRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, event_id: str) -> EventRecord | None:
        """Retrieve an event by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_EVENT_COLUMNS}
            FROM events
            WHERE id = :event_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id},
            operation="get_event_by_id",
        )
        return EventRecord.model_validate(row) if row is not None else None

    async def get_for_organiser(
        self,
        *,
        event_id: str,
        organiser_id: str,
    ) -> EventRecord | None:
        """Retrieve an event only if owned by ``organiser_id``."""
        stmt = text(
            f"""
            SELECT {_EVENT_COLUMNS}
            FROM events
            WHERE id = :event_id
              AND organiser_id = :organiser_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id, "organiser_id": organiser_id},
            operation="get_event_for_organiser",
        )
        return EventRecord.model_validate(row) if row is not None else None

    async def list_events(
        self,
        *,
        organiser_id: str | None = None,
        venue_id: str | None = None,
        performer_id: str | None = None,
        cause_id: str | None = None,
        status: EventStatus | None = None,
        event_model: EventModelType | None = None,
        ticketing_type: TicketingType | None = None,
        city: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        featured: bool | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EventRecord]:
        """List events with optional filters and deterministic ordering."""
        search_pattern = f"%{search.strip()}%" if search and search.strip() else None
        stmt = text(
            f"""
            SELECT {_EVENT_COLUMNS}
            FROM events
            WHERE (CAST(:organiser_id AS text) IS NULL OR organiser_id = CAST(:organiser_id AS text))
              AND (CAST(:venue_id AS text) IS NULL OR venue_id = CAST(:venue_id AS text))
              AND (CAST(:performer_id AS text) IS NULL OR performer_id = CAST(:performer_id AS text))
              AND (CAST(:cause_id AS text) IS NULL OR cause_id = CAST(:cause_id AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:event_model AS text) IS NULL OR event_model = CAST(:event_model AS text))
              AND (CAST(:ticketing_type AS text) IS NULL OR ticketing_type = CAST(:ticketing_type AS text))
              AND (CAST(:city AS text) IS NULL OR LOWER(city) = LOWER(CAST(:city AS text)))
              AND (CAST(:date_from AS text) IS NULL OR date >= CAST(:date_from AS text))
              AND (CAST(:date_to AS text) IS NULL OR date <= CAST(:date_to AS text))
              AND (CAST(:featured AS boolean) IS NULL OR featured = CAST(:featured AS boolean))
              AND (
                  CAST(:search_pattern AS text) IS NULL
                  OR title ILIKE CAST(:search_pattern AS text)
                  OR performer_name ILIKE CAST(:search_pattern AS text)
                  OR venue_name ILIKE CAST(:search_pattern AS text)
                  OR art_form ILIKE CAST(:search_pattern AS text)
              )
            ORDER BY date_time_iso ASC, created_at DESC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "organiser_id": organiser_id,
                "venue_id": venue_id,
                "performer_id": performer_id,
                "cause_id": cause_id,
                "status": status,
                "event_model": event_model,
                "ticketing_type": ticketing_type,
                "city": city,
                "date_from": date_from,
                "date_to": date_to,
                "featured": featured,
                "search_pattern": search_pattern,
                "limit": limit,
                "offset": offset,
            },
            operation="list_events",
        )
        return [EventRecord.model_validate(row) for row in rows]

    async def update_event(
        self,
        *,
        event_id: str,
        updates: EventUpdate,
        organiser_id: str | None = None,
    ) -> EventRecord | None:
        """Apply partial updates to ``events``, preserving omitted fields and explicit ``None`` clears."""
        fields_set = updates.model_fields_set
        if not fields_set:
            if organiser_id is None:
                return await self.get_by_id(event_id)
            return await self.get_for_organiser(event_id=event_id, organiser_id=organiser_id)

        set_clauses: list[str] = []
        params: dict[str, Any] = {"event_id": event_id}

        scalar_fields = (
            "title",
            "performer_id",
            "performer_name",
            "performer_handle",
            "performer_avatar_url",
            "performer_bio",
            "art_form",
            "sub_genre",
            "date",
            "time",
            "date_time_iso",
            "venue_id",
            "venue_name",
            "neighborhood",
            "city",
            "is_indoor",
            "total_seats",
            "available_seats",
            "price_label",
            "seat_status",
            "image_url",
            "description",
            "cause_id",
            "cause_name",
            "featured",
            "organiser_id",
            "status",
            "event_model",
            "ticketing_type",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        if "cause_percentage" in fields_set:
            set_clauses.append("cause_percentage = :cause_percentage")
            params["cause_percentage"] = _quantize_pct(updates.cause_percentage)

        owner_clause = ""
        if organiser_id is not None:
            owner_clause = "AND organiser_id = :owner_organiser_id"
            params["owner_organiser_id"] = organiser_id

        stmt = text(
            f"""
            UPDATE events
            SET {', '.join(set_clauses)}
            WHERE id = :event_id
              {owner_clause}
            RETURNING {_EVENT_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("update_event", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_event", type(exc).__name__) from exc

        return EventRecord.model_validate(row) if row is not None else None

    async def transition_status(
        self,
        *,
        event_id: str,
        status: EventStatus,
        seat_status: str | None = None,
        available_seats: int | None = None,
        organiser_id: str | None = None,
    ) -> EventRecord | None:
        """Transition event lifecycle status (e.g. ``cancelled`` or ``rescheduled``)."""
        upd_kwargs: dict[str, Any] = {"status": status}
        if seat_status is not None:
            upd_kwargs["seat_status"] = seat_status
        elif status == "cancelled":
            upd_kwargs["seat_status"] = "cancelled"
        if available_seats is not None:
            upd_kwargs["available_seats"] = available_seats
        elif status == "cancelled":
            upd_kwargs["available_seats"] = 0

        return await self.update_event(
            event_id=event_id,
            updates=EventUpdate(**upd_kwargs),
            organiser_id=organiser_id,
        )

    async def decrement_available_seats(
        self,
        *,
        event_id: str,
        count: int,
    ) -> EventRecord | None:
        """Atomically decrement ``available_seats`` iff ``available_seats >= count`` and not cancelled.

        Returns the updated ``EventRecord``, or ``None`` if the event is missing,
        cancelled, or has insufficient remaining seats.
        """
        if count <= 0:
            raise ValueError("Seat decrement count must be positive")

        stmt = text(
            f"""
            UPDATE events
            SET available_seats = available_seats - :count,
                seat_status = CASE
                    WHEN available_seats - :count = 0 THEN 'sold_out'
                    WHEN available_seats - :count <= 5 THEN 'limited'
                    ELSE seat_status
                END
            WHERE id = :event_id
              AND status != 'cancelled'
              AND available_seats >= :count
            RETURNING {_EVENT_COLUMNS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id, "count": count},
            operation="decrement_event_available_seats",
        )
        return EventRecord.model_validate(row) if row is not None else None

    async def restore_available_seats(
        self,
        *,
        event_id: str,
        count: int,
    ) -> EventRecord | None:
        """Atomically restore ``available_seats`` up to ``total_seats`` on booking cancellation."""
        if count <= 0:
            raise ValueError("Seat restore count must be positive")

        stmt = text(
            f"""
            UPDATE events
            SET available_seats = LEAST(total_seats, available_seats + :count),
                seat_status = CASE
                    WHEN status = 'cancelled' THEN seat_status
                    WHEN LEAST(total_seats, available_seats + :count) > 5 THEN 'available'
                    ELSE 'limited'
                END
            WHERE id = :event_id
            RETURNING {_EVENT_COLUMNS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"event_id": event_id, "count": count},
            operation="restore_event_available_seats",
        )
        return EventRecord.model_validate(row) if row is not None else None
