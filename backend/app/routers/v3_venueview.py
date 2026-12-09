"""PostgreSQL-native VenueView Digital Twin API router under ``/api/v3/venueview`` (Task 22A)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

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
    VenueZoneRecord,
)
from app.services.pg_auth import get_pg_current_user, get_pg_db_required, get_pg_optional_user
from app.services.pg_venueview_holds import VenueViewHoldRecord, VenueViewHoldService
from app.services.pg_venueview_service import VenueViewService

router = APIRouter(prefix="/api/v3/venueview", tags=["v3-venueview"])


class CreateLayoutDraftRequest(BaseModel):
    venue_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=200)
    admission_mode: AdmissionMode = "reserved_seating"
    calibration_status: str = Field("architectural_plan", min_length=1, max_length=64)
    origin_json: Optional[Dict[str, Any]] = None
    transform_json: Optional[Dict[str, Any]] = None
    bounds_json: Optional[Dict[str, Any]] = None


class UpdateLayoutDraftRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    admission_mode: Optional[AdmissionMode] = None
    calibration_status: Optional[str] = Field(default=None, min_length=1, max_length=64)
    bounds_json: Optional[Dict[str, Any]] = None


class AddLevelRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    level_index: int = 0
    elevation_m: float = 0.0


class AddSectionRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    code: str = Field(..., min_length=1, max_length=32)
    admission_type: AdmissionMode = "reserved_seating"
    capacity: int = Field(0, ge=0)
    level_id: Optional[str] = None
    pricing_tier: Optional[str] = Field(default=None, max_length=64)
    default_price: Decimal = Field(default=Decimal("0.00"), ge=0)
    is_accessible: bool = False
    position_json: Optional[Dict[str, Any]] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    display_order: int = 0


class AddZoneRequest(BaseModel):
    section_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=120)
    zone_type: str = Field("standing", min_length=1, max_length=32)
    capacity: int = Field(0, ge=0)
    area_sqm: float = Field(10.0, gt=0)
    position_json: Optional[Dict[str, Any]] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    is_accessible: bool = False


class AddRowRequest(BaseModel):
    section_id: str = Field(..., min_length=1)
    row_label: str = Field(..., min_length=1, max_length=32)
    row_order: int = 0
    elevation_m: float = 0.0


class AddSeatRequest(BaseModel):
    section_id: str = Field(..., min_length=1)
    row_id: str = Field(..., min_length=1)
    seat_label: str = Field(..., min_length=1, max_length=32)
    seat_code: str = Field(..., min_length=1, max_length=64)
    x_m: float
    y_m: float
    z_m: float
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    is_accessible: bool = False
    restricted_view: bool = False
    obstruction_note: Optional[str] = Field(default=None, max_length=500)


class RegisterAssetRequest(BaseModel):
    asset_type: str = Field(..., min_length=1, max_length=64)
    storage_uri: str = Field(..., min_length=1, max_length=1000)
    format_name: str = Field(..., min_length=1, max_length=32)
    size_bytes: int = Field(..., gt=0)
    checksum_sha256: str = Field(..., min_length=64, max_length=64)
    asset_version: str = Field("1.0.0", min_length=1, max_length=32)


class AddSpatialFeatureRequest(BaseModel):
    feature_type: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    x_m: float
    y_m: float
    z_m: float
    level_id: Optional[str] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    metadata_json: Optional[Dict[str, Any]] = None


class UpdateLevelRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    level_index: Optional[int] = None
    elevation_m: Optional[float] = None


class UpdateSectionRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    code: Optional[str] = Field(default=None, min_length=1, max_length=32)
    admission_type: Optional[AdmissionMode] = None
    capacity: Optional[int] = Field(default=None, ge=0)
    level_id: Optional[str] = None
    pricing_tier: Optional[str] = Field(default=None, max_length=64)
    default_price: Optional[Decimal] = Field(default=None, ge=0)
    is_accessible: Optional[bool] = None
    position_json: Optional[Dict[str, Any]] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class UpdateZoneRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    zone_type: Optional[str] = Field(default=None, min_length=1, max_length=32)
    capacity: Optional[int] = Field(default=None, ge=0)
    area_sqm: Optional[float] = Field(default=None, gt=0)
    position_json: Optional[Dict[str, Any]] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    is_accessible: Optional[bool] = None
    is_active: Optional[bool] = None


class UpdateRowRequest(BaseModel):
    row_label: Optional[str] = Field(default=None, min_length=1, max_length=32)
    row_order: Optional[int] = None
    elevation_m: Optional[float] = None


class UpdateSeatRequest(BaseModel):
    seat_label: Optional[str] = Field(default=None, min_length=1, max_length=32)
    seat_code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    x_m: Optional[float] = None
    y_m: Optional[float] = None
    z_m: Optional[float] = None
    yaw_deg: Optional[float] = None
    pitch_deg: Optional[float] = None
    is_accessible: Optional[bool] = None
    restricted_view: Optional[bool] = None
    obstruction_note: Optional[str] = Field(default=None, max_length=500)
    is_active: Optional[bool] = None


class UpdateSpatialFeatureRequest(BaseModel):
    feature_type: Optional[str] = Field(default=None, min_length=1, max_length=64)
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    x_m: Optional[float] = None
    y_m: Optional[float] = None
    z_m: Optional[float] = None
    level_id: Optional[str] = None
    dimensions_json: Optional[Dict[str, Any]] = None
    metadata_json: Optional[Dict[str, Any]] = None


class GenerateSeatsRequest(BaseModel):
    section_id: str = Field(..., min_length=1)
    row_label: str = Field(..., min_length=1, max_length=32)
    row_order: int = 0
    elevation_m: float = 0.0
    seat_count: int = Field(..., ge=1, le=200)
    starting_seat_number: int = 1
    seat_spacing_m: float = Field(0.6, gt=0)
    origin_x_m: float = 0.0
    origin_z_m: float = 4.0
    orientation_deg: float = 0.0
    is_accessible: bool = False


class CloneDraftRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)


class CreateSeatHoldRequest(BaseModel):
    section_id: str = Field(..., min_length=1)
    seat_ids: Optional[List[str]] = None
    quantity: int = Field(1, ge=1, le=10)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)
    ttl_seconds: int = Field(600, ge=60, le=1800)


class AddSightlineRequest(BaseModel):
    stage_focal_distance_m: float = Field(..., gt=0)
    visibility_score: float = Field(..., ge=0.0, le=1.0)
    seat_id: Optional[str] = None
    section_id: Optional[str] = None
    eye_height_m: float = Field(1.15, gt=0)
    obstruction_level: str = Field("none", min_length=1, max_length=32)
    notes: Optional[str] = Field(default=None, max_length=500)


@router.post("/layouts", response_model=VenueLayoutVersionRecord, status_code=201)
async def create_layout_draft(
    body: CreateLayoutDraftRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLayoutVersionRecord:
    service = VenueViewService(session)
    return await service.create_layout_draft(
        venue_id=body.venue_id,
        current_user=current_user,
        name=body.name,
        admission_mode=body.admission_mode,
        calibration_status=body.calibration_status,
        origin_json=body.origin_json,
        transform_json=body.transform_json,
        bounds_json=body.bounds_json,
    )


async def _require_venue_view_access(
    session: AsyncSession,
    venue_id: str,
    current_user: UserRecord,
) -> bool:
    """Verify venue visibility; returns True if caller is venue owner or admin."""
    venue = await StageVenuesRepository(session).get_by_id(venue_id)
    if venue is None:
        raise HTTPException(status_code=404, detail="Venue not found.")
    is_pub = bool(venue.is_published) and (venue.status == "published")
    is_owner_or_admin = current_user.role == "admin" or (
        bool(venue.provider_id) and venue.provider_id == current_user.id
    )
    if not is_pub and not is_owner_or_admin:
        raise HTTPException(status_code=404, detail="Venue not found.")
    return is_owner_or_admin


@router.get("/venues/{venue_id}/layouts", response_model=List[VenueLayoutVersionRecord])
async def list_venue_layouts(
    venue_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[VenueLayoutVersionRecord]:
    is_owner_or_admin = await _require_venue_view_access(session, venue_id, current_user)
    service = VenueViewService(session)
    layouts = await service.repo.list_layout_versions(venue_id)
    if not is_owner_or_admin:
        return [l for l in layouts if l.status == "PUBLISHED"]
    return layouts


@router.get("/venues/{venue_id}/published-layout")
async def get_published_layout(
    venue_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    await _require_venue_view_access(session, venue_id, current_user)
    service = VenueViewService(session)
    published = await service.repo.get_latest_published_layout(venue_id)
    if published is None:
        raise HTTPException(status_code=404, detail="No published layout found for venue.")
    return await service.get_layout_detail(published.id)


@router.get("/layouts/{layout_id}")
async def get_layout_detail(
    layout_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    layout = await service.repo.get_layout_version(layout_id)
    if layout is None:
        raise HTTPException(status_code=404, detail="Layout not found.")
    is_owner_or_admin = await _require_venue_view_access(session, layout.venue_id, current_user)
    if layout.status != "PUBLISHED" and not is_owner_or_admin:
        raise HTTPException(status_code=404, detail="Layout not found.")
    return await service.get_layout_detail(layout_id)


@router.patch("/layouts/{layout_id}", response_model=VenueLayoutVersionRecord)
async def update_layout_draft(
    layout_id: str,
    body: UpdateLayoutDraftRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLayoutVersionRecord:
    service = VenueViewService(session)
    return await service.update_draft(
        layout_id=layout_id,
        current_user=current_user,
        name=body.name,
        admission_mode=body.admission_mode,
        calibration_status=body.calibration_status,
        bounds_json=body.bounds_json,
    )


@router.post("/layouts/{layout_id}/levels", response_model=VenueLevelRecord, status_code=201)
async def add_level(
    layout_id: str,
    body: AddLevelRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLevelRecord:
    service = VenueViewService(session)
    return await service.add_level(
        layout_id=layout_id,
        current_user=current_user,
        name=body.name,
        level_index=body.level_index,
        elevation_m=body.elevation_m,
    )


@router.post("/layouts/{layout_id}/sections", response_model=VenueSectionRecord, status_code=201)
async def add_section(
    layout_id: str,
    body: AddSectionRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSectionRecord:
    service = VenueViewService(session)
    return await service.add_section(
        layout_id=layout_id,
        current_user=current_user,
        name=body.name,
        code=body.code,
        admission_type=body.admission_type,
        capacity=body.capacity,
        level_id=body.level_id,
        pricing_tier=body.pricing_tier,
        default_price=body.default_price,
        is_accessible=body.is_accessible,
        position_json=body.position_json,
        dimensions_json=body.dimensions_json,
        display_order=body.display_order,
    )


@router.post("/layouts/{layout_id}/zones", response_model=VenueZoneRecord, status_code=201)
async def add_zone(
    layout_id: str,
    body: AddZoneRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueZoneRecord:
    service = VenueViewService(session)
    return await service.add_zone(
        layout_id=layout_id,
        section_id=body.section_id,
        current_user=current_user,
        name=body.name,
        zone_type=body.zone_type,
        capacity=body.capacity,
        area_sqm=body.area_sqm,
        position_json=body.position_json,
        dimensions_json=body.dimensions_json,
        is_accessible=body.is_accessible,
    )


@router.post("/layouts/{layout_id}/rows", response_model=VenueSeatingRowRecord, status_code=201)
async def add_row(
    layout_id: str,
    body: AddRowRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSeatingRowRecord:
    service = VenueViewService(session)
    return await service.add_row(
        layout_id=layout_id,
        section_id=body.section_id,
        current_user=current_user,
        row_label=body.row_label,
        row_order=body.row_order,
        elevation_m=body.elevation_m,
    )


@router.post("/layouts/{layout_id}/seats", response_model=VenueSeatRecord, status_code=201)
async def add_seat(
    layout_id: str,
    body: AddSeatRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSeatRecord:
    service = VenueViewService(session)
    return await service.add_seat(
        layout_id=layout_id,
        section_id=body.section_id,
        row_id=body.row_id,
        current_user=current_user,
        seat_label=body.seat_label,
        seat_code=body.seat_code,
        x_m=body.x_m,
        y_m=body.y_m,
        z_m=body.z_m,
        yaw_deg=body.yaw_deg,
        pitch_deg=body.pitch_deg,
        is_accessible=body.is_accessible,
        restricted_view=body.restricted_view,
        obstruction_note=body.obstruction_note,
    )


@router.post("/layouts/{layout_id}/assets", response_model=VenueGeometryAssetRecord, status_code=201)
async def register_asset(
    layout_id: str,
    body: RegisterAssetRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueGeometryAssetRecord:
    service = VenueViewService(session)
    return await service.register_asset(
        layout_id=layout_id,
        current_user=current_user,
        asset_type=body.asset_type,
        storage_uri=body.storage_uri,
        format_name=body.format_name,
        size_bytes=body.size_bytes,
        checksum_sha256=body.checksum_sha256,
        asset_version=body.asset_version,
    )


@router.post("/layouts/{layout_id}/features", response_model=VenueSpatialFeatureRecord, status_code=201)
async def add_spatial_feature(
    layout_id: str,
    body: AddSpatialFeatureRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSpatialFeatureRecord:
    service = VenueViewService(session)
    return await service.add_spatial_feature(
        layout_id=layout_id,
        current_user=current_user,
        feature_type=body.feature_type,
        name=body.name,
        x_m=body.x_m,
        y_m=body.y_m,
        z_m=body.z_m,
        level_id=body.level_id,
        dimensions_json=body.dimensions_json,
        metadata_json=body.metadata_json,
    )


@router.post("/layouts/{layout_id}/sightlines", response_model=VenueSightlineRecord, status_code=201)
async def add_sightline(
    layout_id: str,
    body: AddSightlineRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSightlineRecord:
    service = VenueViewService(session)
    return await service.add_sightline(
        layout_id=layout_id,
        current_user=current_user,
        stage_focal_distance_m=body.stage_focal_distance_m,
        visibility_score=body.visibility_score,
        seat_id=body.seat_id,
        section_id=body.section_id,
        eye_height_m=body.eye_height_m,
        obstruction_level=body.obstruction_level,
        notes=body.notes,
    )


@router.get("/layouts/{layout_id}/capacity")
async def get_layout_capacity(
    layout_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    layout = await service.repo.get_layout_version(layout_id)
    if layout is None:
        raise HTTPException(status_code=404, detail="Layout not found.")
    is_owner_or_admin = await _require_venue_view_access(session, layout.venue_id, current_user)
    if layout.status != "PUBLISHED" and not is_owner_or_admin:
        raise HTTPException(status_code=404, detail="Layout not found.")
    return await service.calculate_validated_capacity(layout_id)


@router.post("/layouts/{layout_id}/publish", response_model=VenueLayoutVersionRecord)
async def publish_layout(
    layout_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLayoutVersionRecord:
    service = VenueViewService(session)
    return await service.publish_layout(layout_id=layout_id, current_user=current_user)


@router.post("/events/{event_id}/associate-layout/{layout_id}")
async def associate_layout_and_initialize_inventory(
    event_id: str,
    layout_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.associate_layout_and_initialize_inventory(
        event_id=event_id,
        layout_id=layout_id,
        current_user=current_user,
    )


@router.get("/events/{event_id}/inventory")
async def get_event_inventory_summary(
    event_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.get_event_inventory_summary(event_id, current_user=current_user)


# --- Draft Component Update / Delete / Bulk Generate / Clone Endpoints ---
@router.patch("/layouts/{layout_id}/levels/{level_id}", response_model=VenueLevelRecord)
async def update_level(
    layout_id: str,
    level_id: str,
    body: UpdateLevelRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLevelRecord:
    service = VenueViewService(session)
    return await service.update_level(
        layout_id=layout_id,
        level_id=level_id,
        current_user=current_user,
        name=body.name,
        level_index=body.level_index,
        elevation_m=body.elevation_m,
    )


@router.delete("/layouts/{layout_id}/levels/{level_id}")
async def delete_level(
    layout_id: str,
    level_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_level(layout_id=layout_id, level_id=level_id, current_user=current_user)


@router.patch("/layouts/{layout_id}/sections/{section_id}", response_model=VenueSectionRecord)
async def update_section(
    layout_id: str,
    section_id: str,
    body: UpdateSectionRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSectionRecord:
    service = VenueViewService(session)
    return await service.update_section(
        layout_id=layout_id,
        section_id=section_id,
        current_user=current_user,
        name=body.name,
        code=body.code,
        admission_type=body.admission_type,
        capacity=body.capacity,
        level_id=body.level_id,
        pricing_tier=body.pricing_tier,
        default_price=body.default_price,
        is_accessible=body.is_accessible,
        position_json=body.position_json,
        dimensions_json=body.dimensions_json,
        display_order=body.display_order,
        is_active=body.is_active,
    )


@router.delete("/layouts/{layout_id}/sections/{section_id}")
async def delete_section(
    layout_id: str,
    section_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_section(layout_id=layout_id, section_id=section_id, current_user=current_user)


@router.patch("/layouts/{layout_id}/zones/{zone_id}", response_model=VenueZoneRecord)
async def update_zone(
    layout_id: str,
    zone_id: str,
    body: UpdateZoneRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueZoneRecord:
    service = VenueViewService(session)
    return await service.update_zone(
        layout_id=layout_id,
        zone_id=zone_id,
        current_user=current_user,
        name=body.name,
        zone_type=body.zone_type,
        capacity=body.capacity,
        area_sqm=body.area_sqm,
        position_json=body.position_json,
        dimensions_json=body.dimensions_json,
        is_accessible=body.is_accessible,
        is_active=body.is_active,
    )


@router.delete("/layouts/{layout_id}/zones/{zone_id}")
async def delete_zone(
    layout_id: str,
    zone_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_zone(layout_id=layout_id, zone_id=zone_id, current_user=current_user)


@router.patch("/layouts/{layout_id}/rows/{row_id}", response_model=VenueSeatingRowRecord)
async def update_row(
    layout_id: str,
    row_id: str,
    body: UpdateRowRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSeatingRowRecord:
    service = VenueViewService(session)
    return await service.update_row(
        layout_id=layout_id,
        row_id=row_id,
        current_user=current_user,
        row_label=body.row_label,
        row_order=body.row_order,
        elevation_m=body.elevation_m,
    )


@router.delete("/layouts/{layout_id}/rows/{row_id}")
async def delete_row(
    layout_id: str,
    row_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_row(layout_id=layout_id, row_id=row_id, current_user=current_user)


@router.patch("/layouts/{layout_id}/seats/{seat_id}", response_model=VenueSeatRecord)
async def update_seat(
    layout_id: str,
    seat_id: str,
    body: UpdateSeatRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSeatRecord:
    service = VenueViewService(session)
    return await service.update_seat(
        layout_id=layout_id,
        seat_id=seat_id,
        current_user=current_user,
        seat_label=body.seat_label,
        seat_code=body.seat_code,
        x_m=body.x_m,
        y_m=body.y_m,
        z_m=body.z_m,
        yaw_deg=body.yaw_deg,
        pitch_deg=body.pitch_deg,
        is_accessible=body.is_accessible,
        restricted_view=body.restricted_view,
        obstruction_note=body.obstruction_note,
        is_active=body.is_active,
    )


@router.delete("/layouts/{layout_id}/seats/{seat_id}")
async def delete_seat(
    layout_id: str,
    seat_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_seat(layout_id=layout_id, seat_id=seat_id, current_user=current_user)


@router.patch("/layouts/{layout_id}/features/{feature_id}", response_model=VenueSpatialFeatureRecord)
async def update_spatial_feature(
    layout_id: str,
    feature_id: str,
    body: UpdateSpatialFeatureRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueSpatialFeatureRecord:
    service = VenueViewService(session)
    return await service.update_spatial_feature(
        layout_id=layout_id,
        feature_id=feature_id,
        current_user=current_user,
        feature_type=body.feature_type,
        name=body.name,
        x_m=body.x_m,
        y_m=body.y_m,
        z_m=body.z_m,
        level_id=body.level_id,
        dimensions_json=body.dimensions_json,
        metadata_json=body.metadata_json,
    )


@router.delete("/layouts/{layout_id}/features/{feature_id}")
async def delete_spatial_feature(
    layout_id: str,
    feature_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.delete_spatial_feature(layout_id=layout_id, feature_id=feature_id, current_user=current_user)


@router.post("/layouts/{layout_id}/rows/generate-seats", status_code=201)
async def generate_seating_row_and_seats(
    layout_id: str,
    body: GenerateSeatsRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewService(session)
    return await service.generate_seating_row_and_seats(
        layout_id=layout_id,
        current_user=current_user,
        section_id=body.section_id,
        row_label=body.row_label,
        row_order=body.row_order,
        elevation_m=body.elevation_m,
        seat_count=body.seat_count,
        starting_seat_number=body.starting_seat_number,
        seat_spacing_m=body.seat_spacing_m,
        origin_x_m=body.origin_x_m,
        origin_z_m=body.origin_z_m,
        orientation_deg=body.orientation_deg,
        is_accessible=body.is_accessible,
    )


@router.post("/layouts/{layout_id}/clone-draft", response_model=VenueLayoutVersionRecord, status_code=201)
async def clone_layout_to_draft(
    layout_id: str,
    body: CloneDraftRequest = CloneDraftRequest(),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueLayoutVersionRecord:
    service = VenueViewService(session)
    return await service.clone_layout_to_draft(
        layout_id=layout_id,
        current_user=current_user,
        name=body.name,
    )


# --- Audience 2D Viewer & Concurrency-Safe Seat Hold Endpoints (Task 22C) ---
@router.get("/events/{event_id}/viewer")
async def get_event_venue_viewer(
    event_id: str,
    current_user: Optional[UserRecord] = Depends(get_pg_optional_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewHoldService(session)
    return await service.get_event_viewer_data(event_id=event_id, current_user=current_user)


@router.post("/events/{event_id}/holds", response_model=VenueViewHoldRecord, status_code=201)
async def create_event_seat_hold(
    event_id: str,
    body: CreateSeatHoldRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> VenueViewHoldRecord:
    service = VenueViewHoldService(session)
    return await service.create_hold(
        event_id=event_id,
        current_user=current_user,
        section_id=body.section_id,
        seat_ids=body.seat_ids,
        quantity=body.quantity,
        idempotency_key=body.idempotency_key,
        ttl_seconds=body.ttl_seconds,
    )


@router.get("/events/{event_id}/holds/my", response_model=List[VenueViewHoldRecord])
async def list_my_event_holds(
    event_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[VenueViewHoldRecord]:
    service = VenueViewHoldService(session)
    return await service.list_user_holds(event_id=event_id, current_user=current_user)


@router.delete("/holds/{hold_id}")
async def release_event_seat_hold(
    hold_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    service = VenueViewHoldService(session)
    return await service.release_hold(hold_id=hold_id, current_user=current_user)
