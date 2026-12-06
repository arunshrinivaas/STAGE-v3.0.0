"""PostgreSQL repository for STAGE VenueView Digital Twin Foundation (Task 22A)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import DuplicateEntityError, RepositoryIntegrityError, RepositoryQueryError

LayoutStatus = Literal["DRAFT", "PUBLISHED", "ARCHIVED"]
AdmissionMode = Literal["reserved_seating", "general_admission", "hybrid"]
SeatInventoryStatus = Literal["available", "held", "reserved", "blocked"]


def _coerce_dict(v: Any) -> dict[str, Any]:
    if v is None:
        return {}
    if isinstance(v, str):
        return json.loads(v) if v.strip() else {}
    return v if isinstance(v, dict) else {}


class VenueLayoutVersionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    owner_id: str | None = None
    version_number: int
    name: str
    admission_mode: AdmissionMode = "reserved_seating"
    status: LayoutStatus = "DRAFT"
    coordinate_system: str = "right_handed_y_up"
    unit: str = "meters"
    calibration_status: str = "architectural_plan"
    origin_json: dict[str, Any] = Field(default_factory=dict)
    transform_json: dict[str, Any] = Field(default_factory=dict)
    bounds_json: dict[str, Any] = Field(default_factory=dict)
    validated_capacity: int = 0
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("origin_json", "transform_json", "bounds_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueGeometryAssetRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    asset_type: str
    storage_uri: str
    format: str
    size_bytes: int
    checksum_sha256: str
    asset_version: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueLevelRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    name: str
    level_index: int
    elevation_m: float = 0.0
    bounds_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("bounds_json", mode="before")
    @classmethod
    def _v_bounds(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueSectionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    level_id: str | None = None
    name: str
    code: str
    admission_type: AdmissionMode
    capacity: int = 0
    pricing_tier: str | None = None
    default_price: Decimal = Decimal("0.00")
    is_accessible: bool = False
    position_json: dict[str, Any] = Field(default_factory=dict)
    dimensions_json: dict[str, Any] = Field(default_factory=dict)
    display_order: int = 0
    is_active: bool = True
    created_at: datetime
    updated_at: datetime

    @field_validator("position_json", "dimensions_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueZoneRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    section_id: str
    name: str
    zone_type: str = "standing"
    capacity: int = 0
    area_sqm: float = 1.0
    position_json: dict[str, Any] = Field(default_factory=dict)
    dimensions_json: dict[str, Any] = Field(default_factory=dict)
    is_accessible: bool = False
    is_active: bool = True
    created_at: datetime

    @field_validator("position_json", "dimensions_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueSeatingRowRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    section_id: str
    row_label: str
    row_order: int = 0
    elevation_m: float = 0.0
    created_at: datetime


class VenueSeatRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    section_id: str
    row_id: str
    seat_label: str
    seat_code: str
    x_m: float
    y_m: float
    z_m: float
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    is_accessible: bool = False
    restricted_view: bool = False
    obstruction_note: str | None = None
    is_active: bool = True
    created_at: datetime


class VenueSpatialFeatureRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    level_id: str | None = None
    feature_type: str
    name: str
    x_m: float
    y_m: float
    z_m: float
    dimensions_json: dict[str, Any] = Field(default_factory=dict)
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("dimensions_json", "metadata_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueSightlineRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    layout_version_id: str
    seat_id: str | None = None
    section_id: str | None = None
    eye_height_m: float = 1.15
    stage_focal_distance_m: float
    visibility_score: float
    obstruction_level: str = "none"
    notes: str | None = None
    created_at: datetime


class EventInventorySectionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    layout_version_id: str
    section_id: str
    admission_type: str
    total_capacity: int
    available_capacity: int
    held_capacity: int = 0
    reserved_capacity: int = 0
    price_amount: Decimal = Decimal("0.00")
    status: str = "active"
    created_at: datetime
    updated_at: datetime


class EventSeatInventoryRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    layout_version_id: str
    section_id: str
    seat_id: str
    status: SeatInventoryStatus = "available"
    price_amount: Decimal = Decimal("0.00")
    hold_id: str | None = None
    hold_expires_at: datetime | None = None
    booking_id: str | None = None
    created_at: datetime
    updated_at: datetime


class VenueViewRepository(BaseAsyncRepository):
    """Asynchronous PostgreSQL repository for VenueView geometry, seating, and event inventory."""

    async def next_version_number(self, venue_id: str) -> int:
        row = await self._fetch_one_mapping(
            text(
                "SELECT COALESCE(MAX(version_number), 0) + 1 AS next_ver "
                "FROM venue_layout_versions WHERE venue_id = :vid"
            ),
            {"vid": venue_id},
            operation="venueview.next_version_number",
        )
        return int(row["next_ver"]) if row else 1

    async def create_layout_version(
        self,
        *,
        venue_id: str,
        owner_id: str | None,
        name: str,
        admission_mode: AdmissionMode = "reserved_seating",
        calibration_status: str = "architectural_plan",
        origin_json: dict[str, Any] | None = None,
        transform_json: dict[str, Any] | None = None,
        bounds_json: dict[str, Any] | None = None,
    ) -> VenueLayoutVersionRecord:
        ver = await self.next_version_number(venue_id)
        lid = f"vlay-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_layout_versions (
                    id, venue_id, owner_id, version_number, name, admission_mode,
                    status, coordinate_system, unit, calibration_status,
                    origin_json, transform_json, bounds_json
                )
                VALUES (
                    :id, :vid, :oid, :ver, :name, :mode,
                    'DRAFT', 'right_handed_y_up', 'meters', :cal,
                    CAST(:origin AS jsonb), CAST(:transform AS jsonb), CAST(:bounds AS jsonb)
                )
                RETURNING *
                """
            ),
            {
                "id": lid,
                "vid": venue_id,
                "oid": owner_id,
                "ver": ver,
                "name": name,
                "mode": admission_mode,
                "cal": calibration_status,
                "origin": json.dumps(origin_json or {"x": 0.0, "y": 0.0, "z": 0.0}),
                "transform": json.dumps(transform_json or {"scale": 1.0, "yaw_deg": 0.0}),
                "bounds": json.dumps(bounds_json or {}),
            },
            operation="venueview.create_layout_version",
        )
        return VenueLayoutVersionRecord.model_validate(row)

    async def get_layout_version(self, layout_id: str) -> VenueLayoutVersionRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM venue_layout_versions WHERE id = :lid LIMIT 1"),
            {"lid": layout_id},
            operation="venueview.get_layout_version",
        )
        return VenueLayoutVersionRecord.model_validate(row) if row is not None else None

    async def list_layout_versions(self, venue_id: str) -> list[VenueLayoutVersionRecord]:
        rows = await self._fetch_all_mappings(
            text(
                "SELECT * FROM venue_layout_versions WHERE venue_id = :vid "
                "ORDER BY version_number DESC"
            ),
            {"vid": venue_id},
            operation="venueview.list_layout_versions",
        )
        return [VenueLayoutVersionRecord.model_validate(r) for r in rows]

    async def get_latest_published_layout(self, venue_id: str) -> VenueLayoutVersionRecord | None:
        row = await self._fetch_one_mapping(
            text(
                "SELECT * FROM venue_layout_versions "
                "WHERE venue_id = :vid AND status = 'PUBLISHED' "
                "ORDER BY version_number DESC LIMIT 1"
            ),
            {"vid": venue_id},
            operation="venueview.get_latest_published_layout",
        )
        return VenueLayoutVersionRecord.model_validate(row) if row is not None else None

    async def update_draft_layout(
        self,
        *,
        layout_id: str,
        name: str | None = None,
        admission_mode: AdmissionMode | None = None,
        calibration_status: str | None = None,
        bounds_json: dict[str, Any] | None = None,
    ) -> VenueLayoutVersionRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_layout_versions
                SET name = COALESCE(CAST(:name AS text), name),
                    admission_mode = COALESCE(CAST(:mode AS text), admission_mode),
                    calibration_status = COALESCE(CAST(:cal AS text), calibration_status),
                    bounds_json = COALESCE(CAST(:bounds AS jsonb), bounds_json),
                    updated_at = NOW()
                WHERE id = :lid AND status = 'DRAFT'
                RETURNING *
                """
            ),
            {
                "lid": layout_id,
                "name": name,
                "mode": admission_mode,
                "cal": calibration_status,
                "bounds": json.dumps(bounds_json) if bounds_json is not None else None,
            },
            operation="venueview.update_draft_layout",
        )
        if row is None:
            raise ValueError("Layout not found or not in DRAFT status.")
        return VenueLayoutVersionRecord.model_validate(row)

    async def publish_layout(
        self, *, layout_id: str, validated_capacity: int
    ) -> VenueLayoutVersionRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_layout_versions
                SET status = 'PUBLISHED',
                    validated_capacity = :cap,
                    published_at = NOW(),
                    updated_at = NOW()
                WHERE id = :lid AND status = 'DRAFT'
                RETURNING *
                """
            ),
            {"lid": layout_id, "cap": validated_capacity},
            operation="venueview.publish_layout",
        )
        if row is None:
            raise ValueError("Layout not found or already published.")
        return VenueLayoutVersionRecord.model_validate(row)

    # --- Geometry Entities ---
    async def register_asset(
        self,
        *,
        layout_version_id: str,
        asset_type: str,
        storage_uri: str,
        format_name: str,
        size_bytes: int,
        checksum_sha256: str,
        asset_version: str = "1.0.0",
        metadata_json: dict[str, Any] | None = None,
    ) -> VenueGeometryAssetRecord:
        aid = f"vast-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_geometry_assets (
                    id, layout_version_id, asset_type, storage_uri, format,
                    size_bytes, checksum_sha256, asset_version, metadata_json
                )
                VALUES (
                    :id, :lid, :atype, :uri, :fmt, :sz, :sha, :aver, CAST(:meta AS jsonb)
                )
                RETURNING *
                """
            ),
            {
                "id": aid,
                "lid": layout_version_id,
                "atype": asset_type,
                "uri": storage_uri,
                "fmt": format_name,
                "sz": size_bytes,
                "sha": checksum_sha256,
                "aver": asset_version,
                "meta": json.dumps(metadata_json or {}),
            },
            operation="venueview.register_asset",
        )
        return VenueGeometryAssetRecord.model_validate(row)

    async def list_assets(self, layout_version_id: str) -> list[VenueGeometryAssetRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_geometry_assets WHERE layout_version_id = :lid ORDER BY created_at ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_assets",
        )
        return [VenueGeometryAssetRecord.model_validate(r) for r in rows]

    async def add_level(
        self,
        *,
        layout_version_id: str,
        name: str,
        level_index: int,
        elevation_m: float = 0.0,
        bounds_json: dict[str, Any] | None = None,
    ) -> VenueLevelRecord:
        lvl_id = f"vlvl-{uuid.uuid4().hex[:12]}"
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    INSERT INTO venue_levels (id, layout_version_id, name, level_index, elevation_m, bounds_json)
                    VALUES (:id, :lid, :name, :idx, :elev, CAST(:bounds AS jsonb))
                    RETURNING *
                    """
                ),
                {
                    "id": lvl_id,
                    "lid": layout_version_id,
                    "name": name,
                    "idx": level_index,
                    "elev": elevation_m,
                    "bounds": json.dumps(bounds_json or {}),
                },
                operation="venueview.add_level",
            )
            return VenueLevelRecord.model_validate(row)
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueLevel", f"level_index={level_index}") from exc

    async def list_levels(self, layout_version_id: str) -> list[VenueLevelRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_levels WHERE layout_version_id = :lid ORDER BY level_index ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_levels",
        )
        return [VenueLevelRecord.model_validate(r) for r in rows]

    async def add_section(
        self,
        *,
        layout_version_id: str,
        name: str,
        code: str,
        admission_type: AdmissionMode,
        capacity: int = 0,
        level_id: str | None = None,
        pricing_tier: str | None = None,
        default_price: Decimal = Decimal("0.00"),
        is_accessible: bool = False,
        position_json: dict[str, Any] | None = None,
        dimensions_json: dict[str, Any] | None = None,
        display_order: int = 0,
    ) -> VenueSectionRecord:
        sid = f"vsec-{uuid.uuid4().hex[:12]}"
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    INSERT INTO venue_sections (
                        id, layout_version_id, level_id, name, code, admission_type,
                        capacity, pricing_tier, default_price, is_accessible,
                        position_json, dimensions_json, display_order
                    )
                    VALUES (
                        :id, :lid, :lvl, :name, :code, :atype,
                        :cap, :tier, :price, :acc,
                        CAST(:pos AS jsonb), CAST(:dim AS jsonb), :ord
                    )
                    RETURNING *
                    """
                ),
                {
                    "id": sid,
                    "lid": layout_version_id,
                    "lvl": level_id,
                    "name": name,
                    "code": code,
                    "atype": admission_type,
                    "cap": capacity,
                    "tier": pricing_tier,
                    "price": default_price,
                    "acc": is_accessible,
                    "pos": json.dumps(position_json or {"x": 0.0, "y": 0.0, "z": 0.0}),
                    "dim": json.dumps(dimensions_json or {"width_m": 10.0, "depth_m": 10.0, "height_m": 3.0}),
                    "ord": display_order,
                },
                operation="venueview.add_section",
            )
            return VenueSectionRecord.model_validate(row)
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSection", f"code={code}") from exc

    async def list_sections(self, layout_version_id: str) -> list[VenueSectionRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_sections WHERE layout_version_id = :lid ORDER BY display_order ASC, code ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_sections",
        )
        return [VenueSectionRecord.model_validate(r) for r in rows]

    async def add_zone(
        self,
        *,
        layout_version_id: str,
        section_id: str,
        name: str,
        zone_type: str = "standing",
        capacity: int = 0,
        area_sqm: float = 10.0,
        position_json: dict[str, Any] | None = None,
        dimensions_json: dict[str, Any] | None = None,
        is_accessible: bool = False,
    ) -> VenueZoneRecord:
        zid = f"vzon-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_zones (
                    id, layout_version_id, section_id, name, zone_type, capacity,
                    area_sqm, position_json, dimensions_json, is_accessible
                )
                VALUES (
                    :id, :lid, :sid, :name, :ztype, :cap,
                    :area, CAST(:pos AS jsonb), CAST(:dim AS jsonb), :acc
                )
                RETURNING *
                """
            ),
            {
                "id": zid,
                "lid": layout_version_id,
                "sid": section_id,
                "name": name,
                "ztype": zone_type,
                "cap": capacity,
                "area": area_sqm,
                "pos": json.dumps(position_json or {"x": 0.0, "y": 0.0, "z": 0.0}),
                "dim": json.dumps(dimensions_json or {"width_m": 5.0, "depth_m": 2.0}),
                "acc": is_accessible,
            },
            operation="venueview.add_zone",
        )
        return VenueZoneRecord.model_validate(row)

    async def list_zones(self, layout_version_id: str) -> list[VenueZoneRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_zones WHERE layout_version_id = :lid ORDER BY created_at ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_zones",
        )
        return [VenueZoneRecord.model_validate(r) for r in rows]

    async def add_row(
        self,
        *,
        layout_version_id: str,
        section_id: str,
        row_label: str,
        row_order: int = 0,
        elevation_m: float = 0.0,
    ) -> VenueSeatingRowRecord:
        rid = f"vrow-{uuid.uuid4().hex[:12]}"
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    INSERT INTO venue_seating_rows (id, layout_version_id, section_id, row_label, row_order, elevation_m)
                    VALUES (:id, :lid, :sid, :label, :ord, :elev)
                    RETURNING *
                    """
                ),
                {
                    "id": rid,
                    "lid": layout_version_id,
                    "sid": section_id,
                    "label": row_label,
                    "ord": row_order,
                    "elev": elevation_m,
                },
                operation="venueview.add_row",
            )
            return VenueSeatingRowRecord.model_validate(row)
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSeatingRow", f"row_label={row_label}") from exc

    async def list_rows(self, layout_version_id: str) -> list[VenueSeatingRowRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_seating_rows WHERE layout_version_id = :lid ORDER BY row_order ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_rows",
        )
        return [VenueSeatingRowRecord.model_validate(r) for r in rows]

    async def add_seat(
        self,
        *,
        layout_version_id: str,
        section_id: str,
        row_id: str,
        seat_label: str,
        seat_code: str,
        x_m: float,
        y_m: float,
        z_m: float,
        yaw_deg: float = 0.0,
        pitch_deg: float = 0.0,
        is_accessible: bool = False,
        restricted_view: bool = False,
        obstruction_note: str | None = None,
    ) -> VenueSeatRecord:
        sid = f"vseat-{uuid.uuid4().hex[:12]}"
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    INSERT INTO venue_seats (
                        id, layout_version_id, section_id, row_id, seat_label, seat_code,
                        x_m, y_m, z_m, yaw_deg, pitch_deg, is_accessible, restricted_view, obstruction_note
                    )
                    VALUES (
                        :id, :lid, :sec, :row, :slabel, :scode,
                        :x, :y, :z, :yaw, :pitch, :acc, :rview, :note
                    )
                    RETURNING *
                    """
                ),
                {
                    "id": sid,
                    "lid": layout_version_id,
                    "sec": section_id,
                    "row": row_id,
                    "slabel": seat_label,
                    "scode": seat_code,
                    "x": x_m,
                    "y": y_m,
                    "z": z_m,
                    "yaw": yaw_deg,
                    "pitch": pitch_deg,
                    "acc": is_accessible,
                    "rview": restricted_view,
                    "note": obstruction_note,
                },
                operation="venueview.add_seat",
            )
            return VenueSeatRecord.model_validate(row)
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSeat", f"seat_code={seat_code}") from exc

    async def list_seats(self, layout_version_id: str) -> list[VenueSeatRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_seats WHERE layout_version_id = :lid ORDER BY seat_code ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_seats",
        )
        return [VenueSeatRecord.model_validate(r) for r in rows]

    async def add_spatial_feature(
        self,
        *,
        layout_version_id: str,
        feature_type: str,
        name: str,
        x_m: float,
        y_m: float,
        z_m: float,
        level_id: str | None = None,
        dimensions_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> VenueSpatialFeatureRecord:
        fid = f"vfeat-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_spatial_features (
                    id, layout_version_id, level_id, feature_type, name,
                    x_m, y_m, z_m, dimensions_json, metadata_json
                )
                VALUES (
                    :id, :lid, :lvl, :ftype, :name,
                    :x, :y, :z, CAST(:dim AS jsonb), CAST(:meta AS jsonb)
                )
                RETURNING *
                """
            ),
            {
                "id": fid,
                "lid": layout_version_id,
                "lvl": level_id,
                "ftype": feature_type,
                "name": name,
                "x": x_m,
                "y": y_m,
                "z": z_m,
                "dim": json.dumps(dimensions_json or {}),
                "meta": json.dumps(metadata_json or {}),
            },
            operation="venueview.add_spatial_feature",
        )
        return VenueSpatialFeatureRecord.model_validate(row)

    async def list_spatial_features(self, layout_version_id: str) -> list[VenueSpatialFeatureRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_spatial_features WHERE layout_version_id = :lid ORDER BY created_at ASC"),
            {"lid": layout_version_id},
            operation="venueview.list_spatial_features",
        )
        return [VenueSpatialFeatureRecord.model_validate(r) for r in rows]

    async def add_sightline(
        self,
        *,
        layout_version_id: str,
        stage_focal_distance_m: float,
        visibility_score: float,
        seat_id: str | None = None,
        section_id: str | None = None,
        eye_height_m: float = 1.15,
        obstruction_level: str = "none",
        notes: str | None = None,
    ) -> VenueSightlineRecord:
        slid = f"vsig-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_sightline_metadata (
                    id, layout_version_id, seat_id, section_id, eye_height_m,
                    stage_focal_distance_m, visibility_score, obstruction_level, notes
                )
                VALUES (
                    :id, :lid, :seat, :sec, :eye, :dist, :score, :obs, :notes
                )
                RETURNING *
                """
            ),
            {
                "id": slid,
                "lid": layout_version_id,
                "seat": seat_id,
                "sec": section_id,
                "eye": eye_height_m,
                "dist": stage_focal_distance_m,
                "score": visibility_score,
                "obs": obstruction_level,
                "notes": notes,
            },
            operation="venueview.add_sightline",
        )
        return VenueSightlineRecord.model_validate(row)

    async def list_sightlines(self, layout_version_id: str) -> list[VenueSightlineRecord]:
        rows = await self._fetch_all_mappings(
            text(
                """
                SELECT * FROM venue_sightline_metadata
                WHERE layout_version_id = :lid
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"lid": layout_version_id},
            operation="venueview.list_sightlines",
        )
        return [VenueSightlineRecord.model_validate(r) for r in rows]

    # --- Event Inventory ---
    async def list_event_inventory_sections(self, event_id: str) -> list[EventInventorySectionRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM event_inventory_sections WHERE event_id = :eid ORDER BY section_id ASC"),
            {"eid": event_id},
            operation="venueview.list_event_inventory_sections",
        )
        return [EventInventorySectionRecord.model_validate(r) for r in rows]

    # --- Draft Component Update & Delete Operations ---
    async def update_level(
        self,
        *,
        layout_version_id: str,
        level_id: str,
        name: str | None = None,
        level_index: int | None = None,
        elevation_m: float | None = None,
    ) -> VenueLevelRecord | None:
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    UPDATE venue_levels
                    SET name = COALESCE(:name, name),
                        level_index = COALESCE(:idx, level_index),
                        elevation_m = COALESCE(:elev, elevation_m)
                    WHERE id = :id AND layout_version_id = :lid
                    RETURNING *
                    """
                ),
                {"id": level_id, "lid": layout_version_id, "name": name, "idx": level_index, "elev": elevation_m},
                operation="venueview.update_level",
            )
            return VenueLevelRecord.model_validate(row) if row else None
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueLevel", f"level_index={level_index}") from exc

    async def delete_level(self, *, layout_version_id: str, level_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_levels WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": level_id, "lid": layout_version_id},
            operation="venueview.delete_level",
        )
        return row is not None

    async def update_section(
        self,
        *,
        layout_version_id: str,
        section_id: str,
        name: str | None = None,
        code: str | None = None,
        admission_type: AdmissionMode | None = None,
        capacity: int | None = None,
        level_id: str | None = None,
        pricing_tier: str | None = None,
        default_price: Decimal | None = None,
        is_accessible: bool | None = None,
        position_json: dict[str, Any] | None = None,
        dimensions_json: dict[str, Any] | None = None,
        display_order: int | None = None,
        is_active: bool | None = None,
    ) -> VenueSectionRecord | None:
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    UPDATE venue_sections
                    SET name = COALESCE(:name, name),
                        code = COALESCE(:code, code),
                        admission_type = COALESCE(:atype, admission_type),
                        capacity = COALESCE(:cap, capacity),
                        level_id = COALESCE(:lvl, level_id),
                        pricing_tier = COALESCE(:tier, pricing_tier),
                        default_price = COALESCE(:price, default_price),
                        is_accessible = COALESCE(:acc, is_accessible),
                        position_json = COALESCE(CAST(:pos AS jsonb), position_json),
                        dimensions_json = COALESCE(CAST(:dim AS jsonb), dimensions_json),
                        display_order = COALESCE(:ord, display_order),
                        is_active = COALESCE(:active, is_active),
                        updated_at = now()
                    WHERE id = :id AND layout_version_id = :lid
                    RETURNING *
                    """
                ),
                {
                    "id": section_id,
                    "lid": layout_version_id,
                    "name": name,
                    "code": code,
                    "atype": admission_type,
                    "cap": capacity,
                    "lvl": level_id,
                    "tier": pricing_tier,
                    "price": default_price,
                    "acc": is_accessible,
                    "pos": json.dumps(position_json) if position_json is not None else None,
                    "dim": json.dumps(dimensions_json) if dimensions_json is not None else None,
                    "ord": display_order,
                    "active": is_active,
                },
                operation="venueview.update_section",
            )
            return VenueSectionRecord.model_validate(row) if row else None
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSection", f"code={code}") from exc

    async def delete_section(self, *, layout_version_id: str, section_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_sections WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": section_id, "lid": layout_version_id},
            operation="venueview.delete_section",
        )
        return row is not None

    async def update_zone(
        self,
        *,
        layout_version_id: str,
        zone_id: str,
        name: str | None = None,
        zone_type: str | None = None,
        capacity: int | None = None,
        area_sqm: float | None = None,
        position_json: dict[str, Any] | None = None,
        dimensions_json: dict[str, Any] | None = None,
        is_accessible: bool | None = None,
        is_active: bool | None = None,
    ) -> VenueZoneRecord | None:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_zones
                SET name = COALESCE(:name, name),
                    zone_type = COALESCE(:ztype, zone_type),
                    capacity = COALESCE(:cap, capacity),
                    area_sqm = COALESCE(:area, area_sqm),
                    position_json = COALESCE(CAST(:pos AS jsonb), position_json),
                    dimensions_json = COALESCE(CAST(:dim AS jsonb), dimensions_json),
                    is_accessible = COALESCE(:acc, is_accessible),
                    is_active = COALESCE(:active, is_active)
                WHERE id = :id AND layout_version_id = :lid
                RETURNING *
                """
            ),
            {
                "id": zone_id,
                "lid": layout_version_id,
                "name": name,
                "ztype": zone_type,
                "cap": capacity,
                "area": area_sqm,
                "pos": json.dumps(position_json) if position_json is not None else None,
                "dim": json.dumps(dimensions_json) if dimensions_json is not None else None,
                "acc": is_accessible,
                "active": is_active,
            },
            operation="venueview.update_zone",
        )
        return VenueZoneRecord.model_validate(row) if row else None

    async def delete_zone(self, *, layout_version_id: str, zone_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_zones WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": zone_id, "lid": layout_version_id},
            operation="venueview.delete_zone",
        )
        return row is not None

    async def update_row(
        self,
        *,
        layout_version_id: str,
        row_id: str,
        row_label: str | None = None,
        row_order: int | None = None,
        elevation_m: float | None = None,
    ) -> VenueSeatingRowRecord | None:
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    UPDATE venue_seating_rows
                    SET row_label = COALESCE(:lbl, row_label),
                        row_order = COALESCE(:ord, row_order),
                        elevation_m = COALESCE(:elev, elevation_m)
                    WHERE id = :id AND layout_version_id = :lid
                    RETURNING *
                    """
                ),
                {"id": row_id, "lid": layout_version_id, "lbl": row_label, "ord": row_order, "elev": elevation_m},
                operation="venueview.update_row",
            )
            return VenueSeatingRowRecord.model_validate(row) if row else None
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSeatingRow", f"row_label={row_label}") from exc

    async def delete_row(self, *, layout_version_id: str, row_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_seating_rows WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": row_id, "lid": layout_version_id},
            operation="venueview.delete_row",
        )
        return row is not None

    async def update_seat(
        self,
        *,
        layout_version_id: str,
        seat_id: str,
        seat_label: str | None = None,
        seat_code: str | None = None,
        x_m: float | None = None,
        y_m: float | None = None,
        z_m: float | None = None,
        yaw_deg: float | None = None,
        pitch_deg: float | None = None,
        is_accessible: bool | None = None,
        restricted_view: bool | None = None,
        obstruction_note: str | None = None,
        is_active: bool | None = None,
    ) -> VenueSeatRecord | None:
        try:
            row = await self._fetch_one_mapping(
                text(
                    """
                    UPDATE venue_seats
                    SET seat_label = COALESCE(:lbl, seat_label),
                        seat_code = COALESCE(:code, seat_code),
                        x_m = COALESCE(:x, x_m),
                        y_m = COALESCE(:y, y_m),
                        z_m = COALESCE(:z, z_m),
                        yaw_deg = COALESCE(:yaw, yaw_deg),
                        pitch_deg = COALESCE(:pitch, pitch_deg),
                        is_accessible = COALESCE(:acc, is_accessible),
                        restricted_view = COALESCE(:rv, restricted_view),
                        obstruction_note = COALESCE(:note, obstruction_note),
                        is_active = COALESCE(:active, is_active)
                    WHERE id = :id AND layout_version_id = :lid
                    RETURNING *
                    """
                ),
                {
                    "id": seat_id,
                    "lid": layout_version_id,
                    "lbl": seat_label,
                    "code": seat_code,
                    "x": x_m,
                    "y": y_m,
                    "z": z_m,
                    "yaw": yaw_deg,
                    "pitch": pitch_deg,
                    "acc": is_accessible,
                    "rv": restricted_view,
                    "note": obstruction_note,
                    "active": is_active,
                },
                operation="venueview.update_seat",
            )
            return VenueSeatRecord.model_validate(row) if row else None
        except (IntegrityError, RepositoryIntegrityError, RepositoryQueryError) as exc:
            if isinstance(exc, RepositoryQueryError) and "IntegrityError" not in str(exc):
                raise
            raise DuplicateEntityError("VenueSeat", f"seat_code={seat_code}") from exc

    async def delete_seat(self, *, layout_version_id: str, seat_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_seats WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": seat_id, "lid": layout_version_id},
            operation="venueview.delete_seat",
        )
        return row is not None

    async def update_spatial_feature(
        self,
        *,
        layout_version_id: str,
        feature_id: str,
        feature_type: str | None = None,
        name: str | None = None,
        x_m: float | None = None,
        y_m: float | None = None,
        z_m: float | None = None,
        level_id: str | None = None,
        dimensions_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> VenueSpatialFeatureRecord | None:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_spatial_features
                SET feature_type = COALESCE(:ftype, feature_type),
                    name = COALESCE(:name, name),
                    x_m = COALESCE(:x, x_m),
                    y_m = COALESCE(:y, y_m),
                    z_m = COALESCE(:z, z_m),
                    level_id = COALESCE(:lvl, level_id),
                    dimensions_json = COALESCE(CAST(:dim AS jsonb), dimensions_json),
                    metadata_json = COALESCE(CAST(:meta AS jsonb), metadata_json)
                WHERE id = :id AND layout_version_id = :lid
                RETURNING *
                """
            ),
            {
                "id": feature_id,
                "lid": layout_version_id,
                "ftype": feature_type,
                "name": name,
                "x": x_m,
                "y": y_m,
                "z": z_m,
                "lvl": level_id,
                "dim": json.dumps(dimensions_json) if dimensions_json is not None else None,
                "meta": json.dumps(metadata_json) if metadata_json is not None else None,
            },
            operation="venueview.update_spatial_feature",
        )
        return VenueSpatialFeatureRecord.model_validate(row) if row else None

    async def delete_spatial_feature(self, *, layout_version_id: str, feature_id: str) -> bool:
        row = await self._fetch_one_mapping(
            text("DELETE FROM venue_spatial_features WHERE id = :id AND layout_version_id = :lid RETURNING id"),
            {"id": feature_id, "lid": layout_version_id},
            operation="venueview.delete_spatial_feature",
        )
        return row is not None

    async def list_event_seat_inventory(self, event_id: str) -> list[EventSeatInventoryRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM event_seat_inventory WHERE event_id = :eid ORDER BY seat_id ASC"),
            {"eid": event_id},
            operation="venueview.list_event_seat_inventory",
        )
        return [EventSeatInventoryRecord.model_validate(r) for r in rows]
