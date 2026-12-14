"""PostgreSQL repository for STAGE Autonomous Productivity & Scheduling Engine (Task 21B)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)

ScheduleStatus = Literal["DRAFT", "ACTIVE", "NEEDS_CLARIFICATION", "CANCELLED", "COMPLETED"]
ScheduleItemType = Literal["event", "calendar_event", "reminder", "preparation", "followup", "review"]
SyncTargetAdapter = Literal["internal", "calendar", "reminders", "both"]
SyncStatus = Literal[
    "PLANNED",
    "AWAITING_APPROVAL",
    "APPROVED",
    "ATTEMPTING",
    "SYNCED",
    "FAILED",
    "CANCELLED",
    "SKIPPED",
]


def _coerce_json_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        return json.loads(value) if value.strip() else {}
    if isinstance(value, dict):
        return value
    return {}


def _coerce_json_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value) if value.strip() else []
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    if isinstance(value, list):
        return [str(x) for x in value]
    return []


class AgenticScheduleRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    task_id: str | None = None
    event_id: str | None = None
    title: str
    city: str | None = None
    timezone: str = "Asia/Kolkata"
    anchor_at: datetime
    working_hours_start: int = 9
    working_hours_end: int = 21
    allow_outside_working_hours: bool = False
    status: ScheduleStatus = "DRAFT"
    clarification_question: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_json_dict(v)


class AgenticScheduleItemRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    schedule_id: str
    user_id: str
    task_id: str | None = None
    step_id: str | None = None
    item_type: ScheduleItemType
    title: str
    description: str | None = None
    offset_days: int | None = None
    scheduled_at: datetime
    end_at: datetime | None = None
    priority: int = 5
    list_name: str | None = None
    calendar_name: str | None = None
    depends_on_item_ids: list[str] = Field(default_factory=list)
    internal_reminder_id: str | None = None
    target_adapter: SyncTargetAdapter = "internal"
    sync_status: SyncStatus = "PLANNED"
    external_calendar_id: str | None = None
    external_reminder_id: str | None = None
    idempotency_key: str | None = None
    approval_id: str | None = None
    retry_count: int = 0
    max_retries: int = 3
    last_error: str | None = None
    conflict_detected: bool = False
    conflict_details: dict[str, Any] | None = None
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("depends_on_item_ids", mode="before")
    @classmethod
    def _v_deps(cls, v: Any) -> list[str]:
        return _coerce_json_list(v)

    @field_validator("conflict_details", mode="before")
    @classmethod
    def _v_conflict(cls, v: Any) -> dict[str, Any] | None:
        if v is None:
            return None
        return _coerce_json_dict(v)


_SCHED_COLS = """
    id, user_id, task_id, event_id, title, city, timezone, anchor_at,
    working_hours_start, working_hours_end, allow_outside_working_hours,
    status, clarification_question, metadata_json, created_at, updated_at
"""

_ITEM_COLS = """
    id, schedule_id, user_id, task_id, step_id, item_type, title, description,
    offset_days, scheduled_at, end_at, priority, list_name, calendar_name,
    depends_on_item_ids, internal_reminder_id, target_adapter, sync_status,
    external_calendar_id, external_reminder_id, idempotency_key, approval_id,
    retry_count, max_retries, last_error, conflict_detected, conflict_details,
    last_synced_at, created_at, updated_at
"""


class AgenticSchedulesRepository(BaseAsyncRepository):
    """PostgreSQL repository for persistent schedules and external sync items."""

    async def create_schedule(
        self,
        *,
        user_id: str,
        title: str,
        anchor_at: datetime,
        timezone_name: str = "Asia/Kolkata",
        task_id: str | None = None,
        event_id: str | None = None,
        city: str | None = None,
        working_hours_start: int = 9,
        working_hours_end: int = 21,
        allow_outside_working_hours: bool = False,
        status: ScheduleStatus = "ACTIVE",
        clarification_question: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> AgenticScheduleRecord:
        sid = f"asched-{uuid.uuid4().hex[:12]}"
        stmt = text(
            f"""
            INSERT INTO agentic_schedules (
                id, user_id, task_id, event_id, title, city, timezone, anchor_at,
                working_hours_start, working_hours_end, allow_outside_working_hours,
                status, clarification_question, metadata_json
            )
            VALUES (
                :id, :user_id, :task_id, :event_id, :title, :city, :tz, :anchor_at,
                :wh_start, :wh_end, :allow_outside,
                :status, :clarification_question, CAST(:metadata_json AS jsonb)
            )
            RETURNING {_SCHED_COLS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "id": sid,
                "user_id": user_id,
                "task_id": task_id,
                "event_id": event_id,
                "title": title,
                "city": city,
                "tz": timezone_name,
                "anchor_at": anchor_at,
                "wh_start": working_hours_start,
                "wh_end": working_hours_end,
                "allow_outside": allow_outside_working_hours,
                "status": status,
                "clarification_question": clarification_question,
                "metadata_json": json.dumps(metadata_json or {}, default=str),
            },
            operation="agentic_schedules.create_schedule",
        )
        return AgenticScheduleRecord.model_validate(row)

    async def get_schedule(self, schedule_id: str) -> AgenticScheduleRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_SCHED_COLS} FROM agentic_schedules WHERE id = :sid LIMIT 1"),
            {"sid": schedule_id},
            operation="agentic_schedules.get_schedule",
        )
        return AgenticScheduleRecord.model_validate(row) if row is not None else None

    async def list_schedules_for_user(
        self, *, user_id: str, task_id: str | None = None, limit: int = 50
    ) -> list[AgenticScheduleRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_SCHED_COLS}
                FROM agentic_schedules
                WHERE user_id = :user_id
                  AND (CAST(:task_id AS text) IS NULL OR task_id = CAST(:task_id AS text))
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"user_id": user_id, "task_id": task_id, "limit": limit},
            operation="agentic_schedules.list_schedules_for_user",
        )
        return [AgenticScheduleRecord.model_validate(r) for r in rows]

    async def update_schedule(
        self,
        *,
        schedule_id: str,
        anchor_at: datetime | None = None,
        status: ScheduleStatus | None = None,
        clarification_question: str | None = None,
    ) -> AgenticScheduleRecord:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE agentic_schedules
                SET anchor_at = COALESCE(CAST(:anchor_at AS timestamptz), anchor_at),
                    status = COALESCE(CAST(:status AS text), status),
                    clarification_question = COALESCE(CAST(:clarification AS text), clarification_question),
                    updated_at = NOW()
                WHERE id = :sid
                RETURNING {_SCHED_COLS}
                """
            ),
            {
                "sid": schedule_id,
                "anchor_at": anchor_at,
                "status": status,
                "clarification": clarification_question,
            },
            operation="agentic_schedules.update_schedule",
        )
        if row is None:
            raise ValueError(f"Schedule '{schedule_id}' not found.")
        return AgenticScheduleRecord.model_validate(row)

    async def get_item_by_idempotency(
        self, *, user_id: str, idempotency_key: str
    ) -> AgenticScheduleItemRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_ITEM_COLS} FROM agentic_schedule_items "
                "WHERE user_id = :user_id AND idempotency_key = :idem LIMIT 1"
            ),
            {"user_id": user_id, "idem": idempotency_key},
            operation="agentic_schedules.get_item_by_idempotency",
        )
        return AgenticScheduleItemRecord.model_validate(row) if row is not None else None

    async def create_item(
        self,
        *,
        schedule_id: str,
        user_id: str,
        item_type: ScheduleItemType,
        title: str,
        scheduled_at: datetime,
        task_id: str | None = None,
        step_id: str | None = None,
        description: str | None = None,
        offset_days: int | None = None,
        end_at: datetime | None = None,
        priority: int = 5,
        list_name: str | None = None,
        calendar_name: str | None = None,
        depends_on_item_ids: list[str] | None = None,
        internal_reminder_id: str | None = None,
        target_adapter: SyncTargetAdapter = "internal",
        sync_status: SyncStatus = "PLANNED",
        idempotency_key: str | None = None,
        approval_id: str | None = None,
        conflict_detected: bool = False,
        conflict_details: dict[str, Any] | None = None,
    ) -> AgenticScheduleItemRecord:
        if idempotency_key:
            existing = await self.get_item_by_idempotency(
                user_id=user_id, idempotency_key=idempotency_key
            )
            if existing is not None:
                return existing

        iid = f"aitem-{uuid.uuid4().hex[:12]}"
        stmt = text(
            f"""
            INSERT INTO agentic_schedule_items (
                id, schedule_id, user_id, task_id, step_id, item_type, title, description,
                offset_days, scheduled_at, end_at, priority, list_name, calendar_name,
                depends_on_item_ids, internal_reminder_id, target_adapter, sync_status,
                idempotency_key, approval_id, conflict_detected, conflict_details
            )
            VALUES (
                :id, :schedule_id, :user_id, :task_id, :step_id, :item_type, :title, :description,
                :offset_days, :scheduled_at, :end_at, :priority, :list_name, :calendar_name,
                CAST(:deps AS jsonb), :internal_reminder_id, :target_adapter, :sync_status,
                :idem, :approval_id, :conflict_detected, CAST(:conflict_details AS jsonb)
            )
            RETURNING {_ITEM_COLS}
            """
        )
        try:
            row = await self._fetch_one_mapping(
                stmt,
                {
                    "id": iid,
                    "schedule_id": schedule_id,
                    "user_id": user_id,
                    "task_id": task_id,
                    "step_id": step_id,
                    "item_type": item_type,
                    "title": title,
                    "description": description,
                    "offset_days": offset_days,
                    "scheduled_at": scheduled_at,
                    "end_at": end_at,
                    "priority": priority,
                    "list_name": list_name,
                    "calendar_name": calendar_name,
                    "deps": json.dumps(depends_on_item_ids or []),
                    "internal_reminder_id": internal_reminder_id,
                    "target_adapter": target_adapter,
                    "sync_status": sync_status,
                    "idem": idempotency_key,
                    "approval_id": approval_id,
                    "conflict_detected": conflict_detected,
                    "conflict_details": json.dumps(conflict_details) if conflict_details is not None else None,
                },
                operation="agentic_schedules.create_item",
            )
            return AgenticScheduleItemRecord.model_validate(row)
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique" in err or "duplicate" in err:
                raise DuplicateEntityError("AgenticScheduleItem", f"idempotency_key={idempotency_key}") from exc
            raise RepositoryIntegrityError("agentic_schedules.create_item", type(exc).__name__) from exc

    async def get_item(self, item_id: str) -> AgenticScheduleItemRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_ITEM_COLS} FROM agentic_schedule_items WHERE id = :iid LIMIT 1"),
            {"iid": item_id},
            operation="agentic_schedules.get_item",
        )
        return AgenticScheduleItemRecord.model_validate(row) if row is not None else None

    async def list_items(self, schedule_id: str) -> list[AgenticScheduleItemRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_ITEM_COLS}
                FROM agentic_schedule_items
                WHERE schedule_id = :sid
                ORDER BY scheduled_at ASC, id ASC
                """
            ),
            {"sid": schedule_id},
            operation="agentic_schedules.list_items",
        )
        return [AgenticScheduleItemRecord.model_validate(r) for r in rows]

    async def list_items_for_user(
        self,
        *,
        user_id: str,
        sync_status: SyncStatus | None = None,
        limit: int = 100,
    ) -> list[AgenticScheduleItemRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_ITEM_COLS}
                FROM agentic_schedule_items
                WHERE user_id = :user_id
                  AND (CAST(:sync_status AS text) IS NULL OR sync_status = CAST(:sync_status AS text))
                ORDER BY scheduled_at ASC, id ASC
                LIMIT :limit
                """
            ),
            {"user_id": user_id, "sync_status": sync_status, "limit": limit},
            operation="agentic_schedules.list_items_for_user",
        )
        return [AgenticScheduleItemRecord.model_validate(r) for r in rows]

    async def update_item(
        self,
        *,
        item_id: str,
        scheduled_at: datetime | None = None,
        end_at: datetime | None = None,
        sync_status: SyncStatus | None = None,
        external_calendar_id: str | None = None,
        external_reminder_id: str | None = None,
        internal_reminder_id: str | None = None,
        approval_id: str | None = None,
        retry_count: int | None = None,
        last_error: str | None = None,
        clear_error: bool = False,
        conflict_detected: bool | None = None,
        conflict_details: dict[str, Any] | None = None,
        mark_synced: bool = False,
    ) -> AgenticScheduleItemRecord:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE agentic_schedule_items
                SET scheduled_at = COALESCE(CAST(:scheduled_at AS timestamptz), scheduled_at),
                    end_at = COALESCE(CAST(:end_at AS timestamptz), end_at),
                    sync_status = COALESCE(CAST(:sync_status AS text), sync_status),
                    external_calendar_id = COALESCE(CAST(:ext_cal AS text), external_calendar_id),
                    external_reminder_id = COALESCE(CAST(:ext_rem AS text), external_reminder_id),
                    internal_reminder_id = COALESCE(CAST(:int_rem AS text), internal_reminder_id),
                    approval_id = COALESCE(CAST(:approval_id AS text), approval_id),
                    retry_count = COALESCE(CAST(:retry_count AS integer), retry_count),
                    last_error = CASE
                        WHEN :clear_error THEN NULL
                        ELSE COALESCE(CAST(:last_error AS text), last_error)
                    END,
                    conflict_detected = COALESCE(CAST(:conflict_detected AS boolean), conflict_detected),
                    conflict_details = COALESCE(CAST(:conflict_details AS jsonb), conflict_details),
                    last_synced_at = CASE WHEN :mark_synced THEN NOW() ELSE last_synced_at END,
                    updated_at = NOW()
                WHERE id = :iid
                RETURNING {_ITEM_COLS}
                """
            ),
            {
                "iid": item_id,
                "scheduled_at": scheduled_at,
                "end_at": end_at,
                "sync_status": sync_status,
                "ext_cal": external_calendar_id,
                "ext_rem": external_reminder_id,
                "int_rem": internal_reminder_id,
                "approval_id": approval_id,
                "retry_count": retry_count,
                "last_error": last_error,
                "clear_error": clear_error,
                "conflict_detected": conflict_detected,
                "conflict_details": json.dumps(conflict_details) if conflict_details is not None else None,
                "mark_synced": mark_synced,
            },
            operation="agentic_schedules.update_item",
        )
        if row is None:
            raise ValueError(f"Schedule item '{item_id}' not found.")
        return AgenticScheduleItemRecord.model_validate(row)
