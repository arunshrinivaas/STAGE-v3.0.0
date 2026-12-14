"""PostgreSQL Autonomous Stage Provider Operations Service (Task 27.2).

Coordinates venue operational profiles, concurrency-safe availability & buffers,
booking request assessment/confirmation/cancellation/rescheduling, compliance
tracking, infrastructure checklists, staff tasks, UCG calendar sync, and
deterministic Model 1/2/3 financial settlement visibility.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.pg_tools_base import verify_persisted_approval
from app.repositories.agentic import AgenticRepository
from app.repositories.civic_cases import CivicCasesRepository
from app.repositories.events import EventsRepository
from app.repositories.financial_settlements import FinancialSettlementsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.provider_operations import (
    ProviderOperationsRepository,
    SlotType,
    StaffTaskStatus,
    VenueAvailabilitySlotRecord,
    VenueBookingRequestRecord,
    VenueComplianceDocumentRecord,
    VenueOperationsProfileRecord,
    VenuePreparationChecklistRecord,
    VenueSlotConflictError,
    VenueStaffTaskRecord,
)
from app.repositories.stage_venues import StageVenueRecord, StageVenuesRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.timezone_service import get_user_timezone, parse_local_date_time_to_utc, utc_to_local


class ProviderOperationsService:
    """Orchestrates provider-owned venue operations within authorised autonomy boundaries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.venues_repo = StageVenuesRepository(session)
        self.ops_repo = ProviderOperationsRepository(session)
        self.events_repo = EventsRepository(session)
        self.settlements_repo = FinancialSettlementsRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.agentic_repo = AgenticRepository(session)
        self.civic_cases_repo = CivicCasesRepository(session)
        self.policy = PolicyEngineService(session)

    async def _require_owned_venue(self, venue_id: str, current_user: UserRecord) -> StageVenueRecord:
        venue = await self.venues_repo.get_by_id(venue_id)
        if venue is None:
            raise HTTPException(status_code=404, detail="Venue not found.")
        if current_user.role != "admin" and venue.provider_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this venue.")
        return venue

    # --- 1. Operational Profile ---
    async def get_profile(self, *, venue_id: str, current_user: UserRecord) -> Dict[str, Any]:
        venue = await self._require_owned_venue(venue_id, current_user)
        profile = await self.ops_repo.get_profile(venue_id)
        return {
            "venue": venue,
            "profile": profile,
        }

    async def upsert_profile(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        fields: Dict[str, Any],
    ) -> VenueOperationsProfileRecord:
        venue = await self._require_owned_venue(venue_id, current_user)
        return await self.ops_repo.upsert_profile(
            venue_id=venue_id,
            provider_id=venue.provider_id or current_user.id,
            fields=fields,
        )

    # --- 2. Availability & Conflict Detection ---
    async def add_recurring_availability(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        day_of_week: int,
        start_time: str,
        end_time: str,
        is_available: bool = True,
        notes: Optional[str] = None,
    ):
        venue = await self._require_owned_venue(venue_id, current_user)
        return await self.ops_repo.add_recurring_rule(
            venue_id=venue_id,
            provider_id=venue.provider_id or current_user.id,
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
            is_available=is_available,
            notes=notes,
        )

    async def block_or_reserve_slot(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        slot_type: SlotType,
        start_utc: datetime,
        end_utc: datetime,
        setup_minutes: Optional[int] = None,
        teardown_minutes: Optional[int] = None,
        reason: Optional[str] = None,
        external_calendar_uid: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        approval_id: Optional[str] = None,
    ) -> VenueAvailabilitySlotRecord:
        venue = await self._require_owned_venue(venue_id, current_user)
        if slot_type in ("CONFIRMED_BOOKING", "PROVISIONAL_HOLD") and not approval_id:
            raise HTTPException(
                status_code=409,
                detail="Explicit persisted approval (approval_id) is required for consequential booking slots.",
            )
        try:
            async with self.session.begin_nested():
                if approval_id is not None:
                    await verify_persisted_approval(
                        self.session,
                        approval_id=approval_id,
                        authorized_user_ids=[venue.provider_id or current_user.id],
                        expected_tool_name="pg_manage_venue_availability_block",
                        expected_specialist_agent="stage_provider_ops",
                        expected_action_categories=("availability_block", "booking_confirmation"),
                        expected_resource_keys={"venue_id": venue_id},
                        consume=True,
                    )
                profile = await self.ops_repo.get_profile(venue_id)
                smin = setup_minutes if setup_minutes is not None else (profile.setup_buffer_minutes if profile else 0)
                tmin = teardown_minutes if teardown_minutes is not None else (profile.teardown_buffer_minutes if profile else 0)
                if slot_type in ("BLOCKED", "EXTERNAL_CALENDAR", "EXCEPTION_OPEN"):
                    smin = setup_minutes or 0
                    tmin = teardown_minutes or 0
                return await self.ops_repo.create_slot_atomic(
                    venue_id=venue_id,
                    provider_id=venue.provider_id or current_user.id,
                    slot_type=slot_type,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    setup_minutes=smin,
                    teardown_minutes=tmin,
                    external_calendar_uid=external_calendar_uid,
                    reason=reason,
                    idempotency_key=idempotency_key,
                )
        except VenueSlotConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def check_availability(
        self,
        *,
        venue_id: str,
        start_utc: datetime,
        end_utc: datetime,
        expected_attendance: Optional[int] = None,
        event_category: Optional[str] = None,
        current_user: Optional[UserRecord] = None,
    ) -> Dict[str, Any]:
        venue = await self.venues_repo.get_by_id(venue_id)
        if venue is None:
            raise HTTPException(status_code=404, detail="Venue not found.")
        is_owner_or_admin = (
            current_user is not None
            and (current_user.role == "admin" or venue.provider_id == current_user.id)
        )
        is_pub = bool(venue.is_published) and (venue.status == "published")
        if not is_pub and not is_owner_or_admin:
            raise HTTPException(status_code=404, detail="Venue not found.")
        profile = await self.ops_repo.get_profile(venue_id)

        sbuf = profile.setup_buffer_minutes if profile else 60
        tbuf = profile.teardown_buffer_minutes if profile else 45
        eff_start = start_utc - timedelta(minutes=sbuf)
        eff_end = end_utc + timedelta(minutes=tbuf)

        conflicts: List[Dict[str, Any]] = []
        constraint_violations: List[str] = []

        # Slot / buffer overlap check
        active_slots = await self.ops_repo.list_slots(venue_id, active_only=True)
        for s in active_slots:
            if s.slot_type == "EXCEPTION_OPEN":
                continue
            if s.effective_start_utc < eff_end and s.effective_end_utc > eff_start:
                conflicts.append(
                    {
                        "slot_id": s.id if is_owner_or_admin else None,
                        "slot_type": s.slot_type,
                        "effective_start_utc": s.effective_start_utc.isoformat(),
                        "effective_end_utc": s.effective_end_utc.isoformat(),
                        "reason": s.reason if is_owner_or_admin else "Unavailable",
                    }
                )

        # Capacity check
        max_cap = (profile.max_capacity if profile and profile.max_capacity else None) or max(
            venue.seated_capacity, venue.standing_capacity
        )
        if expected_attendance is not None and max_cap and expected_attendance > max_cap:
            constraint_violations.append(
                f"Expected attendance ({expected_attendance}) exceeds venue maximum capacity ({max_cap})."
            )

        # Category check
        permitted = (profile.permitted_categories_json if profile else None) or venue.suitable_categories
        if event_category and permitted:
            if not any(event_category.lower() in c.lower() or c.lower() in event_category.lower() for c in permitted):
                constraint_violations.append(
                    f"Event category '{event_category}' is outside permitted categories ({', '.join(permitted)})."
                )

        # Minimum notice check
        if profile and profile.min_booking_notice_hours:
            hours_ahead = (start_utc - datetime.now(timezone.utc)).total_seconds() / 3600.0
            if hours_ahead < profile.min_booking_notice_hours:
                constraint_violations.append(
                    f"Booking notice ({hours_ahead:.1f}h) is below minimum required ({profile.min_booking_notice_hours}h)."
                )

        return {
            "venue_id": venue_id,
            "available": len(conflicts) == 0 and len(constraint_violations) == 0,
            "setup_buffer_minutes": sbuf,
            "teardown_buffer_minutes": tbuf,
            "effective_start_utc": eff_start.isoformat(),
            "effective_end_utc": eff_end.isoformat(),
            "conflicts": conflicts,
            "constraint_violations": constraint_violations,
        }

    # --- 3. Booking Request Coordination ---
    async def submit_booking_request(
        self,
        *,
        venue_id: str,
        requester: UserRecord,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        event_id: Optional[str] = None,
        performance_request_id: Optional[str] = None,
        event_category: Optional[str] = None,
        expected_attendance: Optional[int] = None,
        commercial_terms: Optional[Dict[str, Any]] = None,
        hold_provisional: bool = False,
        approval_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> VenueBookingRequestRecord:
        venue = await self.venues_repo.get_by_id(venue_id)
        if venue is None:
            raise HTTPException(status_code=404, detail="Venue not found.")
        is_owner_or_admin = requester.role == "admin" or venue.provider_id == requester.id
        is_pub = bool(venue.is_published) and (venue.status == "published")
        if not is_pub and not is_owner_or_admin:
            raise HTTPException(status_code=404, detail="Venue not found.")
        provider_id = venue.provider_id or requester.id

        assessment = await self.check_availability(
            venue_id=venue_id,
            start_utc=start_utc,
            end_utc=end_utc,
            expected_attendance=expected_attendance,
            event_category=event_category,
            current_user=requester,
        )

        slot_id: Optional[str] = None
        status: str = "AWAITING_PROVIDER_APPROVAL" if not assessment["available"] else "REQUESTED"
        if hold_provisional and assessment["available"]:
            latest_venue = await self.venues_repo.get_by_id(venue_id)
            if latest_venue is None or (
                (not latest_venue.is_published or latest_venue.status != "published")
                and not is_owner_or_admin
            ):
                raise HTTPException(status_code=404, detail="Venue not found.")
            if not approval_id:
                raise HTTPException(
                    status_code=409,
                    detail="Provider approval (approval_id) is required to place a provisional venue hold.",
                )
            try:
                async with self.session.begin_nested():
                    await verify_persisted_approval(
                        self.session,
                        approval_id=approval_id,
                        authorized_user_ids=[provider_id],
                        expected_tool_name="pg_manage_venue_availability_block",
                        expected_specialist_agent="stage_provider_ops",
                        expected_action_categories=(
                            "availability_block",
                            "venue_availability_block",
                            "provisional_hold",
                        ),
                        expected_resource_keys={"venue_id": venue_id},
                        consume=True,
                    )
                    slot = await self.ops_repo.create_slot_atomic(
                        venue_id=venue_id,
                        provider_id=provider_id,
                        slot_type="PROVISIONAL_HOLD",
                        start_utc=start_utc,
                        end_utc=end_utc,
                        setup_minutes=assessment["setup_buffer_minutes"],
                        teardown_minutes=assessment["teardown_buffer_minutes"],
                        event_id=event_id,
                        reason=f"Provisional hold for '{title}'",
                        idempotency_key=f"hold:{idempotency_key}" if idempotency_key else None,
                        require_published_or_owner_id=None if requester.role == "admin" else requester.id,
                    )
                slot_id = slot.id
                status = "PROVISIONAL"
            except VenueSlotConflictError as exc:
                msg_lower = str(exc).lower()
                if "not found" in msg_lower or "not published" in msg_lower:
                    raise HTTPException(status_code=404, detail="Venue not found.") from exc
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        proposal = {
            "venue_id": venue_id,
            "venue_name": venue.name,
            "proposed_window_utc": {"start": start_utc.isoformat(), "end": end_utc.isoformat()},
            "buffers": {
                "setup_minutes": assessment["setup_buffer_minutes"],
                "teardown_minutes": assessment["teardown_buffer_minutes"],
            },
            "requires_provider_approval": True,
        }

        return await self.ops_repo.create_booking_request(
            venue_id=venue_id,
            provider_id=provider_id,
            requester_id=requester.id,
            event_id=event_id,
            performance_request_id=performance_request_id,
            title=title,
            event_category=event_category,
            expected_attendance=expected_attendance,
            start_utc=start_utc,
            end_utc=end_utc,
            status=status,  # type: ignore[arg-type]
            assessment_json=assessment,
            proposal_json=proposal,
            commercial_terms_json=commercial_terms or {},
            slot_id=slot_id,
            idempotency_key=idempotency_key,
        )

    async def confirm_booking_request(
        self,
        *,
        booking_request_id: str,
        current_user: UserRecord,
        approval_id: Optional[str] = None,
    ) -> VenueBookingRequestRecord:
        req = await self.ops_repo.get_booking_request(booking_request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Booking request not found.")
        if current_user.role != "admin" and req.provider_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this venue booking request.")

        if req.status == "CONFIRMED":
            return req

        profile = await self.ops_repo.get_profile(req.venue_id)
        autonomy = (profile.autonomy_policy_json if profile else {}) or {}

        # Release provisional hold if this request already owns one before re-checking
        if req.slot_id:
            await self.ops_repo.release_slot(req.slot_id)

        check = await self.check_availability(
            venue_id=req.venue_id,
            start_utc=req.start_utc,
            end_utc=req.end_utc,
            expected_attendance=req.expected_attendance,
            event_category=req.event_category,
            current_user=current_user,
        )
        if not check["available"]:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot confirm booking: conflicts={check['conflicts']}, violations={check['constraint_violations']}",
            )

        # All booking confirmations require explicit persisted approval; autonomy flags cannot bypass.
        if not approval_id:
            await self.ops_repo.update_booking_request_status(
                booking_request_id=req.id,
                status="AWAITING_PROVIDER_APPROVAL",
            )
            raise HTTPException(
                status_code=409,
                detail="Provider approval (approval_id) is required to confirm this venue booking.",
            )
        try:
            async with self.session.begin_nested():
                await verify_persisted_approval(
                    self.session,
                    approval_id=approval_id,
                    authorized_user_ids=[req.provider_id],
                    expected_tool_name="pg_confirm_venue_booking",
                    expected_specialist_agent="stage_provider_ops",
                    expected_action_categories=("booking_confirmation",),
                    expected_resource_keys={"booking_request_id": req.id},
                    consume=True,
                )
                slot = await self.ops_repo.create_slot_atomic(
                    venue_id=req.venue_id,
                    provider_id=req.provider_id,
                    slot_type="CONFIRMED_BOOKING",
                    start_utc=req.start_utc,
                    end_utc=req.end_utc,
                    setup_minutes=check["setup_buffer_minutes"],
                    teardown_minutes=check["teardown_buffer_minutes"],
                    booking_request_id=req.id,
                    event_id=req.event_id,
                    reason=f"Confirmed booking: {req.title}",
                    idempotency_key=f"confirm:{req.id}",
                )
        except VenueSlotConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        updated = await self.ops_repo.update_booking_request_status(
            booking_request_id=req.id,
            status="CONFIRMED",
            approval_id=approval_id,
            slot_id=slot.id,
        )
        return updated

    async def cancel_booking_request(
        self,
        *,
        booking_request_id: str,
        current_user: UserRecord,
    ) -> VenueBookingRequestRecord:
        req = await self.ops_repo.get_booking_request(booking_request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Booking request not found.")
        if current_user.role != "admin" and req.provider_id != current_user.id and req.requester_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: Not authorized to cancel this booking request.")

        if req.slot_id:
            await self.ops_repo.release_slot(req.slot_id)
        return await self.ops_repo.update_booking_request_status(
            booking_request_id=req.id,
            status="CANCELLED",
        )

    async def reschedule_booking_request(
        self,
        *,
        booking_request_id: str,
        current_user: UserRecord,
        new_start_utc: datetime,
        new_end_utc: datetime,
        approval_id: Optional[str] = None,
    ) -> VenueBookingRequestRecord:
        req = await self.ops_repo.get_booking_request(booking_request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Booking request not found.")
        if current_user.role != "admin" and req.provider_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this booking request.")

        # All booking reschedules require explicit persisted approval; autonomy flags cannot bypass.
        if not approval_id:
            raise HTTPException(
                status_code=409,
                detail="Provider approval (approval_id) is required to reschedule this booking.",
            )

        async with self.session.begin_nested():
            await verify_persisted_approval(
                self.session,
                approval_id=approval_id,
                authorized_user_ids=[req.provider_id],
                expected_tool_name="pg_confirm_venue_booking",
                expected_specialist_agent="stage_provider_ops",
                expected_action_categories=("booking_confirmation", "booking_reschedule"),
                expected_resource_keys={"booking_request_id": req.id},
                consume=True,
            )

            if req.slot_id:
                await self.ops_repo.release_slot(req.slot_id)

            check = await self.check_availability(
                venue_id=req.venue_id,
                start_utc=new_start_utc,
                end_utc=new_end_utc,
                expected_attendance=req.expected_attendance,
                event_category=req.event_category,
                current_user=current_user,
            )
            if not check["available"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot reschedule: conflicts={check['conflicts']}, violations={check['constraint_violations']}",
                )

            new_slot = await self.ops_repo.create_slot_atomic(
                venue_id=req.venue_id,
                provider_id=req.provider_id,
                slot_type="CONFIRMED_BOOKING" if req.status == "CONFIRMED" else "PROVISIONAL_HOLD",
                start_utc=new_start_utc,
                end_utc=new_end_utc,
                setup_minutes=check["setup_buffer_minutes"],
                teardown_minutes=check["teardown_buffer_minutes"],
                booking_request_id=req.id,
                event_id=req.event_id,
                reason=f"Rescheduled: {req.title}",
            )
            return await self.ops_repo.update_booking_request_status(
                booking_request_id=req.id,
                status=req.status,
                slot_id=new_slot.id,
                start_utc=new_start_utc,
                end_utc=new_end_utc,
            )

    # --- 4. Venue Compliance Management (Task 27.1 Integration) ---
    async def add_compliance_document(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        doc_type: str,
        title: str,
        issuing_authority: Optional[str] = None,
        licence_number: Optional[str] = None,
        issued_date: Optional[str] = None,
        expiry_date: Optional[str] = None,
        file_reference: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> VenueComplianceDocumentRecord:
        venue = await self._require_owned_venue(venue_id, current_user)
        # Never mark verified merely because uploaded
        return await self.ops_repo.create_compliance_doc(
            venue_id=venue_id,
            provider_id=venue.provider_id or current_user.id,
            doc_type=doc_type,
            title=title,
            issuing_authority=issuing_authority,
            licence_number=licence_number,
            issued_date=issued_date,
            expiry_date=expiry_date,
            verification_status="UNVERIFIED",
            file_reference=file_reference,
            notes=notes,
        )

    async def schedule_compliance_renewal_reminder(
        self,
        *,
        doc_id: str,
        current_user: UserRecord,
        target_date: str,
        target_time: str = "09:00",
        advance_hours: int = 48,
    ) -> Dict[str, Any]:
        doc = await self.ops_repo.get_compliance_doc(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Compliance document not found.")
        await self._require_owned_venue(doc.venue_id, current_user)

        user_tz = await get_user_timezone(self.session, current_user.id)
        utc_dt = parse_local_date_time_to_utc(target_date, target_time, user_tz)
        local_dt = utc_to_local(utc_dt, user_tz)

        reminder = await self.reminders_repo.create_reminder(
            reminder_id=f"rem-{uuid.uuid4().hex[:12]}",
            user_id=current_user.id,
            title=f"Renew venue licence: {doc.title}",
            category="civic_deadline",
            target_date=target_date,
            target_time=target_time,
            target_timestamp=utc_dt.isoformat(),
            venue=doc.venue_id,
            status="pending",
            advance_hours=advance_hours,
        )
        updated_doc = await self.ops_repo.update_compliance_doc_reminder(doc.id, reminder.id)
        return {
            "document": updated_doc,
            "reminder_id": reminder.id,
            "timezone": user_tz,
            "local_iso": local_dt.isoformat(),
        }

    async def get_compliance_summary(self, *, venue_id: str, current_user: UserRecord) -> Dict[str, Any]:
        await self._require_owned_venue(venue_id, current_user)
        docs = await self.ops_repo.list_compliance_docs(venue_id)
        today_str = datetime.now(timezone.utc).date().isoformat()
        expired = [d for d in docs if d.expiry_date and d.expiry_date < today_str]
        unverified = [d for d in docs if d.verification_status != "VERIFIED"]
        return {
            "venue_id": venue_id,
            "total_documents": len(docs),
            "expired_count": len(expired),
            "unverified_count": len(unverified),
            "documents": docs,
            "event_legal_clearance_granted": False,  # Venue compliance alone never clears an event
            "disclaimer": (
                "Venue-level compliance records support event preparation but do not grant "
                "event-specific civic clearance (handled per event via Task 27.1 CivicPermissionService)."
            ),
        }

    # --- 5. Infrastructure Preparation & Staff Coordination ---
    async def generate_preparation_checklist(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        title: str,
        required_equipment: Optional[List[str]] = None,
        event_id: Optional[str] = None,
        booking_request_id: Optional[str] = None,
    ) -> VenuePreparationChecklistRecord:
        venue = await self._require_owned_venue(venue_id, current_user)
        profile = await self.ops_repo.get_profile(venue_id)
        confirmed_items = {
            str(e.get("name", "")).lower()
            for e in (profile.available_equipment_json if profile else [])
        }
        confirmed_items.update(a.lower() for a in venue.amenities)

        requested = required_equipment or [
            "PA Sound System",
            "Stage Lighting Rig",
            "Microphones & Stands",
            "Green Room / Backstage Access",
        ]
        items: List[Dict[str, Any]] = []
        missing: List[str] = []
        for req_name in requested:
            is_confirmed = any(req_name.lower() in c or c in req_name.lower() for c in confirmed_items if c)
            items.append(
                {
                    "item": req_name,
                    "source": "provider_confirmed" if is_confirmed else "ai_inferred_requirement",
                    "available_at_venue": is_confirmed,
                    "installed_and_inspected": False,  # Requires human confirmation
                }
            )
            if not is_confirmed:
                missing.append(req_name)

        return await self.ops_repo.create_checklist(
            venue_id=venue_id,
            provider_id=venue.provider_id or current_user.id,
            event_id=event_id,
            booking_request_id=booking_request_id,
            title=title,
            items_json=items,
            missing_infrastructure_json=missing,
            readiness_status="BLOCKED" if missing else "PENDING",
        )

    async def create_staff_task(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
        assignee_name: str,
        title: str,
        description: Optional[str] = None,
        category: str = "general",
        due_date: Optional[str] = None,
        due_time: str = "09:00",
        event_id: Optional[str] = None,
        checklist_id: Optional[str] = None,
        assignee_id: Optional[str] = None,
    ) -> VenueStaffTaskRecord:
        venue = await self._require_owned_venue(venue_id, current_user)
        due_utc: Optional[datetime] = None
        reminder_id: Optional[str] = None
        if due_date:
            user_tz = await get_user_timezone(self.session, current_user.id)
            due_utc = parse_local_date_time_to_utc(due_date, due_time, user_tz)
            rem = await self.reminders_repo.create_reminder(
                reminder_id=f"rem-{uuid.uuid4().hex[:12]}",
                user_id=current_user.id,
                title=f"[{venue.name}] {title} ({assignee_name})",
                category="schedule",
                target_date=due_date,
                target_time=due_time,
                target_timestamp=due_utc.isoformat(),
                venue=venue.name,
                status="pending",
                advance_hours=12,
            )
            reminder_id = rem.id

        return await self.ops_repo.create_staff_task(
            venue_id=venue_id,
            provider_id=venue.provider_id or current_user.id,
            assignee_name=assignee_name,
            title=title,
            description=description,
            category=category,
            due_utc=due_utc,
            event_id=event_id,
            checklist_id=checklist_id,
            assignee_id=assignee_id,
            reminder_id=reminder_id,
        )

    async def update_staff_task_status(
        self,
        *,
        task_id: str,
        current_user: UserRecord,
        status: StaffTaskStatus,
    ) -> VenueStaffTaskRecord:
        task = await self.ops_repo.get_staff_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Staff task not found.")
        if current_user.role != "admin" and task.provider_id != current_user.id and task.assignee_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: Not authorized to update this staff task.")
        return await self.ops_repo.update_staff_task_status(
            task_id=task_id,
            status=status,
            confirmed_by=current_user.id if status == "COMPLETED" else None,
        )

    # --- 6. Financial Settlement Visibility & Reconciliation ---
    async def get_venue_financial_summary(
        self,
        *,
        venue_id: str,
        current_user: UserRecord,
    ) -> Dict[str, Any]:
        venue = await self._require_owned_venue(venue_id, current_user)
        res = await self.session.execute(
            text(
                """
                SELECT id, title, event_model, status
                FROM events
                WHERE venue_id = :vid
                ORDER BY created_at DESC
                """
            ),
            {"vid": venue_id},
        )
        events = [dict(r) for r in res.mappings().all()]

        total_venue_revenue = Decimal("0.00")
        total_cause_allocation = Decimal("0.00")
        total_performer_allocation = Decimal("0.00")
        event_breakdowns: List[Dict[str, Any]] = []
        discrepancies: List[str] = []

        for ev in events:
            settlements = await self.settlements_repo.list_by_event(event_id=ev["id"])
            ev_venue = Decimal("0.00")
            ev_cause = Decimal("0.00")
            ev_perf = Decimal("0.00")
            for s in settlements:
                alloc = await self.settlements_repo.get_allocation(s.id)
                if alloc is None:
                    discrepancies.append(f"Settlement {s.id} for event {ev['id']} is missing an allocation record.")
                    continue
                if ev["event_model"] == "model_1_commercial":
                    ev_venue += Decimal(str(alloc.venue_share))
                    ev_cause += Decimal(str(alloc.cause_share))
                    ev_perf += Decimal(str(alloc.performer_share))
                elif ev["event_model"] == "model_3_cause_driven":
                    # Voluntary donations remain separate from venue revenue (100% cause)
                    ev_cause += Decimal(str(alloc.cause_share))
                    if Decimal(str(alloc.venue_share)) > Decimal("0.00"):
                        discrepancies.append(f"Model 3 event {ev['id']} has non-zero venue_share in settlement {s.id}.")
                # Model 2 free-entry events generate 0.00 ticket revenue

            total_venue_revenue += ev_venue
            total_cause_allocation += ev_cause
            total_performer_allocation += ev_perf
            event_breakdowns.append(
                {
                    "event_id": ev["id"],
                    "title": ev["title"],
                    "event_model": ev["event_model"],
                    "venue_revenue": str(ev_venue),
                    "cause_allocation": str(ev_cause),
                    "performer_allocation": str(ev_perf),
                    "settlement_count": len(settlements),
                }
            )

        return {
            "venue_id": venue_id,
            "venue_name": venue.name,
            "total_venue_revenue": str(total_venue_revenue),
            "total_cause_allocation": str(total_cause_allocation),
            "total_performer_allocation": str(total_performer_allocation),
            "event_breakdowns": event_breakdowns,
            "discrepancies": discrepancies,
            "simulated_ledger_only": True,
            "notice": "Figures reflect PostgreSQL deterministic settlement allocations. No live bank payout is executed.",
        }
