"""PostgreSQL-backed v3 Event-to-Booking, Digital Pass & Check-in Router (Task 18A).

Exposed strictly under `/api/v3` without altering legacy SQLite endpoints.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_frontend_url

from app.repositories import DigitalPassRecord, EventAttendanceSummary, EventRecord, UserRecord
from app.repositories.exceptions import RepositoryError
from app.schemas.booking import BookingCancelRequest, BookingCreate, BookingResponse
from app.services.pg_auth import get_pg_current_user, get_pg_db_required, require_pg_role
from app.services.pg_booking_workflow import PostgresBookingWorkflowService

router = APIRouter(prefix="/api/v3", tags=["Bookings & Passes v3 (PostgreSQL)"])


class V3CheckInRequest(BaseModel):
    token: str = Field(..., min_length=1)
    device_info: Optional[str] = "web-scanner"


class V3BookingCreatedResponse(BaseModel):
    booking: BookingResponse
    passes: List[DigitalPassRecord]


def _get_workflow_service(
    session: AsyncSession = Depends(get_pg_db_required),
) -> PostgresBookingWorkflowService:
    return PostgresBookingWorkflowService(session)


@router.post("/bookings", response_model=V3BookingCreatedResponse, status_code=201)
async def v3_create_booking(
    payload: BookingCreate,
    current_user: UserRecord = Depends(require_pg_role(["audience"])),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        booking, passes = await service.create_booking_and_issue_passes(
            payload=payload,
            authenticated_user=current_user,
        )
        return V3BookingCreatedResponse(booking=booking, passes=passes)
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL booking service is unavailable.")


@router.get("/bookings", response_model=List[BookingResponse])
async def v3_list_bookings(
    event_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        return await service.list_bookings_for_user(
            authenticated_user=current_user,
            event_id=event_id,
            limit=limit,
            offset=offset,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL booking service is unavailable.")


@router.get("/bookings/{booking_id}", response_model=BookingResponse)
async def v3_get_booking(
    booking_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        return await service.get_booking_for_user(
            booking_id=booking_id,
            authenticated_user=current_user,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL booking service is unavailable.")


@router.post("/bookings/{booking_id}/cancel", response_model=BookingResponse)
async def v3_cancel_booking(
    booking_id: str,
    payload: Optional[BookingCancelRequest] = None,
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        return await service.cancel_booking_workflow(
            booking_id=booking_id,
            reason=payload.reason if payload else None,
            authenticated_user=current_user,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL booking service is unavailable.")


@router.get("/bookings/{booking_id}/passes", response_model=List[DigitalPassRecord])
async def v3_get_booking_passes(
    booking_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        return await service.list_passes_for_booking(
            booking_id=booking_id,
            authenticated_user=current_user,
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL pass service is unavailable.")


@router.get("/passes/my-passes", response_model=List[DigitalPassRecord])
async def v3_get_my_passes(
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    try:
        return await service.list_my_passes(authenticated_user=current_user)
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL pass service is unavailable.")


@router.get("/passes/my-passes/details")
async def v3_get_my_passes_details(
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
) -> List[Dict[str, Any]]:
    """Return enriched DigitalPassItem camelCase records from PostgreSQL."""
    try:
        base_query = """
            SELECT p.id AS pass_id, p.booking_id, p.event_id, p.user_id, p.booking_code,
                   p.pass_index,
                   COALESCE(p.attendee_name, b.attendee_name) AS pass_attendee_name,
                   COALESCE(p.attendee_email, b.attendee_email) AS pass_attendee_email,
                   p.attendee_age,
                   p.verification_token, p.status AS pass_status,
                   p.issued_at, p.used_at,
                   b.ticket_count, b.total_paid,
                   b.linked_cause_name, b.cause_contribution_amount, b.booked_at,
                   e.title AS event_title, e.date AS event_date, e.time AS event_time,
                   e.venue_name, e.city, e.image_url, e.art_form, e.sub_genre
            FROM digital_passes p
            JOIN bookings b ON p.booking_id = b.id
            JOIN events e ON p.event_id = e.id
        """
        params: Dict[str, Any] = {}
        if current_user.role != "admin":
            base_query += " WHERE (p.user_id = :user_id OR LOWER(b.attendee_email) = LOWER(:email))"
            params = {"user_id": current_user.id, "email": current_user.email.strip()}
        base_query += " ORDER BY p.issued_at DESC, p.pass_index ASC"

        rows = (await service.session.execute(text(base_query), params)).mappings().all()
        frontend_base = get_frontend_url()
        results: List[Dict[str, Any]] = []
        for r in rows:
            verification_token = r["verification_token"]
            ticket_count = max(1, int(r["ticket_count"] or 1))
            results.append({
                "passId": r["pass_id"],
                "bookingId": r["booking_id"],
                "eventId": r["event_id"],
                "bookingCode": r["booking_code"],
                "passIndex": r["pass_index"],
                "verificationToken": verification_token,
                "verificationUrl": f"{frontend_base}/verify-pass?token={verification_token}",
                "status": r["pass_status"],
                "issuedAt": r["issued_at"].isoformat() if hasattr(r["issued_at"], "isoformat") else str(r["issued_at"] or ""),
                "usedAt": r["used_at"].isoformat() if hasattr(r["used_at"], "isoformat") else (str(r["used_at"]) if r["used_at"] else None),
                "ticketCount": 1,
                "bookingTicketCount": ticket_count,
                "totalPaid": round(float(r["total_paid"] or 0) / ticket_count, 2),
                "attendeeName": r["pass_attendee_name"],
                "attendeeEmail": r["pass_attendee_email"],
                "attendeeAge": r["attendee_age"],
                "linkedCauseName": r["linked_cause_name"],
                "causeContributionAmount": float(r["cause_contribution_amount"] or 0),
                "bookedAt": r["booked_at"].isoformat() if hasattr(r["booked_at"], "isoformat") else str(r["booked_at"] or ""),
                "eventTitle": r["event_title"],
                "eventDate": r["event_date"],
                "eventTime": r["event_time"],
                "venueName": r["venue_name"],
                "city": r["city"],
                "imageUrl": r["image_url"],
                "artForm": r["art_form"],
                "subGenre": r["sub_genre"],
            })
        return results
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL pass details service is unavailable.")


@router.post("/passes/check-in")
async def v3_checkin_pass(
    payload: V3CheckInRequest,
    scanner_user: UserRecord = Depends(require_pg_role(["provider", "organiser"])),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
) -> Dict[str, Any]:
    try:
        result = await service.checkin_pass_workflow(
            verification_token=payload.token.strip(),
            device_info=payload.device_info,
            scanner_user=scanner_user,
        )
        if not result.admitted:
            if result.checkin is not None:
                await service.session.commit()
            raise HTTPException(status_code=result.http_status, detail=result.message)
        return {
            "status": "success",
            "message": result.message,
            "passDetails": result.pass_record.model_dump(mode="json") if result.pass_record else None,
            "checkin": result.checkin.model_dump(mode="json") if result.checkin else None,
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL check-in service is unavailable.")


@router.get("/events/{event_id}/attendance", response_model=EventAttendanceSummary)
async def v3_get_event_attendance(
    event_id: str,
    scanner_user: UserRecord = Depends(require_pg_role(["provider", "organiser"])),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
):
    del scanner_user
    try:
        return await service.get_event_attendance(event_id=event_id)
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL check-in service is unavailable.")


@router.get("/passes/booking/{booking_id}")
async def v3_get_pass_for_booking(
    booking_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
) -> Dict[str, Any]:
    try:
        passes = await service.list_passes_for_booking(
            booking_id=booking_id,
            authenticated_user=current_user,
        )
        if not passes:
            raise HTTPException(status_code=404, detail="Digital pass not found for booking.")
        serialized = [p.model_dump(mode="json") for p in passes]
        primary = dict(serialized[0])
        primary["passes"] = serialized
        return primary
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL pass service is unavailable.")


@router.get("/passes/verify/{token}")
async def v3_verify_pass_token(
    token: str,
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
) -> Dict[str, Any]:
    try:
        pass_rec = await service.passes.get_by_verification_token(token.strip())
        if pass_rec is None:
            return {
                "valid": False,
                "status": "invalid",
                "message": "Invalid or unrecognized pass verification token.",
                "passDetails": None,
            }
        ev = await service.events.get_by_id(pass_rec.event_id)
        is_valid = pass_rec.status == "valid"
        return {
            "valid": is_valid,
            "status": pass_rec.status,
            "message": f"Pass is {pass_rec.status.upper()}",
            "passDetails": {
                "passId": pass_rec.id,
                "bookingId": pass_rec.booking_id,
                "bookingCode": pass_rec.booking_code,
                "eventId": pass_rec.event_id,
                "eventTitle": ev.title if ev else None,
                "eventDate": ev.date if ev else None,
                "eventTime": ev.time if ev else None,
                "venueName": ev.venue_name if ev else None,
                "status": pass_rec.status,
                "passIndex": pass_rec.pass_index,
                "usedAt": pass_rec.used_at.isoformat() if pass_rec.used_at else None,
            },
        }
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL pass verification service is unavailable.")


@router.get("/passes/audit/check-ins")
async def v3_list_checkin_audits(
    limit: int = 50,
    scanner_user: UserRecord = Depends(require_pg_role(["provider", "organiser"])),
    service: PostgresBookingWorkflowService = Depends(_get_workflow_service),
) -> List[Dict[str, Any]]:
    try:
        records = await service.checkins.list_by_venue_or_provider(
            provider_id=None if scanner_user.role == "admin" else scanner_user.id,
            limit=max(1, min(limit, 200)),
        )
        return [r.model_dump(mode="json") for r in records]
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL check-in audit service is unavailable.")
