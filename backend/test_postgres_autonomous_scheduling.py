"""PostgreSQL + UCG Autonomous Productivity & Scheduling Acceptance Tests (Task 21B)."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.agentic_schedules import AgenticSchedulesRepository
from app.repositories.users import UserRepository
from app.services.pg_agentic_orchestrator import AgenticOrchestratorService
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_scheduling_engine import (
    AutonomousSchedulingService,
    parse_schedule_objective,
)
from daemon.adapters.macos_calendar import MacOSCalendarAdapter
from daemon.adapters.macos_reminders import MacOSRemindersAdapter


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM agentic_schedule_items WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_schedules WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


def test_deterministic_date_calculation_timezones_and_missing_date():
    now_ref = datetime(2026, 11, 1, 8, 0, tzinfo=timezone.utc)
    plan = parse_schedule_objective(
        objective=(
            "Organise a fundraising concert in Chennai for December 20. "
            "Create a preparation schedule. Remind me 15 days before about civic permissions, "
            "10 days before about performer confirmation, 7 days before about ticketing readiness, "
            "and 3 days before about venue inspection. Add these to my Apple Calendar and Reminders."
        ),
        timezone_name="Asia/Kolkata",
        now_utc=now_ref,
    )
    assert not plan.needs_clarification
    assert plan.anchor_at_utc is not None
    assert plan.target_adapter == "both"
    # 4 reminders (-15, -10, -7, -3) + main_event (0) + post_review (+2) = 6 items
    assert len(plan.items) == 6
    offsets = [it["offset_days"] for it in plan.items]
    assert offsets == [-15, -10, -7, -3, 0, 2]

    # Verify Asia/Kolkata working-hour representation (10:00 IST for reminders)
    ist = ZoneInfo("Asia/Kolkata")
    first_local = plan.items[0]["scheduled_at"].astimezone(ist)
    assert first_local.hour == 10
    assert first_local.month == 12 and first_local.day == 5

    # Missing date triggers clarification
    missing = parse_schedule_objective(
        objective="Organise a fundraising concert in Chennai and remind me about civic permissions.",
        timezone_name="America/New_York",
        now_utc=now_ref,
    )
    assert missing.needs_clarification
    assert missing.clarification_question is not None


@pytest.mark.asyncio
async def test_e2e_december_20_acceptance_adapters_idempotency_and_recalc(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL scheduling tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    cal_adapter = MacOSCalendarAdapter(mock_mode=True)
    rem_adapter = MacOSRemindersAdapter(mock_mode=True)

    # Pre-seed a conflicting event on Dec 20, 2026 19:00 IST so conflict detection triggers
    ist = ZoneInfo("Asia/Kolkata")
    conflict_start = datetime(2026, 12, 20, 18, 30, tzinfo=ist).astimezone(timezone.utc)
    conflict_end = datetime(2026, 12, 20, 20, 30, tzinfo=ist).astimezone(timezone.utc)
    await cal_adapter.create_event(
        {
            "title": "Existing Acoustic Rehearsal",
            "start_iso": conflict_start.isoformat(),
            "end_iso": conflict_end.isoformat(),
            "calendar_name": "STAGE Calendar",
        }
    )

    async def _ucg_dispatcher(method: str, params: dict) -> dict:
        if method == "calendar.create_event":
            return await cal_adapter.create_event(params)
        if method == "calendar.update_event":
            return await cal_adapter.update_event(params)
        if method == "calendar.check_conflicts":
            return await cal_adapter.check_conflicts(params)
        if method == "reminders.create_reminder":
            return await rem_adapter.create_reminder(params)
        if method == "reminders.update_reminder":
            return await rem_adapter.update_reminder(params)
        raise RuntimeError(f"Unsupported method {method}")

    uid = f"usr-sched-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=uid,
                name="Chennai Concert Organiser",
                email=f"{uid}@example.com",
                password_hash="not-used",
                role="organiser",
                username=uid,
            )
            orch = AgenticOrchestratorService(session, ucg_dispatcher=_ucg_dispatcher)
            task, steps = await orch.create_and_plan_task(
                current_user=user,
                objective=(
                    "Organise a fundraising concert in Chennai for December 20, 2026. "
                    "Create a preparation schedule. Remind me 15 days before about civic permissions, "
                    "10 days before about performer confirmation, 7 days before about ticketing readiness, "
                    "and 3 days before about venue inspection. Add these to my Apple Calendar and Reminders."
                ),
                instructions="Do not contact anyone or submit any application without my approval.",
                context={"timezone": "Asia/Kolkata"},
            )
            task = await orch.run_task_cycle(task_id=task.id)
            assert task.status == "AWAITING_APPROVAL"

            # Verify schedule + internal reminders created and conflict detected on main event
            sched_repo = AgenticSchedulesRepository(session)
            schedules = await sched_repo.list_schedules_for_user(user_id=uid, task_id=task.id)
            assert len(schedules) == 1
            items = await sched_repo.list_items(schedules[0].id)
            assert len(items) == 6
            assert any(it.conflict_detected for it in items)
            assert all(it.sync_status in ("AWAITING_APPROVAL", "SYNCED") for it in items)

            # Approve external calendar/reminders sync & outreach approvals
            pending_approvals = await orch.repo.list_approvals_for_user(
                user_id=uid, task_id=task.id, status="PENDING"
            )
            assert len(pending_approvals) >= 1
            for appr in pending_approvals:
                await orch.decide_approval(
                    approval_id=appr.id,
                    approved=True,
                    decision_note="Authorized for test sync",
                    current_user=user,
                )

            final_task = await orch.repo.get_task(task.id)
            assert final_task is not None
            assert final_task.status == "COMPLETED"

            synced_items = await sched_repo.list_items(schedules[0].id)
            ext_cal_count = sum(1 for it in synced_items if it.external_calendar_id)
            ext_rem_count = sum(1 for it in synced_items if it.external_reminder_id)
            assert ext_cal_count >= 5
            assert ext_rem_count >= 4

            # Idempotency check: re-syncing an already synced item does NOT create duplicates
            before_cal = len(cal_adapter._mock_events)
            before_rem = len(rem_adapter._mock_reminders)
            sched_svc = AutonomousSchedulingService(session, ucg_dispatcher=_ucg_dispatcher)
            await sched_svc.sync_schedule_item(item_id=synced_items[0].id, current_user=user)
            assert len(cal_adapter._mock_events) == before_cal
            assert len(rem_adapter._mock_reminders) == before_rem

            # Recalculation when anchor date shifts to Dec 25, 2026
            new_anchor = datetime(2026, 12, 25, 19, 0, tzinfo=ist).isoformat()
            _, recalc_items = await sched_svc.recalculate_schedule_dates(
                schedule_id=schedules[0].id,
                new_anchor_iso=new_anchor,
                current_user=user,
            )
            civic_item = next(it for it in recalc_items if it.offset_days == -15)
            assert civic_item.scheduled_at.astimezone(ist).day == 10
            await session.commit()
    finally:
        await _cleanup_user(uid)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_permission_denial_policy_revocation_and_ownership_isolation(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL scheduling tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    async def _deny_dispatcher(method: str, params: dict) -> dict:
        if method == "calendar.check_conflicts":
            return {"has_conflict": False, "conflicts": []}
        raise PermissionError("macOS Calendar permission denied (-1743)")

    owner_id = f"usr-schown-{uuid.uuid4().hex[:8]}"
    other_id = f"usr-schoth-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            owner = await users_repo.create(
                user_id=owner_id,
                name="Sched Owner",
                email=f"{owner_id}@example.com",
                password_hash="not-used",
                role="organiser",
                username=owner_id,
            )
            other = await users_repo.create(
                user_id=other_id,
                name="Other User",
                email=f"{other_id}@example.com",
                password_hash="not-used",
                role="organiser",
                username=other_id,
            )

            svc = AutonomousSchedulingService(session, ucg_dispatcher=_deny_dispatcher)
            sched, items = await svc.create_schedule_from_objective(
                current_user=owner,
                objective="Concert in Chennai on 2026-12-22. Remind me 5 days before about sound check. Add to Apple Calendar.",
                timezone_name="Asia/Kolkata",
            )
            target_item = next(it for it in items if it.target_adapter in ("calendar", "both"))

            # Cross-user isolation
            with pytest.raises(HTTPException) as exc_403:
                await svc.sync_schedule_item(
                    item_id=target_item.id,
                    current_user=other,
                    auto_approve_for_authorized_step=True,
                )
            assert exc_403.value.status_code == 403

            # Permission denial failure recorded cleanly without faking success
            failed_item = await svc.sync_schedule_item(
                item_id=target_item.id,
                current_user=owner,
                auto_approve_for_authorized_step=True,
            )
            assert failed_item.sync_status == "FAILED"
            assert "permission denied" in (failed_item.last_error or "").lower()

            # Policy revocation to DENY blocks subsequent sync attempt
            policies = await PolicyEngineService(session).get_or_create_default_policies(owner.id)
            cal_pol = next(p for p in policies if p.action_category == "external_calendar_write")
            await svc.agentic_repo.update_policy(
                policy_id=cal_pol.id,
                user_id=owner.id,
                autonomy_level="DENY",
                requires_approval=False,
                enabled=True,
            )
            skipped_item = await svc.sync_schedule_item(
                item_id=target_item.id,
                current_user=owner,
                auto_approve_for_authorized_step=True,
            )
            assert skipped_item.sync_status == "SKIPPED"
            await session.commit()
    finally:
        await _cleanup_user(owner_id)
        await _cleanup_user(other_id)
        await pg_mod.dispose_postgres_engine()
