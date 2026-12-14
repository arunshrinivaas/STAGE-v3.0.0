"""PostgreSQL-authoritative VenueView Seat Inventory & Concurrency-Safe Hold Service (Task 22C)."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.events import EventRecord, EventsRepository
from app.repositories.users import UserRecord
from app.repositories.venueview import VenueViewRepository
from app.services.event_metadata import extract_and_sanitize_event_metadata
from app.services.financial_settlement import resolve_model_1_allocation_state

_CENT = Decimal("0.01")
DEFAULT_HOLD_TTL_SECONDS = 600


def _quantize(val: Decimal | int | float | str) -> Decimal:
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _coerce_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return json.loads(v) if v.strip() else []
    return list(v) if isinstance(v, list) else []


class VenueViewHoldRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    layout_version_id: str
    user_id: str
    section_id: str
    admission_type: str
    seat_ids_json: list[str] = Field(default_factory=list)
    quantity: int
    unit_price: Decimal = Decimal("0.00")
    total_amount: Decimal = Decimal("0.00")
    status: str
    idempotency_key: str | None = None
    booking_id: str | None = None
    expires_at: datetime
    created_at: datetime
    updated_at: datetime

    @field_validator("seat_ids_json", mode="before")
    @classmethod
    def _v_seats(cls, v: Any) -> list[str]:
        return _coerce_list(v)


def resolve_event_pricing(event: EventRecord, section_price: Decimal | None = None) -> Dict[str, Any]:
    """Derive authoritative pricing and model-configuration bookability."""
    is_free = (
        event.event_model in ("model_2_open_talent", "model_3_cause_driven")
        or event.ticketing_type in ("free_rsvp", "open_walkin")
        or "free" in event.price_label.lower()
        or "open" in event.price_label.lower()
    )
    if is_free:
        if event.event_model == "model_3_cause_driven" and not event.cause_id:
            return {
                "is_free_booking": True,
                "unit_price": Decimal("0.00"),
                "is_bookable": False,
                "reason": "Model 3 cause-driven event is missing a valid linked cause.",
            }
        return {"is_free_booking": True, "unit_price": Decimal("0.00"), "is_bookable": True, "reason": None}

    if event.event_model == "model_1_commercial":
        meta, _ = extract_and_sanitize_event_metadata(event.description)
        alloc = resolve_model_1_allocation_state(
            cause_pct=float(event.cause_percentage) if event.cause_percentage is not None else None,
            performer_pct=float(meta["performer_percentage"]) if meta.get("performer_percentage") is not None else None,
            venue_pct=float(meta["venue_percentage"]) if meta.get("venue_percentage") is not None else None,
        )
        if not alloc["allocation_complete"] or not alloc["allocation_valid"]:
            return {
                "is_free_booking": False,
                "unit_price": Decimal("0.00"),
                "is_bookable": False,
                "reason": alloc.get("validation_error") or "Incomplete Model 1 financial allocation.",
            }

    if section_price is not None and _quantize(section_price) > Decimal("0.00"):
        return {"is_free_booking": False, "unit_price": _quantize(section_price), "is_bookable": True, "reason": None}

    match = re.search(r"\d[\d,]*", event.price_label or "")
    if match:
        parsed = _quantize(match.group(0).replace(",", ""))
        if parsed > Decimal("0.00"):
            return {"is_free_booking": False, "unit_price": parsed, "is_bookable": True, "reason": None}

    return {
        "is_free_booking": False,
        "unit_price": Decimal("0.00"),
        "is_bookable": False,
        "reason": "Pricing data is not configured for this paid event.",
    }


class VenueViewHoldService:
    """Concurrency-safe seat/GA hold and viewer inventory service backed by PostgreSQL."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = VenueViewRepository(session)
        self.events_repo = EventsRepository(session)

    async def expire_stale_holds(self, event_id: Optional[str] = None) -> int:
        """Atomically expire active holds past expires_at and restore inventory."""
        where_ev = "AND event_id = :eid" if event_id else ""
        params: Dict[str, Any] = {"eid": event_id} if event_id else {}
        expired_res = await self.session.execute(
            text(
                f"""
                SELECT * FROM venueview_holds
                WHERE status = 'active' AND expires_at <= now() {where_ev}
                FOR UPDATE SKIP LOCKED
                """
            ),
            params,
        )
        expired_rows = [dict(r) for r in expired_res.mappings().all()]
        if not expired_rows:
            return 0

        for h in expired_rows:
            hold_id = h["id"]
            seat_ids = _coerce_list(h["seat_ids_json"])
            if seat_ids:
                await self.session.execute(
                    text(
                        """
                        UPDATE event_seat_inventory
                        SET status = 'available', hold_id = NULL, hold_expires_at = NULL, updated_at = now()
                        WHERE event_id = :eid AND hold_id = :hid AND status = 'held'
                        """
                    ),
                    {"eid": h["event_id"], "hid": hold_id},
                )
            await self.session.execute(
                text(
                    """
                    UPDATE event_inventory_sections
                    SET available_capacity = available_capacity + :qty,
                        held_capacity = GREATEST(0, held_capacity - :qty),
                        updated_at = now()
                    WHERE event_id = :eid AND section_id = :sec
                    """
                ),
                {"qty": int(h["quantity"]), "eid": h["event_id"], "sec": h["section_id"]},
            )
            await self.session.execute(
                text(
                    """
                    UPDATE venueview_holds
                    SET status = 'expired', updated_at = now()
                    WHERE id = :hid
                    """
                ),
                {"hid": hold_id},
            )
        return len(expired_rows)

    async def _require_event_viewer_access(
        self,
        event: Any,
        current_user: Optional[UserRecord],
    ) -> None:
        """Enforce visibility policy for public, authenticated, and owner-only event/venue viewer data."""
        is_admin = current_user is not None and current_user.role == "admin"
        is_organiser = (
            current_user is not None
            and bool(getattr(event, "organiser_id", None))
            and event.organiser_id == current_user.id
        )
        ev_status = str(getattr(event, "status", "") or "").lower()
        opp_status = extract_and_sanitize_event_metadata(getattr(event, "description", None))[0].get("opportunity_status")
        is_ev_public = (
            ev_status in ("scheduled", "published", "approved", "upcoming", "active")
            and opp_status not in ("unpublished", "draft")
        )
        if not is_ev_public and not is_admin and not is_organiser:
            raise HTTPException(status_code=404, detail="Event not found.")

        venue_id = getattr(event, "venue_id", None)
        if venue_id:
            vrow = (
                await self.session.execute(
                    text(
                        "SELECT id, is_published, status, provider_id FROM stage_venues WHERE id = :vid LIMIT 1"
                    ),
                    {"vid": venue_id},
                )
            ).mappings().first()
            is_venue_pub = vrow is not None and bool(vrow["is_published"]) and vrow["status"] == "published"
            is_venue_owner = (
                current_user is not None
                and vrow is not None
                and bool(vrow["provider_id"])
                and vrow["provider_id"] == current_user.id
            )
            if not is_venue_pub and not is_admin and not is_organiser and not is_venue_owner:
                raise HTTPException(status_code=404, detail="Event not found.")

    async def get_event_viewer_data(
        self,
        *,
        event_id: str,
        current_user: Optional[UserRecord] = None,
    ) -> Dict[str, Any]:
        event = await self.events_repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        await self._require_event_viewer_access(event, current_user)

        await self.expire_stale_holds(event_id)

        # Resolve linked layout_version_id from events table
        ev_row = (
            await self.session.execute(
                text("SELECT venue_layout_version_id FROM events WHERE id = :eid"),
                {"eid": event_id},
            )
        ).mappings().first()
        layout_id = ev_row["venue_layout_version_id"] if ev_row else None

        if not layout_id:
            pricing = resolve_event_pricing(event)
            return {
                "event_id": event.id,
                "event_model": event.event_model,
                "has_venue_layout": False,
                "layout": None,
                "assets": [],
                "levels": [],
                "sections": [],
                "zones": [],
                "rows": [],
                "seats": [],
                "spatial_features": [],
                "section_inventory": [],
                "seat_inventory": [],
                "my_holds": [],
                "pricing": {
                    "is_free_booking": pricing["is_free_booking"],
                    "unit_price": float(pricing["unit_price"]),
                    "is_bookable": pricing["is_bookable"],
                    "reason": pricing["reason"],
                    "currency": "₹",
                },
            }

        layout = await self.repo.get_layout_version(layout_id)
        if layout is None or layout.status != "PUBLISHED":
            raise HTTPException(status_code=404, detail="Published venue layout not found for event.")

        levels = await self.repo.list_levels(layout_id)
        sections = await self.repo.list_sections(layout_id)
        zones = await self.repo.list_zones(layout_id)
        rows = await self.repo.list_rows(layout_id)
        seats = await self.repo.list_seats(layout_id)
        features = await self.repo.list_spatial_features(layout_id)
        assets = await self.repo.list_assets(layout_id)
        sightlines = await self.repo.list_sightlines(layout_id)
        venue_row = (
            await self.session.execute(
                text(
                    """
                    SELECT id, name, venue_type, city, address
                    FROM stage_venues
                    WHERE id = :vid
                    """
                ),
                {"vid": layout.venue_id},
            )
        ).mappings().first()
        v_type_str = str(venue_row["venue_type"]) if venue_row and venue_row.get("venue_type") else ""
        is_outdoor = any(
            kw in v_type_str.lower()
            for kw in ("park", "garden", "amphitheatre", "amphitheater", "outdoor", "open-air", "open air", "lawn", "courtyard", "plaza")
        )
        venue_meta = {
            "venue_id": layout.venue_id,
            "venue_name": venue_row["name"] if venue_row else event.venue_name,
            "venue_type": v_type_str or None,
            "city": venue_row["city"] if venue_row else event.city,
            "address": venue_row["address"] if venue_row else None,
            "is_outdoor": is_outdoor,
        }
        inv_sections = await self.repo.list_event_inventory_sections(event_id)
        inv_seats = await self.repo.list_event_seat_inventory(event_id)

        my_holds: List[VenueViewHoldRecord] = []
        if current_user is not None:
            my_holds = await self.list_user_holds(event_id=event_id, current_user=current_user)
        my_hold_ids = {h.id for h in my_holds}

        seat_meta_map = {s.id: s for s in seats}
        enriched_seat_inv: List[Dict[str, Any]] = []
        for inv in inv_seats:
            seat_meta = seat_meta_map.get(inv.seat_id)
            pricing = resolve_event_pricing(event, inv.price_amount)
            is_mine = inv.status == "held" and inv.hold_id in my_hold_ids
            if seat_meta and not seat_meta.is_active:
                display_status = "unavailable"
            elif seat_meta and seat_meta.restricted_view:
                display_status = "restricted"
            elif is_mine:
                display_status = "selected_by_user"
            elif inv.status == "reserved":
                display_status = "booked"
            elif inv.status == "blocked":
                display_status = "unavailable"
            else:
                display_status = inv.status  # available | held

            enriched_seat_inv.append(
                {
                    "id": inv.id,
                    "seat_id": inv.seat_id,
                    "section_id": inv.section_id,
                    "status": inv.status,
                    "display_status": display_status,
                    "held_by_current_user": is_mine,
                    "hold_id": inv.hold_id if is_mine else None,
                    "hold_expires_at": inv.hold_expires_at.isoformat() if inv.hold_expires_at else None,
                    "price_amount": float(pricing["unit_price"]),
                    "is_bookable": pricing["is_bookable"] and display_status in ("available", "selected_by_user"),
                    "is_accessible": seat_meta.is_accessible if seat_meta else False,
                    "restricted_view": seat_meta.restricted_view if seat_meta else False,
                    "obstruction_note": seat_meta.obstruction_note if seat_meta else None,
                }
            )

        enriched_sec_inv: List[Dict[str, Any]] = []
        for sec_inv in inv_sections:
            pricing = resolve_event_pricing(event, sec_inv.price_amount)
            enriched_sec_inv.append(
                {
                    "id": sec_inv.id,
                    "section_id": sec_inv.section_id,
                    "admission_type": sec_inv.admission_type,
                    "total_capacity": sec_inv.total_capacity,
                    "available_capacity": sec_inv.available_capacity,
                    "held_capacity": sec_inv.held_capacity,
                    "reserved_capacity": sec_inv.reserved_capacity,
                    "price_amount": float(pricing["unit_price"]),
                    "is_bookable": pricing["is_bookable"],
                    "status": sec_inv.status,
                }
            )

        default_pricing = resolve_event_pricing(event)
        return {
            "event_id": event.id,
            "event_model": event.event_model,
            "has_venue_layout": True,
            "layout": layout,
            "assets": assets,
            "levels": levels,
            "sections": sections,
            "zones": zones,
            "rows": rows,
            "seats": seats,
            "spatial_features": features,
            "sightlines": sightlines,
            "venue_meta": venue_meta,
            "section_inventory": enriched_sec_inv,
            "seat_inventory": enriched_seat_inv,
            "my_holds": my_holds,
            "pricing": {
                "is_free_booking": default_pricing["is_free_booking"],
                "unit_price": float(default_pricing["unit_price"]),
                "is_bookable": default_pricing["is_bookable"],
                "reason": default_pricing["reason"],
                "currency": "₹",
            },
        }

    async def create_hold(
        self,
        *,
        event_id: str,
        current_user: UserRecord,
        section_id: str,
        seat_ids: Optional[List[str]] = None,
        quantity: int = 1,
        idempotency_key: Optional[str] = None,
        ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
    ) -> VenueViewHoldRecord:
        event = await self.events_repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        await self._require_event_viewer_access(event, current_user)
        if event.status in ("cancelled", "completed"):
            raise HTTPException(status_code=400, detail=f"Cannot hold seats for {event.status} event.")

        await self.expire_stale_holds(event_id)

        # Idempotency check
        if idempotency_key:
            existing_row = (
                await self.session.execute(
                    text(
                        """
                        SELECT * FROM venueview_holds
                        WHERE user_id = :uid AND event_id = :eid AND idempotency_key = :idem
                        """
                    ),
                    {"uid": current_user.id, "eid": event_id, "idem": idempotency_key},
                )
            ).mappings().first()
            if existing_row is not None:
                rec = VenueViewHoldRecord.model_validate(dict(existing_row))
                if rec.status == "active" and rec.expires_at > datetime.now(timezone.utc):
                    return rec
                raise HTTPException(status_code=409, detail=f"Hold idempotency key already used with status '{rec.status}'.")

        # Lock section inventory row
        sec_inv_row = (
            await self.session.execute(
                text(
                    """
                    SELECT * FROM event_inventory_sections
                    WHERE event_id = :eid AND section_id = :sec
                    FOR UPDATE
                    """
                ),
                {"eid": event_id, "sec": section_id},
            )
        ).mappings().first()
        if sec_inv_row is None:
            raise HTTPException(status_code=404, detail="Section inventory not initialized for this event.")
        if sec_inv_row["status"] != "active":
            raise HTTPException(status_code=400, detail="Section is not active for booking.")

        clean_seat_ids = sorted(set(seat_ids or []))
        admission_type = sec_inv_row["admission_type"]

        if clean_seat_ids:
            if len(clean_seat_ids) > 10:
                raise HTTPException(status_code=400, detail="Cannot hold more than 10 seats in a single reservation.")
            # Lock seats in deterministic order
            seat_rows = (
                await self.session.execute(
                    text(
                        """
                        SELECT esi.*, vs.is_active AS seat_is_active, vs.restricted_view AS seat_restricted
                        FROM event_seat_inventory esi
                        JOIN venue_seats vs ON vs.id = esi.seat_id
                        WHERE esi.event_id = :eid AND esi.section_id = :sec AND esi.seat_id = ANY(:sids)
                        ORDER BY esi.seat_id ASC
                        FOR UPDATE OF esi
                        """
                    ),
                    {"eid": event_id, "sec": section_id, "sids": clean_seat_ids},
                )
            ).mappings().all()

            if len(seat_rows) != len(clean_seat_ids):
                raise HTTPException(status_code=404, detail="One or more selected seats do not exist in this section.")

            for sr in seat_rows:
                if not sr["seat_is_active"] or sr["status"] == "blocked":
                    raise HTTPException(status_code=409, detail=f"Seat '{sr['seat_id']}' is unavailable.")
                if sr["seat_restricted"]:
                    raise HTTPException(status_code=409, detail=f"Seat '{sr['seat_id']}' is restricted-view and not bookable.")
                if sr["status"] != "available":
                    raise HTTPException(status_code=409, detail=f"Seat '{sr['seat_id']}' is already {sr['status']}.")

            eff_qty = len(clean_seat_ids)
            unit_price = _quantize(seat_rows[0]["price_amount"])
            pricing = resolve_event_pricing(event, unit_price)
        else:
            if admission_type == "reserved_seating":
                raise HTTPException(status_code=400, detail="Individual seat selection is required for reserved seating sections.")
            if quantity <= 0 or quantity > 10:
                raise HTTPException(status_code=400, detail="Quantity must be between 1 and 10.")
            if int(sec_inv_row["available_capacity"]) < quantity:
                raise HTTPException(
                    status_code=409,
                    detail=f"Not enough GA capacity available ({sec_inv_row['available_capacity']} remaining).",
                )
            eff_qty = quantity
            pricing = resolve_event_pricing(event, _quantize(sec_inv_row["price_amount"]))

        if not pricing["is_bookable"]:
            raise HTTPException(status_code=400, detail=pricing["reason"] or "Event pricing is not configured.")

        unit_p = pricing["unit_price"]
        total_amt = _quantize(unit_p * eff_qty)
        hold_id = f"vvh-{uuid.uuid4().hex[:12]}"
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, min(ttl_seconds, 1800)))

        if clean_seat_ids:
            await self.session.execute(
                text(
                    """
                    UPDATE event_seat_inventory
                    SET status = 'held', hold_id = :hid, hold_expires_at = :exp, updated_at = now()
                    WHERE event_id = :eid AND seat_id = ANY(:sids)
                    """
                ),
                {"hid": hold_id, "exp": expires_at, "eid": event_id, "sids": clean_seat_ids},
            )

        await self.session.execute(
            text(
                """
                UPDATE event_inventory_sections
                SET available_capacity = GREATEST(0, available_capacity - :qty),
                    held_capacity = held_capacity + :qty,
                    updated_at = now()
                WHERE event_id = :eid AND section_id = :sec
                """
            ),
            {"qty": eff_qty, "eid": event_id, "sec": section_id},
        )

        row = (
            await self.session.execute(
                text(
                    """
                    INSERT INTO venueview_holds (
                        id, event_id, layout_version_id, user_id, section_id,
                        admission_type, seat_ids_json, quantity, unit_price, total_amount,
                        status, idempotency_key, expires_at
                    )
                    VALUES (
                        :id, :eid, :lid, :uid, :sec,
                        :atype, CAST(:sids AS jsonb), :qty, :uprice, :tot,
                        'active', :idem, :exp
                    )
                    RETURNING *
                    """
                ),
                {
                    "id": hold_id,
                    "eid": event_id,
                    "lid": sec_inv_row["layout_version_id"],
                    "uid": current_user.id,
                    "sec": section_id,
                    "atype": admission_type,
                    "sids": json.dumps(clean_seat_ids),
                    "qty": eff_qty,
                    "uprice": unit_p,
                    "tot": total_amt,
                    "idem": idempotency_key,
                    "exp": expires_at,
                },
            )
        ).mappings().first()
        return VenueViewHoldRecord.model_validate(dict(row))

    async def list_user_holds(self, *, event_id: str, current_user: UserRecord) -> List[VenueViewHoldRecord]:
        event = await self.events_repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        await self._require_event_viewer_access(event, current_user)
        await self.expire_stale_holds(event_id)
        rows = (
            await self.session.execute(
                text(
                    """
                    SELECT * FROM venueview_holds
                    WHERE event_id = :eid AND user_id = :uid AND status = 'active'
                    ORDER BY created_at DESC
                    """
                ),
                {"eid": event_id, "uid": current_user.id},
            )
        ).mappings().all()
        return [VenueViewHoldRecord.model_validate(dict(r)) for r in rows]

    async def release_hold(self, *, hold_id: str, current_user: UserRecord) -> Dict[str, Any]:
        row = (
            await self.session.execute(
                text("SELECT * FROM venueview_holds WHERE id = :hid FOR UPDATE"),
                {"hid": hold_id},
            )
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="Hold not found.")
        if current_user.role != "admin" and row["user_id"] != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: cannot release another user's hold.")

        if row["status"] != "active":
            return {"id": hold_id, "status": row["status"], "released": False}

        seat_ids = _coerce_list(row["seat_ids_json"])
        if seat_ids:
            await self.session.execute(
                text(
                    """
                    UPDATE event_seat_inventory
                    SET status = 'available', hold_id = NULL, hold_expires_at = NULL, updated_at = now()
                    WHERE event_id = :eid AND hold_id = :hid AND status = 'held'
                    """
                ),
                {"eid": row["event_id"], "hid": hold_id},
            )

        await self.session.execute(
            text(
                """
                UPDATE event_inventory_sections
                SET available_capacity = available_capacity + :qty,
                    held_capacity = GREATEST(0, held_capacity - :qty),
                    updated_at = now()
                WHERE event_id = :eid AND section_id = :sec
                """
            ),
            {"qty": int(row["quantity"]), "eid": row["event_id"], "sec": row["section_id"]},
        )

        await self.session.execute(
            text("UPDATE venueview_holds SET status = 'released', updated_at = now() WHERE id = :hid"),
            {"hid": hold_id},
        )
        return {"id": hold_id, "status": "released", "released": True}

    async def validate_and_confirm_hold_for_booking(
        self,
        *,
        hold_id: str,
        event_id: str,
        user_id: str,
        ticket_count: int,
        booking_id: str,
    ) -> VenueViewHoldRecord:
        await self.expire_stale_holds(event_id)
        row = (
            await self.session.execute(
                text("SELECT * FROM venueview_holds WHERE id = :hid FOR UPDATE"),
                {"hid": hold_id},
            )
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="Seat hold not found.")
        if row["user_id"] != user_id:
            raise HTTPException(status_code=403, detail="Forbidden: hold belongs to another user.")
        if row["event_id"] != event_id:
            raise HTTPException(status_code=400, detail="Hold does not match target event.")
        if row["status"] != "active":
            raise HTTPException(status_code=409, detail=f"Seat hold is no longer active (status={row['status']}).")
        if int(row["quantity"]) != ticket_count:
            raise HTTPException(
                status_code=400,
                detail=f"Ticket count ({ticket_count}) must match held seat quantity ({row['quantity']}).",
            )

        seat_ids = _coerce_list(row["seat_ids_json"])
        if seat_ids:
            await self.session.execute(
                text(
                    """
                    UPDATE event_seat_inventory
                    SET status = 'reserved', booking_id = :bid, hold_expires_at = NULL, updated_at = now()
                    WHERE event_id = :eid AND hold_id = :hid AND status = 'held'
                    """
                ),
                {"bid": booking_id, "eid": event_id, "hid": hold_id},
            )

        await self.session.execute(
            text(
                """
                UPDATE event_inventory_sections
                SET held_capacity = GREATEST(0, held_capacity - :qty),
                    reserved_capacity = reserved_capacity + :qty,
                    updated_at = now()
                WHERE event_id = :eid AND section_id = :sec
                """
            ),
            {"qty": int(row["quantity"]), "eid": event_id, "sec": row["section_id"]},
        )

        updated = (
            await self.session.execute(
                text(
                    """
                    UPDATE venueview_holds
                    SET status = 'confirmed', booking_id = :bid, updated_at = now()
                    WHERE id = :hid
                    RETURNING *
                    """
                ),
                {"bid": booking_id, "hid": hold_id},
            )
        ).mappings().first()
        return VenueViewHoldRecord.model_validate(dict(updated))

    async def release_inventory_for_cancelled_booking(self, *, booking_id: str, event_id: str) -> None:
        """Restore any VenueView seat/section inventory when a booking is cancelled."""
        hold_row = (
            await self.session.execute(
                text("SELECT * FROM venueview_holds WHERE booking_id = :bid FOR UPDATE"),
                {"bid": booking_id},
            )
        ).mappings().first()
        if hold_row is None:
            return

        seat_ids = _coerce_list(hold_row["seat_ids_json"])
        if seat_ids:
            await self.session.execute(
                text(
                    """
                    UPDATE event_seat_inventory
                    SET status = 'available', hold_id = NULL, booking_id = NULL, hold_expires_at = NULL, updated_at = now()
                    WHERE event_id = :eid AND booking_id = :bid AND status = 'reserved'
                    """
                ),
                {"eid": event_id, "bid": booking_id},
            )

        await self.session.execute(
            text(
                """
                UPDATE event_inventory_sections
                SET available_capacity = available_capacity + :qty,
                    reserved_capacity = GREATEST(0, reserved_capacity - :qty),
                    updated_at = now()
                WHERE event_id = :eid AND section_id = :sec
                """
            ),
            {"qty": int(hold_row["quantity"]), "eid": event_id, "sec": hold_row["section_id"]},
        )

        await self.session.execute(
            text("UPDATE venueview_holds SET status = 'released', updated_at = now() WHERE id = :hid"),
            {"hid": hold_row["id"]},
        )
