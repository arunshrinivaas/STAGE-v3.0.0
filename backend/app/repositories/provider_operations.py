"""PostgreSQL repository for Autonomous Stage Provider Operations (Task 27.2)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from app.repositories.base import BaseAsyncRepository


SlotType = Literal[
    "BLOCKED",
    "EXCEPTION_OPEN",
    "PROVISIONAL_HOLD",
    "CONFIRMED_BOOKING",
    "EXTERNAL_CALENDAR",
]
SlotStatus = Literal["ACTIVE", "RELEASED", "CANCELLED"]
BookingReqStatus = Literal[
    "REQUESTED",
    "PROVISIONAL",
    "AWAITING_PROVIDER_APPROVAL",
    "CONFIRMED",
    "CANCELLED",
    "REJECTED",
]
ComplianceVerificationStatus = Literal[
    "UNVERIFIED",
    "NEEDS_VERIFICATION",
    "VERIFIED",
    "EXPIRED",
]
ReadinessStatus = Literal["PENDING", "IN_PROGRESS", "READY", "BLOCKED"]
StaffTaskStatus = Literal["PENDING", "IN_PROGRESS", "COMPLETED", "OVERDUE", "CANCELLED"]


def _coerce_list(v: Any) -> list[Any]:
    if v is None:
        return []
    if isinstance(v, str):
        parsed = json.loads(v) if v.strip() else []
        return parsed if isinstance(parsed, list) else []
    return v if isinstance(v, list) else []


def _coerce_dict(v: Any) -> dict[str, Any]:
    if v is None:
        return {}
    if isinstance(v, str):
        return json.loads(v) if v.strip() else {}
    return v if isinstance(v, dict) else {}


class VenueSlotConflictError(Exception):
    """Raised when a venue availability slot overlaps an existing active reservation or block."""


class VenueOperationsProfileRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    venue_id: str
    provider_id: str
    verified_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    coords_verified: bool = False
    venue_category: str | None = None
    max_capacity: int | None = None
    indoor_outdoor: str | None = None
    performance_areas_json: list[dict[str, Any]] = Field(default_factory=list)
    stage_dimensions_json: dict[str, Any] = Field(default_factory=dict)
    sound_lighting_json: dict[str, Any] = Field(default_factory=dict)
    available_equipment_json: list[dict[str, Any]] = Field(default_factory=list)
    accessibility_json: list[str] = Field(default_factory=list)
    operating_hours_json: dict[str, Any] = Field(default_factory=dict)
    noise_restrictions_json: dict[str, Any] = Field(default_factory=dict)
    permitted_categories_json: list[str] = Field(default_factory=list)
    operating_constraints_json: list[str] = Field(default_factory=list)
    setup_buffer_minutes: int = 60
    teardown_buffer_minutes: int = 45
    min_booking_notice_hours: int = 24
    cancellation_rules_json: dict[str, Any] = Field(default_factory=dict)
    commercial_terms_json: dict[str, Any] = Field(default_factory=dict)
    autonomy_policy_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator("performance_areas_json", "available_equipment_json", mode="before")
    @classmethod
    def _v_list_dicts(cls, v: Any) -> list[dict[str, Any]]:
        return [x for x in _coerce_list(v) if isinstance(x, dict)]

    @field_validator("accessibility_json", "permitted_categories_json", "operating_constraints_json", mode="before")
    @classmethod
    def _v_list_strs(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]

    @field_validator(
        "stage_dimensions_json",
        "sound_lighting_json",
        "operating_hours_json",
        "noise_restrictions_json",
        "cancellation_rules_json",
        "commercial_terms_json",
        "autonomy_policy_json",
        mode="before",
    )
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueRecurringAvailabilityRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    day_of_week: int
    start_time: str
    end_time: str
    is_available: bool = True
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class VenueAvailabilitySlotRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    slot_type: SlotType
    start_utc: datetime
    end_utc: datetime
    setup_minutes: int = 0
    teardown_minutes: int = 0
    effective_start_utc: datetime
    effective_end_utc: datetime
    booking_request_id: str | None = None
    event_id: str | None = None
    external_calendar_uid: str | None = None
    status: SlotStatus = "ACTIVE"
    reason: str | None = None
    idempotency_key: str | None = None
    created_at: datetime
    updated_at: datetime


class VenueBookingRequestRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    requester_id: str
    event_id: str | None = None
    performance_request_id: str | None = None
    title: str
    event_category: str | None = None
    expected_attendance: int | None = None
    start_utc: datetime
    end_utc: datetime
    status: BookingReqStatus = "REQUESTED"
    assessment_json: dict[str, Any] = Field(default_factory=dict)
    proposal_json: dict[str, Any] = Field(default_factory=dict)
    commercial_terms_json: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None
    slot_id: str | None = None
    calendar_schedule_id: str | None = None
    idempotency_key: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("assessment_json", "proposal_json", "commercial_terms_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class VenueComplianceDocumentRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    doc_type: str
    title: str
    issuing_authority: str | None = None
    licence_number: str | None = None
    issued_date: str | None = None
    expiry_date: str | None = None
    verification_status: ComplianceVerificationStatus = "UNVERIFIED"
    file_reference: str | None = None
    notes: str | None = None
    reminder_id: str | None = None
    created_at: datetime
    updated_at: datetime


class VenuePreparationChecklistRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    event_id: str | None = None
    booking_request_id: str | None = None
    title: str
    items_json: list[dict[str, Any]] = Field(default_factory=list)
    missing_infrastructure_json: list[str] = Field(default_factory=list)
    readiness_status: ReadinessStatus = "PENDING"
    created_at: datetime
    updated_at: datetime

    @field_validator("items_json", mode="before")
    @classmethod
    def _v_items(cls, v: Any) -> list[dict[str, Any]]:
        return [x for x in _coerce_list(v) if isinstance(x, dict)]

    @field_validator("missing_infrastructure_json", mode="before")
    @classmethod
    def _v_missing(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]


class VenueStaffTaskRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    venue_id: str
    provider_id: str
    event_id: str | None = None
    checklist_id: str | None = None
    assignee_id: str | None = None
    assignee_name: str
    title: str
    description: str | None = None
    category: str = "general"
    due_utc: datetime | None = None
    status: StaffTaskStatus = "PENDING"
    reminder_id: str | None = None
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProviderOperationsRepository(BaseAsyncRepository):
    """PostgreSQL repository for venue operations profiles, availability, bookings, compliance, checklists & staff tasks."""

    # --- Operations Profile ---
    async def upsert_profile(
        self,
        *,
        venue_id: str,
        provider_id: str,
        fields: dict[str, Any],
    ) -> VenueOperationsProfileRecord:
        existing = await self.get_profile(venue_id)
        merged = existing.model_dump() if existing else {}
        merged.update({k: v for k, v in fields.items() if v is not None})

        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_operations_profiles (
                    venue_id, provider_id, verified_address, latitude, longitude, coords_verified,
                    venue_category, max_capacity, indoor_outdoor, performance_areas_json,
                    stage_dimensions_json, sound_lighting_json, available_equipment_json,
                    accessibility_json, operating_hours_json, noise_restrictions_json,
                    permitted_categories_json, operating_constraints_json,
                    setup_buffer_minutes, teardown_buffer_minutes, min_booking_notice_hours,
                    cancellation_rules_json, commercial_terms_json, autonomy_policy_json
                )
                VALUES (
                    :vid, :pid, :vaddr, :lat, :lon, :cver,
                    :vcat, :mcap, :io, CAST(:pareas AS jsonb),
                    CAST(:sdims AS jsonb), CAST(:sl AS jsonb), CAST(:equip AS jsonb),
                    CAST(:access AS jsonb), CAST(:ohours AS jsonb), CAST(:noise AS jsonb),
                    CAST(:pcats AS jsonb), CAST(:oconstr AS jsonb),
                    :sbuf, :tbuf, :mnotice,
                    CAST(:crules AS jsonb), CAST(:cterms AS jsonb), CAST(:apolicy AS jsonb)
                )
                ON CONFLICT (venue_id) DO UPDATE SET
                    verified_address = EXCLUDED.verified_address,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude,
                    coords_verified = EXCLUDED.coords_verified,
                    venue_category = EXCLUDED.venue_category,
                    max_capacity = EXCLUDED.max_capacity,
                    indoor_outdoor = EXCLUDED.indoor_outdoor,
                    performance_areas_json = EXCLUDED.performance_areas_json,
                    stage_dimensions_json = EXCLUDED.stage_dimensions_json,
                    sound_lighting_json = EXCLUDED.sound_lighting_json,
                    available_equipment_json = EXCLUDED.available_equipment_json,
                    accessibility_json = EXCLUDED.accessibility_json,
                    operating_hours_json = EXCLUDED.operating_hours_json,
                    noise_restrictions_json = EXCLUDED.noise_restrictions_json,
                    permitted_categories_json = EXCLUDED.permitted_categories_json,
                    operating_constraints_json = EXCLUDED.operating_constraints_json,
                    setup_buffer_minutes = EXCLUDED.setup_buffer_minutes,
                    teardown_buffer_minutes = EXCLUDED.teardown_buffer_minutes,
                    min_booking_notice_hours = EXCLUDED.min_booking_notice_hours,
                    cancellation_rules_json = EXCLUDED.cancellation_rules_json,
                    commercial_terms_json = EXCLUDED.commercial_terms_json,
                    autonomy_policy_json = EXCLUDED.autonomy_policy_json,
                    updated_at = NOW()
                RETURNING *
                """
            ),
            {
                "vid": venue_id,
                "pid": provider_id,
                "vaddr": merged.get("verified_address"),
                "lat": merged.get("latitude"),
                "lon": merged.get("longitude"),
                "cver": bool(merged.get("coords_verified", False)),
                "vcat": merged.get("venue_category"),
                "mcap": merged.get("max_capacity"),
                "io": merged.get("indoor_outdoor"),
                "pareas": json.dumps(merged.get("performance_areas_json") or []),
                "sdims": json.dumps(merged.get("stage_dimensions_json") or {}),
                "sl": json.dumps(merged.get("sound_lighting_json") or {}),
                "equip": json.dumps(merged.get("available_equipment_json") or []),
                "access": json.dumps(merged.get("accessibility_json") or []),
                "ohours": json.dumps(merged.get("operating_hours_json") or {}),
                "noise": json.dumps(merged.get("noise_restrictions_json") or {}),
                "pcats": json.dumps(merged.get("permitted_categories_json") or []),
                "oconstr": json.dumps(merged.get("operating_constraints_json") or []),
                "sbuf": int(merged.get("setup_buffer_minutes", 60)),
                "tbuf": int(merged.get("teardown_buffer_minutes", 45)),
                "mnotice": int(merged.get("min_booking_notice_hours", 24)),
                "crules": json.dumps(merged.get("cancellation_rules_json") or {}),
                "cterms": json.dumps(merged.get("commercial_terms_json") or {}),
                "apolicy": json.dumps(merged.get("autonomy_policy_json") or {}),
            },
            operation="provider_ops.upsert_profile",
        )
        return VenueOperationsProfileRecord.model_validate(row)

    async def get_profile(self, venue_id: str) -> VenueOperationsProfileRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM venue_operations_profiles WHERE venue_id = :vid LIMIT 1"),
            {"vid": venue_id},
            operation="provider_ops.get_profile",
        )
        return VenueOperationsProfileRecord.model_validate(row) if row is not None else None

    # --- Recurring Availability ---
    async def add_recurring_rule(
        self,
        *,
        venue_id: str,
        provider_id: str,
        day_of_week: int,
        start_time: str,
        end_time: str,
        is_available: bool = True,
        notes: str | None = None,
    ) -> VenueRecurringAvailabilityRecord:
        rid = f"vrec-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_recurring_availability (
                    id, venue_id, provider_id, day_of_week, start_time, end_time, is_available, notes
                )
                VALUES (:id, :vid, :pid, :dow, :st, :et, :avail, :notes)
                RETURNING *
                """
            ),
            {
                "id": rid,
                "vid": venue_id,
                "pid": provider_id,
                "dow": day_of_week,
                "st": start_time,
                "et": end_time,
                "avail": is_available,
                "notes": notes,
            },
            operation="provider_ops.add_recurring_rule",
        )
        return VenueRecurringAvailabilityRecord.model_validate(row)

    async def list_recurring_rules(self, venue_id: str) -> list[VenueRecurringAvailabilityRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_recurring_availability WHERE venue_id = :vid ORDER BY day_of_week ASC, start_time ASC"),
            {"vid": venue_id},
            operation="provider_ops.list_recurring_rules",
        )
        return [VenueRecurringAvailabilityRecord.model_validate(r) for r in rows]

    # --- Availability Slots (Transactional Concurrency Control) ---
    async def create_slot_atomic(
        self,
        *,
        venue_id: str,
        provider_id: str,
        slot_type: SlotType,
        start_utc: datetime,
        end_utc: datetime,
        setup_minutes: int = 0,
        teardown_minutes: int = 0,
        booking_request_id: str | None = None,
        event_id: str | None = None,
        external_calendar_uid: str | None = None,
        reason: str | None = None,
        idempotency_key: str | None = None,
        require_published_or_owner_id: str | None = None,
    ) -> VenueAvailabilitySlotRecord:
        if end_utc <= start_utc:
            raise ValueError("end_utc must be after start_utc.")

        if idempotency_key:
            existing = await self._fetch_one_mapping(
                text(
                    "SELECT * FROM venue_availability_slots WHERE venue_id = :vid AND idempotency_key = :idem LIMIT 1"
                ),
                {"vid": venue_id, "idem": idempotency_key},
                operation="provider_ops.get_slot_idem",
            )
            if existing is not None:
                return VenueAvailabilitySlotRecord.model_validate(existing)

        eff_start = start_utc - timedelta(minutes=setup_minutes)
        eff_end = end_utc + timedelta(minutes=teardown_minutes)

        # Serialize concurrent slot reservations for this venue
        locked_venue = await self._fetch_one_mapping(
            text(
                "SELECT id, is_published, status, provider_id FROM stage_venues WHERE id = :vid FOR UPDATE"
            ),
            {"vid": venue_id},
            operation="provider_ops.lock_venue",
        )
        if locked_venue is None:
            raise VenueSlotConflictError("Venue not found.")
        if require_published_or_owner_id is not None:
            is_pub = bool(locked_venue["is_published"]) and (locked_venue["status"] == "published")
            if not is_pub and locked_venue["provider_id"] != require_published_or_owner_id:
                raise VenueSlotConflictError("Venue is not published.")

        # EXCEPTION_OPEN is an explicit override; all blocking/booking slot types must not overlap active blocking/booking slots
        if slot_type != "EXCEPTION_OPEN":
            conflicts = await self._fetch_all_mappings(
                text(
                    """
                    SELECT id, slot_type, effective_start_utc, effective_end_utc
                    FROM venue_availability_slots
                    WHERE venue_id = :vid
                      AND status = 'ACTIVE'
                      AND slot_type != 'EXCEPTION_OPEN'
                      AND effective_start_utc < :eff_end
                      AND effective_end_utc > :eff_start
                    LIMIT 5
                    """
                ),
                {"vid": venue_id, "eff_start": eff_start, "eff_end": eff_end},
                operation="provider_ops.check_slot_conflicts",
            )
            if conflicts:
                c0 = conflicts[0]
                raise VenueSlotConflictError(
                    f"Venue '{venue_id}' has an overlapping {c0['slot_type']} slot ({c0['id']}) "
                    f"from {c0['effective_start_utc']} to {c0['effective_end_utc']}."
                )

        sid = f"vslot-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_availability_slots (
                    id, venue_id, provider_id, slot_type, start_utc, end_utc,
                    setup_minutes, teardown_minutes, effective_start_utc, effective_end_utc,
                    booking_request_id, event_id, external_calendar_uid, status, reason, idempotency_key
                )
                VALUES (
                    :id, :vid, :pid, :stype, :st, :et,
                    :smin, :tmin, :est, :eet,
                    :breq, :eid, :ecuid, 'ACTIVE', :reason, :idem
                )
                RETURNING *
                """
            ),
            {
                "id": sid,
                "vid": venue_id,
                "pid": provider_id,
                "stype": slot_type,
                "st": start_utc,
                "et": end_utc,
                "smin": setup_minutes,
                "tmin": teardown_minutes,
                "est": eff_start,
                "eet": eff_end,
                "breq": booking_request_id,
                "eid": event_id,
                "ecuid": external_calendar_uid,
                "reason": reason,
                "idem": idempotency_key,
            },
            operation="provider_ops.create_slot_atomic",
        )
        return VenueAvailabilitySlotRecord.model_validate(row)

    async def list_slots(
        self,
        venue_id: str,
        *,
        active_only: bool = True,
    ) -> list[VenueAvailabilitySlotRecord]:
        sql = "SELECT * FROM venue_availability_slots WHERE venue_id = :vid"
        if active_only:
            sql += " AND status = 'ACTIVE'"
        sql += " ORDER BY effective_start_utc ASC"
        rows = await self._fetch_all_mappings(
            text(sql),
            {"vid": venue_id},
            operation="provider_ops.list_slots",
        )
        return [VenueAvailabilitySlotRecord.model_validate(r) for r in rows]

    async def release_slot(self, slot_id: str) -> VenueAvailabilitySlotRecord | None:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_availability_slots
                SET status = 'RELEASED', updated_at = NOW()
                WHERE id = :sid
                RETURNING *
                """
            ),
            {"sid": slot_id},
            operation="provider_ops.release_slot",
        )
        return VenueAvailabilitySlotRecord.model_validate(row) if row is not None else None

    # --- Booking Requests ---
    async def create_booking_request(
        self,
        *,
        venue_id: str,
        provider_id: str,
        requester_id: str,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        event_id: str | None = None,
        performance_request_id: str | None = None,
        event_category: str | None = None,
        expected_attendance: int | None = None,
        status: BookingReqStatus = "REQUESTED",
        assessment_json: dict[str, Any] | None = None,
        proposal_json: dict[str, Any] | None = None,
        commercial_terms_json: dict[str, Any] | None = None,
        slot_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> VenueBookingRequestRecord:
        if idempotency_key:
            existing = await self._fetch_one_mapping(
                text(
                    "SELECT * FROM venue_booking_requests WHERE provider_id = :pid AND idempotency_key = :idem LIMIT 1"
                ),
                {"pid": provider_id, "idem": idempotency_key},
                operation="provider_ops.get_booking_req_idem",
            )
            if existing is not None:
                return VenueBookingRequestRecord.model_validate(existing)

        bid = f"vbreq-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_booking_requests (
                    id, venue_id, provider_id, requester_id, event_id, performance_request_id,
                    title, event_category, expected_attendance, start_utc, end_utc, status,
                    assessment_json, proposal_json, commercial_terms_json, slot_id, idempotency_key
                )
                VALUES (
                    :id, :vid, :pid, :rid, :eid, :prid,
                    :title, :ecat, :eatt, :st, :et, :status,
                    CAST(:assess AS jsonb), CAST(:prop AS jsonb), CAST(:cterms AS jsonb), :sid, :idem
                )
                RETURNING *
                """
            ),
            {
                "id": bid,
                "vid": venue_id,
                "pid": provider_id,
                "rid": requester_id,
                "eid": event_id,
                "prid": performance_request_id,
                "title": title,
                "ecat": event_category,
                "eatt": expected_attendance,
                "st": start_utc,
                "et": end_utc,
                "status": status,
                "assess": json.dumps(assessment_json or {}, default=str),
                "prop": json.dumps(proposal_json or {}, default=str),
                "cterms": json.dumps(commercial_terms_json or {}, default=str),
                "sid": slot_id,
                "idem": idempotency_key,
            },
            operation="provider_ops.create_booking_request",
        )
        return VenueBookingRequestRecord.model_validate(row)

    async def get_booking_request(self, booking_request_id: str) -> VenueBookingRequestRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM venue_booking_requests WHERE id = :id LIMIT 1"),
            {"id": booking_request_id},
            operation="provider_ops.get_booking_request",
        )
        return VenueBookingRequestRecord.model_validate(row) if row is not None else None

    async def list_booking_requests_for_provider(
        self,
        provider_id: str,
        *,
        venue_id: str | None = None,
    ) -> list[VenueBookingRequestRecord]:
        rows = await self._fetch_all_mappings(
            text(
                """
                SELECT * FROM venue_booking_requests
                WHERE provider_id = :pid
                  AND (CAST(:vid AS text) IS NULL OR venue_id = CAST(:vid AS text))
                ORDER BY created_at DESC
                """
            ),
            {"pid": provider_id, "vid": venue_id},
            operation="provider_ops.list_booking_requests_for_provider",
        )
        return [VenueBookingRequestRecord.model_validate(r) for r in rows]

    async def update_booking_request_status(
        self,
        *,
        booking_request_id: str,
        status: BookingReqStatus,
        approval_id: str | None = None,
        slot_id: str | None = None,
        calendar_schedule_id: str | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
    ) -> VenueBookingRequestRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_booking_requests
                SET status = :status,
                    approval_id = COALESCE(CAST(:aid AS text), approval_id),
                    slot_id = COALESCE(CAST(:sid AS text), slot_id),
                    calendar_schedule_id = COALESCE(CAST(:csid AS text), calendar_schedule_id),
                    start_utc = COALESCE(:st, start_utc),
                    end_utc = COALESCE(:et, end_utc),
                    updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {
                "id": booking_request_id,
                "status": status,
                "aid": approval_id,
                "sid": slot_id,
                "csid": calendar_schedule_id,
                "st": start_utc,
                "et": end_utc,
            },
            operation="provider_ops.update_booking_request_status",
        )
        return VenueBookingRequestRecord.model_validate(row)

    # --- Compliance Documents ---
    async def create_compliance_doc(
        self,
        *,
        venue_id: str,
        provider_id: str,
        doc_type: str,
        title: str,
        issuing_authority: str | None = None,
        licence_number: str | None = None,
        issued_date: str | None = None,
        expiry_date: str | None = None,
        verification_status: ComplianceVerificationStatus = "UNVERIFIED",
        file_reference: str | None = None,
        notes: str | None = None,
        reminder_id: str | None = None,
    ) -> VenueComplianceDocumentRecord:
        did = f"vcomp-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_compliance_documents (
                    id, venue_id, provider_id, doc_type, title, issuing_authority,
                    licence_number, issued_date, expiry_date, verification_status,
                    file_reference, notes, reminder_id
                )
                VALUES (
                    :id, :vid, :pid, :dtype, :title, :iauth,
                    :lnum, :idate, :edate, :vstat,
                    :fref, :notes, :rid
                )
                RETURNING *
                """
            ),
            {
                "id": did,
                "vid": venue_id,
                "pid": provider_id,
                "dtype": doc_type,
                "title": title,
                "iauth": issuing_authority,
                "lnum": licence_number,
                "idate": issued_date,
                "edate": expiry_date,
                "vstat": verification_status,
                "fref": file_reference,
                "notes": notes,
                "rid": reminder_id,
            },
            operation="provider_ops.create_compliance_doc",
        )
        return VenueComplianceDocumentRecord.model_validate(row)

    async def list_compliance_docs(self, venue_id: str) -> list[VenueComplianceDocumentRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_compliance_documents WHERE venue_id = :vid ORDER BY created_at DESC"),
            {"vid": venue_id},
            operation="provider_ops.list_compliance_docs",
        )
        return [VenueComplianceDocumentRecord.model_validate(r) for r in rows]

    async def get_compliance_doc(self, doc_id: str) -> VenueComplianceDocumentRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM venue_compliance_documents WHERE id = :id LIMIT 1"),
            {"id": doc_id},
            operation="provider_ops.get_compliance_doc",
        )
        return VenueComplianceDocumentRecord.model_validate(row) if row is not None else None

    async def update_compliance_doc_reminder(self, doc_id: str, reminder_id: str) -> VenueComplianceDocumentRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_compliance_documents
                SET reminder_id = :rid, updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {"id": doc_id, "rid": reminder_id},
            operation="provider_ops.update_compliance_doc_reminder",
        )
        return VenueComplianceDocumentRecord.model_validate(row)

    # --- Preparation Checklists ---
    async def create_checklist(
        self,
        *,
        venue_id: str,
        provider_id: str,
        title: str,
        items_json: list[dict[str, Any]],
        missing_infrastructure_json: list[str],
        readiness_status: ReadinessStatus = "PENDING",
        event_id: str | None = None,
        booking_request_id: str | None = None,
    ) -> VenuePreparationChecklistRecord:
        cid = f"vchk-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_preparation_checklists (
                    id, venue_id, provider_id, event_id, booking_request_id,
                    title, items_json, missing_infrastructure_json, readiness_status
                )
                VALUES (
                    :id, :vid, :pid, :eid, :brid,
                    :title, CAST(:items AS jsonb), CAST(:missing AS jsonb), :rstat
                )
                RETURNING *
                """
            ),
            {
                "id": cid,
                "vid": venue_id,
                "pid": provider_id,
                "eid": event_id,
                "brid": booking_request_id,
                "title": title,
                "items": json.dumps(items_json, default=str),
                "missing": json.dumps(missing_infrastructure_json, default=str),
                "rstat": readiness_status,
            },
            operation="provider_ops.create_checklist",
        )
        return VenuePreparationChecklistRecord.model_validate(row)

    async def list_checklists(self, venue_id: str) -> list[VenuePreparationChecklistRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_preparation_checklists WHERE venue_id = :vid ORDER BY created_at DESC"),
            {"vid": venue_id},
            operation="provider_ops.list_checklists",
        )
        return [VenuePreparationChecklistRecord.model_validate(r) for r in rows]

    # --- Staff Tasks ---
    async def create_staff_task(
        self,
        *,
        venue_id: str,
        provider_id: str,
        assignee_name: str,
        title: str,
        description: str | None = None,
        category: str = "general",
        due_utc: datetime | None = None,
        event_id: str | None = None,
        checklist_id: str | None = None,
        assignee_id: str | None = None,
        reminder_id: str | None = None,
    ) -> VenueStaffTaskRecord:
        tid = f"vstask-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO venue_staff_tasks (
                    id, venue_id, provider_id, event_id, checklist_id,
                    assignee_id, assignee_name, title, description, category,
                    due_utc, status, reminder_id
                )
                VALUES (
                    :id, :vid, :pid, :eid, :cid,
                    :aid, :aname, :title, :desc, :cat,
                    :due, 'PENDING', :rid
                )
                RETURNING *
                """
            ),
            {
                "id": tid,
                "vid": venue_id,
                "pid": provider_id,
                "eid": event_id,
                "cid": checklist_id,
                "aid": assignee_id,
                "aname": assignee_name,
                "title": title,
                "desc": description,
                "cat": category,
                "due": due_utc,
                "rid": reminder_id,
            },
            operation="provider_ops.create_staff_task",
        )
        return VenueStaffTaskRecord.model_validate(row)

    async def get_staff_task(self, task_id: str) -> VenueStaffTaskRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM venue_staff_tasks WHERE id = :id LIMIT 1"),
            {"id": task_id},
            operation="provider_ops.get_staff_task",
        )
        return VenueStaffTaskRecord.model_validate(row) if row is not None else None

    async def list_staff_tasks(self, venue_id: str) -> list[VenueStaffTaskRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM venue_staff_tasks WHERE venue_id = :vid ORDER BY created_at DESC"),
            {"vid": venue_id},
            operation="provider_ops.list_staff_tasks",
        )
        return [VenueStaffTaskRecord.model_validate(r) for r in rows]

    async def update_staff_task_status(
        self,
        *,
        task_id: str,
        status: StaffTaskStatus,
        confirmed_by: str | None = None,
    ) -> VenueStaffTaskRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE venue_staff_tasks
                SET status = :status,
                    confirmed_by = COALESCE(CAST(:cby AS text), confirmed_by),
                    confirmed_at = CASE WHEN :status = 'COMPLETED' THEN NOW() ELSE confirmed_at END,
                    updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {"id": task_id, "status": status, "cby": confirmed_by},
            operation="provider_ops.update_staff_task_status",
        )
        return VenueStaffTaskRecord.model_validate(row)
