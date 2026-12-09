"""PostgreSQL Autonomous Performer Operations Agent Tests (Task 27.3)."""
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
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.repositories.agentic import AgenticRepository
from app.repositories.causes import CausesRepository
from app.repositories.contributions import ContributionCreate, ContributionsRepository
from app.repositories.events import EventsRepository
from app.repositories.financial_settlements import (
    FinancialSettlementCreate,
    FinancialSettlementsRepository,
)
from app.repositories.user_settings import UserSettingsRepository, UserSettingsUpdate
from app.repositories.users import UserRepository
from app.routers.v3_performer_ops import router as v3_performer_ops_router
from app.services.pg_performer_ops_service import PerformerOperationsService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup(user_ids: List[str], event_ids: List[str], cause_prefix: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        for eid in event_ids:
            await session.execute(
                text(
                    "DELETE FROM settlement_ledger WHERE settlement_id IN "
                    "(SELECT id FROM financial_settlements WHERE event_id = :eid)"
                ),
                {"eid": eid},
            )
            await session.execute(
                text(
                    "DELETE FROM settlement_allocations WHERE settlement_id IN "
                    "(SELECT id FROM financial_settlements WHERE event_id = :eid)"
                ),
                {"eid": eid},
            )
            await session.execute(text("DELETE FROM financial_settlements WHERE event_id = :eid"), {"eid": eid})
            await session.execute(text("DELETE FROM contributions WHERE event_id = :eid"), {"eid": eid})
            await session.execute(text("DELETE FROM performer_talent_applications WHERE event_id = :eid"), {"eid": eid})
            await session.execute(text("DELETE FROM events WHERE id = :eid"), {"eid": eid})
        await session.execute(text(f"DELETE FROM causes WHERE id LIKE '{cause_prefix}%'"))
        for uid in user_ids:
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM notifications WHERE recipient_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_settings WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        await session.commit()


@pytest.mark.asyncio
async def test_task27_3_performer_ops_end_to_end(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.3 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid_perf1 = f"usr-273-p1-{uuid.uuid4().hex[:8]}"
    uid_perf2 = f"usr-273-p2-{uuid.uuid4().hex[:8]}"
    uid_org = f"usr-273-org-{uuid.uuid4().hex[:8]}"
    ev_m2_id = f"evt-273-m2-{uuid.uuid4().hex[:8]}"
    ev_m1_id = f"evt-273-m1-{uuid.uuid4().hex[:8]}"
    ev_m3_id = f"evt-273-m3-{uuid.uuid4().hex[:8]}"
    cause_id = f"cause-273-{uuid.uuid4().hex[:6]}"

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            p1 = await users_repo.create(
                user_id=uid_perf1,
                name="Ananya Vocalist",
                email=f"{uid_perf1}@example.com",
                password_hash="x",
                role="performer",
                username=uid_perf1,
            )
            p2 = await users_repo.create(
                user_id=uid_perf2,
                name="Other Performer",
                email=f"{uid_perf2}@example.com",
                password_hash="x",
                role="performer",
                username=uid_perf2,
            )
            org = await users_repo.create(
                user_id=uid_org,
                name="Organiser Lead",
                email=f"{uid_org}@example.com",
                password_hash="x",
                role="organiser",
                username=uid_org,
            )
            await UserSettingsRepository(session).update_settings(
                p1.id, UserSettingsUpdate(timezone="America/New_York")
            )

            await CausesRepository(session).create_cause(
                cause_id=cause_id,
                title="Youth Music Fund",
                tagline="Support young musicians",
                description="Arts support fund",
                target_amount=Decimal("5000.00"),
                organizer_name="Organiser Lead",
                organizer_type="NGO",
                focus_area="Music",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
            )

            events_repo = EventsRepository(session)
            await events_repo.create_event(
                event_id=ev_m2_id,
                title="Chennai Open Talent Classical Night",
                performer_name="Open Call",
                performer_handle="@opencall",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-22",
                time_str="18:00",
                date_time_iso="2026-12-22T18:00:00Z",
                venue_name="Music Academy Mini Hall",
                neighborhood="Alwarpet",
                city="Chennai",
                total_seats=120,
                available_seats=120,
                price_label="Free RSVP",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Model 2 open talent showcase",
                event_model="model_2_open_talent",
                ticketing_type="free_rsvp",
                organiser_id=org.id,
                status="scheduled",
            )

            svc = PerformerOperationsService(session)

            # 1. Profile upsert
            prof = await svc.upsert_profile(
                current_user=p1,
                fields={
                    "stage_name": "Ananya Ensemble",
                    "categories_json": ["Music"],
                    "genres_json": ["Classical"],
                    "city": "Chennai",
                    "technical_rider": "2 vocal mics + tanpura DI",
                    "monitoring_enabled": True,
                    "autonomy_policy_json": {"auto_submit_predefined_model2": False},
                },
            )
            assert prof.stage_name == "Ananya Ensemble"

            # 2. Portfolio ownership isolation
            priv_asset = await svc.add_portfolio_asset(
                current_user=p1,
                asset_type="recording",
                title="Private Studio Demo",
                url_or_ref="https://example.com/demo.mp3",
                tags=["Classical", "Music"],
                is_private=True,
            )
            pub_asset = await svc.add_portfolio_asset(
                current_user=p1,
                asset_type="recording",
                title="Live Sabha Recording",
                url_or_ref="https://example.com/live.mp3",
                tags=["Classical", "Music"],
                is_private=False,
            )
            assert pub_asset.version == 1
            with pytest.raises(HTTPException) as exc_port:
                await svc.get_portfolio_asset(asset_id=priv_asset.id, current_user=p2)
            assert exc_port.value.status_code == 403

            # 3. Deterministic opportunity discovery & duplicate monitoring detection
            disc1 = await svc.discover_opportunities(current_user=p1, notify_new=True)
            assert disc1["new_opportunities"] >= 1
            m2_item = next(m for m in disc1["matches"] if m["match"].event_id == ev_m2_id)
            assert m2_item["match"].eligible is True
            assert m2_item["is_new"] is True
            assert m2_item["match"].match_score >= 0.8

            disc2 = await svc.discover_opportunities(current_user=p1, notify_new=True)
            m2_item_2 = next(m for m in disc2["matches"] if m["match"].event_id == ev_m2_id)
            assert m2_item_2["is_new"] is False

            # 4. Application workflow preparation, approval gate & duplicate prevention
            wf = await svc.prepare_application_workflow(event_id=ev_m2_id, current_user=p1)
            assert wf.status == "DRAFT_PREPARED"
            assert pub_asset.id in wf.selected_asset_ids_json

            # Duplicate prepare returns existing workflow
            wf_dup = await svc.prepare_application_workflow(event_id=ev_m2_id, current_user=p1)
            assert wf_dup.id == wf.id

            # Submit without approval_id fails with 409
            with pytest.raises(HTTPException) as exc_appr:
                await svc.submit_application_workflow(workflow_id=wf.id, current_user=p1, approval_id=None)
            assert exc_appr.value.status_code == 409

            # Non-owner cannot submit
            with pytest.raises(HTTPException) as exc_wf_own:
                await svc.submit_application_workflow(workflow_id=wf.id, current_user=p2, approval_id="appr-x")
            assert exc_wf_own.value.status_code == 403

            arepo = AgenticRepository(session)
            perf_task = await arepo.create_task(
                user_id=p1.id,
                title="Performer application submission approval",
                objective="Performer application submission approval",
            )
            perf_step = await arepo.create_step(
                task_id=perf_task.id,
                step_order=1,
                specialist_agent="performer_ops",
                title="Submit application",
                description="Submit application",
                action_category="application_submission",
                requires_approval=True,
            )
            perf_appr = await arepo.create_approval(
                task_id=perf_task.id,
                step_id=perf_step.id,
                user_id=p1.id,
                action_category="application_submission",
                specialist_agent="performer_ops",
                title="Approve performer application",
                reason="Test approval",
                consequence="Submits talent application",
                proposed_payload={"workflow_id": wf.id},
            )
            await arepo.decide_approval(approval_id=perf_appr.id, status="APPROVED", decided_by=p1.id)

            # Submit with approval_id succeeds via Model 2 PostgresTalentService
            submitted_wf = await svc.submit_application_workflow(
                workflow_id=wf.id,
                current_user=p1,
                approval_id=perf_appr.id,
            )
            assert submitted_wf.status == "SUBMITTED"
            assert submitted_wf.talent_application_id is not None

            # Calendar must NOT be blocked merely because application was submitted
            cal_after_submit = await svc.ops_repo.list_commitments(p1.id)
            assert len(cal_after_submit) == 0

            # 5. Follow-up communication draft (approval-gated outbox)
            fup = await svc.prepare_followup_email(
                workflow_id=wf.id,
                current_user=p1,
                recipient_email="organiser@chennaiarts.example.org",
            )
            assert fup["message"].id in fup["workflow"].comms_message_ids_json

            # 6. Calendar commitment, conflict detection, and cancellation
            c_start = datetime.now(timezone.utc) + timedelta(days=14)
            c_end = c_start + timedelta(hours=2)
            comm = await svc.schedule_commitment(
                current_user=p1,
                commitment_type="CONFIRMED_BOOKING",
                title="Confirmed Sabha Performance",
                start_utc=c_start,
                end_utc=c_end,
                event_id=ev_m2_id,
                venue_name="Music Academy Mini Hall",
            )
            assert comm.status == "ACTIVE"
            assert comm.reminder_id is not None

            with pytest.raises(HTTPException) as exc_cal:
                await svc.schedule_commitment(
                    current_user=p1,
                    commitment_type="REHEARSAL",
                    title="Overlapping Rehearsal",
                    start_utc=c_start + timedelta(minutes=30),
                    end_utc=c_end + timedelta(minutes=30),
                )
            assert exc_cal.value.status_code == 409

            cancelled_comm = await svc.cancel_commitment(commitment_id=comm.id, current_user=p1)
            assert cancelled_comm.status == "CANCELLED"

            # 7. Model 1 / Model 2 / Model 3 earnings separation
            await events_repo.create_event(
                event_id=ev_m1_id,
                title="Model 1 Paid Concert",
                performer_id=p1.id,
                performer_name=p1.name,
                performer_handle="@ananya",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-25",
                time_str="19:00",
                date_time_iso="2026-12-25T19:00:00Z",
                venue_name="Music Academy",
                neighborhood="Alwarpet",
                city="Chennai",
                total_seats=200,
                available_seats=200,
                price_label="₹500",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Paid concert",
                event_model="model_1_commercial",
                ticketing_type="paid_pass",
                organiser_id=org.id,
                cause_id=cause_id,
                cause_percentage=Decimal("70.00"),
                status="scheduled",
            )
            await events_repo.create_event(
                event_id=ev_m3_id,
                title="Model 3 Charity Concert",
                performer_id=p1.id,
                performer_name=p1.name,
                performer_handle="@ananya",
                art_form="Music",
                sub_genre="Classical",
                date="2026-12-26",
                time_str="19:00",
                date_time_iso="2026-12-26T19:00:00Z",
                venue_name="Music Academy",
                neighborhood="Alwarpet",
                city="Chennai",
                total_seats=200,
                available_seats=200,
                price_label="Free / Voluntary",
                image_url="https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=900",
                description="Charity concert",
                event_model="model_3_cause_driven",
                ticketing_type="free_rsvp",
                organiser_id=org.id,
                cause_id=cause_id,
                cause_percentage=Decimal("100.00"),
                status="scheduled",
            )
            contrib_repo = ContributionsRepository(session)
            c1 = await contrib_repo.create_contribution(
                ContributionCreate(
                    id=f"contrib-273-1-{uuid.uuid4().hex[:6]}",
                    cause_id=cause_id,
                    cause_title="Youth Music Fund",
                    event_id=ev_m1_id,
                    event_title="Model 1 Paid Concert",
                    performer_name=p1.name,
                    venue_name="Music Academy",
                    tickets_sold=2,
                    gross_proceeds=Decimal("100.00"),
                    pledged_percentage=Decimal("70.00"),
                )
            )
            c3 = await contrib_repo.create_contribution(
                ContributionCreate(
                    id=f"contrib-273-3-{uuid.uuid4().hex[:6]}",
                    cause_id=cause_id,
                    cause_title="Youth Music Fund",
                    event_id=ev_m3_id,
                    event_title="Model 3 Charity Concert",
                    performer_name=p1.name,
                    venue_name="Music Academy",
                    gross_proceeds=Decimal("50.00"),
                    pledged_percentage=Decimal("100.00"),
                )
            )
            set_repo = FinancialSettlementsRepository(session)
            await set_repo.create_settlement(
                FinancialSettlementCreate(
                    id=f"set-273-1-{uuid.uuid4().hex[:6]}",
                    contribution_id=c1.id,
                    campaign_id=cause_id,
                    event_id=ev_m1_id,
                    event_model="model_1_commercial",
                    gross_amount=Decimal("100.00"),
                    cause_pct=Decimal("70.00"),
                    performer_pct=Decimal("15.00"),
                    venue_pct=Decimal("15.00"),
                )
            )
            await set_repo.create_settlement(
                FinancialSettlementCreate(
                    id=f"set-273-3-{uuid.uuid4().hex[:6]}",
                    contribution_id=c3.id,
                    campaign_id=cause_id,
                    event_id=ev_m3_id,
                    event_model="model_3_cause_driven",
                    gross_amount=Decimal("50.00"),
                    cause_pct=Decimal("100.00"),
                    performer_pct=Decimal("0.00"),
                    venue_pct=Decimal("0.00"),
                )
            )
            earn = await svc.get_performer_earnings_summary(current_user=p1)
            assert earn["total_performer_earnings"] == "15.00"
            assert earn["total_cause_impact"] == "120.00"
            assert earn["simulated_ledger_only"] is True

            await session.commit()
    finally:
        await _cleanup([uid_perf1, uid_perf2, uid_org], [ev_m2_id, ev_m1_id, ev_m3_id], "cause-273-")


def test_task27_3_adk_orchestrator_and_routes_registered():
    tool_names = {t.metadata.tool_name for t in PERFORMER_OPS_PG_TOOLS}
    assert "pg_get_performer_operations_profile" in tool_names
    assert "pg_discover_performer_opportunities" in tool_names
    assert "pg_prepare_performer_application" in tool_names
    assert "pg_submit_performer_application" in tool_names
    assert "pg_schedule_performer_commitment" in tool_names
    assert "pg_get_performer_earnings_summary" in tool_names

    orch = create_stage_orchestrator()
    sub_names = {sa.name for sa in orch.sub_agents}
    assert "performer_ops" in sub_names
    assert "stage_provider_ops" in sub_names

    route_paths = {getattr(r, "path", "") for r in v3_performer_ops_router.routes}
    assert "/api/v3/performer-ops/profile" in route_paths
    assert "/api/v3/performer-ops/portfolio" in route_paths
    assert "/api/v3/performer-ops/opportunities/discover" in route_paths
    assert "/api/v3/performer-ops/applications/prepare" in route_paths
    assert "/api/v3/performer-ops/applications/{workflow_id}/submit" in route_paths
    assert "/api/v3/performer-ops/calendar" in route_paths
    assert "/api/v3/performer-ops/earnings" in route_paths
