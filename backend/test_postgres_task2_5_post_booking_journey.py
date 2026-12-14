"""Task 2.5 regression tests for post-booking Event Journey orchestration & owner resolution."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.services.pg_journey_coordinator import JourneyCoordinator


@pytest.mark.asyncio
async def test_prepare_journey_resolves_booking_owner_by_user_id_when_attendee_email_differs():
    session = MagicMock()
    coord = JourneyCoordinator(session)
    coord.repo = MagicMock()
    coord.repo.get_by_booking = AsyncMock(return_value=None)
    coord.repo.get_policy = AsyncMock(return_value={"default_arrival_buffer_min": 30, "default_travel_mode": "driving"})
    coord.repo.get_default_origin = AsyncMock(return_value=None)
    coord.repo.create_journey = AsyncMock(return_value={"id": "jrn-1", "booking_id": "bk-1", "user_id": "usr-rhea"})

    recorded_actions: list[dict] = []

    async def _upsert_action(payload):
        recorded_actions.append(payload)
        return {"id": f"act-{len(recorded_actions)}", **payload}

    coord.repo.upsert_action = AsyncMock(side_effect=_upsert_action)
    coord.repo.add_audit_log = AsyncMock(return_value=None)
    coord.get_journey_detail = AsyncMock(return_value={"journey": {"id": "jrn-1", "user_id": "usr-rhea"}, "actions": recorded_actions})

    future_date = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d")

    async def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        m = res.mappings.return_value
        if "FROM bookings" in sql:
            m.first.return_value = {
                "id": "bk-1",
                "booking_code": "STG-BK-1",
                "event_id": "evt-01",
                "event_title": "Echoes of the Ghats",
                "event_date": future_date,
                "event_time": "19:00",
                "venue_name": "The Vault Amphitheater",
                "city": "Kolkata",
                "ticket_count": 2,
                "total_paid": Decimal("900.00"),
                "currency": "INR",
                "attendee_name": "Pooja Sen",
                "attendee_email": "pooja.guest@example.com",  # Differs from owner email!
                "user_id": "usr-rhea",
                "status": "confirmed",
                "is_simulated": True,
            }
        elif "FROM users WHERE id" in sql:
            m.first.return_value = {
                "id": "usr-rhea",
                "name": "Rhea Sen",
                "email": "rhea.sen@example.com",
                "timezone": "Asia/Kolkata",
            }
        elif "FROM events" in sql:
            m.first.return_value = {
                "id": "evt-01",
                "venue_id": "venue-01",
                "date": future_date,
                "time": "19:00",
                "venue_name": "The Vault Amphitheater",
                "event_model": "model_1_commercial",
            }
        elif "FROM stage_venues" in sql:
            m.first.return_value = {
                "id": "venue-01",
                "address": "14 River Heritage Way, Kolkata",
                "lat": None,
                "lng": None,
            }
        else:
            m.first.return_value = None
        return res

    session.execute = AsyncMock(side_effect=_exec)
    coord.travel_service = MagicMock()
    coord.travel_service.calculate = AsyncMock(
        return_value=MagicMock(
            travel_duration_min=None,
            road_distance_km=None,
            traffic_duration_min=None,
            recommended_arrival_iso=(datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            recommended_departure_iso=None,
            travel_provider="unavailable",
            calculated_at=datetime.now(timezone.utc),
            provenance_status="UNAVAILABLE",
            failure_reason="Origin not provided",
        )
    )

    gmail_calls: list[dict] = []

    async def _prep_gmail(**kwargs):
        gmail_calls.append(kwargs)
        return {"id": "act-gmail"}

    coord._prepare_journey_gmail_action = AsyncMock(side_effect=_prep_gmail)

    detail = await coord.prepare_journey_for_booking(
        booking_id="bk-1",
        authenticated_user_id="usr-rhea",
    )
    assert detail["journey"]["user_id"] == "usr-rhea"
    # Verify 1 calendar + 3 reminders + 1 notes + 1 maps = 6 upserted actions + 1 gmail = 7 total
    assert len(recorded_actions) == 6
    reminder_keys = [a["idempotency_key"] for a in recorded_actions if a["target_app"] == "reminders"]
    assert reminder_keys == ["bk-1:reminders:prep", "bk-1:reminders:departure", "bk-1:reminders:event_day"]

    notes_act = next(a for a in recorded_actions if a["target_app"] == "notes")
    assert notes_act["payload_json"]["title"] == f"STAGE | Echoes of the Ghats | {future_date}"
    for section in ("## A. Booking Confirmation", "## B. Event Information", "## C. Location & Maps", "## D. Travel & Navigation Plan", "## E. Timeline & Preparation", "## F. Booking & Pass References", "## G. Synchronization Status"):
        assert section in notes_act["payload_json"]["body"]
    assert "Unverified / Unavailable" in notes_act["payload_json"]["body"]

    # Gmail uses verified booking owner's email, not unrelated attendee_email
    assert gmail_calls[0]["recipient_email"] == "rhea.sen@example.com"
    assert "simulated payment" in gmail_calls[0]["body_text"].lower()


@pytest.mark.asyncio
async def test_prepare_journey_rejects_cross_user_access():
    session = MagicMock()
    coord = JourneyCoordinator(session)
    coord.repo = MagicMock()
    coord.repo.get_by_booking = AsyncMock(return_value={"id": "jrn-1", "user_id": "usr-rhea"})

    with pytest.raises(HTTPException) as exc_info:
        await coord.prepare_journey_for_booking(
            booking_id="bk-1",
            authenticated_user_id="usr-other",
        )
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_dag_engine_runs_parallel_waves_isolates_notes_failure_and_retries_without_duplication():
    from app.services.journey_dag_engine import AgentExecutionResult, execute_journey_dag

    journey = {"id": "jrn-1", "booking_id": "bk-1", "booking_code": "STG-BK-1"}
    actions = [
        {"id": "a-gmail", "idempotency_key": "bk-1:gmail:send_email", "specialist_agent": "communications", "status": "APPROVED", "approved_by_user": True},
        {"id": "a-maps", "idempotency_key": "bk-1:maps:prepare_route", "specialist_agent": "navigation_travel_agent", "status": "APPROVED", "approved_by_user": True},
        {"id": "a-cal", "idempotency_key": "bk-1:calendar:create", "specialist_agent": "calendar_agent", "status": "APPROVED", "approved_by_user": True},
        {"id": "a-prep", "idempotency_key": "bk-1:reminders:prep", "specialist_agent": "reminder_agent", "status": "APPROVED", "approved_by_user": True},
        {"id": "a-dep", "idempotency_key": "bk-1:reminders:departure", "specialist_agent": "reminder_agent", "status": "APPROVED", "approved_by_user": True},
        {"id": "a-notes", "idempotency_key": "bk-1:notes:create", "specialist_agent": "notes_agent", "status": "APPROVED", "approved_by_user": True},
    ]

    exec_order: list[str] = []
    notes_should_fail = True

    async def _run_act(act, upstream):
        ik = act["idempotency_key"]
        exec_order.append(ik)
        if ik == "bk-1:notes:create":
            # Verify Notes waited for Maps, Calendar, and Prep Reminder
            assert "bk-1:maps:prepare_route" in upstream
            assert "bk-1:calendar:create" in upstream
            assert "bk-1:reminders:prep" in upstream
            if notes_should_fail:
                return AgentExecutionResult(
                    journey_id="jrn-1",
                    task_id=act["id"],
                    agent_identity=act["specialist_agent"],
                    input_context_ref="booking:STG-BK-1",
                    execution_status="RETRY_PENDING",
                    error_details="Transient Notes adapter failure",
                )
        return AgentExecutionResult(
            journey_id="jrn-1",
            task_id=act["id"],
            agent_identity=act["specialist_agent"],
            input_context_ref="booking:STG-BK-1",
            execution_status="SUCCEEDED",
            structured_result={"ok": True},
        )

    results_1, metrics_1 = await execute_journey_dag(
        journey=journey,
        actions=actions,
        execute_single_action=_run_act,
    )
    assert metrics_1.parallel_waves == 2
    assert metrics_1.max_parallel_tasks == 4  # Wave 1: gmail, maps, cal, prep
    assert metrics_1.retry_count == 1
    assert len(results_1) == 6

    # Simulate persisted statuses after Wave 1+2 where only Notes is RETRY_PENDING
    for a in actions:
        if a["idempotency_key"] == "bk-1:notes:create":
            a["status"] = "RETRY_PENDING"
        else:
            a["status"] = "COMPLETED"
            a["external_object_id"] = f"ext-{a['id']}"

    exec_order.clear()
    notes_should_fail = False
    results_2, metrics_2 = await execute_journey_dag(
        journey=journey,
        actions=actions,
        execute_single_action=_run_act,
    )
    # Only Notes is retried; completed actions (gmail, calendar, reminders, maps) are NOT repeated!
    assert exec_order == ["bk-1:notes:create"]
    assert metrics_2.retry_count == 0
    assert results_2[0].execution_status == "SUCCEEDED"
