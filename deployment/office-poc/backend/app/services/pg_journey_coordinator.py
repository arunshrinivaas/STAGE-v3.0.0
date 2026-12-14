"""Milestone 25: Autonomous Cross-Application Coordination Engine (PostgreSQL-native).

Coordinates confirmed bookings across Calendar, Reminders, Notes, Apple Maps, and Gmail
using bounded specialist responsibilities, consolidated approval, idempotent outbox triggers,
durable per-action state, partial-failure isolation, and lifecycle change synchronization.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.journeys import JourneyRepository, compute_payload_hash
from app.repositories.users import UserRepository
from app.services.journey_dag_engine import (
    AgentExecutionResult,
    build_action_dependencies,
    execute_journey_dag,
)
from app.services.pg_comms_engine import (
    AutonomousCommsService,
    EmailProviderProtocol,
    compute_message_content_hash,
)
from app.services.travel_intelligence import TravelIntelligenceService
from app.ucg.gateway import ucg_gateway
from daemon.adapters.macos_maps import AppleMapsAdapter

logger = logging.getLogger("pg_journey_coordinator")

AdapterDispatcher = Callable[[str, str, str, Dict[str, Any]], Awaitable[Dict[str, Any]]]


class _UncertainOutcomeDispatchError(Exception):
    """Raised when Gmail send outcome is uncertain and automatic resend must be blocked."""


def _parse_event_window(date_str: str, time_str: str) -> tuple[datetime, datetime]:
    clean_d = (date_str or "").strip()
    clean_t = (time_str or "7:00 PM").strip().upper()
    dt: Optional[datetime] = None
    for fmt in (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %I:%M %p",
        "%Y-%m-%d %I:%M%p",
        "%a, %b %d %I:%M %p",
        "%a, %b %d %H:%M",
    ):
        try:
            dt = datetime.strptime(f"{clean_d} {clean_t}", fmt)
            if dt.year == 1900:
                dt = dt.replace(year=datetime.now(timezone.utc).year)
            break
        except ValueError:
            continue
    if dt is None:
        dt = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=19, minute=0, second=0, microsecond=0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt, dt + timedelta(hours=2)


def _estimate_travel_minutes(
    origin_lat: Optional[float],
    origin_lng: Optional[float],
    dest_lat: Optional[float],
    dest_lng: Optional[float],
    travel_mode: str,
) -> Optional[int]:
    """Compute conservative straight-line travel estimate ONLY when both coordinates exist."""
    if None in (origin_lat, origin_lng, dest_lat, dest_lng):
        return None
    r_km = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [origin_lat, origin_lng, dest_lat, dest_lng])  # type: ignore[arg-type]
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    dist_km = 2 * r_km * math.asin(min(1.0, math.sqrt(a)))
    speed_kmh = {"walking": 4.5, "transit": 22.0, "driving": 28.0}.get((travel_mode or "driving").lower(), 28.0)
    return max(5, int(math.ceil((dist_km * 1.3 / speed_kmh) * 60)))


class JourneyCoordinator:
    """Orchestrates Event Journey Planner, Calendar, Reminders, Notes, Maps, Comms & Lifecycle Monitor."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        adapter_dispatcher: Optional[AdapterDispatcher] = None,
        travel_service: Optional[TravelIntelligenceService] = None,
        email_provider: Optional[EmailProviderProtocol] = None,
    ) -> None:
        self.session = session
        self.repo = JourneyRepository(session)
        self._custom_dispatcher = adapter_dispatcher
        self.travel_service = travel_service or TravelIntelligenceService()
        self._email_provider = email_provider

    # ------------------------------------------------------------------
    # Internal UCG / Adapter / Gmail Dispatcher
    # ------------------------------------------------------------------
    async def _dispatch_external(
        self,
        *,
        user_id: str,
        target_app: str,
        operation_type: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        if self._custom_dispatcher is not None:
            return await self._custom_dispatcher(user_id, target_app, operation_type, payload)

        # Maps URL preparation via explicitly identified paired UCG device when online (never fabricates routes)
        explicit_device_id = str(payload.get("device_id") or "").strip() or None
        if target_app == "maps":
            if explicit_device_id:
                active_dev = ucg_gateway.resolve_explicit_device_for_user(
                    user_id=user_id,
                    device_id=explicit_device_id,
                )
                res = await ucg_gateway.dispatch(
                    device_id=active_dev.device_id,
                    method="maps.prepare_route",
                    params=payload,
                )
                return res if isinstance(res, dict) else {"result": res}
            adapter = AppleMapsAdapter(mock_mode=True)
            return await adapter.prepare_route(payload)

        # Real Gmail dispatch via hardened PostgreSQL AutonomousCommsService
        if target_app == "gmail":
            comms = AutonomousCommsService(self.session, provider=self._email_provider)
            owner = await UserRepository(self.session).get_by_id(user_id)
            if owner is None:
                raise PermissionError("Journey owner user account not found.")

            acct = await comms.comms_repo.get_active_account_for_user(user_id)
            if acct is None or acct.status != "CONNECTED" or not acct.encrypted_access_token:
                raise PermissionError(
                    "No connected Gmail OAuth account found. Connect your Gmail account to send this email."
                )

            comm_msg_id = str(payload.get("communication_message_id") or "").strip()
            if not comm_msg_id:
                raise RuntimeError("Missing communication_message_id on Gmail journey action.")

            sent_msg = await comms.dispatch_message(message_id=comm_msg_id, current_user=owner)
            if sent_msg.status == "SENT" and sent_msg.provider_message_id:
                return {
                    "status": "SENT",
                    "external_id": sent_msg.provider_message_id,
                    "provider_thread_id": sent_msg.provider_thread_id,
                    "communication_message_id": sent_msg.id,
                    "recipient": sent_msg.recipient_email,
                    "subject": sent_msg.subject,
                }
            if sent_msg.status == "UNKNOWN_OUTCOME":
                raise _UncertainOutcomeDispatchError(
                    sent_msg.last_error
                    or "Gmail send outcome uncertain after timeout; automatic resend blocked."
                )
            if sent_msg.status == "FAILED":
                refreshed_acct = await comms.comms_repo.get_account_internal(acct.id)
                if refreshed_acct is not None and refreshed_acct.status in ("REVOKED", "EXPIRED"):
                    raise PermissionError(
                        sent_msg.last_error or "Gmail OAuth access revoked or expired. Reconnect Gmail."
                    )
                raise RuntimeError(sent_msg.last_error or "Gmail dispatch failed.")
            raise RuntimeError(sent_msg.last_error or f"Gmail dispatch ended with status '{sent_msg.status}'.")

        # Local macOS apps (calendar, reminders, notes) via explicitly identified UCG WebSocket device
        if explicit_device_id:
            active_dev = ucg_gateway.resolve_explicit_device_for_user(
                user_id=user_id,
                device_id=explicit_device_id,
            )
            method_map = {
                ("calendar", "create"): "calendar.create_event",
                ("calendar", "update"): "calendar.update_event",
                ("calendar", "cancel"): "calendar.delete_event",
                ("reminders", "create"): "reminders.create_reminder",
                ("reminders", "reschedule"): "reminders.update_reminder",
                ("reminders", "cancel"): "reminders.delete_reminder",
                ("notes", "create"): "notes.create_note",
                ("notes", "update"): "notes.update_note",
                ("notes", "cancel"): "notes.update_note",
            }
            method_name = method_map.get((target_app, operation_type), f"{target_app}.{operation_type}")
            if target_app == "notes" and operation_type == "cancel" and payload.get("confirm"):
                method_name = "notes.delete_note"
            res = await ucg_gateway.dispatch(
                device_id=active_dev.device_id,
                method=method_name,
                params=payload,
            )
            return res if isinstance(res, dict) else {"result": res}

        # No live device connected -> report cleanly as REQUIRES_PERMISSION / device offline
        raise PermissionError(
            f"No active local UCG device connected for '{target_app}'. Pair or connect your macOS workstation to execute."
        )

    # ------------------------------------------------------------------
    # Stage C: Booking Confirmation -> Autonomous Action Planning
    # ------------------------------------------------------------------
    async def prepare_journey_for_booking(
        self,
        *,
        booking_id: str,
        source_outbox_event_id: Optional[str] = None,
        origin_label: Optional[str] = None,
        origin_lat: Optional[float] = None,
        origin_lng: Optional[float] = None,
        authenticated_user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Event Journey Planner Agent: idempotently create itinerary & consolidated approval plan."""
        existing = await self.repo.get_by_booking(booking_id)
        if existing:
            if authenticated_user_id and existing["user_id"] != authenticated_user_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
            return await self.get_journey_detail(existing["id"], existing["user_id"])

        b_row = (
            await self.session.execute(
                text("SELECT * FROM bookings WHERE id = :bid OR booking_code = :bid LIMIT 1"),
                {"bid": booking_id},
            )
        ).mappings().first()
        if not b_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found.")
        if b_row["status"] not in ("confirmed", "active", "booked"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot prepare journey for booking with status '{b_row['status']}'.",
            )

        # Resolve booking owner deterministically from bookings.user_id first;
        # fall back to attendee_email only for legacy rows without user_id.
        u_row = None
        if b_row.get("user_id"):
            u_row = (
                await self.session.execute(
                    text("SELECT id, name, email, timezone FROM users WHERE id = :uid LIMIT 1"),
                    {"uid": b_row["user_id"]},
                )
            ).mappings().first()
        elif b_row.get("attendee_email"):
            u_row = (
                await self.session.execute(
                    text("SELECT id, name, email, timezone FROM users WHERE LOWER(email) = LOWER(:em) LIMIT 1"),
                    {"em": b_row["attendee_email"]},
                )
            ).mappings().first()
        if not u_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking user not found.")
        user_id = u_row["id"]
        if authenticated_user_id and user_id != authenticated_user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        user_tz = str(u_row.get("timezone") or "Asia/Kolkata")

        ev_row = (
            await self.session.execute(
                text("SELECT * FROM events WHERE id = :eid LIMIT 1"),
                {"eid": b_row["event_id"]},
            )
        ).mappings().first()

        venue_row = None
        if ev_row and ev_row.get("venue_id"):
            venue_row = (
                await self.session.execute(
                    text("SELECT * FROM stage_venues WHERE id = :vid LIMIT 1"),
                    {"vid": ev_row["venue_id"]},
                )
            ).mappings().first()

        policy = await self.repo.get_policy(user_id)
        start_dt, end_dt = _parse_event_window(
            ev_row["date"] if ev_row else b_row["event_date"],
            ev_row["time"] if ev_row else b_row["event_time"],
        )
        buffer_min = int(policy.get("default_arrival_buffer_min") or 30)
        travel_mode = str(policy.get("default_travel_mode") or "driving")
        venue_name = (ev_row["venue_name"] if ev_row else b_row["venue_name"]) or "Event Venue"
        venue_address = (
            (venue_row["address"] if venue_row and venue_row.get("address") else None)
            or f"{venue_name}, {b_row['city']}"
        )
        venue_lat = float(venue_row["lat"]) if venue_row and venue_row.get("lat") is not None else None
        venue_lng = float(venue_row["lng"]) if venue_row and venue_row.get("lng") is not None else None

        if origin_lat is None and origin_lng is None and not (origin_label and origin_label.strip()):
            saved_origin = await self.repo.get_default_origin(user_id)
            if saved_origin:
                origin_label = saved_origin.get("address") or saved_origin.get("label")
                origin_lat = saved_origin.get("lat")
                origin_lng = saved_origin.get("lng")

        travel_res = await self.travel_service.calculate(
            origin_label=origin_label,
            origin_lat=origin_lat,
            origin_lng=origin_lng,
            dest_name=venue_name,
            dest_address=venue_address,
            dest_lat=venue_lat,
            dest_lng=venue_lng,
            travel_mode=travel_mode,
            event_start=start_dt,
            arrival_buffer_min=buffer_min,
        )
        travel_min = travel_res.travel_duration_min
        rec_arrival = datetime.fromisoformat(travel_res.recommended_arrival_iso)
        departure_dt = (
            datetime.fromisoformat(travel_res.recommended_departure_iso)
            if travel_res.recommended_departure_iso
            else None
        )

        route_info = AppleMapsAdapter.build_route_urls(
            destination_name=venue_name,
            destination_address=venue_address,
            destination_lat=venue_lat,
            destination_lng=venue_lng,
            origin_label=origin_label,
            origin_lat=origin_lat,
            origin_lng=origin_lng,
            travel_mode=travel_mode,
        )

        plan_id = f"plan-{uuid.uuid4().hex[:10]}"
        journey = await self.repo.create_journey(
            {
                "booking_id": b_row["id"],
                "user_id": user_id,
                "event_id": b_row["event_id"],
                "booking_code": b_row["booking_code"],
                "execution_plan_id": plan_id,
                "source_outbox_event_id": source_outbox_event_id,
                "status": "AWAITING_APPROVAL",
                "event_title": b_row["event_title"],
                "event_start_iso": start_dt.isoformat(),
                "event_end_iso": end_dt.isoformat(),
                "venue_id": ev_row["venue_id"] if ev_row else None,
                "venue_name": venue_name,
                "venue_address": venue_address,
                "venue_lat": venue_lat,
                "venue_lng": venue_lng,
                "origin_label": origin_label,
                "origin_lat": origin_lat,
                "origin_lng": origin_lng,
                "travel_mode": travel_mode,
                "travel_duration_min": travel_min,
                "road_distance_km": travel_res.road_distance_km,
                "traffic_duration_min": travel_res.traffic_duration_min,
                "travel_provider": travel_res.travel_provider,
                "travel_calculated_at": travel_res.calculated_at,
                "travel_provenance_status": travel_res.provenance_status,
                "travel_failure_reason": travel_res.failure_reason,
                "arrival_buffer_min": buffer_min,
                "recommended_arrival_iso": rec_arrival.isoformat(),
                "departure_iso": departure_dt.isoformat() if departure_dt else None,
                "maps_url": route_info["apple_maps_url"],
            }
        )

        # Build the 5 specialist actions idempotently
        jid = journey["id"]
        bid = b_row["id"]
        bcode = b_row["booking_code"]

        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "calendar",
                "operation_type": "create",
                "specialist_agent": "calendar_agent",
                "title": f"Create Calendar Event: {b_row['event_title']}",
                "preview_summary": f"Add '{b_row['event_title']}' at {venue_name} ({start_dt.strftime('%b %d %I:%M %p')} {user_tz}) with ref {bcode}.",
                "idempotency_key": f"{bid}:calendar:create",
                "requires_os_permission": True,
                "payload_json": {
                    "title": f"STAGE: {b_row['event_title']}",
                    "start_iso": start_dt.isoformat(),
                    "end_iso": end_dt.isoformat(),
                    "timezone": user_tz,
                    "location": venue_address,
                    "lat": venue_lat,
                    "lng": venue_lng,
                    "maps_url": route_info["apple_maps_url"],
                    "description": (
                        f"STAGE Booking Ref: {bcode}\n"
                        f"Tickets: {b_row['ticket_count']}\n"
                        f"Timezone: {user_tz}\n"
                        f"Arrive by: {rec_arrival.isoformat()}\n"
                        f"Maps: {route_info['apple_maps_url']}"
                    ),
                    "notes": (
                        f"STAGE Booking Ref: {bcode}\n"
                        f"Tickets: {b_row['ticket_count']}\n"
                        f"Timezone: {user_tz}\n"
                        f"Arrive by: {rec_arrival.isoformat()}\n"
                        f"Maps: {route_info['apple_maps_url']}"
                    ),
                    "booking_code": bcode,
                },
            }
        )

        now_utc = datetime.now(timezone.utc)

        def _guard_future_reminder(candidate: datetime, label: str) -> tuple[datetime, str]:
            if candidate <= now_utc:
                adjusted = now_utc + timedelta(minutes=5)
                return adjusted, f"{label} (adjusted to imminent schedule)"
            return candidate, label

        prep_trigger, prep_note = _guard_future_reminder(
            start_dt - timedelta(hours=24),
            "Event preparation reminder",
        )
        dep_trigger, dep_note = _guard_future_reminder(
            departure_dt or (start_dt - timedelta(hours=2)),
            "Departure reminder",
        )
        day_trigger, day_note = _guard_future_reminder(
            start_dt - timedelta(hours=4),
            "Event-day reminder",
        )

        for r_key, r_title, r_dt, r_desc in (
            ("prep", f"Prepare for {b_row['event_title']} ({bcode})", prep_trigger, prep_note),
            ("departure", f"Depart for {b_row['event_title']} ({bcode})", dep_trigger, dep_note),
            ("event_day", f"Event Day: {b_row['event_title']} ({bcode})", day_trigger, day_note),
        ):
            await self.repo.upsert_action(
                {
                    "journey_id": jid,
                    "booking_id": bid,
                    "user_id": user_id,
                    "target_app": "reminders",
                    "operation_type": "create",
                    "specialist_agent": "reminder_agent",
                    "title": f"Create {r_desc}: {b_row['event_title']}",
                    "preview_summary": f"{r_desc} at {r_dt.strftime('%b %d %I:%M %p')} for {venue_name} (ref {bcode}).",
                    "idempotency_key": f"{bid}:reminders:{r_key}",
                    "requires_os_permission": True,
                    "payload_json": {
                        "title": r_title,
                        "due_iso": r_dt.isoformat(),
                        "due_date_iso": r_dt.isoformat(),
                        "timezone": user_tz,
                        "notes": (
                            f"{r_desc}\n"
                            f"Event: {b_row['event_title']}\n"
                            f"Date/Time: {start_dt.isoformat()} ({user_tz})\n"
                            f"Venue: {venue_address}\n"
                            f"Booking Ref: {bcode}\n"
                            f"Maps: {route_info['apple_maps_url']}"
                        ),
                        "booking_code": bcode,
                        "booking_ref": bcode,
                    },
                }
            )

        event_date_str = ev_row["date"] if ev_row else b_row["event_date"]
        event_model_str = (ev_row.get("event_model") if ev_row else None) or "stage_event"
        is_sim = bool(b_row.get("is_simulated"))
        coord_text = (
            f"{venue_lat}, {venue_lng}"
            if venue_lat is not None and venue_lng is not None
            else "Unverified / Unavailable"
        )
        origin_text = origin_label or "Unavailable (awaiting location permission)"
        dist_text = f"{travel_res.road_distance_km} km" if travel_res.road_distance_km is not None else "Unavailable"
        dur_text = f"{travel_min} min" if travel_min is not None else "Unavailable"
        dep_text = departure_dt.isoformat() if departure_dt else "Unavailable (origin/route required)"
        gmail_url = f"https://www.google.com/maps/search/?api=1&query={venue_lat},{venue_lng}" if (venue_lat is not None and venue_lng is not None) else f"https://www.google.com/maps/search/?api=1&query={venue_address.replace(' ', '+')}"

        note_lines = [
            f"# STAGE | {b_row['event_title']} | {event_date_str}",
            f"<!-- STAGE-MANAGED-START:{bcode} -->",
            "## A. Booking Confirmation",
            f"- Event: {b_row['event_title']}",
            f"- Booking Reference: {bcode}",
            f"- Booking Model: {event_model_str}",
            f"- Status: {b_row['status']}",
            f"- Pass Quantity: {b_row['ticket_count']}",
            f"- Attendee: {b_row['attendee_name']}",
            f"- Total Paid: {b_row['total_paid']} {b_row['currency']}" + (" (Simulated Payment)" if is_sim else ""),
            "",
            "## B. Event Information",
            f"- Date: {event_date_str}",
            f"- Window: {start_dt.isoformat()} -> {end_dt.isoformat()}",
            f"- Timezone: {user_tz}",
            f"- Venue: {venue_name}",
            f"- Address: {venue_address}",
            "",
            "## C. Location & Maps",
            f"- Coordinates: {coord_text}",
            f"- Apple Maps: {route_info['apple_maps_url']}",
            f"- Google Maps: {gmail_url}",
            f"- Provenance: {travel_res.provenance_status}",
            "",
            "## D. Travel & Navigation Plan",
            f"- Origin: {origin_text}",
            f"- Mode: {travel_mode}",
            f"- Distance: {dist_text} | Duration: {dur_text}",
            f"- Suggested Departure: {dep_text}",
            f"- Recommended Arrival: {rec_arrival.isoformat()}",
            "",
            "## E. Timeline & Preparation",
            f"- Preparation Reminder: {prep_trigger.isoformat()}",
            f"- Departure Milestone: {dep_trigger.isoformat()}",
            f"- Event Start: {start_dt.isoformat()} -> End: {end_dt.isoformat()}",
            "",
            "## F. Booking & Pass References",
            f"- Digital Pass Verification: /verify-pass (Booking Ref: {bcode})",
            "",
            "## G. Synchronization Status",
            "- Journey Plan Prepared: Completed (individual adapter sync status tracked in STAGE Journey Panel)",
            f"<!-- STAGE-MANAGED-END:{bcode} -->",
        ]
        note_body = "\n".join(note_lines) + "\n"
        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "notes",
                "operation_type": "create",
                "specialist_agent": "notes_agent",
                "title": f"Create Event Journey Plan Note ({bcode})",
                "preview_summary": f"Save 7-section itinerary, maps, travel plan & pass ref {bcode} in Apple Notes.",
                "idempotency_key": f"{bid}:notes:create",
                "requires_os_permission": True,
                "payload_json": {
                    "name": f"STAGE | {b_row['event_title']} | {event_date_str}",
                    "title": f"STAGE | {b_row['event_title']} | {event_date_str}",
                    "body": note_body,
                    "booking_ref": bcode,
                    "booking_code": bcode,
                },
            }
        )

        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "maps",
                "operation_type": "prepare_route",
                "specialist_agent": "navigation_travel_agent",
                "title": f"Prepare Apple Maps Route to {venue_name}",
                "preview_summary": f"Generate {travel_mode} route to {venue_address}.",
                "idempotency_key": f"{bid}:maps:prepare_route",
                "requires_location": origin_lat is not None,
                "payload_json": {
                    "destination_name": venue_name,
                    "destination_address": venue_address,
                    "destination_lat": venue_lat,
                    "destination_lng": venue_lng,
                    "origin_label": origin_label,
                    "origin_lat": origin_lat,
                    "origin_lng": origin_lng,
                    "travel_mode": travel_mode,
                },
            }
        )

        owner_email = u_row["email"]
        sim_note = "\nPayment Note: This booking uses STAGE simulated payment processing." if is_sim else ""
        await self._prepare_journey_gmail_action(
            journey_id=jid,
            booking_id=bid,
            user_id=user_id,
            event_id=b_row["event_id"],
            booking_code=bcode,
            recipient_email=owner_email,
            recipient_name=u_row["name"] or owner_email,
            title=f"Send Booking Confirmation Email ({bcode})",
            preview_summary=f"Email itinerary & pass details to {owner_email}.",
            subject=f"STAGE Booking Confirmed: {b_row['event_title']} ({bcode})",
            body_text=(
                f"Booking Confirmed: {b_row['event_title']} ({event_model_str})\n"
                f"Booking Reference: {bcode}\n"
                f"Status: {b_row['status']}\n"
                f"Attendee: {b_row['attendee_name']} | Passes: {b_row['ticket_count']}\n"
                f"Date/Time: {start_dt.isoformat()} ({user_tz})\n"
                f"Venue: {venue_name}, {venue_address}\n"
                f"Digital Pass Verification: /verify-pass\n"
                f"Maps & Directions: {route_info['apple_maps_url']}"
                f"{sim_note}"
            ),
            idempotency_key=f"{bid}:gmail:send_email",
        )

        await self.repo.add_audit_log(
            journey_id=jid,
            user_id=user_id,
            event_type="journey.planned",
            actor="event_journey_planner_agent",
            message=f"Prepared consolidated 7-action itinerary plan for booking {bcode}.",
            metadata={"plan_id": plan_id, "source_outbox_event_id": source_outbox_event_id},
        )
        return await self.get_journey_detail(jid, user_id)

    # ------------------------------------------------------------------
    # Stage C/D/E: Consolidated Approval & Execution
    # ------------------------------------------------------------------
    async def approve_and_execute_journey(
        self,
        *,
        journey_id: str,
        user_id: str,
        decision: str = "approved_all",
        selected_action_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        journey = await self.repo.get_by_booking(journey_id)
        if not journey or journey["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event journey not found.")
        if journey["status"] == "CANCELLED":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot execute cancelled journey.")

        actions = await self.repo.list_actions(journey["id"])
        if decision == "deferred":
            await self.repo.create_approval(
                {
                    "journey_id": journey["id"],
                    "booking_id": journey["booking_id"],
                    "user_id": user_id,
                    "scope": f"booking:{journey['booking_id']}",
                    "approved_action_ids_json": [],
                    "decision": "deferred",
                }
            )
            await self.repo.add_audit_log(
                journey_id=journey["id"],
                user_id=user_id,
                event_type="approval.deferred",
                actor="user",
                message="User deferred autonomous execution ('Not now').",
            )
            return await self.get_journey_detail(journey["id"], user_id)

        approved_set = (
            {a["id"] for a in actions}
            if decision == "approved_all"
            else set(selected_action_ids or [])
        )
        approval = await self.repo.create_approval(
            {
                "journey_id": journey["id"],
                "booking_id": journey["booking_id"],
                "user_id": user_id,
                "scope": f"booking:{journey['booking_id']}",
                "approved_action_ids_json": sorted(approved_set),
                "decision": decision,
            }
        )

        comms = AutonomousCommsService(self.session, provider=self._email_provider)
        for act in actions:
            if act["status"] in ("COMPLETED", "CANCELLED", "UNKNOWN_OUTCOME"):
                continue
            if act["id"] in approved_set:
                if act["target_app"] == "gmail":
                    appr_id = (act.get("payload_json") or {}).get("communication_approval_id")
                    if appr_id:
                        appr = await comms.agentic_repo.get_approval(str(appr_id))
                        if appr is not None and appr.user_id == user_id and appr.status == "PENDING":
                            await comms.agentic_repo.decide_approval(
                                approval_id=appr.id,
                                status="APPROVED",
                                decided_by=user_id,
                                decision_note=f"Consolidated journey approval {approval['id']}",
                            )
                            comm_msg_id = (act.get("payload_json") or {}).get("communication_message_id")
                            if comm_msg_id:
                                await comms.comms_repo.update_message(
                                    message_id=str(comm_msg_id),
                                    status="APPROVED",
                                )
                await self.repo.update_action(
                    act["id"],
                    {"approved_by_user": True, "approval_id": approval["id"], "status": "APPROVED"},
                )
            else:
                await self.repo.update_action(
                    act["id"],
                    {"approved_by_user": False, "status": "SKIPPED"},
                )

        await self.repo.update_journey(journey["id"], {"status": "EXECUTING"})
        await self.repo.add_audit_log(
            journey_id=journey["id"],
            user_id=user_id,
            event_type="approval.granted",
            actor="user",
            message=f"Consolidated consent '{decision}' recorded for {len(approved_set)} action(s).",
            metadata={"approval_id": approval["id"], "approved_action_ids": sorted(approved_set)},
        )

        return await self._execute_approved_actions(journey["id"], user_id)

    async def _execute_approved_actions(self, journey_id: str, user_id: str) -> Dict[str, Any]:
        journey = await self.repo.get_by_booking(journey_id)
        if not journey:
            raise HTTPException(status_code=404, detail="Journey not found.")

        # Ensure approval was not revoked
        approvals = await self.repo.list_approvals(journey["id"])
        if any(a.get("revoked_at") is not None for a in approvals) and not any(
            a.get("revoked_at") is None and a.get("decision") in ("approved_all", "approved_selected")
            for a in approvals
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Journey consent has been revoked.")

        actions = await self.repo.list_actions(journey["id"])
        db_lock = asyncio.Lock()

        async def _execute_single(
            act: Dict[str, Any],
            upstream_results: Dict[str, AgentExecutionResult],
        ) -> AgentExecutionResult:
            ik = str(act["idempotency_key"])
            deps = build_action_dependencies(str(journey["booking_id"]), ik)

            # Integrity check: reject payload tampering after approval
            expected_hash = compute_payload_hash(act["payload_json"])
            if expected_hash != act["payload_hash"]:
                async with db_lock:
                    await self.repo.update_action(
                        act["id"],
                        {
                            "status": "FAILED",
                            "error_message": "Payload hash mismatch after approval; execution blocked.",
                        },
                    )
                    await self.repo.add_audit_log(
                        journey_id=journey["id"],
                        user_id=user_id,
                        action_id=act["id"],
                        event_type="action.tamper_rejected",
                        actor="policy_guard",
                        message=f"Rejected {act['target_app']} action due to payload modification after approval.",
                    )
                return AgentExecutionResult(
                    journey_id=str(journey["id"]),
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{journey.get('booking_code')}",
                    execution_status="FAILED",
                    fact_classification="verified_fact",
                    dependencies=deps,
                    error_details="Payload hash mismatch after approval; execution blocked.",
                )

            # Dynamic replanning: if departure reminder depends on maps and maps has unavailable origin/route,
            # keep departure reminder awaiting location/route rather than fabricating an estimate.
            if ik.endswith(":reminders:departure"):
                maps_res = upstream_results.get(f"{journey['booking_id']}:maps:prepare_route")
                if maps_res and maps_res.structured_result.get("route_unavailable"):
                    msg = "Awaiting location permission / verified route before scheduling departure reminder."
                    async with db_lock:
                        await self.repo.update_action(
                            act["id"],
                            {"status": "REQUIRES_PERMISSION", "error_message": msg},
                        )
                        await self.repo.add_audit_log(
                            journey_id=journey["id"],
                            user_id=user_id,
                            action_id=act["id"],
                            event_type="action.replanned_blocked",
                            actor="stage_orchestrator",
                            message=msg,
                        )
                    return AgentExecutionResult(
                        journey_id=str(journey["id"]),
                        task_id=str(act["id"]),
                        agent_identity=str(act["specialist_agent"]),
                        input_context_ref=f"booking:{journey.get('booking_code')}",
                        execution_status="AWAITING_AUTHORIZATION",
                        fact_classification="missing_information",
                        missing_information=["authorized_origin_or_route"],
                        dependencies=deps,
                        error_details=msg,
                    )

            async with db_lock:
                await self.repo.update_action(
                    act["id"],
                    {"status": "RUNNING", "last_attempt_at": datetime.now(timezone.utc)},
                )
            try:
                res = await self._dispatch_external(
                    user_id=user_id,
                    target_app=act["target_app"],
                    operation_type=act["operation_type"],
                    payload=act["payload_json"],
                )
                ext_id = str(
                    res.get("external_id")
                    or res.get("event_id")
                    or res.get("reminder_id")
                    or res.get("note_id")
                    or res.get("id")
                    or f"{act['target_app']}-{uuid.uuid4().hex[:8]}"
                )
                route_unavailable = (
                    act["target_app"] == "maps"
                    and journey.get("travel_provenance_status") in ("UNAVAILABLE", None)
                )
                async with db_lock:
                    await self.repo.update_action(
                        act["id"],
                        {
                            "status": "COMPLETED",
                            "external_object_id": ext_id,
                            "error_message": None,
                            "completed_at": datetime.now(timezone.utc),
                        },
                    )
                    await self._record_external_id_on_journey(journey["id"], act["target_app"], ext_id)
                    await self.repo.add_audit_log(
                        journey_id=journey["id"],
                        user_id=user_id,
                        action_id=act["id"],
                        event_type="action.completed",
                        actor=act["specialist_agent"],
                        message=f"{act['target_app']} {act['operation_type']} completed (external ID: {ext_id}).",
                    )
                return AgentExecutionResult(
                    journey_id=str(journey["id"]),
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{journey.get('booking_code')}",
                    structured_result={
                        "external_object_id": ext_id,
                        "route_unavailable": route_unavailable,
                    },
                    execution_status="SUCCEEDED",
                    fact_classification="external_provider_result",
                    dependencies=deps,
                    evidence_refs={"external_object_id": ext_id},
                )
            except _UncertainOutcomeDispatchError as u_err:
                async with db_lock:
                    await self.repo.update_action(
                        act["id"],
                        {"status": "UNKNOWN_OUTCOME", "error_message": str(u_err)},
                    )
                    await self.repo.add_audit_log(
                        journey_id=journey["id"],
                        user_id=user_id,
                        action_id=act["id"],
                        event_type="action.unknown_outcome",
                        actor=act["specialist_agent"],
                        message=str(u_err),
                    )
                return AgentExecutionResult(
                    journey_id=str(journey["id"]),
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{journey.get('booking_code')}",
                    execution_status="UNKNOWN_OUTCOME",
                    fact_classification="missing_information",
                    dependencies=deps,
                    error_details=str(u_err),
                )
            except PermissionError as p_err:
                async with db_lock:
                    await self.repo.update_action(
                        act["id"],
                        {"status": "REQUIRES_PERMISSION", "error_message": str(p_err)},
                    )
                    await self.repo.add_audit_log(
                        journey_id=journey["id"],
                        user_id=user_id,
                        action_id=act["id"],
                        event_type="action.requires_permission",
                        actor=act["specialist_agent"],
                        message=str(p_err),
                    )
                return AgentExecutionResult(
                    journey_id=str(journey["id"]),
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{journey.get('booking_code')}",
                    execution_status="AWAITING_AUTHORIZATION",
                    fact_classification="missing_information",
                    dependencies=deps,
                    error_details=str(p_err),
                )
            except Exception as exc:
                retries = int(act["retry_count"]) + 1
                max_r = int(act["max_retries"])
                new_status = "RETRY_PENDING" if retries < max_r else "FAILED"
                backoff_sec = 30 * (2 ** min(retries - 1, 4))
                async with db_lock:
                    await self.repo.update_action(
                        act["id"],
                        {
                            "status": new_status,
                            "retry_count": retries,
                            "next_retry_at": datetime.now(timezone.utc) + timedelta(seconds=backoff_sec),
                            "error_message": str(exc),
                        },
                    )
                    await self.repo.add_audit_log(
                        journey_id=journey["id"],
                        user_id=user_id,
                        action_id=act["id"],
                        event_type="action.failed",
                        actor=act["specialist_agent"],
                        message=f"{act['target_app']} failed ({new_status}): {exc}",
                    )
                return AgentExecutionResult(
                    journey_id=str(journey["id"]),
                    task_id=str(act["id"]),
                    agent_identity=str(act["specialist_agent"]),
                    input_context_ref=f"booking:{journey.get('booking_code')}",
                    execution_status=new_status,
                    fact_classification="missing_information",
                    dependencies=deps,
                    error_details=str(exc),
                )

        _, exec_metrics = await execute_journey_dag(
            journey=journey,
            actions=actions,
            execute_single_action=_execute_single,
        )
        await self.repo.add_audit_log(
            journey_id=journey["id"],
            user_id=user_id,
            event_type="journey.metrics",
            actor="journey_supervisor",
            message=(
                f"Executed {exec_metrics.parallel_waves} wave(s) "
                f"(max parallel={exec_metrics.max_parallel_tasks}) in {exec_metrics.end_to_end_duration_ms}ms."
            ),
            metadata=exec_metrics.model_dump(mode="json"),
        )

        # Compute overall journey status
        refreshed_actions = await self.repo.list_actions(journey["id"])
        statuses = {a["status"] for a in refreshed_actions}
        if statuses & {"RETRY_PENDING", "FAILED", "REQUIRES_PERMISSION", "UNKNOWN_OUTCOME"}:
            final_status = "PARTIAL_ATTENTION"
        else:
            final_status = "SYNCHRONIZED"
        await self.repo.update_journey(
            journey["id"],
            {"status": final_status, "last_sync_at": datetime.now(timezone.utc)},
        )
        return await self.get_journey_detail(journey["id"], user_id)

    async def _record_external_id_on_journey(self, journey_id: str, target_app: str, ext_id: str) -> None:
        j = await self.repo.get_by_booking(journey_id)
        if not j:
            return
        if target_app == "calendar":
            await self.repo.update_journey(journey_id, {"calendar_external_id": ext_id})
        elif target_app == "notes":
            await self.repo.update_journey(journey_id, {"notes_external_id": ext_id})
        elif target_app == "reminders":
            rems = list(j.get("reminder_external_ids_json") or [])
            if ext_id not in rems:
                rems.append(ext_id)
            await self.repo.update_journey(journey_id, {"reminder_external_ids_json": rems})
        elif target_app == "gmail":
            emails = list(j.get("email_message_ids_json") or [])
            if ext_id not in emails:
                emails.append(ext_id)
            await self.repo.update_journey(journey_id, {"email_message_ids_json": emails})

    async def retry_failed_actions(self, *, journey_id: str, user_id: str) -> Dict[str, Any]:
        journey = await self.repo.get_by_booking(journey_id)
        if not journey or journey["user_id"] != user_id:
            raise HTTPException(status_code=404, detail="Journey not found.")
        return await self._execute_approved_actions(journey["id"], user_id)

    async def _prepare_journey_gmail_action(
        self,
        *,
        journey_id: str,
        booking_id: str,
        user_id: str,
        event_id: Optional[str],
        booking_code: str,
        recipient_email: str,
        recipient_name: str,
        title: str,
        preview_summary: str,
        subject: str,
        body_text: str,
        idempotency_key: str,
    ) -> Dict[str, Any]:
        """Prepare a journey Gmail action backed by AutonomousCommsService + mandatory approval."""
        existing_act = (
            await self.session.execute(
                text("SELECT * FROM journey_actions WHERE idempotency_key = :ik LIMIT 1"),
                {"ik": idempotency_key},
            )
        ).mappings().first()
        if existing_act is not None:
            return dict(existing_act)

        owner = await UserRepository(self.session).get_by_id(user_id)
        if owner is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journey owner not found.")

        comms = AutonomousCommsService(self.session, provider=self._email_provider)
        task_idem = f"journey-comms:{journey_id}"
        task = await comms.agentic_repo.get_task_by_idempotency(user_id=user_id, idempotency_key=task_idem)
        if task is None:
            task = await comms.agentic_repo.create_task(
                user_id=user_id,
                title=f"Journey Communications ({booking_code})",
                objective=f"Coordinate approved Gmail notifications for booking {booking_code}.",
                idempotency_key=task_idem,
            )
        steps = await comms.agentic_repo.list_steps(task.id)
        if steps:
            step = steps[0]
        else:
            step = await comms.agentic_repo.create_step(
                task_id=task.id,
                step_order=1,
                title="External Email Dispatch",
                description="Send approved journey email via user Gmail OAuth account.",
                specialist_agent="communications",
                action_category="external_email_send",
            )

        draft = await comms.prepare_draft(
            current_user=owner,
            recipient_type="other",
            recipient_name=recipient_name,
            recipient_email=recipient_email,
            subject=subject,
            body_text=body_text,
            task_id=task.id,
            step_id=step.id,
            event_id=event_id,
            action_category="external_email_send",
            idempotency_key=idempotency_key,
        )
        content_hash = compute_message_content_hash(
            recipient_email=draft.recipient_email,
            subject=draft.subject,
            body_text=draft.body_text,
            attachments=draft.attachments_json,
        )
        return await self.repo.upsert_action(
            {
                "journey_id": journey_id,
                "booking_id": booking_id,
                "user_id": user_id,
                "target_app": "gmail",
                "operation_type": "send_email",
                "specialist_agent": "communications_agent",
                "title": title,
                "preview_summary": preview_summary,
                "idempotency_key": idempotency_key,
                "requires_external_email": True,
                "approved_by_user": False,
                "status": "PENDING_APPROVAL",
                "payload_json": {
                    "to_email": recipient_email,
                    "subject": subject,
                    "body": body_text,
                    "booking_code": booking_code,
                    "communication_message_id": draft.id,
                    "communication_approval_id": draft.approval_id,
                    "content_hash": content_hash,
                },
            }
        )

    async def revoke_consent(self, *, journey_id: str, user_id: str) -> Dict[str, Any]:
        journey = await self.repo.get_by_booking(journey_id)
        if not journey or journey["user_id"] != user_id:
            raise HTTPException(status_code=404, detail="Journey not found.")
        await self.repo.revoke_approvals(journey["id"], user_id)
        comms = AutonomousCommsService(self.session, provider=self._email_provider)
        for act in await self.repo.list_actions(journey["id"]):
            if act["status"] in ("PENDING_APPROVAL", "APPROVED", "RETRY_PENDING", "REQUIRES_PERMISSION"):
                if act["target_app"] == "gmail":
                    payload = act.get("payload_json") or {}
                    appr_id = payload.get("communication_approval_id")
                    if appr_id:
                        appr = await comms.agentic_repo.get_approval(str(appr_id))
                        if appr is not None and appr.user_id == user_id and appr.status in ("PENDING", "APPROVED"):
                            await comms.agentic_repo.decide_approval(
                                approval_id=appr.id,
                                status="REJECTED",
                                decided_by=user_id,
                                decision_note="Journey consent revoked by user",
                            )
                    comm_msg_id = payload.get("communication_message_id")
                    if comm_msg_id:
                        cmsg = await comms.comms_repo.get_message(str(comm_msg_id))
                        if cmsg is not None and cmsg.status not in ("SENT", "SENDING", "UNKNOWN_OUTCOME"):
                            await comms.comms_repo.update_message(
                                message_id=cmsg.id,
                                status="CANCELLED",
                                last_error="Journey consent revoked by user.",
                            )
                await self.repo.update_action(act["id"], {"approved_by_user": False, "status": "CANCELLED"})
        await self.repo.add_audit_log(
            journey_id=journey["id"],
            user_id=user_id,
            event_type="approval.revoked",
            actor="user",
            message="User revoked autonomous coordination consent; pending actions cancelled.",
        )
        return await self.get_journey_detail(journey["id"], user_id)

    # ------------------------------------------------------------------
    # Stage F & G: Event Schedule / Venue Changes & Cancellations
    # ------------------------------------------------------------------
    async def sync_event_changes(
        self,
        *,
        event_id: str,
        new_date: Optional[str] = None,
        new_time: Optional[str] = None,
        new_venue_name: Optional[str] = None,
        new_venue_address: Optional[str] = None,
        new_venue_lat: Optional[float] = None,
        new_venue_lng: Optional[float] = None,
        change_reason: str = "Organiser updated event details",
    ) -> List[Dict[str, Any]]:
        """Event Lifecycle Monitoring Agent: synchronize all active journeys when an event changes."""
        journeys = await self.repo.list_for_event(event_id)
        updated_results: List[Dict[str, Any]] = []
        change_token = uuid.uuid4().hex[:8]

        for j in journeys:
            if j["status"] == "CANCELLED":
                continue
            policy = await self.repo.get_policy(j["user_id"])
            old_start = datetime.fromisoformat(j["event_start_iso"])
            if new_date or new_time:
                d_str = new_date or old_start.strftime("%Y-%m-%d")
                t_str = new_time or old_start.strftime("%I:%M %p")
                start_dt, end_dt = _parse_event_window(d_str, t_str)
            else:
                start_dt = old_start
                end_dt = datetime.fromisoformat(j["event_end_iso"])

            v_name = new_venue_name or j["venue_name"]
            if new_venue_address:
                v_addr = new_venue_address
            elif new_venue_name:
                v_addr = new_venue_name
            else:
                v_addr = j["venue_address"] or v_name
            v_lat = new_venue_lat if new_venue_lat is not None else j.get("venue_lat")
            v_lng = new_venue_lng if new_venue_lng is not None else j.get("venue_lng")
            if (new_venue_name or new_venue_address) and new_venue_lat is None:
                v_lat = None
                v_lng = None

            buf_min = int(j["arrival_buffer_min"] or 30)
            rec_arrival = start_dt - timedelta(minutes=buf_min)

            # If only event time changed and we already have a LIVE provider duration, recalculate departure cleanly;
            # otherwise recompute via TravelIntelligenceService.
            venue_changed = bool(new_venue_name or new_venue_address or new_venue_lat is not None or new_venue_lng is not None)
            if not venue_changed and j.get("travel_provenance_status") == "LIVE" and j.get("travel_duration_min") is not None:
                eff_min = j.get("traffic_duration_min") if j.get("traffic_duration_min") is not None else j["travel_duration_min"]
                departure_dt = rec_arrival - timedelta(minutes=int(eff_min))
                travel_min = j["travel_duration_min"]
                road_km = j.get("road_distance_km")
                traffic_min = j.get("traffic_duration_min")
                provider_name = j.get("travel_provider")
                calc_at = datetime.now(timezone.utc)
                prov_status = "LIVE"
                fail_reason = None
            else:
                t_res = await self.travel_service.calculate(
                    origin_label=j.get("origin_label"),
                    origin_lat=j.get("origin_lat"),
                    origin_lng=j.get("origin_lng"),
                    dest_name=v_name,
                    dest_address=v_addr,
                    dest_lat=v_lat,
                    dest_lng=v_lng,
                    travel_mode=j["travel_mode"],
                    event_start=start_dt,
                    arrival_buffer_min=buf_min,
                )
                travel_min = t_res.travel_duration_min
                road_km = t_res.road_distance_km
                traffic_min = t_res.traffic_duration_min
                provider_name = t_res.travel_provider
                calc_at = t_res.calculated_at
                prov_status = "STALE" if (venue_changed and t_res.provenance_status == "UNAVAILABLE") else t_res.provenance_status
                fail_reason = t_res.failure_reason
                departure_dt = (
                    datetime.fromisoformat(t_res.recommended_departure_iso)
                    if t_res.recommended_departure_iso
                    else None
                )

            route_info = AppleMapsAdapter.build_route_urls(
                destination_name=v_name,
                destination_address=v_addr,
                destination_lat=v_lat,
                destination_lng=v_lng,
                origin_label=j.get("origin_label"),
                origin_lat=j.get("origin_lat"),
                origin_lng=j.get("origin_lng"),
                travel_mode=j["travel_mode"],
            )

            await self.repo.update_journey(
                j["id"],
                {
                    "event_start_iso": start_dt.isoformat(),
                    "event_end_iso": end_dt.isoformat(),
                    "venue_name": v_name,
                    "venue_address": v_addr,
                    "venue_lat": v_lat,
                    "venue_lng": v_lng,
                    "travel_duration_min": travel_min,
                    "road_distance_km": road_km,
                    "traffic_duration_min": traffic_min,
                    "travel_provider": provider_name,
                    "travel_calculated_at": calc_at,
                    "travel_provenance_status": prov_status,
                    "travel_failure_reason": fail_reason,
                    "recommended_arrival_iso": rec_arrival.isoformat(),
                    "departure_iso": departure_dt.isoformat() if departure_dt else None,
                    "maps_url": route_info["apple_maps_url"],
                },
            )

            auto_exec = bool(policy.get("auto_update_on_change", True))
            if j.get("calendar_external_id"):
                await self.repo.upsert_action(
                    {
                        "journey_id": j["id"],
                        "booking_id": j["booking_id"],
                        "user_id": j["user_id"],
                        "target_app": "calendar",
                        "operation_type": "update",
                        "specialist_agent": "calendar_agent",
                        "title": f"Update Calendar Event ({j['booking_code']})",
                        "preview_summary": f"Update time to {start_dt.strftime('%b %d %I:%M %p')} at {v_name}.",
                        "idempotency_key": f"{j['booking_id']}:calendar:update:{change_token}",
                        "approved_by_user": auto_exec,
                        "status": "APPROVED" if auto_exec else "PENDING_APPROVAL",
                        "payload_json": {
                            "event_id": j["calendar_external_id"],
                            "external_id": j["calendar_external_id"],
                            "start_iso": start_dt.isoformat(),
                            "end_iso": end_dt.isoformat(),
                            "location": v_addr,
                            "booking_code": j["booking_code"],
                        },
                    }
                )
            from app.services.timezone_service import get_user_timezone, utc_to_local

            user_tz = await get_user_timezone(self.session, j["user_id"])
            for idx, rem_id in enumerate(j.get("reminder_external_ids_json") or []):
                rem_due = departure_dt or (start_dt - timedelta(hours=2))
                rem_due_local = utc_to_local(rem_due, user_tz)
                await self.repo.upsert_action(
                    {
                        "journey_id": j["id"],
                        "booking_id": j["booking_id"],
                        "user_id": j["user_id"],
                        "target_app": "reminders",
                        "operation_type": "reschedule",
                        "specialist_agent": "reminder_agent",
                        "title": f"Reschedule Reminder ({j['booking_code']})",
                        "preview_summary": f"Move reminder to {rem_due_local.strftime('%b %d %I:%M %p')} ({user_tz}).",
                        "idempotency_key": f"{j['booking_id']}:reminders:reschedule:{change_token}:{idx}",
                        "approved_by_user": auto_exec,
                        "status": "APPROVED" if auto_exec else "PENDING_APPROVAL",
                        "payload_json": {
                            "reminder_id": rem_id,
                            "external_id": rem_id,
                            "title": f"Depart for {j['event_title']} ({j['booking_code']})",
                            "due_iso": rem_due.isoformat(),
                            "due_date_iso": rem_due.isoformat(),
                            "notes": (
                                f"Event: {j['event_title']}\n"
                                f"Updated Date/Time: {start_dt.isoformat()}\n"
                                f"Updated Venue: {v_addr}\n"
                                f"Booking Ref: {j['booking_code']}\n"
                                f"Maps: {route_info['apple_maps_url']}"
                            ),
                        },
                    }
                )
            if j.get("notes_external_id"):
                await self.repo.upsert_action(
                    {
                        "journey_id": j["id"],
                        "booking_id": j["booking_id"],
                        "user_id": j["user_id"],
                        "target_app": "notes",
                        "operation_type": "update",
                        "specialist_agent": "notes_agent",
                        "title": f"Update Event Note ({j['booking_code']})",
                        "preview_summary": f"Update STAGE-managed block in Notes with new schedule/venue.",
                        "idempotency_key": f"{j['booking_id']}:notes:update:{change_token}",
                        "approved_by_user": auto_exec,
                        "status": "APPROVED" if auto_exec else "PENDING_APPROVAL",
                        "payload_json": {
                            "note_id": j["notes_external_id"],
                            "external_id": j["notes_external_id"],
                            "name": f"STAGE Itinerary — {j['event_title']} ({j['booking_code']})",
                            "title": f"STAGE Itinerary — {j['event_title']} ({j['booking_code']})",
                            "booking_ref": j["booking_code"],
                            "booking_code": j["booking_code"],
                            "body": (
                                f"# {j['event_title']} [Managed by STAGE]\n"
                                f"<!-- STAGE-MANAGED-START:{j['booking_code']} -->\n"
                                f"Booking Reference: {j['booking_code']}\n"
                                f"[UPDATED] {change_reason}\n"
                                f"Start: {start_dt.isoformat()}\n"
                                f"Venue: {v_name}\n"
                                f"Address: {v_addr}\n"
                                f"Recommended Arrival: {rec_arrival.isoformat()}\n"
                                f"Apple Maps: {route_info['apple_maps_url']}\n"
                                f"<!-- STAGE-MANAGED-END:{j['booking_code']} -->"
                            ),
                        },
                    }
                )
            if new_venue_name or new_venue_address:
                for old_act in await self.repo.list_actions(j["id"]):
                    if old_act["target_app"] == "maps" and old_act["status"] in ("COMPLETED", "APPROVED", "PENDING_APPROVAL"):
                        await self.repo.update_action(old_act["id"], {"status": "CANCELLED"})
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "maps",
                    "operation_type": "prepare_route",
                    "specialist_agent": "navigation_travel_agent",
                    "title": f"Recalculate Route to {v_name}",
                    "preview_summary": f"Updated Apple Maps route to {v_addr}.",
                    "idempotency_key": f"{j['booking_id']}:maps:update:{change_token}",
                    "approved_by_user": auto_exec,
                    "status": "APPROVED" if auto_exec else "PENDING_APPROVAL",
                    "payload_json": {
                        "destination_name": v_name,
                        "destination_address": v_addr,
                        "destination_lat": v_lat,
                        "destination_lng": v_lng,
                        "origin_label": j.get("origin_label"),
                        "origin_lat": j.get("origin_lat"),
                        "origin_lng": j.get("origin_lng"),
                        "travel_mode": j["travel_mode"],
                    },
                }
            )
            # External emails on schedule/venue changes ALWAYS require explicit user approval
            b_row = (
                await self.session.execute(
                    text("SELECT attendee_email, attendee_name FROM bookings WHERE id = :bid LIMIT 1"),
                    {"bid": j["booking_id"]},
                )
            ).mappings().first()
            u_row = (
                await self.session.execute(
                    text("SELECT name, email FROM users WHERE id = :uid LIMIT 1"),
                    {"uid": j["user_id"]},
                )
            ).mappings().first()
            recipient_email = (
                (b_row["attendee_email"] if b_row else None)
                or (u_row["email"] if u_row else None)
                or ""
            )
            recipient_name = (
                (b_row["attendee_name"] if b_row and b_row.get("attendee_name") else None)
                or (u_row["name"] if u_row else None)
                or recipient_email
            )
            time_changed = bool(new_date or new_time)
            if time_changed and venue_changed:
                change_label = "Schedule & Venue Update"
            elif venue_changed:
                change_label = "Venue Change"
            else:
                change_label = "Schedule Change"
            if recipient_email:
                await self._prepare_journey_gmail_action(
                    journey_id=j["id"],
                    booking_id=j["booking_id"],
                    user_id=j["user_id"],
                    event_id=j.get("event_id"),
                    booking_code=j["booking_code"],
                    recipient_email=recipient_email,
                    recipient_name=recipient_name,
                    title=f"Send {change_label} Email ({j['booking_code']})",
                    preview_summary=f"Notify {recipient_email} of {change_label.lower()} for {j['event_title']}.",
                    subject=f"STAGE {change_label}: {j['event_title']} ({j['booking_code']})",
                    body_text=(
                        f"{change_reason}\n"
                        f"New Start: {start_dt.isoformat()}\n"
                        f"Venue: {v_name} ({v_addr})\n"
                        f"Route: {route_info['apple_maps_url']}"
                    ),
                    idempotency_key=f"{j['booking_id']}:gmail:update:{change_token}",
                )
            await self.repo.add_audit_log(
                journey_id=j["id"],
                user_id=j["user_id"],
                event_type="event.change_detected",
                actor="event_lifecycle_monitoring_agent",
                message=f"Detected event change ({change_reason}); scheduled cross-app updates.",
            )
            updated_results.append(await self._execute_approved_actions(j["id"], j["user_id"]))
        return updated_results

    async def cancel_journey(
        self,
        *,
        booking_id: str,
        reason: str = "Booking cancelled",
    ) -> Optional[Dict[str, Any]]:
        """Cleanup STAGE-owned Calendar, Reminders, and Notes on cancellation while preserving user data."""
        j = await self.repo.get_by_booking(booking_id)
        if not j or j["status"] == "CANCELLED":
            return j
        policy = await self.repo.get_policy(j["user_id"])
        token = uuid.uuid4().hex[:8]

        for act in await self.repo.list_actions(j["id"]):
            if act["status"] in ("PENDING_APPROVAL", "APPROVED", "RETRY_PENDING", "REQUIRES_PERMISSION"):
                await self.repo.update_action(act["id"], {"status": "CANCELLED"})
            elif act["target_app"] == "maps" and act["status"] == "COMPLETED":
                await self.repo.update_action(act["id"], {"status": "CANCELLED"})

        auto_clean = not bool(policy.get("ask_before_delete", False))
        if j.get("calendar_external_id"):
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "calendar",
                    "operation_type": "cancel",
                    "specialist_agent": "calendar_agent",
                    "title": f"Cancel STAGE Calendar Event ({j['booking_code']})",
                    "preview_summary": f"Remove STAGE-created calendar entry {j['calendar_external_id']}.",
                    "idempotency_key": f"{j['booking_id']}:calendar:cancel:{token}",
                    "approved_by_user": auto_clean,
                    "status": "APPROVED" if auto_clean else "PENDING_APPROVAL",
                    "payload_json": {"event_id": j["calendar_external_id"], "external_id": j["calendar_external_id"], "booking_code": j["booking_code"], "confirm": auto_clean},
                }
            )
        for idx, rem_id in enumerate(j.get("reminder_external_ids_json") or []):
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "reminders",
                    "operation_type": "cancel",
                    "specialist_agent": "reminder_agent",
                    "title": f"Cancel Event Reminder ({j['booking_code']})",
                    "preview_summary": f"Cancel obsolete STAGE reminder {rem_id}.",
                    "idempotency_key": f"{j['booking_id']}:reminders:cancel:{token}:{idx}",
                    "approved_by_user": auto_clean,
                    "status": "APPROVED" if auto_clean else "PENDING_APPROVAL",
                    "payload_json": {"reminder_id": rem_id, "external_id": rem_id, "booking_code": j["booking_code"], "confirm": auto_clean},
                }
            )
        if j.get("notes_external_id") and policy.get("preserve_notes_on_cancel", True):
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "notes",
                    "operation_type": "cancel",
                    "specialist_agent": "notes_agent",
                    "title": f"Mark Event Note Cancelled ({j['booking_code']})",
                    "preview_summary": "Mark STAGE-managed note section as [CANCELLED] while preserving user notes.",
                    "idempotency_key": f"{j['booking_id']}:notes:cancel:{token}",
                    "approved_by_user": True,
                    "status": "APPROVED",
                    "payload_json": {
                        "note_id": j["notes_external_id"],
                        "external_id": j["notes_external_id"],
                        "booking_ref": j["booking_code"],
                        "booking_code": j["booking_code"],
                        "body": f"[CANCELLED] {reason} — Booking {j['booking_code']} cancelled.",
                    },
                }
            )
        elif j.get("notes_external_id"):
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "notes",
                    "operation_type": "cancel",
                    "specialist_agent": "notes_agent",
                    "title": f"Delete STAGE Event Note ({j['booking_code']})",
                    "preview_summary": f"Delete STAGE-managed note {j['notes_external_id']}.",
                    "idempotency_key": f"{j['booking_id']}:notes:cancel:{token}",
                    "approved_by_user": auto_clean,
                    "status": "APPROVED" if auto_clean else "PENDING_APPROVAL",
                    "payload_json": {
                        "note_id": j["notes_external_id"],
                        "external_id": j["notes_external_id"],
                        "booking_ref": j["booking_code"],
                        "booking_code": j["booking_code"],
                        "confirm": auto_clean,
                    },
                }
            )

        await self._execute_approved_actions(j["id"], j["user_id"])

        # Prepare approval-protected cancellation notification ONLY if booking or event is actually cancelled
        b_cancel = (
            await self.session.execute(
                text("SELECT status, attendee_email, attendee_name FROM bookings WHERE id = :bid LIMIT 1"),
                {"bid": j["booking_id"]},
            )
        ).mappings().first()
        ev_cancel = None
        if j.get("event_id"):
            ev_cancel = (
                await self.session.execute(
                    text("SELECT status FROM events WHERE id = :eid LIMIT 1"),
                    {"eid": j["event_id"]},
                )
            ).mappings().first()
        actually_cancelled = (
            (b_cancel is not None and str(b_cancel["status"]).lower() == "cancelled")
            or (ev_cancel is not None and str(ev_cancel["status"]).lower() == "cancelled")
        )
        if actually_cancelled and b_cancel and b_cancel.get("attendee_email"):
            cancel_kind = (
                "Event Cancellation"
                if (ev_cancel is not None and str(ev_cancel["status"]).lower() == "cancelled")
                else "Booking Cancellation"
            )
            await self._prepare_journey_gmail_action(
                journey_id=j["id"],
                booking_id=j["booking_id"],
                user_id=j["user_id"],
                event_id=j.get("event_id"),
                booking_code=j["booking_code"],
                recipient_email=b_cancel["attendee_email"],
                recipient_name=b_cancel.get("attendee_name") or b_cancel["attendee_email"],
                title=f"Send {cancel_kind} Email ({j['booking_code']})",
                preview_summary=f"Notify {b_cancel['attendee_email']} of {cancel_kind.lower()} for {j['event_title']}.",
                subject=f"STAGE {cancel_kind}: {j['event_title']} ({j['booking_code']})",
                body_text=(
                    f"{cancel_kind} notice for booking {j['booking_code']} ({j['event_title']}).\n"
                    f"Reason: {reason}"
                ),
                idempotency_key=f"{j['booking_id']}:gmail:cancel:{j['booking_code']}",
            )

        await self.repo.update_journey(
            j["id"],
            {
                "status": "CANCELLED",
                "maps_url": None,
                "departure_iso": None,
                "travel_duration_min": None,
                "road_distance_km": None,
                "traffic_duration_min": None,
                "travel_provenance_status": "INVALIDATED",
                "travel_failure_reason": None,
                "last_sync_at": datetime.now(timezone.utc),
            },
        )
        await self.repo.add_audit_log(
            journey_id=j["id"],
            user_id=j["user_id"],
            event_type="journey.cancelled",
            actor="event_lifecycle_monitoring_agent",
            message=f"Coordinated cancellation cleanup ({reason}). Unrelated personal records preserved.",
        )
        return await self.get_journey_detail(j["id"], j["user_id"])

    async def refresh_travel_estimate(
        self,
        *,
        journey_id: str,
        user_id: str,
        origin_id: Optional[str] = None,
        origin_label: Optional[str] = None,
        origin_lat: Optional[float] = None,
        origin_lng: Optional[float] = None,
        arrival_buffer_min: Optional[int] = None,
        travel_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Recompute travel estimate, departure recommendation, and route URL for an owned journey."""
        j = await self.repo.get_by_booking(journey_id)
        if not j or j["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event journey not found.")
        if j["status"] == "CANCELLED":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot refresh travel for a cancelled journey.")

        eff_origin_label = j.get("origin_label")
        eff_origin_lat = j.get("origin_lat")
        eff_origin_lng = j.get("origin_lng")

        if origin_id:
            saved = await self.repo.get_origin(origin_id, user_id)
            if not saved or not saved.get("consent_granted"):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Authorized origin not found.")
            eff_origin_label = saved.get("address") or saved.get("label")
            eff_origin_lat = saved.get("lat")
            eff_origin_lng = saved.get("lng")
        elif origin_label is not None or origin_lat is not None or origin_lng is not None:
            eff_origin_label = origin_label
            eff_origin_lat = origin_lat
            eff_origin_lng = origin_lng

        eff_mode = str(travel_mode or j.get("travel_mode") or "driving")
        eff_buffer = int(arrival_buffer_min if arrival_buffer_min is not None else (j.get("arrival_buffer_min") or 30))
        start_dt = datetime.fromisoformat(j["event_start_iso"])

        t_res = await self.travel_service.calculate(
            origin_label=eff_origin_label,
            origin_lat=eff_origin_lat,
            origin_lng=eff_origin_lng,
            dest_name=j["venue_name"],
            dest_address=j.get("venue_address"),
            dest_lat=j.get("venue_lat"),
            dest_lng=j.get("venue_lng"),
            travel_mode=eff_mode,
            event_start=start_dt,
            arrival_buffer_min=eff_buffer,
        )
        route_info = AppleMapsAdapter.build_route_urls(
            destination_name=j["venue_name"],
            destination_address=j.get("venue_address"),
            destination_lat=j.get("venue_lat"),
            destination_lng=j.get("venue_lng"),
            origin_label=eff_origin_label,
            origin_lat=eff_origin_lat,
            origin_lng=eff_origin_lng,
            travel_mode=eff_mode,
        )

        await self.repo.update_journey(
            j["id"],
            {
                "origin_label": eff_origin_label,
                "origin_lat": eff_origin_lat,
                "origin_lng": eff_origin_lng,
                "travel_mode": eff_mode,
                "arrival_buffer_min": eff_buffer,
                "travel_duration_min": t_res.travel_duration_min,
                "road_distance_km": t_res.road_distance_km,
                "traffic_duration_min": t_res.traffic_duration_min,
                "travel_provider": t_res.travel_provider,
                "travel_calculated_at": t_res.calculated_at,
                "travel_provenance_status": t_res.provenance_status,
                "travel_failure_reason": t_res.failure_reason,
                "recommended_arrival_iso": t_res.recommended_arrival_iso,
                "departure_iso": t_res.recommended_departure_iso,
                "maps_url": route_info["apple_maps_url"],
            },
        )
        await self.repo.add_audit_log(
            journey_id=j["id"],
            user_id=user_id,
            event_type="travel.refreshed",
            actor="navigation_travel_agent",
            message=f"Travel estimate refreshed ({t_res.provenance_status}).",
        )
        return await self.get_journey_detail(j["id"], user_id)

    async def get_journey_detail(self, journey_or_booking_id: str, user_id: str) -> Dict[str, Any]:
        j = await self.repo.get_by_booking(journey_or_booking_id)
        if not j or j["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event journey not found.")
        actions = await self.repo.list_actions(j["id"])
        approvals = await self.repo.list_approvals(j["id"])
        audit_logs = await self.repo.list_audit_logs(j["id"])
        policy = await self.repo.get_policy(user_id)

        comms_repo = AgenticCommsRepository(self.session)
        accts = await comms_repo.list_accounts_for_user(user_id)
        gmail_acct = next((a for a in accts if a.provider == "gmail"), None)
        gmail_summary = (
            {
                "id": gmail_acct.id,
                "provider": gmail_acct.provider,
                "account_email": gmail_acct.account_email,
                "status": gmail_acct.status,
                "last_error": gmail_acct.last_error,
                "verified_at": gmail_acct.verified_at.isoformat() if gmail_acct.verified_at else None,
            }
            if gmail_acct is not None
            else None
        )

        for act in actions:
            act["dependencies"] = build_action_dependencies(str(j["booking_id"]), str(act["idempotency_key"]))
            if act.get("target_app") == "gmail":
                cmsg_id = (act.get("payload_json") or {}).get("communication_message_id")
                if cmsg_id:
                    cmsg = await comms_repo.get_message(str(cmsg_id))
                    if cmsg is not None and cmsg.user_id == user_id:
                        act["comm_status"] = cmsg.status
                        act["provider_message_id"] = cmsg.provider_message_id
                        act["provider_thread_id"] = cmsg.provider_thread_id
                        act["comm_last_error"] = cmsg.last_error

        latest_metrics = next(
            (
                log.get("metadata")
                for log in reversed(audit_logs)
                if log.get("event_type") == "journey.metrics" and isinstance(log.get("metadata"), dict)
            ),
            None,
        )

        return {
            "journey": j,
            "actions": actions,
            "approvals": approvals,
            "audit_logs": audit_logs,
            "policy": policy,
            "gmail_account": gmail_summary,
            "execution_metrics": latest_metrics,
        }
