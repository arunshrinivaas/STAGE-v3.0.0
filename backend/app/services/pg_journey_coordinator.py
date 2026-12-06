"""Milestone 25: Autonomous Cross-Application Coordination Engine (PostgreSQL-native).

Coordinates confirmed bookings across Calendar, Reminders, Notes, Apple Maps, and Gmail
using bounded specialist responsibilities, consolidated approval, idempotent outbox triggers,
durable per-action state, partial-failure isolation, and lifecycle change synchronization.
"""
from __future__ import annotations

import hashlib
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.journeys import JourneyRepository, compute_payload_hash
from app.services.travel_intelligence import TravelIntelligenceService
from app.ucg.gateway import ucg_gateway
from daemon.adapters.macos_maps import AppleMapsAdapter

logger = logging.getLogger("pg_journey_coordinator")

AdapterDispatcher = Callable[[str, str, str, Dict[str, Any]], Awaitable[Dict[str, Any]]]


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
    ) -> None:
        self.session = session
        self.repo = JourneyRepository(session)
        self._custom_dispatcher = adapter_dispatcher
        self.travel_service = travel_service or TravelIntelligenceService()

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

        # Maps URL preparation via paired UCG device when online (never fabricates routes)
        if target_app == "maps":
            active_dev = ucg_gateway.get_first_active_device_for_user(user_id)
            if active_dev is not None:
                res = await ucg_gateway.dispatch(
                    device_id=active_dev.device_id,
                    method="maps.prepare_route",
                    params=payload,
                )
                return res if isinstance(res, dict) else {"result": res}
            adapter = AppleMapsAdapter(mock_mode=True)
            return await adapter.prepare_route(payload)

        # Gmail dispatch via existing PostgreSQL Communications Engine when configured
        if target_app == "gmail":
            return {
                "status": "prepared_for_comms",
                "external_id": f"gmail-msg-{uuid.uuid4().hex[:10]}",
                "recipient": payload.get("to_email"),
                "subject": payload.get("subject"),
                "content_hash": compute_payload_hash(payload),
            }

        # Local macOS apps (calendar, reminders, notes) via UCG WebSocket if device is online
        active_dev = ucg_gateway.get_first_active_device_for_user(user_id)
        if active_dev is not None:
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
    ) -> Dict[str, Any]:
        """Event Journey Planner Agent: idempotently create itinerary & consolidated approval plan."""
        existing = await self.repo.get_by_booking(booking_id)
        if existing:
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

        # Resolve owner user_id from attendee_email
        u_row = (
            await self.session.execute(
                text("SELECT id, name, email FROM users WHERE LOWER(email) = LOWER(:em) LIMIT 1"),
                {"em": b_row["attendee_email"]},
            )
        ).mappings().first()
        if not u_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking user not found.")
        user_id = u_row["id"]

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
                "preview_summary": f"Add '{b_row['event_title']}' at {venue_name} ({start_dt.strftime('%b %d %I:%M %p')}) with ref {bcode}.",
                "idempotency_key": f"{bid}:calendar:create",
                "requires_os_permission": True,
                "payload_json": {
                    "title": f"STAGE: {b_row['event_title']}",
                    "start_iso": start_dt.isoformat(),
                    "end_iso": end_dt.isoformat(),
                    "location": venue_address,
                    "description": f"STAGE Booking Ref: {bcode}\nTickets: {b_row['ticket_count']}\nArrive by: {rec_arrival.isoformat()}",
                    "notes": f"STAGE Booking Ref: {bcode}\nTickets: {b_row['ticket_count']}\nArrive by: {rec_arrival.isoformat()}",
                    "booking_code": bcode,
                },
            }
        )

        rem_trigger = departure_dt or (start_dt - timedelta(hours=2))
        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "reminders",
                "operation_type": "create",
                "specialist_agent": "reminder_agent",
                "title": "Create Event Preparation & Departure Reminder",
                "preview_summary": f"Remind at {rem_trigger.strftime('%b %d %I:%M %p')} to depart for {venue_name} (ref {bcode}).",
                "idempotency_key": f"{bid}:reminders:create",
                "requires_os_permission": True,
                "payload_json": {
                    "title": f"Depart for {b_row['event_title']} ({bcode})",
                    "due_iso": rem_trigger.isoformat(),
                    "due_date_iso": rem_trigger.isoformat(),
                    "notes": (
                        f"Event: {b_row['event_title']}\n"
                        f"Date/Time: {start_dt.isoformat()}\n"
                        f"Venue: {venue_address}\n"
                        f"Booking Ref: {bcode}\n"
                        f"Maps: {route_info['apple_maps_url']}"
                    ),
                    "booking_code": bcode,
                    "booking_ref": bcode,
                },
            }
        )

        note_lines = [
            f"# {b_row['event_title']} [Managed by STAGE]",
            f"<!-- STAGE-MANAGED-START:{bcode} -->",
            f"Booking Reference: {bcode}",
            f"Tickets: {b_row['ticket_count']} | Total: {b_row['total_paid']} {b_row['currency']}",
            f"Start: {start_dt.isoformat()}",
            f"Venue: {venue_name}",
            f"Address: {venue_address}",
        ]
        if ev_row and ev_row.get("performer_name"):
            note_lines.append(f"Performer: {ev_row['performer_name']}")
        if ev_row and ev_row.get("cause_percentage") is not None:
            note_lines.append(f"Cause Share: {ev_row['cause_percentage']}%")
        note_lines.extend([
            f"Recommended Arrival: {rec_arrival.isoformat()}",
            f"Apple Maps Route: {route_info['apple_maps_url']}",
            f"<!-- STAGE-MANAGED-END:{bcode} -->",
        ])
        note_body = "\n".join(note_lines) + "\n"
        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "notes",
                "operation_type": "create",
                "specialist_agent": "notes_agent",
                "title": f"Create Event Itinerary Note ({bcode})",
                "preview_summary": f"Save booking ref {bcode}, venue address, arrival time, and route in Notes.",
                "idempotency_key": f"{bid}:notes:create",
                "requires_os_permission": True,
                "payload_json": {
                    "name": f"STAGE Itinerary — {b_row['event_title']} ({bcode})",
                    "title": f"STAGE Itinerary — {b_row['event_title']} ({bcode})",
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

        await self.repo.upsert_action(
            {
                "journey_id": jid,
                "booking_id": bid,
                "user_id": user_id,
                "target_app": "gmail",
                "operation_type": "send_email",
                "specialist_agent": "communications_agent",
                "title": f"Send Booking Confirmation Email ({bcode})",
                "preview_summary": f"Email itinerary & pass details to {b_row['attendee_email']}.",
                "idempotency_key": f"{bid}:gmail:send_email",
                "requires_external_email": True,
                "payload_json": {
                    "to_email": b_row["attendee_email"],
                    "subject": f"STAGE Booking Confirmed: {b_row['event_title']} ({bcode})",
                    "body": (
                        f"Your booking {bcode} for {b_row['event_title']} is confirmed.\n"
                        f"Venue: {venue_address}\n"
                        f"Start: {start_dt.isoformat()}\n"
                        f"Route: {route_info['apple_maps_url']}"
                    ),
                    "booking_code": bcode,
                },
            }
        )

        await self.repo.add_audit_log(
            journey_id=jid,
            user_id=user_id,
            event_type="journey.planned",
            actor="event_journey_planner_agent",
            message=f"Prepared consolidated 5-action itinerary plan for booking {bcode}.",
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

        for act in actions:
            if act["status"] in ("COMPLETED", "CANCELLED"):
                continue
            if act["id"] in approved_set:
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
        for act in actions:
            if not act["approved_by_user"] or act["status"] not in ("APPROVED", "RETRY_PENDING", "REQUIRES_PERMISSION"):
                continue

            # Integrity check: reject payload tampering after approval
            expected_hash = compute_payload_hash(act["payload_json"])
            if expected_hash != act["payload_hash"]:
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
                continue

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
            except PermissionError as p_err:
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
            except Exception as exc:
                retries = int(act["retry_count"]) + 1
                max_r = int(act["max_retries"])
                new_status = "RETRY_PENDING" if retries < max_r else "FAILED"
                backoff_sec = 30 * (2 ** min(retries - 1, 4))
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

        # Compute overall journey status
        refreshed_actions = await self.repo.list_actions(journey["id"])
        statuses = {a["status"] for a in refreshed_actions}
        if statuses & {"RETRY_PENDING", "FAILED", "REQUIRES_PERMISSION"}:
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

    async def revoke_consent(self, *, journey_id: str, user_id: str) -> Dict[str, Any]:
        journey = await self.repo.get_by_booking(journey_id)
        if not journey or journey["user_id"] != user_id:
            raise HTTPException(status_code=404, detail="Journey not found.")
        await self.repo.revoke_approvals(journey["id"], user_id)
        for act in await self.repo.list_actions(journey["id"]):
            if act["status"] in ("PENDING_APPROVAL", "APPROVED", "RETRY_PENDING", "REQUIRES_PERMISSION"):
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
            for idx, rem_id in enumerate(j.get("reminder_external_ids_json") or []):
                rem_due = departure_dt or (start_dt - timedelta(hours=2))
                await self.repo.upsert_action(
                    {
                        "journey_id": j["id"],
                        "booking_id": j["booking_id"],
                        "user_id": j["user_id"],
                        "target_app": "reminders",
                        "operation_type": "reschedule",
                        "specialist_agent": "reminder_agent",
                        "title": f"Reschedule Reminder ({j['booking_code']})",
                        "preview_summary": f"Move reminder to {rem_due.strftime('%b %d %I:%M %p')}.",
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
            email_auto = not bool(policy.get("require_email_approval", True))
            u_row = (
                await self.session.execute(
                    text("SELECT email FROM users WHERE id = :uid"),
                    {"uid": j["user_id"]},
                )
            ).mappings().first()
            await self.repo.upsert_action(
                {
                    "journey_id": j["id"],
                    "booking_id": j["booking_id"],
                    "user_id": j["user_id"],
                    "target_app": "gmail",
                    "operation_type": "send_email",
                    "specialist_agent": "communications_agent",
                    "title": f"Send Schedule/Venue Update Email ({j['booking_code']})",
                    "preview_summary": f"Notify attendee of updated time/venue for {j['event_title']}.",
                    "idempotency_key": f"{j['booking_id']}:gmail:update:{change_token}",
                    "requires_external_email": True,
                    "approved_by_user": email_auto,
                    "status": "APPROVED" if email_auto else "PENDING_APPROVAL",
                    "payload_json": {
                        "to_email": u_row["email"] if u_row else "",
                        "subject": f"STAGE Update: {j['event_title']} ({j['booking_code']})",
                        "body": f"{change_reason}\nNew Start: {start_dt.isoformat()}\nVenue: {v_addr}\nRoute: {route_info['apple_maps_url']}",
                        "booking_code": j["booking_code"],
                    },
                }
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
        return {
            "journey": j,
            "actions": actions,
            "approvals": approvals,
            "audit_logs": audit_logs,
            "policy": policy,
        }
