"""PostgreSQL-native Autonomous Stage Provider Operations API router under ``/api/v3/provider-ops`` (Task 27.2)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.provider_operations import SlotType, StaffTaskStatus
from app.repositories.users import UserRecord
from app.services.pg_auth import get_pg_db_required, require_pg_role
from app.services.pg_provider_ops_service import ProviderOperationsService

router = APIRouter(prefix="/api/v3/provider-ops", tags=["v3-provider-ops"])


class VenueOpsProfileUpsertRequest(BaseModel):
    verified_address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    coords_verified: Optional[bool] = None
    venue_category: Optional[str] = None
    max_capacity: Optional[int] = None
    indoor_outdoor: Optional[str] = None
    performance_areas_json: Optional[List[Dict[str, Any]]] = None
    stage_dimensions_json: Optional[Dict[str, Any]] = None
    sound_lighting_json: Optional[Dict[str, Any]] = None
    available_equipment_json: Optional[List[Dict[str, Any]]] = None
    accessibility_json: Optional[List[str]] = None
    operating_hours_json: Optional[Dict[str, Any]] = None
    noise_restrictions_json: Optional[Dict[str, Any]] = None
    permitted_categories_json: Optional[List[str]] = None
    operating_constraints_json: Optional[List[str]] = None
    setup_buffer_minutes: Optional[int] = None
    teardown_buffer_minutes: Optional[int] = None
    min_booking_notice_hours: Optional[int] = None
    cancellation_rules_json: Optional[Dict[str, Any]] = None
    commercial_terms_json: Optional[Dict[str, Any]] = None
    autonomy_policy_json: Optional[Dict[str, Any]] = None


class RecurringRuleCreateRequest(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6)
    start_time: str
    end_time: str
    is_available: bool = True
    notes: Optional[str] = None


class AvailabilitySlotCreateRequest(BaseModel):
    slot_type: SlotType = "BLOCKED"
    start_utc: datetime
    end_utc: datetime
    setup_minutes: Optional[int] = None
    teardown_minutes: Optional[int] = None
    reason: Optional[str] = None
    external_calendar_uid: Optional[str] = None
    idempotency_key: Optional[str] = None
    approval_id: Optional[str] = None


class AvailabilityCheckRequest(BaseModel):
    start_utc: datetime
    end_utc: datetime
    expected_attendance: Optional[int] = None
    event_category: Optional[str] = None


class BookingRequestCreatePayload(BaseModel):
    title: str
    start_utc: datetime
    end_utc: datetime
    event_id: Optional[str] = None
    performance_request_id: Optional[str] = None
    event_category: Optional[str] = None
    expected_attendance: Optional[int] = None
    commercial_terms: Dict[str, Any] = Field(default_factory=dict)
    hold_provisional: bool = False
    approval_id: Optional[str] = None
    idempotency_key: Optional[str] = None


class BookingConfirmPayload(BaseModel):
    approval_id: Optional[str] = None


class BookingReschedulePayload(BaseModel):
    new_start_utc: datetime
    new_end_utc: datetime
    approval_id: Optional[str] = None


class ComplianceDocCreatePayload(BaseModel):
    doc_type: str
    title: str
    issuing_authority: Optional[str] = None
    licence_number: Optional[str] = None
    issued_date: Optional[str] = None
    expiry_date: Optional[str] = None
    file_reference: Optional[str] = None
    notes: Optional[str] = None


class ComplianceReminderPayload(BaseModel):
    target_date: str
    target_time: str = "09:00"
    advance_hours: int = 48


class ChecklistCreatePayload(BaseModel):
    title: str
    required_equipment: Optional[List[str]] = None
    event_id: Optional[str] = None
    booking_request_id: Optional[str] = None


class StaffTaskCreatePayload(BaseModel):
    assignee_name: str
    title: str
    description: Optional[str] = None
    category: str = "general"
    due_date: Optional[str] = None
    due_time: str = "09:00"
    event_id: Optional[str] = None
    checklist_id: Optional[str] = None
    assignee_id: Optional[str] = None


class StaffTaskStatusPayload(BaseModel):
    status: StaffTaskStatus


@router.get("/venues/{venue_id}/profile")
async def get_venue_ops_profile_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    res = await svc.get_profile(venue_id=venue_id, current_user=current_user)
    return {
        "venue": res["venue"].model_dump(mode="json"),
        "profile": res["profile"].model_dump(mode="json") if res["profile"] else None,
    }


@router.put("/venues/{venue_id}/profile")
async def upsert_venue_ops_profile_v3(
    venue_id: str,
    payload: VenueOpsProfileUpsertRequest,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    prof = await svc.upsert_profile(
        venue_id=venue_id,
        current_user=current_user,
        fields=payload.model_dump(exclude_none=True),
    )
    return prof.model_dump(mode="json")


@router.get("/venues/{venue_id}/availability")
async def list_venue_availability_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    await svc._require_owned_venue(venue_id, current_user)
    rules = await svc.ops_repo.list_recurring_rules(venue_id)
    slots = await svc.ops_repo.list_slots(venue_id, active_only=True)
    return {
        "venue_id": venue_id,
        "recurring_rules": [r.model_dump(mode="json") for r in rules],
        "active_slots": [s.model_dump(mode="json") for s in slots],
    }


@router.post("/venues/{venue_id}/availability/recurring", status_code=201)
async def add_recurring_availability_v3(
    venue_id: str,
    payload: RecurringRuleCreateRequest,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    rule = await svc.add_recurring_availability(
        venue_id=venue_id,
        current_user=current_user,
        day_of_week=payload.day_of_week,
        start_time=payload.start_time,
        end_time=payload.end_time,
        is_available=payload.is_available,
        notes=payload.notes,
    )
    return rule.model_dump(mode="json")


@router.post("/venues/{venue_id}/availability/slots", status_code=201)
async def create_availability_slot_v3(
    venue_id: str,
    payload: AvailabilitySlotCreateRequest,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    slot = await svc.block_or_reserve_slot(
        venue_id=venue_id,
        current_user=current_user,
        slot_type=payload.slot_type,
        start_utc=payload.start_utc,
        end_utc=payload.end_utc,
        setup_minutes=payload.setup_minutes,
        teardown_minutes=payload.teardown_minutes,
        reason=payload.reason,
        external_calendar_uid=payload.external_calendar_uid,
        idempotency_key=payload.idempotency_key,
        approval_id=payload.approval_id,
    )
    return slot.model_dump(mode="json")


@router.post("/venues/{venue_id}/availability/check")
async def check_venue_availability_v3(
    venue_id: str,
    payload: AvailabilityCheckRequest,
    current_user: UserRecord = Depends(require_pg_role(["provider", "organiser", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    return await svc.check_availability(
        venue_id=venue_id,
        start_utc=payload.start_utc,
        end_utc=payload.end_utc,
        expected_attendance=payload.expected_attendance,
        event_category=payload.event_category,
        current_user=current_user,
    )


@router.get("/booking-requests")
async def list_provider_booking_requests_v3(
    venue_id: Optional[str] = Query(None),
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = ProviderOperationsService(session)
    rows = await svc.ops_repo.list_booking_requests_for_provider(current_user.id, venue_id=venue_id)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/venues/{venue_id}/booking-requests", status_code=201)
async def submit_venue_booking_request_v3(
    venue_id: str,
    payload: BookingRequestCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "organiser", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    req = await svc.submit_booking_request(
        venue_id=venue_id,
        requester=current_user,
        title=payload.title,
        start_utc=payload.start_utc,
        end_utc=payload.end_utc,
        event_id=payload.event_id,
        performance_request_id=payload.performance_request_id,
        event_category=payload.event_category,
        expected_attendance=payload.expected_attendance,
        commercial_terms=payload.commercial_terms,
        hold_provisional=payload.hold_provisional,
        approval_id=payload.approval_id,
        idempotency_key=payload.idempotency_key,
    )
    return req.model_dump(mode="json")


@router.post("/booking-requests/{booking_request_id}/confirm")
async def confirm_venue_booking_request_v3(
    booking_request_id: str,
    payload: BookingConfirmPayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    req = await svc.confirm_booking_request(
        booking_request_id=booking_request_id,
        current_user=current_user,
        approval_id=payload.approval_id,
    )
    return req.model_dump(mode="json")


@router.post("/booking-requests/{booking_request_id}/cancel")
async def cancel_venue_booking_request_v3(
    booking_request_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "organiser", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    req = await svc.cancel_booking_request(
        booking_request_id=booking_request_id,
        current_user=current_user,
    )
    return req.model_dump(mode="json")


@router.post("/booking-requests/{booking_request_id}/reschedule")
async def reschedule_venue_booking_request_v3(
    booking_request_id: str,
    payload: BookingReschedulePayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    req = await svc.reschedule_booking_request(
        booking_request_id=booking_request_id,
        current_user=current_user,
        new_start_utc=payload.new_start_utc,
        new_end_utc=payload.new_end_utc,
        approval_id=payload.approval_id,
    )
    return req.model_dump(mode="json")


@router.get("/venues/{venue_id}/compliance")
async def get_venue_compliance_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    summary = await svc.get_compliance_summary(venue_id=venue_id, current_user=current_user)
    summary["documents"] = [d.model_dump(mode="json") for d in summary["documents"]]
    return summary


@router.post("/venues/{venue_id}/compliance", status_code=201)
async def add_venue_compliance_doc_v3(
    venue_id: str,
    payload: ComplianceDocCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    doc = await svc.add_compliance_document(
        venue_id=venue_id,
        current_user=current_user,
        doc_type=payload.doc_type,
        title=payload.title,
        issuing_authority=payload.issuing_authority,
        licence_number=payload.licence_number,
        issued_date=payload.issued_date,
        expiry_date=payload.expiry_date,
        file_reference=payload.file_reference,
        notes=payload.notes,
    )
    return doc.model_dump(mode="json")


@router.post("/compliance/{doc_id}/reminder")
async def schedule_compliance_reminder_v3(
    doc_id: str,
    payload: ComplianceReminderPayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    res = await svc.schedule_compliance_renewal_reminder(
        doc_id=doc_id,
        current_user=current_user,
        target_date=payload.target_date,
        target_time=payload.target_time,
        advance_hours=payload.advance_hours,
    )
    res["document"] = res["document"].model_dump(mode="json")
    return res


@router.get("/venues/{venue_id}/checklists")
async def list_venue_checklists_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = ProviderOperationsService(session)
    await svc._require_owned_venue(venue_id, current_user)
    rows = await svc.ops_repo.list_checklists(venue_id)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/venues/{venue_id}/checklists", status_code=201)
async def create_venue_checklist_v3(
    venue_id: str,
    payload: ChecklistCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    chk = await svc.generate_preparation_checklist(
        venue_id=venue_id,
        current_user=current_user,
        title=payload.title,
        required_equipment=payload.required_equipment,
        event_id=payload.event_id,
        booking_request_id=payload.booking_request_id,
    )
    return chk.model_dump(mode="json")


@router.get("/venues/{venue_id}/staff-tasks")
async def list_venue_staff_tasks_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = ProviderOperationsService(session)
    await svc._require_owned_venue(venue_id, current_user)
    rows = await svc.ops_repo.list_staff_tasks(venue_id)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/venues/{venue_id}/staff-tasks", status_code=201)
async def create_venue_staff_task_v3(
    venue_id: str,
    payload: StaffTaskCreatePayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    task = await svc.create_staff_task(
        venue_id=venue_id,
        current_user=current_user,
        assignee_name=payload.assignee_name,
        title=payload.title,
        description=payload.description,
        category=payload.category,
        due_date=payload.due_date,
        due_time=payload.due_time,
        event_id=payload.event_id,
        checklist_id=payload.checklist_id,
        assignee_id=payload.assignee_id,
    )
    return task.model_dump(mode="json")


@router.patch("/staff-tasks/{task_id}/status")
async def update_staff_task_status_v3(
    task_id: str,
    payload: StaffTaskStatusPayload,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    task = await svc.update_staff_task_status(
        task_id=task_id,
        current_user=current_user,
        status=payload.status,
    )
    return task.model_dump(mode="json")


@router.get("/venues/{venue_id}/settlements")
async def get_venue_settlements_v3(
    venue_id: str,
    current_user: UserRecord = Depends(require_pg_role(["provider", "admin"])),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = ProviderOperationsService(session)
    return await svc.get_venue_financial_summary(venue_id=venue_id, current_user=current_user)
