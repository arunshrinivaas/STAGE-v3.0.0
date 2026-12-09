"""PostgreSQL Task 24D.2 tests: Specialist Toolsets, Security Boundaries & ADK Adapters."""

from __future__ import annotations

import inspect
import json
import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS, get_civic_assist_adk_tools
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS, get_communications_adk_tools
from app.agents.impact_flow.pg_tools import IMPACT_FLOW_PG_TOOLS, get_impact_flow_adk_tools
from app.agents.local_operator.pg_tools import LOCAL_OPERATOR_PG_TOOLS, get_local_operator_adk_tools
from app.agents.pg_tools_base import TrustedToolContext, execute_specialist_tool
from app.agents.stage_match.pg_tools import STAGE_MATCH_PG_TOOLS, get_stage_match_adk_tools
from app.repositories.agentic import AgenticRepository
from app.repositories.causes import CausesRepository
from app.repositories.civic_cases import CivicCasesRepository
from app.repositories.events import EventsRepository
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRepository
from app.services.pg_comms_engine import AutonomousCommsService, compute_message_content_hash


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


def _tool_by_name(tools, name: str):
    return next(t for t in tools if t.metadata.tool_name == name)


async def _cleanup_users(*user_ids: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        for uid in user_ids:
            await session.execute(text("DELETE FROM events WHERE organiser_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM stage_venues WHERE provider_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM performer_profiles WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        await session.commit()


def test_adk_adapters_hide_trusted_context_and_enforce_confirmation_flags() -> None:
    dummy_ctx_provider = lambda: None  # type: ignore[return-value,assignment]
    for factory_fn in (
        get_stage_match_adk_tools,
        get_civic_assist_adk_tools,
        get_impact_flow_adk_tools,
        get_communications_adk_tools,
        get_local_operator_adk_tools,
    ):
        adk_tools = factory_fn(ctx_provider=dummy_ctx_provider)
        assert len(adk_tools) >= 3
        for ft in adk_tools:
            sig = inspect.signature(ft.func)
            for forbidden in ("session", "user_id", "current_user", "task_id", "email_provider", "ucg_dispatcher"):
                assert forbidden not in sig.parameters, f"{ft.func.__name__} exposed {forbidden}"


@pytest.mark.asyncio
async def test_all_five_postgres_specialist_toolsets_and_security_boundaries(monkeypatch) -> None:
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 24D.2 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid1 = f"usr-24d2a-{uuid.uuid4().hex[:8]}"
    uid2 = f"usr-24d2b-{uuid.uuid4().hex[:8]}"
    uid_aud = f"usr-24d2c-{uuid.uuid4().hex[:8]}"
    cause_id: str | None = None
    try:
        async with factory() as session:
            users = UserRepository(session)
            org1 = await users.create(
                user_id=uid1,
                name="Org One",
                email=f"{uid1}@example.com",
                password_hash="x",
                role="organiser",
                username=uid1,
            )
            org2 = await users.create(
                user_id=uid2,
                name="Org Two",
                email=f"{uid2}@example.com",
                password_hash="x",
                role="organiser",
                username=uid2,
            )
            aud_user = await users.create(
                user_id=uid_aud,
                name="Audience User",
                email=f"{uid_aud}@example.com",
                password_hash="x",
                role="audience",
                username=uid_aud,
            )

            # Seed PostgreSQL venue (published), unpublished venue (owned by org2), and venue with missing capacity/avail
            v_repo = StageVenuesRepository(session)
            v_pub = await v_repo.create_venue(
                provider_id=uid1,
                name="Music Academy Mini Hall",
                venue_type="Acoustic Hall",
                city="Chennai",
                neighborhood="Alwarpet",
                address="168 TTK Road, Chennai",
                seated_capacity=300,
                standing_capacity=350,
                formatted_capacity="300 Seated",
                suitable_categories=["Music", "Carnatic"],
                amenities=["Acoustic Panels"],
                host_name="Org One",
                host_role="Venue Host",
                host_policy="10 PM curfew",
                image_url="https://example.org/v1.jpg",
                is_published=True,
                availability_status="open_slots",
            )
            v_unpub = await v_repo.create_venue(
                provider_id=uid2,
                name="Org2 Private Unpublished Studio",
                venue_type="Studio",
                city="Chennai",
                neighborhood="Adyar",
                address="Adyar, Chennai",
                seated_capacity=0,
                standing_capacity=0,
                formatted_capacity="TBD",
                suitable_categories=[],
                amenities=[],
                host_name="Org Two",
                host_role="Venue Host",
                host_policy="Private",
                image_url="https://example.org/v2.jpg",
                is_published=False,
                availability_status="",
            )

            p_repo = PerformerProfilesRepository(session)
            p1 = await p_repo.create_profile(
                user_id=uid1,
                name="Meera Krishnan",
                handle=f"meera-{uuid.uuid4().hex[:6]}",
                art_form="Carnatic Vocal",
                bio="Classical vocalist",
                verified=True,
            )

            c_repo = CausesRepository(session)
            cause = await c_repo.create_cause(
                title=f"Child Music Education {uuid.uuid4().hex[:6]}",
                tagline="Music scholarships for rural youth",
                description="Support rural music education",
                focus_area="Education",
                organizer_name="Child Welfare Trust",
                organizer_type="NGO",
                image_url="https://example.org/cause.jpg",
                target_amount=Decimal("100000.00"),
                organizer_verified=True,
                status="active",
            )
            cause_id = cause.id

            ev_repo = EventsRepository(session)
            ev1 = await ev_repo.create_event(
                organiser_id=uid1,
                title="Chennai Charity Concert",
                performer_name=p1.name,
                performer_handle=p1.handle,
                art_form="Carnatic",
                sub_genre="Classical",
                date="2026-12-20",
                time_str="19:00",
                date_time_iso="2026-12-20T19:00:00+05:30",
                venue_id=v_pub.id,
                venue_name=v_pub.name,
                neighborhood="Alwarpet",
                city="Chennai",
                total_seats=300,
                available_seats=300,
                price_label="₹500",
                image_url="https://example.org/ev1.jpg",
                description="Charity fundraising concert",
                event_model="model_1_commercial",
                ticketing_type="paid_pass",
                cause_id=cause.id,
                cause_name=cause.title,
                cause_percentage=Decimal("70.00"),
                status="scheduled",
            )
            await session.commit()

            ctx1 = TrustedToolContext(session=session, current_user=org1, task_id=None)
            ctx2 = TrustedToolContext(session=session, current_user=org2, task_id=None)
            ctx_aud = TrustedToolContext(session=session, current_user=aud_user, task_id=None)

            # 1. Common authorization & input validation checks
            unauth = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_search_venues"),
                trusted_ctx=ctx_aud,
                raw_input={"city": "Chennai"},
            )
            assert unauth.success is False
            assert "Forbidden" in (unauth.error or "")

            bad_in = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_search_venues"),
                trusted_ctx=ctx1,
                raw_input={"limit": 999},
            )
            assert bad_in.success is False
            assert "Invalid input" in (bad_in.error or "")

            # 2. StageMatch tests
            sm_search = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_search_venues"),
                trusted_ctx=ctx1,
                raw_input={"city": "Chennai"},
            )
            assert sm_search.success is True
            assert json.dumps(sm_search.model_dump(mode="json"))  # JSON-serializable
            found_ids = {v["id"] for v in sm_search.data["venues"]}  # type: ignore[index]
            assert v_pub.id in found_ids
            assert v_unpub.id not in found_ids  # Unpublished venue hidden from org1

            # Org1 cannot inspect Org2's unpublished venue
            sm_forbidden = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_get_venue_details"),
                trusted_ctx=ctx1,
                raw_input={"venue_id": v_unpub.id},
            )
            assert sm_forbidden.success is False
            assert "Forbidden" in (sm_forbidden.error or "")

            # Org2 scoring its own venue with missing capacity/availability marks them unknown (+0)
            sm_missing = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_score_venue_match"),
                trusted_ctx=ctx2,
                raw_input={"venue_id": v_unpub.id, "target_city": "Chennai", "expected_attendance": 100},
            )
            assert sm_missing.success is True
            assert sm_missing.data["capacity_fit"] is None  # type: ignore[index]
            assert "seated_capacity" in sm_missing.data["missing_data"]  # type: ignore[index]
            assert "availability_status" in sm_missing.data["missing_data"]  # type: ignore[index]

            sm_perf = await execute_specialist_tool(
                _tool_by_name(STAGE_MATCH_PG_TOOLS, "pg_get_performer_details"),
                trusted_ctx=ctx1,
                raw_input={"profile_id": p1.id},
            )
            assert sm_perf.success is True
            assert sm_perf.data["name"] == "Meera Krishnan"  # type: ignore[index]

            # 3. CivicAssist tests
            ca_guide = await execute_specialist_tool(
                _tool_by_name(CIVIC_ASSIST_PG_TOOLS, "pg_search_civic_guidance"),
                trusted_ctx=ctx1,
                raw_input={"query": "Chennai sound curfew", "city": "Chennai", "venue_type": "Acoustic Hall"},
            )
            assert ca_guide.success is True
            assert ca_guide.data["legal_disclaimer"]  # type: ignore[index]

            ca_prep = await execute_specialist_tool(
                _tool_by_name(CIVIC_ASSIST_PG_TOOLS, "pg_prepare_civic_checklist_and_case"),
                trusted_ctx=ctx1,
                raw_input={"city": "Chennai", "venue_name": v_pub.name, "expected_audience": 300},
            )
            assert ca_prep.success is True
            assert ca_prep.data["external_correspondence_sent"] is False  # type: ignore[index]
            case_id = ca_prep.data["civic_case_id"]  # type: ignore[index]

            # Org2 cannot inspect Org1's civic case
            ca_iso = await execute_specialist_tool(
                _tool_by_name(CIVIC_ASSIST_PG_TOOLS, "pg_get_civic_case_status"),
                trusted_ctx=ctx2,
                raw_input={"case_id": case_id},
            )
            assert ca_iso.success is False
            assert "Forbidden" in (ca_iso.error or "")

            # 4. ImpactFlow tests (Model 1, Model 2, Model 3 + isolation)
            if_m1 = await execute_specialist_tool(
                _tool_by_name(IMPACT_FLOW_PG_TOOLS, "pg_calculate_proposed_allocation"),
                trusted_ctx=ctx1,
                raw_input={"event_model": "model_1_cause_split", "gross_amount": "1000.00"},
            )
            assert if_m1.success is True
            assert if_m1.data["cause_share"] == "700.00"  # type: ignore[index]
            assert if_m1.data["performer_share"] == "150.00"  # type: ignore[index]
            assert if_m1.data["venue_share"] == "150.00"  # type: ignore[index]
            assert if_m1.data["platform_fee"] == "0.00"  # type: ignore[index]
            assert if_m1.data["is_projection"] is True  # type: ignore[index]
            assert if_m1.data["settlement_executed"] is False  # type: ignore[index]

            if_m2 = await execute_specialist_tool(
                _tool_by_name(IMPACT_FLOW_PG_TOOLS, "pg_calculate_proposed_allocation"),
                trusted_ctx=ctx1,
                raw_input={"event_model": "model_2_free_rsvp", "gross_amount": "0.00"},
            )
            assert if_m2.success is True and if_m2.data["gross_amount"] == "0.00"  # type: ignore[index]

            if_m3 = await execute_specialist_tool(
                _tool_by_name(IMPACT_FLOW_PG_TOOLS, "pg_calculate_proposed_allocation"),
                trusted_ctx=ctx1,
                raw_input={"event_model": "model_3_cause_driven", "gross_amount": "250.50"},
            )
            assert if_m3.success is True
            assert if_m3.data["cause_share"] == "250.50"  # type: ignore[index]
            assert if_m3.data["performer_share"] == "0.00"  # type: ignore[index]
            assert if_m3.data["venue_share"] == "0.00"  # type: ignore[index]

            # Org2 cannot inspect Org1's unpublished event config or settlements
            if_ev_iso = await execute_specialist_tool(
                _tool_by_name(IMPACT_FLOW_PG_TOOLS, "pg_inspect_event_financial_config"),
                trusted_ctx=ctx2,
                raw_input={"event_id": ev1.id},
            )
            assert if_ev_iso.success is False and "Forbidden" in (if_ev_iso.error or "")

            if_settle_iso = await execute_specialist_tool(
                _tool_by_name(IMPACT_FLOW_PG_TOOLS, "pg_get_authorized_settlements"),
                trusted_ctx=ctx2,
                raw_input={"event_id": ev1.id},
            )
            assert if_settle_iso.success is False and "Forbidden" in (if_settle_iso.error or "")

            # 5. Communications tests (no dispatch, no implicit approval, exact hash)
            cm_contacts = await execute_specialist_tool(
                _tool_by_name(COMMUNICATIONS_PG_TOOLS, "pg_discover_verified_contacts"),
                trusted_ctx=ctx1,
                raw_input={"city": "Chennai"},
            )
            assert cm_contacts.success is True

            # Without approval_reference, approval-gated draft tool fails closed
            cm_draft_denied = await execute_specialist_tool(
                _tool_by_name(COMMUNICATIONS_PG_TOOLS, "pg_prepare_message_draft"),
                trusted_ctx=ctx1,
                raw_input={
                    "recipient_type": "civic_authority",
                    "recipient_name": "Chennai Permits Cell",
                    "recipient_email": "permits@chennai.example.org",
                    "subject": "Permission Enquiry",
                    "body_text": "Requesting acoustic hall permission guidance.",
                    "action_category": "civic_authority_correspondence",
                },
            )
            assert cm_draft_denied.success is False

            arepo = AgenticRepository(session)
            t_24d2 = await arepo.create_task(
                user_id=org1.id,
                title="24d2 draft approval",
                objective="24d2 draft approval",
            )
            s_24d2 = await arepo.create_step(
                task_id=t_24d2.id,
                step_order=1,
                specialist_agent="communications",
                title="Draft message",
                description="Draft message",
                action_category="civic_authority_correspondence",
                requires_approval=True,
            )
            a_24d2 = await arepo.create_approval(
                task_id=t_24d2.id,
                step_id=s_24d2.id,
                user_id=org1.id,
                action_category="civic_authority_correspondence",
                specialist_agent="communications",
                title="Approve draft message",
                reason="Test approval",
                consequence="Creates draft",
                proposed_payload={
                    "recipient_type": "civic_authority",
                    "recipient_name": "Chennai Permits Cell",
                    "recipient_email": "permits@chennai.example.org",
                    "subject": "Permission Enquiry",
                    "body_text": "Requesting acoustic hall permission guidance.",
                    "action_category": "civic_authority_correspondence",
                },
            )
            await arepo.decide_approval(approval_id=a_24d2.id, status="APPROVED", decided_by=org1.id)
            ctx1_appr = TrustedToolContext(
                session=session,
                current_user=org1,
                task_id=t_24d2.id,
                step_id=s_24d2.id,
                approval_reference=a_24d2.id,
            )

            cm_draft = await execute_specialist_tool(
                _tool_by_name(COMMUNICATIONS_PG_TOOLS, "pg_prepare_message_draft"),
                trusted_ctx=ctx1_appr,
                raw_input={
                    "recipient_type": "civic_authority",
                    "recipient_name": "Chennai Permits Cell",
                    "recipient_email": "permits@chennai.example.org",
                    "subject": "Permission Enquiry",
                    "body_text": "Requesting acoustic hall permission guidance.",
                    "action_category": "civic_authority_correspondence",
                },
            )
            assert cm_draft.success is True
            assert cm_draft.data["message_status"] == "AWAITING_APPROVAL"  # type: ignore[index]
            assert cm_draft.data["dispatched"] is False  # type: ignore[index]
            expected_hash = compute_message_content_hash(
                recipient_email="permits@chennai.example.org",
                subject="Permission Enquiry",
                body_text="Requesting acoustic hall permission guidance.",
                attachments=[],
            )
            assert cm_draft.data["content_hash"] == expected_hash  # type: ignore[index]
            msg_id = cm_draft.data["message_id"]  # type: ignore[index]

            # Org2 cannot inspect Org1's draft
            cm_iso = await execute_specialist_tool(
                _tool_by_name(COMMUNICATIONS_PG_TOOLS, "pg_get_message_draft_status"),
                trusted_ctx=ctx2,
                raw_input={"message_id": msg_id},
            )
            assert cm_iso.success is False and "Forbidden" in (cm_iso.error or "")

            # 6. LocalOperator tests
            lo_adapters = await execute_specialist_tool(
                _tool_by_name(LOCAL_OPERATOR_PG_TOOLS, "pg_list_ucg_adapters"),
                trusted_ctx=ctx1,
                raw_input={},
            )
            assert lo_adapters.success is True
            assert len(lo_adapters.data["adapters"]) == 3  # type: ignore[index]

            s_sched = await arepo.create_step(
                task_id=t_24d2.id,
                step_order=2,
                specialist_agent="local_operator",
                title="Propose schedule preview",
                description="Propose schedule preview",
                action_category="calendar_sync",
                requires_approval=True,
            )
            a_sched = await arepo.create_approval(
                task_id=t_24d2.id,
                step_id=s_sched.id,
                user_id=org1.id,
                action_category="calendar_sync",
                specialist_agent="local_operator",
                title="Approve schedule preview",
                reason="Test approval",
                consequence="Creates schedule preview",
                proposed_payload={
                    "objective": "Concert on December 20, 2026 in Chennai; remind me 3 days before",
                    "city": "Chennai",
                },
            )
            await arepo.decide_approval(approval_id=a_sched.id, status="APPROVED", decided_by=org1.id)
            ctx1_sched_appr = TrustedToolContext(
                session=session,
                current_user=org1,
                task_id=t_24d2.id,
                step_id=s_sched.id,
                approval_reference=a_sched.id,
            )

            lo_sched = await execute_specialist_tool(
                _tool_by_name(LOCAL_OPERATOR_PG_TOOLS, "pg_propose_schedule_or_sync_preview"),
                trusted_ctx=ctx1_sched_appr,
                raw_input={
                    "objective": "Concert on December 20, 2026 in Chennai; remind me 3 days before",
                    "city": "Chennai",
                },
            )
            assert lo_sched.success is True
            assert lo_sched.data["executed_externally"] is False  # type: ignore[index]
            assert lo_sched.data["requires_explicit_approval"] is True  # type: ignore[index]
            sched_id = lo_sched.data["schedule_id"]  # type: ignore[index]

            # Org2 cannot inspect Org1's schedule
            lo_iso = await execute_specialist_tool(
                _tool_by_name(LOCAL_OPERATOR_PG_TOOLS, "pg_get_schedule_operation_status"),
                trusted_ctx=ctx2,
                raw_input={"schedule_id": sched_id},
            )
            assert lo_iso.success is False and "Forbidden" in (lo_iso.error or "")

            await session.commit()
    finally:
        await _cleanup_users(uid1, uid2, uid_aud)
        if cause_id:
            async with factory() as s_c:
                await s_c.execute(text("DELETE FROM causes WHERE id = :cid"), {"cid": cause_id})
                await s_c.commit()
        await pg_mod.dispose_postgres_engine()
