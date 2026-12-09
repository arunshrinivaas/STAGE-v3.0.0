"""PostgreSQL Autonomous Stage Provider Operations Agent Tests (Task 27.2)."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import List

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.orchestrator import create_stage_orchestrator
from app.agents.pg_tools_base import TrustedToolContext
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.agents.stage_match.pg_tools import STAGE_MATCH_PG_TOOLS, AssessVenueSuitabilityInput
from app.repositories.agentic import AgenticRepository
from app.repositories.causes import CausesRepository
from app.repositories.contributions import ContributionCreate, ContributionsRepository
from app.repositories.events import EventsRepository
from app.repositories.financial_settlements import (
    FinancialSettlementCreate,
    FinancialSettlementsRepository,
)
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.user_settings import UserSettingsRepository, UserSettingsUpdate
from app.repositories.users import UserRepository
from app.routers.v3_provider_ops import router as v3_provider_ops_router
from app.services.pg_provider_ops_service import ProviderOperationsService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup(user_ids: List[str], venue_ids: List[str], event_ids: List[str]) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        for eid in event_ids:
            await session.execute(text("DELETE FROM settlement_ledger WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE event_id = :eid)"), {"eid": eid})
            await session.execute(text("DELETE FROM settlement_allocations WHERE settlement_id IN (SELECT id FROM financial_settlements WHERE event_id = :eid)"), {"eid": eid})
            await session.execute(text("DELETE FROM financial_settlements WHERE event_id = :eid"), {"eid": eid})
            await session.execute(text("DELETE FROM contributions WHERE event_id = :eid"), {"eid": eid})
            await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
        await session.execute(text("DELETE FROM causes WHERE id LIKE 'cause-272-%'"))
        for vid in venue_ids:
            await session.execute(text("DELETE FROM stage_venues WHERE id = :vid"), {"vid": vid})
        for uid in user_ids:
            await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_settings WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        await session.commit()


@pytest.mark.asyncio
async def test_task27_2_provider_ops_end_to_end(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.2 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_p1 = f"usr-272-p1-{uuid.uuid4().hex[:8]}"
    uid_p2 = f"usr-272-p2-{uuid.uuid4().hex[:8]}"
    uid_org = f"usr-272-org-{uuid.uuid4().hex[:8]}"
    vid = f"ven-272-{uuid.uuid4().hex[:8]}"
    ev1_id = f"evt-272-m1-{uuid.uuid4().hex[:8]}"
    ev3_id = f"evt-272-m3-{uuid.uuid4().hex[:8]}"

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            p1 = await users_repo.create(
                user_id=uid_p1,
                name="Provider One",
                email=f"{uid_p1}@example.com",
                password_hash="x",
                role="provider",
                username=uid_p1,
            )
            p2 = await users_repo.create(
                user_id=uid_p2,
                name="Provider Two",
                email=f"{uid_p2}@example.com",
                password_hash="x",
                role="provider",
                username=uid_p2,
            )
            org = await users_repo.create(
                user_id=uid_org,
                name="Organiser One",
                email=f"{uid_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_org,
            )
            await UserSettingsRepository(session).update_settings(
                p1.id, UserSettingsUpdate(timezone="America/New_York")
            )

            await StageVenuesRepository(session).create_venue(
                venue_id=vid,
                name="Kalakshetra Acoustic Hall",
                venue_type="Acoustic Hall",
                address="100 Besant Ave",
                neighborhood="Adyar",
                city="Chennai",
                seated_capacity=200,
                standing_capacity=250,
                formatted_capacity="200 seated / 250 standing",
                suitable_categories=["Classical Music", "Folk Music"],
                amenities=["PA Sound System", "Green Room"],
                availability_notice="Available evenings",
                host_name="Provider One",
                host_role="Venue Director",
                host_policy="Approval required for commercial bookings",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                provider_id=p1.id,
                is_published=True,
                status="published",
            )

            svc = ProviderOperationsService(session)

            # 1. Profile upsert & ownership isolation
            prof = await svc.upsert_profile(
                venue_id=vid,
                current_user=p1,
                fields={
                    "verified_address": "100 Besant Ave, Chennai",
                    "max_capacity": 250,
                    "indoor_outdoor": "indoor",
                    "setup_buffer_minutes": 60,
                    "teardown_buffer_minutes": 45,
                    "min_booking_notice_hours": 12,
                    "available_equipment_json": [{"name": "PA Sound System", "qty": 1}],
                    "autonomy_policy_json": {"auto_confirm_routine_bookings": False},
                },
            )
            assert prof.setup_buffer_minutes == 60
            with pytest.raises(HTTPException) as exc_own:
                await svc.get_profile(venue_id=vid, current_user=p2)
            assert exc_own.value.status_code == 403

            # 2. Recurring availability & external calendar block
            rec = await svc.add_recurring_availability(
                venue_id=vid,
                current_user=p1,
                day_of_week=5,
                start_time="17:00",
                end_time="22:00",
            )
            assert rec.day_of_week == 5

            base_start = datetime.now(timezone.utc) + timedelta(days=10)
            base_end = base_start + timedelta(hours=3)
            ext_slot = await svc.block_or_reserve_slot(
                venue_id=vid,
                current_user=p1,
                slot_type="EXTERNAL_CALENDAR",
                start_utc=base_start + timedelta(days=2),
                end_utc=base_start + timedelta(days=2, hours=2),
                reason="Private maintenance (Apple Calendar)",
                external_calendar_uid="cal-uid-123",
            )
            assert ext_slot.slot_type == "EXTERNAL_CALENDAR"

            # 3. Booking request, provisional hold, buffer conflict detection
            breq = await svc.submit_booking_request(
                venue_id=vid,
                requester=org,
                title="Chennai Acoustic Showcase",
                start_utc=base_start,
                end_utc=base_end,
                event_category="Classical Music",
                expected_attendance=180,
                commercial_terms={"fee_model": "model_1_commercial"},
                hold_provisional=True,
                idempotency_key=f"idem-br-{uuid.uuid4().hex[:8]}",
            )
            assert breq.status == "PROVISIONAL"
            assert breq.slot_id is not None

            # Overlapping booking inside teardown buffer must detect conflict
            overlap_check = await svc.check_availability(
                venue_id=vid,
                start_utc=base_end + timedelta(minutes=15),
                end_utc=base_end + timedelta(hours=2),
            )
            assert overlap_check["available"] is False
            assert len(overlap_check["conflicts"]) >= 1

            # Conflicting request does NOT receive a provisional hold, and direct slot reservation raises 409
            conflict_req = await svc.submit_booking_request(
                venue_id=vid,
                requester=org,
                title="Conflicting Event",
                start_utc=base_start + timedelta(minutes=30),
                end_utc=base_end + timedelta(minutes=30),
                hold_provisional=True,
            )
            assert conflict_req.status == "AWAITING_PROVIDER_APPROVAL"
            assert conflict_req.slot_id is None

            with pytest.raises(HTTPException) as exc_conf:
                await svc.block_or_reserve_slot(
                    venue_id=vid,
                    current_user=p1,
                    slot_type="CONFIRMED_BOOKING",
                    start_utc=base_start + timedelta(minutes=30),
                    end_utc=base_end + timedelta(minutes=30),
                )
            assert exc_conf.value.status_code == 409

            # 4. Approval-gated confirmation, rescheduling, and cancellation
            with pytest.raises(HTTPException) as exc_appr:
                await svc.confirm_booking_request(booking_request_id=breq.id, current_user=p1, approval_id=None)
            assert exc_appr.value.status_code == 409

            arepo = AgenticRepository(session)
            prov_task = await arepo.create_task(
                user_id=p1.id,
                title="Provider booking confirmation approval",
                objective="Provider booking confirmation approval",
            )
            prov_step = await arepo.create_step(
                task_id=prov_task.id,
                step_order=1,
                specialist_agent="stage_provider_ops",
                title="Confirm booking",
                description="Confirm booking",
                action_category="booking_confirmation",
                requires_approval=True,
            )
            prov_appr = await arepo.create_approval(
                task_id=prov_task.id,
                step_id=prov_step.id,
                user_id=p1.id,
                action_category="booking_confirmation",
                specialist_agent="stage_provider_ops",
                title="Approve venue booking confirmation",
                reason="Test approval",
                consequence="Confirms venue booking",
                proposed_payload={"booking_request_id": breq.id},
            )
            await arepo.decide_approval(approval_id=prov_appr.id, status="APPROVED", decided_by=p1.id)

            confirmed = await svc.confirm_booking_request(
                booking_request_id=breq.id,
                current_user=p1,
                approval_id=prov_appr.id,
            )
            assert confirmed.status == "CONFIRMED"

            resch_appr = await arepo.create_approval(
                task_id=prov_task.id,
                step_id=prov_step.id,
                user_id=p1.id,
                action_category="booking_confirmation",
                specialist_agent="stage_provider_ops",
                title="Approve venue booking reschedule",
                reason="Test reschedule approval",
                consequence="Reschedules venue booking",
                proposed_payload={"booking_request_id": breq.id},
            )
            await arepo.decide_approval(approval_id=resch_appr.id, status="APPROVED", decided_by=p1.id)

            rescheduled = await svc.reschedule_booking_request(
                booking_request_id=breq.id,
                current_user=p1,
                new_start_utc=base_start + timedelta(days=5),
                new_end_utc=base_start + timedelta(days=5, hours=3),
                approval_id=resch_appr.id,
            )
            assert rescheduled.status == "CONFIRMED"

            cancelled = await svc.cancel_booking_request(booking_request_id=breq.id, current_user=p1)
            assert cancelled.status == "CANCELLED"

            # After cancellation, original slot is released and available again
            post_cancel_check = await svc.check_availability(
                venue_id=vid, start_utc=base_start, end_utc=base_end
            )
            assert post_cancel_check["available"] is True

            # 5. StageMatch venue suitability
            suit_spec = next(t for t in STAGE_MATCH_PG_TOOLS if t.metadata.tool_name == "pg_assess_venue_suitability")
            suit_out = await suit_spec.handler(
                TrustedToolContext(session=session, current_user=p1),
                AssessVenueSuitabilityInput(
                    venue_id=vid,
                    performance_genre="Classical Music",
                    expected_audience=150,
                    city="Chennai",
                    required_equipment=["PA Sound System", "Stage Lighting Rig"],
                ),
            )
            assert suit_out.data.commercial_commitment_made is False
            assert "Stage Lighting Rig" in suit_out.data.missing_requirements[0]

            # 6. Compliance document & timezone-aware renewal reminder
            comp_doc = await svc.add_compliance_document(
                venue_id=vid,
                current_user=p1,
                doc_type="fire_noc",
                title="Fire Safety NOC",
                expiry_date="2026-12-30",
            )
            assert comp_doc.verification_status == "UNVERIFIED"
            rem_res = await svc.schedule_compliance_renewal_reminder(
                doc_id=comp_doc.id,
                current_user=p1,
                target_date="2026-12-20",
            )
            assert rem_res["timezone"] == "America/New_York"
            comp_sum = await svc.get_compliance_summary(venue_id=vid, current_user=p1)
            assert comp_sum["event_legal_clearance_granted"] is False
            assert comp_sum["unverified_count"] == 1

            # 7. Infrastructure checklist & staff task authorization
            chk = await svc.generate_preparation_checklist(
                venue_id=vid,
                current_user=p1,
                title="Acoustic Night Prep",
                required_equipment=["PA Sound System", "Stage Lighting Rig"],
            )
            assert chk.readiness_status == "BLOCKED"
            assert "Stage Lighting Rig" in chk.missing_infrastructure_json
            pa_item = next(i for i in chk.items_json if i["item"] == "PA Sound System")
            assert pa_item["source"] == "provider_confirmed"
            assert pa_item["installed_and_inspected"] is False

            stask = await svc.create_staff_task(
                venue_id=vid,
                current_user=p1,
                assignee_name="Ravi Sound Tech",
                title="Inspect PA System",
                category="sound_check",
                due_date="2026-12-18",
            )
            with pytest.raises(HTTPException) as exc_st:
                await svc.update_staff_task_status(task_id=stask.id, current_user=p2, status="COMPLETED")
            assert exc_st.value.status_code == 403
            done_task = await svc.update_staff_task_status(task_id=stask.id, current_user=p1, status="COMPLETED")
            assert done_task.status == "COMPLETED"
            assert done_task.confirmed_by == p1.id

            # 8. Financial settlement Model 1 vs Model 3 separation
            cause_id = f"cause-272-{uuid.uuid4().hex[:6]}"
            await CausesRepository(session).create_cause(
                cause_id=cause_id,
                title="Arts Education Fund",
                tagline="Support local artists",
                description="Support local artists and cultural education",
                target_amount=Decimal("5000.00"),
                organizer_name="Organiser One",
                organizer_type="NGO",
                focus_area="Education",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
            )
            events_repo = EventsRepository(session)
            await events_repo.create_event(
                event_id=ev1_id,
                title="Model 1 Paid Concert",
                performer_name="Test Ensemble",
                performer_handle="@testensemble",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-20",
                time_str="19:00",
                date_time_iso="2026-12-20T19:00:00Z",
                venue_name="Kalakshetra Acoustic Hall",
                neighborhood="Adyar",
                city="Chennai",
                total_seats=200,
                available_seats=200,
                price_label="₹500",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Paid showcase",
                event_model="model_1_commercial",
                ticketing_type="paid_pass",
                organiser_id=org.id,
                venue_id=vid,
                cause_id=cause_id,
                cause_percentage=Decimal("70.00"),
                status="scheduled",
            )
            await events_repo.create_event(
                event_id=ev3_id,
                title="Model 3 Voluntary Cause Event",
                performer_name="Test Ensemble",
                performer_handle="@testensemble",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-21",
                time_str="19:00",
                date_time_iso="2026-12-21T19:00:00Z",
                venue_name="Kalakshetra Acoustic Hall",
                neighborhood="Adyar",
                city="Chennai",
                total_seats=200,
                available_seats=200,
                price_label="Free / Voluntary",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Voluntary donation showcase",
                event_model="model_3_cause_driven",
                ticketing_type="free_rsvp",
                organiser_id=org.id,
                venue_id=vid,
                cause_id=cause_id,
                cause_percentage=Decimal("100.00"),
                status="scheduled",
            )
            contrib_repo = ContributionsRepository(session)
            c1 = await contrib_repo.create_contribution(
                ContributionCreate(
                    id=f"contrib-272-1-{uuid.uuid4().hex[:6]}",
                    cause_id=cause_id,
                    cause_title="Arts Education Fund",
                    event_id=ev1_id,
                    event_title="Model 1 Paid Concert",
                    performer_name="Test Ensemble",
                    venue_name="Kalakshetra Acoustic Hall",
                    tickets_sold=2,
                    gross_proceeds=Decimal("100.00"),
                    pledged_percentage=Decimal("70.00"),
                )
            )
            c3 = await contrib_repo.create_contribution(
                ContributionCreate(
                    id=f"contrib-272-3-{uuid.uuid4().hex[:6]}",
                    cause_id=cause_id,
                    cause_title="Arts Education Fund",
                    event_id=ev3_id,
                    event_title="Model 3 Voluntary Cause Event",
                    performer_name="Test Ensemble",
                    venue_name="Kalakshetra Acoustic Hall",
                    gross_proceeds=Decimal("50.00"),
                    pledged_percentage=Decimal("100.00"),
                )
            )
            set_repo = FinancialSettlementsRepository(session)
            await set_repo.create_settlement(
                FinancialSettlementCreate(
                    id=f"set-272-1-{uuid.uuid4().hex[:6]}",
                    contribution_id=c1.id,
                    campaign_id=cause_id,
                    event_id=ev1_id,
                    event_model="model_1_commercial",
                    gross_amount=Decimal("100.00"),
                    cause_pct=Decimal("70.00"),
                    performer_pct=Decimal("15.00"),
                    venue_pct=Decimal("15.00"),
                )
            )
            await set_repo.create_settlement(
                FinancialSettlementCreate(
                    id=f"set-272-3-{uuid.uuid4().hex[:6]}",
                    contribution_id=c3.id,
                    campaign_id=cause_id,
                    event_id=ev3_id,
                    event_model="model_3_cause_driven",
                    gross_amount=Decimal("50.00"),
                    cause_pct=Decimal("100.00"),
                    performer_pct=Decimal("0.00"),
                    venue_pct=Decimal("0.00"),
                )
            )
            fin = await svc.get_venue_financial_summary(venue_id=vid, current_user=p1)
            assert fin["total_venue_revenue"] == "15.00"
            assert fin["total_cause_allocation"] == "120.00"
            assert fin["total_performer_allocation"] == "15.00"
            assert fin["simulated_ledger_only"] is True

            await session.commit()
    finally:
        await _cleanup([uid_p1, uid_p2, uid_org], [vid], [ev1_id, ev3_id])


def test_task27_2_adk_orchestrator_and_routes_registered():
    tool_names = {t.metadata.tool_name for t in PROVIDER_OPS_PG_TOOLS}
    assert "pg_get_venue_operations_profile" in tool_names
    assert "pg_check_venue_availability" in tool_names
    assert "pg_prepare_venue_booking_proposal" in tool_names
    assert "pg_manage_venue_availability_block" in tool_names
    assert "pg_prepare_venue_infrastructure_checklist" in tool_names
    assert "pg_track_venue_compliance" in tool_names
    assert "pg_create_venue_staff_task" in tool_names
    assert "pg_get_venue_settlement_summary" in tool_names

    orch = create_stage_orchestrator()
    sub_names = {sa.name for sa in orch.sub_agents}
    assert "stage_provider_ops" in sub_names

    route_paths = {getattr(r, "path", "") for r in v3_provider_ops_router.routes}
    assert "/api/v3/provider-ops/venues/{venue_id}/profile" in route_paths
    assert "/api/v3/provider-ops/venues/{venue_id}/availability/slots" in route_paths
    assert "/api/v3/provider-ops/booking-requests/{booking_request_id}/confirm" in route_paths
    assert "/api/v3/provider-ops/venues/{venue_id}/compliance" in route_paths
    assert "/api/v3/provider-ops/venues/{venue_id}/checklists" in route_paths
    assert "/api/v3/provider-ops/venues/{venue_id}/staff-tasks" in route_paths
    assert "/api/v3/provider-ops/venues/{venue_id}/settlements" in route_paths
