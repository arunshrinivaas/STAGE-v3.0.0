"""PostgreSQL service for STAGE VenueView Digital Twin Foundation (Task 22A)."""
from __future__ import annotations

import math
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.events import EventsRepository
from app.repositories.exceptions import DuplicateEntityError
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRecord
from app.repositories.venueview import (
    AdmissionMode,
    VenueGeometryAssetRecord,
    VenueLayoutVersionRecord,
    VenueLevelRecord,
    VenueSeatRecord,
    VenueSeatingRowRecord,
    VenueSectionRecord,
    VenueSightlineRecord,
    VenueSpatialFeatureRecord,
    VenueViewRepository,
    VenueZoneRecord,
)

MAX_STANDING_DENSITY_PER_SQM = 4.0
_ALLOWED_ASSET_FORMATS = frozenset({"glb", "gltf", "ktx2", "svg"})


def _assert_finite(value: float, field_name: str) -> None:
    if not math.isfinite(value):
        raise HTTPException(status_code=400, detail=f"Coordinate '{field_name}' must be finite.")


def _assert_positive_dimensions(dimensions: Dict[str, Any]) -> None:
    for key in ("width_m", "depth_m", "height_m"):
        if key in dimensions and float(dimensions[key]) <= 0:
            raise HTTPException(status_code=400, detail=f"Dimension '{key}' must be > 0.")


class VenueViewService:
    """Transactional VenueView service enforcing ownership, coordinate rules, immutability, and capacity."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = VenueViewRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.events_repo = EventsRepository(session)

    async def _require_venue_owner(self, venue_id: str, current_user: UserRecord):
        venue = await self.venues_repo.get_by_id(venue_id)
        if venue is None:
            raise HTTPException(status_code=404, detail="Venue not found.")
        if current_user.role != "admin":
            if current_user.role != "provider" or not venue.provider_id or venue.provider_id != current_user.id:
                raise HTTPException(status_code=403, detail="Forbidden: You do not own this venue.")
        return venue

    async def _require_draft_owner(
        self, layout_id: str, current_user: UserRecord
    ) -> VenueLayoutVersionRecord:
        layout = await self.repo.get_layout_version(layout_id)
        if layout is None:
            raise HTTPException(status_code=404, detail="Venue layout version not found.")
        await self._require_venue_owner(layout.venue_id, current_user)
        if layout.status != "DRAFT":
            raise HTTPException(
                status_code=409,
                detail=f"Layout version '{layout.id}' is {layout.status} and immutable. Create a new draft version.",
            )
        return layout

    async def create_layout_draft(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        name: str,
        admission_mode: AdmissionMode = "reserved_seating",
        calibration_status: str = "architectural_plan",
        origin_json: Optional[Dict[str, Any]] = None,
        transform_json: Optional[Dict[str, Any]] = None,
        bounds_json: Optional[Dict[str, Any]] = None,
    ) -> VenueLayoutVersionRecord:
        await self._require_venue_owner(venue_id, current_user)
        if bounds_json:
            _assert_positive_dimensions(bounds_json)
        return await self.repo.create_layout_version(
            venue_id=venue_id,
            owner_id=current_user.id,
            name=name,
            admission_mode=admission_mode,
            calibration_status=calibration_status,
            origin_json=origin_json,
            transform_json=transform_json,
            bounds_json=bounds_json,
        )

    async def update_draft(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        name: Optional[str] = None,
        admission_mode: Optional[AdmissionMode] = None,
        calibration_status: Optional[str] = None,
        bounds_json: Optional[Dict[str, Any]] = None,
    ) -> VenueLayoutVersionRecord:
        await self._require_draft_owner(layout_id, current_user)
        if bounds_json:
            _assert_positive_dimensions(bounds_json)
        return await self.repo.update_draft_layout(
            layout_id=layout_id,
            name=name,
            admission_mode=admission_mode,
            calibration_status=calibration_status,
            bounds_json=bounds_json,
        )

    async def add_level(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        name: str,
        level_index: int,
        elevation_m: float = 0.0,
    ) -> VenueLevelRecord:
        await self._require_draft_owner(layout_id, current_user)
        _assert_finite(elevation_m, "elevation_m")
        try:
            return await self.repo.add_level(
                layout_version_id=layout_id,
                name=name,
                level_index=level_index,
                elevation_m=elevation_m,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def add_section(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        name: str,
        code: str,
        admission_type: AdmissionMode,
        capacity: int = 0,
        level_id: Optional[str] = None,
        pricing_tier: Optional[str] = None,
        default_price: Decimal = Decimal("0.00"),
        is_accessible: bool = False,
        position_json: Optional[Dict[str, Any]] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        display_order: int = 0,
    ) -> VenueSectionRecord:
        await self._require_draft_owner(layout_id, current_user)
        if capacity < 0:
            raise HTTPException(status_code=400, detail="Section capacity must be >= 0.")
        if default_price < Decimal("0.00"):
            raise HTTPException(status_code=400, detail="Default price must be >= 0.00.")
        if dimensions_json:
            _assert_positive_dimensions(dimensions_json)
        try:
            return await self.repo.add_section(
                layout_version_id=layout_id,
                name=name,
                code=code,
                admission_type=admission_type,
                capacity=capacity,
                level_id=level_id,
                pricing_tier=pricing_tier,
                default_price=default_price,
                is_accessible=is_accessible,
                position_json=position_json,
                dimensions_json=dimensions_json,
                display_order=display_order,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def add_zone(
        self,
        *,
        layout_id: str,
        section_id: str,
        current_user: UserRecord,
        name: str,
        zone_type: str = "standing",
        capacity: int = 0,
        area_sqm: float = 10.0,
        position_json: Optional[Dict[str, Any]] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        is_accessible: bool = False,
    ) -> VenueZoneRecord:
        await self._require_draft_owner(layout_id, current_user)
        if area_sqm <= 0 or capacity < 0:
            raise HTTPException(status_code=400, detail="Zone area_sqm must be > 0 and capacity >= 0.")
        max_safe = int(math.floor(area_sqm * MAX_STANDING_DENSITY_PER_SQM))
        if zone_type == "standing" and capacity > max_safe:
            raise HTTPException(
                status_code=400,
                detail=f"Standing zone capacity ({capacity}) exceeds safe metric density limit ({max_safe} for {area_sqm} sqm).",
            )
        return await self.repo.add_zone(
            layout_version_id=layout_id,
            section_id=section_id,
            name=name,
            zone_type=zone_type,
            capacity=capacity,
            area_sqm=area_sqm,
            position_json=position_json,
            dimensions_json=dimensions_json,
            is_accessible=is_accessible,
        )

    async def add_row(
        self,
        *,
        layout_id: str,
        section_id: str,
        current_user: UserRecord,
        row_label: str,
        row_order: int = 0,
        elevation_m: float = 0.0,
    ) -> VenueSeatingRowRecord:
        await self._require_draft_owner(layout_id, current_user)
        _assert_finite(elevation_m, "elevation_m")
        try:
            return await self.repo.add_row(
                layout_version_id=layout_id,
                section_id=section_id,
                row_label=row_label,
                row_order=row_order,
                elevation_m=elevation_m,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def add_seat(
        self,
        *,
        layout_id: str,
        section_id: str,
        row_id: str,
        current_user: UserRecord,
        seat_label: str,
        seat_code: str,
        x_m: float,
        y_m: float,
        z_m: float,
        yaw_deg: float = 0.0,
        pitch_deg: float = 0.0,
        is_accessible: bool = False,
        restricted_view: bool = False,
        obstruction_note: Optional[str] = None,
    ) -> VenueSeatRecord:
        await self._require_draft_owner(layout_id, current_user)
        _assert_finite(x_m, "x_m")
        _assert_finite(y_m, "y_m")
        _assert_finite(z_m, "z_m")
        try:
            return await self.repo.add_seat(
                layout_version_id=layout_id,
                section_id=section_id,
                row_id=row_id,
                seat_label=seat_label,
                seat_code=seat_code,
                x_m=x_m,
                y_m=y_m,
                z_m=z_m,
                yaw_deg=yaw_deg,
                pitch_deg=pitch_deg,
                is_accessible=is_accessible,
                restricted_view=restricted_view,
                obstruction_note=obstruction_note,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def register_asset(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        asset_type: str,
        storage_uri: str,
        format_name: str,
        size_bytes: int,
        checksum_sha256: str,
        asset_version: str = "1.0.0",
    ) -> VenueGeometryAssetRecord:
        await self._require_draft_owner(layout_id, current_user)
        fmt = format_name.strip().lower()
        if fmt not in _ALLOWED_ASSET_FORMATS:
            raise HTTPException(status_code=400, detail=f"Unsupported geometry asset format '{format_name}'.")
        if size_bytes <= 0:
            raise HTTPException(status_code=400, detail="Asset size_bytes must be > 0.")
        if ".." in storage_uri or not checksum_sha256.strip():
            raise HTTPException(status_code=400, detail="Invalid storage_uri or missing checksum_sha256.")
        return await self.repo.register_asset(
            layout_version_id=layout_id,
            asset_type=asset_type,
            storage_uri=storage_uri,
            format_name=fmt,
            size_bytes=size_bytes,
            checksum_sha256=checksum_sha256.strip(),
            asset_version=asset_version,
        )

    async def add_spatial_feature(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        feature_type: str,
        name: str,
        x_m: float,
        y_m: float,
        z_m: float,
        level_id: Optional[str] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        metadata_json: Optional[Dict[str, Any]] = None,
    ) -> VenueSpatialFeatureRecord:
        await self._require_draft_owner(layout_id, current_user)
        _assert_finite(x_m, "x_m")
        _assert_finite(y_m, "y_m")
        _assert_finite(z_m, "z_m")
        if dimensions_json:
            _assert_positive_dimensions(dimensions_json)
        return await self.repo.add_spatial_feature(
            layout_version_id=layout_id,
            feature_type=feature_type,
            name=name,
            x_m=x_m,
            y_m=y_m,
            z_m=z_m,
            level_id=level_id,
            dimensions_json=dimensions_json,
            metadata_json=metadata_json,
        )

    async def add_sightline(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        stage_focal_distance_m: float,
        visibility_score: float,
        seat_id: Optional[str] = None,
        section_id: Optional[str] = None,
        eye_height_m: float = 1.15,
        obstruction_level: str = "none",
        notes: Optional[str] = None,
    ) -> VenueSightlineRecord:
        await self._require_draft_owner(layout_id, current_user)
        if visibility_score < 0.0 or visibility_score > 1.0:
            raise HTTPException(status_code=400, detail="visibility_score must be between 0.0 and 1.0.")
        return await self.repo.add_sightline(
            layout_version_id=layout_id,
            stage_focal_distance_m=stage_focal_distance_m,
            visibility_score=visibility_score,
            seat_id=seat_id,
            section_id=section_id,
            eye_height_m=eye_height_m,
            obstruction_level=obstruction_level,
            notes=notes,
        )

    async def calculate_validated_capacity(self, layout_id: str) -> Dict[str, Any]:
        layout = await self.repo.get_layout_version(layout_id)
        if layout is None:
            raise HTTPException(status_code=404, detail="Venue layout version not found.")

        sections = await self.repo.list_sections(layout_id)
        zones = await self.repo.list_zones(layout_id)
        seats = await self.repo.list_seats(layout_id)

        total_reserved = 0
        total_standing = 0
        section_breakdown: List[Dict[str, Any]] = []
        errors: List[str] = []

        for sec in sections:
            if not sec.is_active:
                continue
            sec_seats = [s for s in seats if s.section_id == sec.id and s.is_active]
            sec_zones = [z for z in zones if z.section_id == sec.id and z.is_active]

            if sec.admission_type == "reserved_seating":
                sec_cap = len(sec_seats)
                if sec_cap == 0:
                    errors.append(f"Reserved section '{sec.code}' has 0 active seats.")
                total_reserved += sec_cap
            elif sec.admission_type == "general_admission":
                sec_cap = sum(z.capacity for z in sec_zones) if sec_zones else sec.capacity
                if sec_cap <= 0:
                    errors.append(f"General admission section '{sec.code}' must have capacity > 0.")
                total_standing += sec_cap
            else:  # hybrid
                seat_cap = len(sec_seats)
                zone_cap = sum(z.capacity for z in sec_zones) if sec_zones else max(0, sec.capacity - seat_cap)
                sec_cap = seat_cap + zone_cap
                if sec_cap <= 0:
                    errors.append(f"Hybrid section '{sec.code}' must have seats or standing capacity > 0.")
                total_reserved += seat_cap
                total_standing += zone_cap

            section_breakdown.append(
                {
                    "section_id": sec.id,
                    "code": sec.code,
                    "admission_type": sec.admission_type,
                    "validated_capacity": sec_cap,
                    "active_seats": len(sec_seats),
                    "active_zones": len(sec_zones),
                }
            )

        if not sections:
            errors.append("Layout must have at least one active section.")

        # Bounds & geometry metadata validation
        bounds = layout.bounds_json or {}
        width_m = float(bounds.get("width_m", 0) or 0)
        depth_m = float(bounds.get("depth_m", 0) or 0)
        missing_geometry_warnings: List[str] = []
        if width_m <= 0 or depth_m <= 0:
            missing_geometry_warnings.append(
                "Layout bounds_json is missing positive width_m and depth_m."
            )

        out_of_bounds_items: List[Dict[str, Any]] = []
        if width_m > 0 and depth_m > 0:
            half_w = width_m / 2.0
            half_d = depth_m / 2.0

            def _check_point(kind: str, item_id: str, label: str, x: float, z: float) -> None:
                if abs(x) > half_w or abs(z) > half_d:
                    out_of_bounds_items.append(
                        {"kind": kind, "id": item_id, "label": label, "x_m": x, "z_m": z}
                    )

            for s in seats:
                if s.is_active:
                    _check_point("seat", s.id, s.seat_code, s.x_m, s.z_m)
            for sec in sections:
                if sec.is_active:
                    pos = sec.position_json or {}
                    _check_point("section", sec.id, sec.code, float(pos.get("x", 0.0)), float(pos.get("z", 0.0)))
            for z_obj in zones:
                if z_obj.is_active:
                    pos = z_obj.position_json or {}
                    _check_point("zone", z_obj.id, z_obj.name, float(pos.get("x", 0.0)), float(pos.get("z", 0.0)))
            features = await self.repo.list_spatial_features(layout_id)
            for feat in features:
                _check_point("feature", feat.id, feat.name, feat.x_m, feat.z_m)

        if out_of_bounds_items:
            errors.append(f"{len(out_of_bounds_items)} layout object(s) exceed venue bounds.")

        seen_codes: set[str] = set()
        duplicate_seat_codes: List[str] = []
        for s in seats:
            if s.seat_code in seen_codes:
                duplicate_seat_codes.append(s.seat_code)
            seen_codes.add(s.seat_code)
        if duplicate_seat_codes:
            errors.append(f"Duplicate seat codes detected: {', '.join(sorted(set(duplicate_seat_codes)))}")

        return {
            "layout_version_id": layout_id,
            "is_valid": len(errors) == 0 and (total_reserved + total_standing) > 0,
            "errors": errors,
            "reserved_capacity": total_reserved,
            "general_admission_capacity": total_standing,
            "total_capacity": total_reserved + total_standing,
            "sections": section_breakdown,
            "out_of_bounds_items": out_of_bounds_items,
            "missing_geometry_warnings": missing_geometry_warnings,
            "duplicate_seat_codes": sorted(set(duplicate_seat_codes)),
        }

    async def publish_layout(
        self, *, layout_id: str, current_user: UserRecord
    ) -> VenueLayoutVersionRecord:
        await self._require_draft_owner(layout_id, current_user)
        cap_report = await self.calculate_validated_capacity(layout_id)
        if not cap_report["is_valid"]:
            raise HTTPException(
                status_code=400,
                detail="Cannot publish invalid layout: " + "; ".join(cap_report["errors"]),
            )
        return await self.repo.publish_layout(
            layout_id=layout_id, validated_capacity=cap_report["total_capacity"]
        )

    async def get_layout_detail(self, layout_id: str) -> Dict[str, Any]:
        layout = await self.repo.get_layout_version(layout_id)
        if layout is None:
            raise HTTPException(status_code=404, detail="Venue layout version not found.")
        return {
            "layout": layout,
            "assets": await self.repo.list_assets(layout_id),
            "levels": await self.repo.list_levels(layout_id),
            "sections": await self.repo.list_sections(layout_id),
            "zones": await self.repo.list_zones(layout_id),
            "rows": await self.repo.list_rows(layout_id),
            "seats": await self.repo.list_seats(layout_id),
            "spatial_features": await self.repo.list_spatial_features(layout_id),
        }

    async def associate_layout_and_initialize_inventory(
        self,
        *,
        event_id: str,
        layout_id: str,
        current_user: UserRecord,
    ) -> Dict[str, Any]:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        if current_user.role != "admin" and (not ev.organiser_id or ev.organiser_id != current_user.id):
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this event.")

        layout = await self.repo.get_layout_version(layout_id)
        if layout is None:
            raise HTTPException(status_code=404, detail="Venue layout version not found.")
        if layout.status != "PUBLISHED":
            raise HTTPException(status_code=400, detail="Only PUBLISHED layout versions can be associated with an event.")
        if ev.venue_id and ev.venue_id != layout.venue_id:
            raise HTTPException(
                status_code=400,
                detail=f"Layout belongs to venue '{layout.venue_id}', not event venue '{ev.venue_id}'.",
            )

        # Acquire row-level lock on event to make concurrent inventory initialization idempotent
        await self.session.execute(
            text("SELECT id FROM events WHERE id = :eid FOR UPDATE"),
            {"eid": event_id},
        )
        await self.session.execute(
            text("UPDATE events SET venue_layout_version_id = :lid WHERE id = :eid"),
            {"lid": layout_id, "eid": event_id},
        )

        sections = await self.repo.list_sections(layout_id)
        zones = await self.repo.list_zones(layout_id)
        seats = await self.repo.list_seats(layout_id)

        sec_created = 0
        seat_created = 0
        for sec in sections:
            if not sec.is_active:
                continue
            sec_seats = [s for s in seats if s.section_id == sec.id and s.is_active]
            sec_zones = [z for z in zones if z.section_id == sec.id and z.is_active]
            if sec.admission_type == "reserved_seating":
                tot_cap = len(sec_seats)
            elif sec.admission_type == "general_admission":
                tot_cap = sum(z.capacity for z in sec_zones) if sec_zones else sec.capacity
            else:
                tot_cap = len(sec_seats) + (sum(z.capacity for z in sec_zones) if sec_zones else 0)

            res = await self.session.execute(
                text(
                    """
                    INSERT INTO event_inventory_sections (
                        id, event_id, layout_version_id, section_id, admission_type,
                        total_capacity, available_capacity, price_amount
                    )
                    VALUES (:id, :eid, :lid, :sid, :atype, :tot, :tot, :price)
                    ON CONFLICT (event_id, section_id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": f"eis-{uuid.uuid4().hex[:12]}",
                    "eid": event_id,
                    "lid": layout_id,
                    "sid": sec.id,
                    "atype": sec.admission_type,
                    "tot": tot_cap,
                    "price": sec.default_price,
                },
            )
            if res.first() is not None:
                sec_created += 1

            for seat in sec_seats:
                s_res = await self.session.execute(
                    text(
                        """
                        INSERT INTO event_seat_inventory (
                            id, event_id, layout_version_id, section_id, seat_id,
                            status, price_amount
                        )
                        VALUES (:id, :eid, :lid, :sec, :seat, 'available', :price)
                        ON CONFLICT (event_id, seat_id) DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "id": f"esi-{uuid.uuid4().hex[:12]}",
                        "eid": event_id,
                        "lid": layout_id,
                        "sec": sec.id,
                        "seat": seat.id,
                        "price": sec.default_price,
                    },
                )
                if s_res.first() is not None:
                    seat_created += 1

        return await self.get_event_inventory_summary(event_id)

    async def get_event_inventory_summary(
        self,
        event_id: str,
        *,
        current_user: Optional[UserRecord] = None,
    ) -> Dict[str, Any]:
        ev = await self.events_repo.get_by_id(event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        if current_user is not None:
            is_admin = current_user.role == "admin"
            is_organiser = bool(getattr(ev, "organiser_id", None)) and ev.organiser_id == current_user.id
            ev_status = str(getattr(ev, "status", "") or "").lower()
            is_ev_public = ev_status in ("published", "approved", "upcoming", "active")
            if not is_ev_public and not is_admin and not is_organiser:
                raise HTTPException(status_code=404, detail="Event not found.")
            if getattr(ev, "venue_id", None) and not is_admin and not is_organiser:
                venue = await self.venues_repo.get_by_id(ev.venue_id)
                if venue is None or not venue.is_published or venue.status != "published":
                    if not (venue and venue.provider_id and venue.provider_id == current_user.id):
                        raise HTTPException(status_code=404, detail="Event not found.")
        inv_sections = await self.repo.list_event_inventory_sections(event_id)
        inv_seats = await self.repo.list_event_seat_inventory(event_id)
        return {
            "event_id": event_id,
            "sections_count": len(inv_sections),
            "seats_count": len(inv_seats),
            "available_seats": sum(1 for s in inv_seats if s.status == "available"),
            "total_section_capacity": sum(s.total_capacity for s in inv_sections),
            "sections": inv_sections,
        }

    # --- Editor Gap Closures: Draft Component Updates, Deletes, Bulk Seat Gen & Clone ---
    async def update_level(
        self,
        *,
        layout_id: str,
        level_id: str,
        current_user: UserRecord,
        name: Optional[str] = None,
        level_index: Optional[int] = None,
        elevation_m: Optional[float] = None,
    ) -> VenueLevelRecord:
        await self._require_draft_owner(layout_id, current_user)
        if elevation_m is not None:
            _assert_finite(elevation_m, "elevation_m")
        try:
            updated = await self.repo.update_level(
                layout_version_id=layout_id,
                level_id=level_id,
                name=name,
                level_index=level_index,
                elevation_m=elevation_m,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Level not found in layout.")
        return updated

    async def delete_level(self, *, layout_id: str, level_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_level(layout_version_id=layout_id, level_id=level_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Level not found in layout.")
        return {"deleted": True, "id": level_id}

    async def update_section(
        self,
        *,
        layout_id: str,
        section_id: str,
        current_user: UserRecord,
        name: Optional[str] = None,
        code: Optional[str] = None,
        admission_type: Optional[AdmissionMode] = None,
        capacity: Optional[int] = None,
        level_id: Optional[str] = None,
        pricing_tier: Optional[str] = None,
        default_price: Optional[Decimal] = None,
        is_accessible: Optional[bool] = None,
        position_json: Optional[Dict[str, Any]] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        display_order: Optional[int] = None,
        is_active: Optional[bool] = None,
    ) -> VenueSectionRecord:
        await self._require_draft_owner(layout_id, current_user)
        if capacity is not None and capacity < 0:
            raise HTTPException(status_code=400, detail="Section capacity must be >= 0.")
        if default_price is not None and default_price < Decimal("0.00"):
            raise HTTPException(status_code=400, detail="Default price must be >= 0.00.")
        if dimensions_json:
            _assert_positive_dimensions(dimensions_json)
        if position_json:
            for k in ("x", "y", "z", "rotation_deg"):
                if k in position_json:
                    _assert_finite(float(position_json[k]), k)
        try:
            updated = await self.repo.update_section(
                layout_version_id=layout_id,
                section_id=section_id,
                name=name,
                code=code,
                admission_type=admission_type,
                capacity=capacity,
                level_id=level_id,
                pricing_tier=pricing_tier,
                default_price=default_price,
                is_accessible=is_accessible,
                position_json=position_json,
                dimensions_json=dimensions_json,
                display_order=display_order,
                is_active=is_active,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Section not found in layout.")
        return updated

    async def delete_section(self, *, layout_id: str, section_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_section(layout_version_id=layout_id, section_id=section_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Section not found in layout.")
        return {"deleted": True, "id": section_id}

    async def update_zone(
        self,
        *,
        layout_id: str,
        zone_id: str,
        current_user: UserRecord,
        name: Optional[str] = None,
        zone_type: Optional[str] = None,
        capacity: Optional[int] = None,
        area_sqm: Optional[float] = None,
        position_json: Optional[Dict[str, Any]] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        is_accessible: Optional[bool] = None,
        is_active: Optional[bool] = None,
    ) -> VenueZoneRecord:
        await self._require_draft_owner(layout_id, current_user)
        existing_zones = await self.repo.list_zones(layout_id)
        current_zone = next((z for z in existing_zones if z.id == zone_id), None)
        if current_zone is None:
            raise HTTPException(status_code=404, detail="Zone not found in layout.")
        eff_cap = capacity if capacity is not None else current_zone.capacity
        eff_area = area_sqm if area_sqm is not None else current_zone.area_sqm
        if eff_cap < 0:
            raise HTTPException(status_code=400, detail="Zone capacity must be >= 0.")
        if eff_area <= 0:
            raise HTTPException(status_code=400, detail="Zone area_sqm must be > 0.")
        if eff_cap / eff_area > MAX_STANDING_DENSITY_PER_SQM:
            raise HTTPException(
                status_code=400,
                detail=f"Standing zone density ({eff_cap / eff_area:.2f}/sqm) exceeds safety limit ({MAX_STANDING_DENSITY_PER_SQM}/sqm).",
            )
        if dimensions_json:
            _assert_positive_dimensions(dimensions_json)
        if position_json:
            for k in ("x", "y", "z", "rotation_deg"):
                if k in position_json:
                    _assert_finite(float(position_json[k]), k)
        updated = await self.repo.update_zone(
            layout_version_id=layout_id,
            zone_id=zone_id,
            name=name,
            zone_type=zone_type,
            capacity=capacity,
            area_sqm=area_sqm,
            position_json=position_json,
            dimensions_json=dimensions_json,
            is_accessible=is_accessible,
            is_active=is_active,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Zone not found in layout.")
        return updated

    async def delete_zone(self, *, layout_id: str, zone_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_zone(layout_version_id=layout_id, zone_id=zone_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Zone not found in layout.")
        return {"deleted": True, "id": zone_id}

    async def update_row(
        self,
        *,
        layout_id: str,
        row_id: str,
        current_user: UserRecord,
        row_label: Optional[str] = None,
        row_order: Optional[int] = None,
        elevation_m: Optional[float] = None,
    ) -> VenueSeatingRowRecord:
        await self._require_draft_owner(layout_id, current_user)
        if elevation_m is not None:
            _assert_finite(elevation_m, "elevation_m")
        try:
            updated = await self.repo.update_row(
                layout_version_id=layout_id,
                row_id=row_id,
                row_label=row_label,
                row_order=row_order,
                elevation_m=elevation_m,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Row not found in layout.")
        return updated

    async def delete_row(self, *, layout_id: str, row_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_row(layout_version_id=layout_id, row_id=row_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Row not found in layout.")
        return {"deleted": True, "id": row_id}

    async def update_seat(
        self,
        *,
        layout_id: str,
        seat_id: str,
        current_user: UserRecord,
        seat_label: Optional[str] = None,
        seat_code: Optional[str] = None,
        x_m: Optional[float] = None,
        y_m: Optional[float] = None,
        z_m: Optional[float] = None,
        yaw_deg: Optional[float] = None,
        pitch_deg: Optional[float] = None,
        is_accessible: Optional[bool] = None,
        restricted_view: Optional[bool] = None,
        obstruction_note: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> VenueSeatRecord:
        await self._require_draft_owner(layout_id, current_user)
        for val, fname in ((x_m, "x_m"), (y_m, "y_m"), (z_m, "z_m"), (yaw_deg, "yaw_deg"), (pitch_deg, "pitch_deg")):
            if val is not None:
                _assert_finite(val, fname)
        try:
            updated = await self.repo.update_seat(
                layout_version_id=layout_id,
                seat_id=seat_id,
                seat_label=seat_label,
                seat_code=seat_code,
                x_m=x_m,
                y_m=y_m,
                z_m=z_m,
                yaw_deg=yaw_deg,
                pitch_deg=pitch_deg,
                is_accessible=is_accessible,
                restricted_view=restricted_view,
                obstruction_note=obstruction_note,
                is_active=is_active,
            )
        except DuplicateEntityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Seat not found in layout.")
        return updated

    async def delete_seat(self, *, layout_id: str, seat_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_seat(layout_version_id=layout_id, seat_id=seat_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Seat not found in layout.")
        return {"deleted": True, "id": seat_id}

    async def update_spatial_feature(
        self,
        *,
        layout_id: str,
        feature_id: str,
        current_user: UserRecord,
        feature_type: Optional[str] = None,
        name: Optional[str] = None,
        x_m: Optional[float] = None,
        y_m: Optional[float] = None,
        z_m: Optional[float] = None,
        level_id: Optional[str] = None,
        dimensions_json: Optional[Dict[str, Any]] = None,
        metadata_json: Optional[Dict[str, Any]] = None,
    ) -> VenueSpatialFeatureRecord:
        await self._require_draft_owner(layout_id, current_user)
        for val, fname in ((x_m, "x_m"), (y_m, "y_m"), (z_m, "z_m")):
            if val is not None:
                _assert_finite(val, fname)
        if dimensions_json:
            _assert_positive_dimensions(dimensions_json)
        updated = await self.repo.update_spatial_feature(
            layout_version_id=layout_id,
            feature_id=feature_id,
            feature_type=feature_type,
            name=name,
            x_m=x_m,
            y_m=y_m,
            z_m=z_m,
            level_id=level_id,
            dimensions_json=dimensions_json,
            metadata_json=metadata_json,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Spatial feature not found in layout.")
        return updated

    async def delete_spatial_feature(self, *, layout_id: str, feature_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        ok = await self.repo.delete_spatial_feature(layout_version_id=layout_id, feature_id=feature_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Spatial feature not found in layout.")
        return {"deleted": True, "id": feature_id}

    async def generate_seating_row_and_seats(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        section_id: str,
        row_label: str,
        row_order: int = 0,
        elevation_m: float = 0.0,
        seat_count: int = 10,
        starting_seat_number: int = 1,
        seat_spacing_m: float = 0.6,
        origin_x_m: float = 0.0,
        origin_z_m: float = 4.0,
        orientation_deg: float = 0.0,
        is_accessible: bool = False,
    ) -> Dict[str, Any]:
        await self._require_draft_owner(layout_id, current_user)
        if seat_count <= 0 or seat_count > 200:
            raise HTTPException(status_code=400, detail="seat_count must be between 1 and 200.")
        if seat_spacing_m <= 0:
            raise HTTPException(status_code=400, detail="seat_spacing_m must be > 0.")
        for val, fname in (
            (elevation_m, "elevation_m"),
            (origin_x_m, "origin_x_m"),
            (origin_z_m, "origin_z_m"),
            (orientation_deg, "orientation_deg"),
        ):
            _assert_finite(val, fname)

        sections = await self.repo.list_sections(layout_id)
        sec = next((s for s in sections if s.id == section_id), None)
        if sec is None:
            raise HTTPException(status_code=404, detail="Section not found in layout.")

        existing_rows = await self.repo.list_rows(layout_id)
        row_obj = next(
            (r for r in existing_rows if r.section_id == section_id and r.row_label == row_label),
            None,
        )
        if row_obj is None:
            try:
                row_obj = await self.repo.add_row(
                    layout_version_id=layout_id,
                    section_id=section_id,
                    row_label=row_label,
                    row_order=row_order,
                    elevation_m=elevation_m,
                )
            except DuplicateEntityError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        rad = math.radians(orientation_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        created_seats: List[VenueSeatRecord] = []
        for idx in range(seat_count):
            seat_num = starting_seat_number + idx
            seat_label = str(seat_num)
            seat_code = f"{sec.code}-{row_label}-{seat_label}"
            offset = (idx - (seat_count - 1) / 2.0) * seat_spacing_m
            sx = round(origin_x_m + offset * cos_a, 4)
            sz = round(origin_z_m + offset * sin_a, 4)
            try:
                seat = await self.repo.add_seat(
                    layout_version_id=layout_id,
                    section_id=section_id,
                    row_id=row_obj.id,
                    seat_label=seat_label,
                    seat_code=seat_code,
                    x_m=sx,
                    y_m=elevation_m,
                    z_m=sz,
                    yaw_deg=orientation_deg,
                    is_accessible=is_accessible,
                )
                created_seats.append(seat)
            except DuplicateEntityError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {"row": row_obj, "seats": created_seats}

    async def clone_layout_to_draft(
        self,
        *,
        layout_id: str,
        current_user: UserRecord,
        name: Optional[str] = None,
    ) -> VenueLayoutVersionRecord:
        source = await self.repo.get_layout_version(layout_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Venue layout version not found.")
        await self._require_venue_owner(source.venue_id, current_user)

        draft = await self.repo.create_layout_version(
            venue_id=source.venue_id,
            owner_id=current_user.id,
            name=name or f"{source.name} (Draft)",
            admission_mode=source.admission_mode,
            calibration_status=source.calibration_status,
            origin_json=source.origin_json,
            transform_json=source.transform_json,
            bounds_json=source.bounds_json,
        )

        level_map: Dict[str, str] = {}
        for lvl in await self.repo.list_levels(layout_id):
            new_lvl = await self.repo.add_level(
                layout_version_id=draft.id,
                name=lvl.name,
                level_index=lvl.level_index,
                elevation_m=lvl.elevation_m,
                bounds_json=lvl.bounds_json,
            )
            level_map[lvl.id] = new_lvl.id

        sec_map: Dict[str, str] = {}
        for sec in await self.repo.list_sections(layout_id):
            new_sec = await self.repo.add_section(
                layout_version_id=draft.id,
                name=sec.name,
                code=sec.code,
                admission_type=sec.admission_type,
                capacity=sec.capacity,
                level_id=level_map.get(sec.level_id) if sec.level_id else None,
                pricing_tier=sec.pricing_tier,
                default_price=sec.default_price,
                is_accessible=sec.is_accessible,
                position_json=sec.position_json,
                dimensions_json=sec.dimensions_json,
                display_order=sec.display_order,
            )
            sec_map[sec.id] = new_sec.id

        for z_obj in await self.repo.list_zones(layout_id):
            await self.repo.add_zone(
                layout_version_id=draft.id,
                section_id=sec_map[z_obj.section_id],
                name=z_obj.name,
                zone_type=z_obj.zone_type,
                capacity=z_obj.capacity,
                area_sqm=z_obj.area_sqm,
                position_json=z_obj.position_json,
                dimensions_json=z_obj.dimensions_json,
                is_accessible=z_obj.is_accessible,
            )

        row_map: Dict[str, str] = {}
        for r_obj in await self.repo.list_rows(layout_id):
            new_row = await self.repo.add_row(
                layout_version_id=draft.id,
                section_id=sec_map[r_obj.section_id],
                row_label=r_obj.row_label,
                row_order=r_obj.row_order,
                elevation_m=r_obj.elevation_m,
            )
            row_map[r_obj.id] = new_row.id

        for s_obj in await self.repo.list_seats(layout_id):
            await self.repo.add_seat(
                layout_version_id=draft.id,
                section_id=sec_map[s_obj.section_id],
                row_id=row_map[s_obj.row_id],
                seat_label=s_obj.seat_label,
                seat_code=s_obj.seat_code,
                x_m=s_obj.x_m,
                y_m=s_obj.y_m,
                z_m=s_obj.z_m,
                yaw_deg=s_obj.yaw_deg,
                pitch_deg=s_obj.pitch_deg,
                is_accessible=s_obj.is_accessible,
                restricted_view=s_obj.restricted_view,
                obstruction_note=s_obj.obstruction_note,
            )

        for feat in await self.repo.list_spatial_features(layout_id):
            await self.repo.add_spatial_feature(
                layout_version_id=draft.id,
                feature_type=feat.feature_type,
                name=feat.name,
                x_m=feat.x_m,
                y_m=feat.y_m,
                z_m=feat.z_m,
                level_id=level_map.get(feat.level_id) if feat.level_id else None,
                dimensions_json=feat.dimensions_json,
                metadata_json=feat.metadata_json,
            )

        return draft
