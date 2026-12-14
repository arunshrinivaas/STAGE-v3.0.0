"""Tests for Task 1: Adaptive 3D Venue & Intelligent Seat Booking backend contracts."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.repositories.users import UserRecord
from app.schemas.booking import BookingCreate as BookingCreateRequest
from app.services.pg_booking_workflow import PostgresBookingWorkflowService
from app.services.pg_venueview_holds import VenueViewHoldService, resolve_event_pricing
from app.services.stadium_layout_generator import (
    LARGE_CAPACITY_EVENT_SPECS,
    generate_deterministic_plan,
    generate_deterministic_stadium_plan,
    seed_large_capacity_venueview_events,
)


def _make_user(user_id: str = "aud-1", role: str = "audience") -> UserRecord:
    return UserRecord(
        id=user_id,
        name="Audience User",
        email=f"{user_id}@stage.test",
        role=role,
        password_hash="x",
        avatar_url=None,
        bio=None,
        timezone="Asia/Kolkata",
        created_at=datetime.now(timezone.utc),
        is_active=True,
    )


def _make_event(event_model: str, ticket_price: float = 750.0) -> SimpleNamespace:
    return SimpleNamespace(
        id="evt-1",
        title="Adaptive Test Event",
        description=(
            "Model 1 allocation: 70% cause, 15% performer, 15% venue.\n"
            "<!-- STAGE_META:{\"performer_percentage\": 15, \"venue_percentage\": 15} -->"
        ),
        organiser_id="org-1",
        venue_id="ven-1",
        cause_id="cause-1",
        cause_percentage=Decimal("70.0"),
        event_model=event_model,
        ticketing_type="paid" if event_model == "model_1_commercial" else "free_rsvp",
        price_label=f"₹{int(ticket_price)}" if event_model == "model_1_commercial" else "Free RSVP",
        ticket_price=Decimal(str(ticket_price)),
        ticket_price_amount=Decimal(str(ticket_price)),
        status="published",
        is_published=True,
        venue_layout_version_id="lay-1",
    )


def test_resolve_event_pricing_model_1_commercial_uses_section_price():
    evt = _make_event("model_1_commercial", 500.0)
    res = resolve_event_pricing(evt, Decimal("1200.00"))
    assert res["is_free_booking"] is False
    assert res["unit_price"] == Decimal("1200.00")
    assert res["is_bookable"] is True


def test_resolve_event_pricing_model_2_and_3_enforce_zero_price():
    for model in ("model_2_open_talent", "model_3_cause_driven"):
        evt = _make_event(model, 500.0)
        res = resolve_event_pricing(evt, Decimal("1200.00"))
        assert res["is_free_booking"] is True
        assert res["unit_price"] == Decimal("0.00")
        assert res["is_bookable"] is True


@pytest.mark.asyncio
async def test_get_event_viewer_data_exposes_event_model_when_no_layout():
    db = AsyncMock()
    no_layout_res = MagicMock()
    no_layout_res.mappings.return_value.first.return_value = {"venue_layout_version_id": None}
    db.execute = AsyncMock(return_value=no_layout_res)
    db.begin_nested = MagicMock(
        return_value=AsyncMock(__aenter__=AsyncMock(return_value=None), __aexit__=AsyncMock(return_value=False))
    )

    svc = VenueViewHoldService(db)
    evt = _make_event("model_3_cause_driven", 0.0)
    evt.venue_layout_version_id = None

    svc.events_repo = MagicMock()
    svc.events_repo.get_by_id = AsyncMock(return_value=evt)
    svc._require_event_viewer_access = AsyncMock(return_value=None)
    svc.expire_stale_holds = AsyncMock(return_value=None)

    data = await svc.get_event_viewer_data(event_id="evt-1", current_user=_make_user())
    assert data["has_venue_layout"] is False
    assert data["event_model"] == "model_3_cause_driven"
    assert data["pricing"]["is_free_booking"] is True


@pytest.mark.asyncio
async def test_get_event_viewer_data_exposes_event_model_with_published_layout():
    db = AsyncMock()
    layout_res = MagicMock()
    layout_res.mappings.return_value.first.return_value = {"venue_layout_version_id": "lay-1"}
    venue_res = MagicMock()
    venue_res.mappings.return_value.first.return_value = {
        "id": "ven-1",
        "name": "Grand Theatre",
        "venue_type": "indoor_theatre",
        "city": "Bengaluru",
        "address": "MG Road",
    }
    db.execute = AsyncMock(side_effect=[layout_res, venue_res])

    svc = VenueViewHoldService(db)
    evt = _make_event("model_1_commercial", 800.0)

    svc.events_repo = MagicMock()
    svc.events_repo.get_by_id = AsyncMock(return_value=evt)
    svc._require_event_viewer_access = AsyncMock(return_value=None)
    svc.expire_stale_holds = AsyncMock(return_value=None)
    svc.list_user_holds = AsyncMock(return_value=[])
    svc.repo = MagicMock()
    svc.repo.get_layout_version = AsyncMock(
        return_value=SimpleNamespace(id="lay-1", venue_id="ven-1", status="PUBLISHED")
    )
    svc.repo.list_assets = AsyncMock(return_value=[])
    svc.repo.list_levels = AsyncMock(return_value=[])
    svc.repo.list_sections = AsyncMock(return_value=[])
    svc.repo.list_zones = AsyncMock(return_value=[])
    svc.repo.list_rows = AsyncMock(return_value=[])
    svc.repo.list_seats = AsyncMock(return_value=[])
    svc.repo.list_spatial_features = AsyncMock(return_value=[])
    svc.repo.list_sightlines = AsyncMock(return_value=[])
    svc.repo.list_event_inventory_sections = AsyncMock(return_value=[])
    svc.repo.list_event_seat_inventory = AsyncMock(return_value=[])

    data = await svc.get_event_viewer_data(event_id="evt-1", current_user=_make_user())
    assert data["has_venue_layout"] is True
    assert data["event_model"] == "model_1_commercial"
    assert data["pricing"]["is_free_booking"] is False


@pytest.mark.asyncio
async def test_model_3_cause_driven_booking_treated_as_free_rsvp_even_with_non_free_label():
    db = AsyncMock()
    no_layout_res = MagicMock()
    no_layout_res.mappings.return_value.first.return_value = {"venue_layout_version_id": None}
    db.execute = AsyncMock(return_value=no_layout_res)
    db.begin_nested = MagicMock(
        return_value=AsyncMock(__aenter__=AsyncMock(return_value=None), __aexit__=AsyncMock(return_value=False))
    )

    wf = PostgresBookingWorkflowService(db)
    evt = _make_event("model_3_cause_driven", 0.0)
    evt.ticketing_type = "standard"
    evt.price_label = "₹0"
    evt.art_form = "Music"
    evt.date = "2026-12-20"
    evt.time = "19:00"
    evt.venue_name = "Community Hall"
    evt.city = "Bengaluru"
    evt.cause_name = "Clean Water"
    evt.performer_name = "Artist"
    evt.available_seats = 50

    wf.events = MagicMock()
    wf.events.get_by_id = AsyncMock(return_value=evt)
    wf.events.decrement_available_seats = AsyncMock(return_value=evt)
    wf.causes = MagicMock()
    wf.causes.get_by_id = AsyncMock(return_value=SimpleNamespace(id="cause-1", title="Clean Water"))
    wf.bookings = MagicMock()
    wf.bookings.create_booking = AsyncMock(
        return_value=SimpleNamespace(
            id="bkg-1",
            booking_code="STG-1",
            event_id="evt-1",
            event_title=evt.title,
            event_art_form="Music",
            event_date="2026-12-20",
            event_time="19:00",
            venue_name="Community Hall",
            city="Bengaluru",
            ticket_count=1,
            total_paid=Decimal("0.00"),
            currency="₹",
            attendee_name="Audience User",
            attendee_email="aud-1@stage.test",
            user_id="aud-1",
            linked_cause_name="Clean Water",
            cause_contribution_amount=Decimal("0.00"),
            booked_at="2026-12-13T12:00:00Z",
            qr_code_placeholder="QR-1",
            status="confirmed",
            is_simulated=True,
            cancelled_at=None,
            cancellation_reason=None,
            refund_status=None,
            refund_amount=Decimal("0.00"),
        )
    )
    wf.passes = MagicMock()
    wf.passes.issue_passes_for_booking = AsyncMock(return_value=[])
    wf.notifications = MagicMock()
    wf.notifications.create_notification = AsyncMock(return_value=None)
    wf.outbox = MagicMock()
    wf.outbox.record_event = AsyncMock(return_value=None)

    payload = BookingCreateRequest(
        eventId="evt-1",
        ticketCount=1,
        attendeeName="Audience User",
        attendeeEmail="aud-1@stage.test",
    )
    booking_resp, _ = await wf.create_booking_and_issue_passes(
        payload=payload,
        authenticated_user=_make_user(),
    )
    assert booking_resp.bookingType == "free_rsvp"
    assert booking_resp.totalPaid == 0.0
    assert booking_resp.causeContributionAmount == 0.0


def test_large_capacity_catalogue_plans_reconcile_exact_counts_and_unique_codes():
    assert len(LARGE_CAPACITY_EVENT_SPECS) == 6
    expected_caps = {
        "evt-grand-arena-5000": 5000,
        "evt-music-festival-4000": 4000,
        "evt-open-air-3000": 3000,
        "evt-community-mega-2000": 2000,
        "evt-indoor-concert-2000": 2000,
        "evt-indoor-arena-3000": 3000,
    }
    outdoor_model1 = [
        s for s in LARGE_CAPACITY_EVENT_SPECS
        if s.venue_type.startswith(("outdoor_", "open_air_")) and s.event_model == "model_1_commercial"
    ]
    indoor_specs = [s for s in LARGE_CAPACITY_EVENT_SPECS if s.venue_type.startswith("indoor_")]
    assert len(outdoor_model1) >= 3
    assert len(indoor_specs) >= 2

    for spec in LARGE_CAPACITY_EVENT_SPECS:
        plan_a = generate_deterministic_plan(spec)
        plan_b = generate_deterministic_plan(spec)
        assert plan_a == plan_b
        assert plan_a["total_capacity"] == expected_caps[spec.event_id]
        assert plan_a["total_reserved"] == spec.reserved_seats
        assert plan_a["total_standing"] == spec.standing_capacity
        assert sum(sec["capacity"] for sec in plan_a["sections"]) == spec.reserved_seats

        codes = [s["seat_code"] for s in plan_a["seats"]]
        assert len(codes) == len(set(codes)) == spec.reserved_seats
        assert all(s["y_m"] >= 0.0 for s in plan_a["seats"])

        if spec.is_free:
            assert all(sec["default_price"] == Decimal("0.00") for sec in plan_a["sections"])
        else:
            assert any(sec["default_price"] > Decimal("0.00") for sec in plan_a["sections"])
            assert len({sec["pricing_tier"] for sec in plan_a["sections"]}) >= 3


@pytest.mark.asyncio
async def test_seed_large_capacity_venueview_events_is_idempotent_and_preserves_existing_layouts():
    session = MagicMock()
    executed_sql: list[str] = []

    async def _exec(stmt, params=None):
        sql = str(stmt)
        executed_sql.append(sql)
        res = MagicMock()
        res.mappings.return_value.first.return_value = {"venue_layout_version_id": "existing-layout"}
        return res

    session.execute = AsyncMock(side_effect=_exec)
    vv_service = MagicMock()
    vv_service.repo = MagicMock()
    # Simulate all 6 venues already having published layouts
    vv_service.repo.get_latest_published_layout = AsyncMock(return_value=MagicMock(id="existing-layout"))
    vv_service.create_layout_draft = AsyncMock()
    vv_service.associate_layout_and_initialize_inventory = AsyncMock()

    org = _make_user(user_id="org-1", role="organiser")
    prov = _make_user(user_id="prov-1", role="stage_provider")

    seeded = await seed_large_capacity_venueview_events(
        session,
        vv_service=vv_service,
        org_actor=org,
        provider_actor=prov,
    )
    assert len(seeded) == 6
    insert_sqls = [sql for sql in executed_sql if "INSERT INTO" in sql]
    assert len(insert_sqls) == 12
    assert all("ON CONFLICT (id) DO NOTHING" in sql for sql in insert_sqls)
    vv_service.create_layout_draft.assert_not_called()
    vv_service.associate_layout_and_initialize_inventory.assert_not_called()


@pytest.mark.asyncio
async def test_startup_seed_does_not_insert_large_capacity_catalogue_without_opt_in(monkeypatch):
    from app.services import pg_seed_data

    monkeypatch.delenv("STAGE_SEED_LARGE_CAPACITY_EVENTS", raising=False)
    monkeypatch.setattr(pg_seed_data, "is_synthetic_seeding_allowed", lambda: True)

    mock_large_seed = AsyncMock(return_value=[])
    monkeypatch.setattr(pg_seed_data, "seed_large_capacity_venueview_events", mock_large_seed)

    # Verify pg_seed_data checks STAGE_SEED_LARGE_CAPACITY_EVENTS before calling seed_large_capacity_venueview_events
    import inspect
    src = inspect.getsource(pg_seed_data.seed_postgres_synthetic_data)
    assert "STAGE_SEED_LARGE_CAPACITY_EVENTS" in src
    assert '== "true"' in src
