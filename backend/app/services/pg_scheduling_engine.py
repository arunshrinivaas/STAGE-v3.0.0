"""PostgreSQL + UCG Autonomous Productivity & Scheduling Engine (Task 21B).

Provides deterministic, timezone-aware schedule synthesis, dependency modeling,
conflict detection, authoritative internal reminders (UserRemindersRepository),
server-side policy gating, and durable UCG Apple Calendar / Reminders sync.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_schedules import (
    AgenticScheduleItemRecord,
    AgenticScheduleRecord,
    AgenticSchedulesRepository,
    SyncTargetAdapter,
)
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord
from app.services.pg_agentic_policy import PolicyEngineService
from app.ucg.gateway import ucg_gateway

logger = logging.getLogger("stage.scheduling")

UcgDispatcher = Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]]

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}


def validate_timezone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "Asia/Kolkata")
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid IANA timezone: '{tz_name}'") from exc


def clamp_to_working_hours(
    dt_local: datetime,
    *,
    wh_start: int = 9,
    wh_end: int = 21,
    allow_outside: bool = False,
) -> datetime:
    if allow_outside:
        return dt_local
    if dt_local.hour < wh_start:
        return dt_local.replace(hour=wh_start, minute=0, second=0, microsecond=0)
    if dt_local.hour >= wh_end:
        return dt_local.replace(hour=max(wh_start, wh_end - 1), minute=0, second=0, microsecond=0)
    return dt_local


@dataclass
class ParsedSchedulePlan:
    anchor_at_utc: Optional[datetime]
    needs_clarification: bool
    clarification_question: Optional[str]
    target_adapter: SyncTargetAdapter
    items: List[Dict[str, Any]]


def parse_schedule_objective(
    *,
    objective: str,
    instructions: str = "",
    timezone_name: str = "Asia/Kolkata",
    now_utc: Optional[datetime] = None,
    working_hours_start: int = 9,
    working_hours_end: int = 21,
    allow_outside_working_hours: bool = False,
    explicit_anchor_iso: Optional[str] = None,
) -> ParsedSchedulePlan:
    """Deterministically parse anchor date, relative reminders, dependencies, and target adapters."""
    tz = validate_timezone(timezone_name)
    now_ref = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    combined = f"{objective}\n{instructions}".strip()
    lower = combined.lower()

    wants_cal = "apple calendar" in lower or "calendar" in lower
    wants_rem = "apple reminders" in lower or "reminders" in lower or "remind me" in lower
    if wants_cal and wants_rem:
        target_adapter: SyncTargetAdapter = "both"
    elif wants_cal:
        target_adapter = "calendar"
    elif wants_rem:
        target_adapter = "reminders"
    else:
        target_adapter = "internal"

    anchor_local: Optional[datetime] = None
    if explicit_anchor_iso:
        parsed_explicit = datetime.fromisoformat(explicit_anchor_iso.replace("Z", "+00:00"))
        if parsed_explicit.tzinfo is None:
            parsed_explicit = parsed_explicit.replace(tzinfo=tz)
        anchor_local = parsed_explicit.astimezone(tz)
    else:
        iso_match = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", combined)
        if iso_match:
            y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
            anchor_local = datetime(y, m, d, 19, 0, tzinfo=tz)
        else:
            month_pat = "|".join(_MONTHS.keys())
            m_match = re.search(
                rf"\b({month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(20\d{{2}}))?\b",
                lower,
            )
            if m_match:
                month_num = _MONTHS[m_match.group(1)]
                day_num = int(m_match.group(2))
                year_num = int(m_match.group(3)) if m_match.group(3) else now_ref.year
                candidate = datetime(year_num, month_num, day_num, 19, 0, tzinfo=tz)
                if not m_match.group(3) and candidate.date() < now_ref.date():
                    candidate = datetime(year_num + 1, month_num, day_num, 19, 0, tzinfo=tz)
                anchor_local = candidate
            else:
                rel_match = re.search(r"\bin\s+(\d{1,3})\s+days?\b", lower)
                if rel_match:
                    days_ahead = int(rel_match.group(1))
                    anchor_local = (now_ref + timedelta(days=days_ahead)).replace(
                        hour=19, minute=0, second=0, microsecond=0
                    )
                elif "next month" in lower:
                    next_m = 1 if now_ref.month == 12 else now_ref.month + 1
                    next_y = now_ref.year + 1 if now_ref.month == 12 else now_ref.year
                    anchor_local = datetime(next_y, next_m, 15, 19, 0, tzinfo=tz)

    if anchor_local is None:
        return ParsedSchedulePlan(
            anchor_at_utc=None,
            needs_clarification=True,
            clarification_question=(
                "No target event date was found in your objective. "
                "Please specify the event date (e.g. '2026-12-20' or 'December 20') so deadlines can be calculated."
            ),
            target_adapter=target_adapter,
            items=[],
        )

    # Extract relative reminders: "15 days before about civic permissions"
    rel_matches = re.findall(
        r"(\d{1,3})\s+days?\s+before\s+(?:about|for|on|to)?\s*([^,.;\n]+)",
        combined,
        flags=re.IGNORECASE,
    )

    items: List[Dict[str, Any]] = []
    prep_keys: List[str] = []

    if rel_matches:
        # Sort furthest-out first (-15, -10, -7, -3)
        parsed_offsets = sorted(
            [(int(days_str), topic.strip().rstrip(".")) for days_str, topic in rel_matches],
            key=lambda pair: pair[0],
            reverse=True,
        )
        prev_key: Optional[str] = None
        for idx, (days_before, topic) in enumerate(parsed_offsets, start=1):
            offset = -abs(days_before)
            dt_local = (anchor_local + timedelta(days=offset)).replace(
                hour=10, minute=0, second=0, microsecond=0
            )
            dt_local = clamp_to_working_hours(
                dt_local,
                wh_start=working_hours_start,
                wh_end=working_hours_end,
                allow_outside=allow_outside_working_hours,
            )
            key = f"rem_{idx}_{abs(offset)}d"
            priority = 1 if days_before <= 3 else (5 if days_before <= 10 else 9)
            items.append(
                {
                    "key": key,
                    "item_type": "reminder",
                    "title": f"{topic[:80].capitalize()} ({days_before}d before)",
                    "description": f"Preparation milestone {days_before} days prior to event: {topic}",
                    "offset_days": offset,
                    "scheduled_at": dt_local.astimezone(timezone.utc),
                    "end_at": (dt_local + timedelta(minutes=30)).astimezone(timezone.utc),
                    "priority": priority,
                    "list_name": "STAGE Platform",
                    "calendar_name": "STAGE Calendar",
                    "depends_on_keys": [prev_key] if prev_key else [],
                    "target_adapter": target_adapter,
                }
            )
            prep_keys.append(key)
            prev_key = key
    else:
        # Default 7-day preparation milestone
        prep_local = clamp_to_working_hours(
            (anchor_local - timedelta(days=7)).replace(hour=10, minute=0, second=0, microsecond=0),
            wh_start=working_hours_start,
            wh_end=working_hours_end,
            allow_outside=allow_outside_working_hours,
        )
        items.append(
            {
                "key": "prep_7d",
                "item_type": "preparation",
                "title": "Pre-event readiness & compliance check (7d before)",
                "description": "Verify venue, performers, and permissions 7 days ahead.",
                "offset_days": -7,
                "scheduled_at": prep_local.astimezone(timezone.utc),
                "end_at": (prep_local + timedelta(hours=1)).astimezone(timezone.utc),
                "priority": 5,
                "list_name": "STAGE Platform",
                "calendar_name": "STAGE Calendar",
                "depends_on_keys": [],
                "target_adapter": target_adapter,
            }
        )
        prep_keys.append("prep_7d")

    # Main event entry (depends on all preparation reminders)
    event_local = clamp_to_working_hours(
        anchor_local,
        wh_start=working_hours_start,
        wh_end=working_hours_end,
        allow_outside=allow_outside_working_hours,
    )
    items.append(
        {
            "key": "main_event",
            "item_type": "calendar_event" if wants_cal else "event",
            "title": objective.split(".")[0][:96],
            "description": f"Main STAGE event scheduled in {timezone_name}.",
            "offset_days": 0,
            "scheduled_at": event_local.astimezone(timezone.utc),
            "end_at": (event_local + timedelta(hours=3)).astimezone(timezone.utc),
            "priority": 1,
            "list_name": "STAGE Platform",
            "calendar_name": "STAGE Calendar",
            "depends_on_keys": list(prep_keys),
            "target_adapter": "calendar" if wants_cal else target_adapter,
        }
    )

    # Post-event review & settlement follow-up (+2 days)
    review_local = clamp_to_working_hours(
        (anchor_local + timedelta(days=2)).replace(hour=11, minute=0, second=0, microsecond=0),
        wh_start=working_hours_start,
        wh_end=working_hours_end,
        allow_outside=allow_outside_working_hours,
    )
    items.append(
        {
            "key": "post_review",
            "item_type": "review",
            "title": "Post-event reconciliation & impact settlement review",
            "description": "Review attendance, cause disbursements, and follow-up actions.",
            "offset_days": 2,
            "scheduled_at": review_local.astimezone(timezone.utc),
            "end_at": (review_local + timedelta(hours=1)).astimezone(timezone.utc),
            "priority": 5,
            "list_name": "STAGE Platform",
            "calendar_name": "STAGE Calendar",
            "depends_on_keys": ["main_event"],
            "target_adapter": "internal",
        }
    )

    return ParsedSchedulePlan(
        anchor_at_utc=event_local.astimezone(timezone.utc),
        needs_clarification=False,
        clarification_question=None,
        target_adapter=target_adapter,
        items=items,
    )


class AutonomousSchedulingService:
    """Coordinates schedule persistence, internal reminders, policy checks, and UCG sync."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        ucg_dispatcher: Optional[UcgDispatcher] = None,
    ) -> None:
        self.session = session
        self.sched_repo = AgenticSchedulesRepository(session)
        self.agentic_repo = AgenticRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.policy = PolicyEngineService(session)
        self._ucg_dispatcher = ucg_dispatcher

    def get_integration_status(self, user_id: str) -> Dict[str, Any]:
        conns = ucg_gateway.get_user_connected_devices(user_id)
        return {
            "ucg_connected": len(conns) > 0,
            "connected_devices": [
                {
                    "device_id": c.device_id,
                    "device_name": c.device_name,
                    "platform": c.platform,
                    "last_seen_at": c.last_seen_at,
                }
                for c in conns
            ],
            "test_dispatcher_attached": self._ucg_dispatcher is not None,
        }

    async def _dispatch_ucg(
        self, *, user_id: str, method: str, params: Dict[str, Any]
    ) -> Dict[str, Any]:
        if self._ucg_dispatcher is not None:
            return await self._ucg_dispatcher(method, params)
        conn = ucg_gateway.get_first_active_device_for_user(user_id)
        if conn is None:
            raise RuntimeError(
                "No active UCG local device daemon connected for this user. "
                "Pair and start the STAGE Local Daemon to sync Apple Calendar and Reminders."
            )
        if conn.user_id != user_id:
            raise PermissionError("Forbidden: UCG device is not owned by the authenticated user.")

        adapter_name = "calendar" if "calendar" in method else ("reminders" if "reminder" in method else "filesystem")
        is_mutating = any(
            k in method for k in ("create", "update", "delete", "complete")
        )
        from app.ucg.security import verify_device_permission
        if not verify_device_permission(conn.device_id, adapter_name, require_mutate=is_mutating):
            raise PermissionError(
                f"UCG device '{conn.device_id}' lacks {'mutate' if is_mutating else 'read'} permission for '{adapter_name}'."
            )
        return await ucg_gateway.dispatch(conn.device_id, method, params)

    async def create_schedule_from_objective(
        self,
        *,
        current_user: UserRecord,
        objective: str,
        instructions: str = "",
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        timezone_name: str = "Asia/Kolkata",
        city: Optional[str] = None,
        explicit_anchor_iso: Optional[str] = None,
        working_hours_start: int = 9,
        working_hours_end: int = 21,
        allow_outside_working_hours: bool = False,
    ) -> tuple[AgenticScheduleRecord, List[AgenticScheduleItemRecord]]:
        await self.policy.get_or_create_default_policies(current_user.id)
        plan = parse_schedule_objective(
            objective=objective,
            instructions=instructions,
            timezone_name=timezone_name,
            working_hours_start=working_hours_start,
            working_hours_end=working_hours_end,
            allow_outside_working_hours=allow_outside_working_hours,
            explicit_anchor_iso=explicit_anchor_iso,
        )

        if plan.needs_clarification or plan.anchor_at_utc is None:
            sched = await self.sched_repo.create_schedule(
                user_id=current_user.id,
                task_id=task_id,
                title=objective[:120],
                city=city,
                timezone_name=timezone_name,
                anchor_at=datetime.now(timezone.utc),
                working_hours_start=working_hours_start,
                working_hours_end=working_hours_end,
                allow_outside_working_hours=allow_outside_working_hours,
                status="NEEDS_CLARIFICATION",
                clarification_question=plan.clarification_question,
            )
            return sched, []

        sched = await self.sched_repo.create_schedule(
            user_id=current_user.id,
            task_id=task_id,
            title=objective[:120],
            city=city,
            timezone_name=timezone_name,
            anchor_at=plan.anchor_at_utc,
            working_hours_start=working_hours_start,
            working_hours_end=working_hours_end,
            allow_outside_working_hours=allow_outside_working_hours,
            status="ACTIVE",
        )

        # Optional conflict check if a dispatcher/device is available
        tz = validate_timezone(timezone_name)
        created_items: List[AgenticScheduleItemRecord] = []
        item_ids_by_key: Dict[str, str] = {}

        ext_policy = await self.policy.evaluate_action(
            user_id=current_user.id,
            action_category="external_calendar_write",
            objective_text=objective,
            instructions_text=instructions,
        )

        for spec in plan.items:
            dep_ids = [item_ids_by_key[k] for k in spec.get("depends_on_keys", []) if k in item_ids_by_key]
            dt_local = spec["scheduled_at"].astimezone(tz)
            idem_key = f"{current_user.id}:{sched.id}:{spec['key']}"

            # Always maintain STAGE PostgreSQL authoritative reminder for preparation/review milestones
            int_rem_id: Optional[str] = None
            if spec["item_type"] in ("reminder", "preparation", "review", "followup"):
                rem = await self.reminders_repo.create_reminder(
                    user_id=current_user.id,
                    title=spec["title"],
                    category="civic_deadline" if "civic" in spec["title"].lower() else "schedule",
                    target_date=dt_local.strftime("%Y-%m-%d"),
                    target_time=dt_local.strftime("%H:%M"),
                    target_timestamp=spec["scheduled_at"].isoformat(),
                    venue=city,
                    dedup_key=f"sched:{idem_key}",
                    metadata_json={"schedule_id": sched.id, "offset_days": spec["offset_days"]},
                    on_conflict_ignore=True,
                )
                if rem is not None:
                    int_rem_id = rem.id

            # Conflict detection for calendar_event items if dispatcher/device connected
            conflict_detected = False
            conflict_details: Optional[Dict[str, Any]] = None
            if spec["target_adapter"] in ("calendar", "both") and (
                self._ucg_dispatcher is not None or ucg_gateway.get_first_active_device_for_user(current_user.id) is not None
            ):
                try:
                    c_res = await self._dispatch_ucg(
                        user_id=current_user.id,
                        method="calendar.check_conflicts",
                        params={
                            "start_iso": spec["scheduled_at"].isoformat(),
                            "end_iso": (spec["end_at"] or spec["scheduled_at"] + timedelta(hours=2)).isoformat(),
                            "calendar_name": spec.get("calendar_name", "STAGE Calendar"),
                        },
                    )
                    if c_res.get("has_conflict"):
                        conflict_detected = True
                        conflict_details = {"conflicts": c_res.get("conflicts", [])}
                except Exception:
                    pass

            is_external = spec["target_adapter"] in ("calendar", "reminders", "both")
            initial_sync = "PLANNED"
            approval_id: Optional[str] = None
            if not is_external:
                initial_sync = "SYNCED"
            elif not ext_policy.allowed:
                initial_sync = "SKIPPED"
            elif ext_policy.requires_approval:
                initial_sync = "AWAITING_APPROVAL"

            item = await self.sched_repo.create_item(
                schedule_id=sched.id,
                user_id=current_user.id,
                task_id=task_id,
                step_id=step_id,
                item_type=spec["item_type"],
                title=spec["title"],
                description=spec["description"],
                offset_days=spec["offset_days"],
                scheduled_at=spec["scheduled_at"],
                end_at=spec["end_at"],
                priority=spec["priority"],
                list_name=spec.get("list_name"),
                calendar_name=spec.get("calendar_name"),
                depends_on_item_ids=dep_ids,
                internal_reminder_id=int_rem_id,
                target_adapter=spec["target_adapter"],
                sync_status=initial_sync,
                idempotency_key=idem_key,
                conflict_detected=conflict_detected,
                conflict_details=conflict_details,
            )

            if initial_sync == "AWAITING_APPROVAL" and task_id and step_id:
                appr = await self.agentic_repo.create_approval(
                    task_id=task_id,
                    step_id=step_id,
                    user_id=current_user.id,
                    action_category="external_calendar_write",
                    specialist_agent="local_operator",
                    title=f"Sync to Apple Calendar/Reminders: {item.title}",
                    reason=ext_policy.reason,
                    consequence="Authorizes creating/updating this item in connected Apple Calendar / Reminders.",
                    proposed_payload={"schedule_item_id": item.id, "target_adapter": item.target_adapter},
                )
                approval_id = appr.id
                item = await self.sched_repo.update_item(item_id=item.id, approval_id=approval_id)

            item_ids_by_key[spec["key"]] = item.id
            created_items.append(item)

        return sched, created_items

    async def sync_schedule_item(
        self,
        *,
        item_id: str,
        current_user: UserRecord,
        auto_approve_for_authorized_step: bool = False,
    ) -> AgenticScheduleItemRecord:
        item = await self.sched_repo.get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        if current_user.role != "admin" and item.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this schedule item.")

        if item.target_adapter == "internal":
            return item

        # Idempotency guard: already synced with external identifiers
        if item.sync_status == "SYNCED" and (item.external_calendar_id or item.external_reminder_id):
            return item

        # Server-side policy evaluation before mutating external state
        decision = await self.policy.evaluate_action(
            user_id=item.user_id,
            action_category="external_calendar_write",
        )
        if not decision.allowed:
            return await self.sched_repo.update_item(
                item_id=item.id,
                sync_status="SKIPPED",
                last_error=decision.reason,
            )

        if decision.requires_approval and not auto_approve_for_authorized_step:
            if item.approval_id:
                appr = await self.agentic_repo.get_approval(item.approval_id)
                if appr is None or appr.status != "APPROVED":
                    return await self.sched_repo.update_item(
                        item_id=item.id,
                        sync_status="AWAITING_APPROVAL",
                    )
            else:
                return await self.sched_repo.update_item(
                    item_id=item.id,
                    sync_status="AWAITING_APPROVAL",
                )

        item = await self.sched_repo.update_item(
            item_id=item.id, sync_status="ATTEMPTING", clear_error=True
        )
        ext_cal_id = item.external_calendar_id
        ext_rem_id = item.external_reminder_id

        try:
            if item.target_adapter in ("calendar", "both") and not ext_cal_id:
                cal_res = await self._dispatch_ucg(
                    user_id=item.user_id,
                    method="calendar.create_event",
                    params={
                        "title": item.title,
                        "start_iso": item.scheduled_at.isoformat(),
                        "end_iso": (item.end_at or item.scheduled_at + timedelta(hours=2)).isoformat(),
                        "description": item.description or "",
                        "calendar_name": item.calendar_name or "STAGE Calendar",
                        "booking_ref": item.idempotency_key or item.id,
                    },
                )
                ext_cal_id = cal_res.get("event_id")

            if item.target_adapter in ("reminders", "both") and not ext_rem_id:
                rem_res = await self._dispatch_ucg(
                    user_id=item.user_id,
                    method="reminders.create_reminder",
                    params={
                        "title": item.title,
                        "notes": item.description or "",
                        "due_date_iso": item.scheduled_at.isoformat(),
                        "priority": item.priority,
                        "list_name": item.list_name or "STAGE Platform",
                        "booking_ref": item.idempotency_key or item.id,
                    },
                )
                ext_rem_id = rem_res.get("reminder_id")

            updated = await self.sched_repo.update_item(
                item_id=item.id,
                sync_status="SYNCED",
                external_calendar_id=ext_cal_id,
                external_reminder_id=ext_rem_id,
                clear_error=True,
                mark_synced=True,
            )
            await self.outbox_repo.record_event(
                event_type="agentic_schedule.item_synced",
                aggregate_type="agentic_schedule_item",
                aggregate_id=item.id,
                payload={
                    "item_id": item.id,
                    "external_calendar_id": ext_cal_id,
                    "external_reminder_id": ext_rem_id,
                },
            )
            return updated
        except Exception as exc:
            err_msg = str(exc)[:300]
            next_retry = item.retry_count + 1
            updated = await self.sched_repo.update_item(
                item_id=item.id,
                sync_status="FAILED",
                retry_count=next_retry,
                last_error=err_msg,
            )
            await self.notifications_repo.create_notification(
                role="organiser",
                recipient_id=item.user_id,
                title=f"Scheduling Sync Failed: {item.title}",
                message=err_msg,
                notif_type="alert",
                source_entity_id=item.id,
                source_entity_type="agentic_schedule_item",
                dedup_key=f"agentic_schedule.failed:{item.id}:{next_retry}",
                on_conflict_ignore=True,
            )
            await self.outbox_repo.record_event(
                event_type="agentic_schedule.item_failed",
                aggregate_type="agentic_schedule_item",
                aggregate_id=item.id,
                payload={"item_id": item.id, "error": err_msg, "retry_count": next_retry},
            )
            return updated

    async def recalculate_schedule_dates(
        self,
        *,
        schedule_id: str,
        new_anchor_iso: str,
        current_user: UserRecord,
    ) -> tuple[AgenticScheduleRecord, List[AgenticScheduleItemRecord]]:
        sched = await self.sched_repo.get_schedule(schedule_id)
        if sched is None:
            raise HTTPException(status_code=404, detail="Schedule not found.")
        if current_user.role != "admin" and sched.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this schedule.")

        tz = validate_timezone(sched.timezone)
        parsed = datetime.fromisoformat(new_anchor_iso.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        anchor_local = parsed.astimezone(tz)

        sched = await self.sched_repo.update_schedule(
            schedule_id=schedule_id, anchor_at=anchor_local.astimezone(timezone.utc)
        )
        items = await self.sched_repo.list_items(schedule_id)
        updated_items: List[AgenticScheduleItemRecord] = []

        for it in items:
            if it.sync_status == "CANCELLED" or it.offset_days is None:
                updated_items.append(it)
                continue
            duration = (it.end_at - it.scheduled_at) if it.end_at else timedelta(hours=1)
            base_local = (anchor_local + timedelta(days=it.offset_days))
            if it.offset_days != 0:
                base_local = base_local.replace(hour=10, minute=0, second=0, microsecond=0)
            base_local = clamp_to_working_hours(
                base_local,
                wh_start=sched.working_hours_start,
                wh_end=sched.working_hours_end,
                allow_outside=sched.allow_outside_working_hours,
            )
            new_sched_utc = base_local.astimezone(timezone.utc)
            new_end_utc = (base_local + duration).astimezone(timezone.utc)

            if it.internal_reminder_id:
                from app.repositories.user_reminders import UserReminderUpdate
                await self.reminders_repo.update_reminder(
                    reminder_id=it.internal_reminder_id,
                    user_id=sched.user_id,
                    updates=UserReminderUpdate(
                        target_date=base_local.strftime("%Y-%m-%d"),
                        target_time=base_local.strftime("%H:%M"),
                        target_timestamp=new_sched_utc.isoformat(),
                    ),
                )

            # Update external adapters if already synced
            if it.external_calendar_id:
                try:
                    await self._dispatch_ucg(
                        user_id=sched.user_id,
                        method="calendar.update_event",
                        params={
                            "event_id": it.external_calendar_id,
                            "start_iso": new_sched_utc.isoformat(),
                            "end_iso": new_end_utc.isoformat(),
                        },
                    )
                except Exception as exc:
                    logger.warning("Failed external calendar update for '%s': %s", it.id, exc)
            if it.external_reminder_id:
                try:
                    await self._dispatch_ucg(
                        user_id=sched.user_id,
                        method="reminders.update_reminder",
                        params={
                            "reminder_id": it.external_reminder_id,
                            "due_date_iso": new_sched_utc.isoformat(),
                        },
                    )
                except Exception as exc:
                    logger.warning("Failed external reminder update for '%s': %s", it.id, exc)

            updated_items.append(
                await self.sched_repo.update_item(
                    item_id=it.id, scheduled_at=new_sched_utc, end_at=new_end_utc
                )
            )
        return sched, updated_items

    async def cancel_schedule_item(
        self,
        *,
        item_id: str,
        current_user: UserRecord,
    ) -> AgenticScheduleItemRecord:
        item = await self.sched_repo.get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        if current_user.role != "admin" and item.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this schedule item.")

        if item.external_calendar_id or item.external_reminder_id:
            del_policy = await self.policy.evaluate_action(
                user_id=item.user_id,
                action_category="external_calendar_delete",
            )
            if not del_policy.allowed:
                raise HTTPException(status_code=403, detail=del_policy.reason)
            if del_policy.requires_approval:
                # Only allow deletion if item is explicitly approved for deletion or admin/policy permits
                raise HTTPException(
                    status_code=409,
                    detail="External calendar/reminder deletion requires policy approval (external_calendar_delete).",
                )

        if item.internal_reminder_id:
            from app.repositories.user_reminders import UserReminderUpdate
            await self.reminders_repo.update_reminder(
                reminder_id=item.internal_reminder_id,
                user_id=item.user_id,
                updates=UserReminderUpdate(status="cancelled"),
            )
        return await self.sched_repo.update_item(item_id=item.id, sync_status="CANCELLED")
