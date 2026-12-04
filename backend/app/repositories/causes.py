"""PostgreSQL repository for ``causes`` and ``cause_change_history``."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from decimal import Decimal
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

CauseStatus = Literal["active", "paused", "completed", "withdrawn"]
CauseChangeType = Literal["status_change", "details_update", "created"]

_VALID_CAUSE_STATUSES = frozenset({"active", "paused", "completed", "withdrawn"})
_VALID_CHANGE_TYPES = frozenset({"status_change", "details_update", "created"})


class CauseRecord(BaseModel):
    """Typed representation of a row in ``causes``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    tagline: str
    description: str
    target_amount: Decimal
    current_amount: Decimal = Decimal("0.00")
    currency: str = "₹"
    linked_performances_count: int = 0
    organizer_name: str
    organizer_type: str
    organizer_verified: bool = True
    focus_area: str
    image_url: str
    is_demonstration: bool = True
    organizer_id: str | None = None
    status: CauseStatus = "active"
    updated_at: datetime | None = None
    paused_at: datetime | None = None
    withdrawn_at: datetime | None = None
    status_reason: str | None = None
    created_at: datetime


class CauseUpdate(BaseModel):
    """Partial update payload distinguishing omitted fields from explicit ``None`` clears."""

    title: str | None = None
    tagline: str | None = None
    description: str | None = None
    target_amount: Decimal | None = None
    currency: str | None = None
    organizer_name: str | None = None
    organizer_type: str | None = None
    organizer_verified: bool | None = None
    focus_area: str | None = None
    image_url: str | None = None
    status_reason: str | None = None


class CauseChangeHistoryRecord(BaseModel):
    """Typed representation of a row in ``cause_change_history``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    cause_id: str
    actor_id: str
    actor_name: str | None = None
    actor_role: str
    change_type: CauseChangeType
    changed_fields: list[str] = Field(default_factory=list)
    previous_values: dict[str, Any] = Field(default_factory=dict)
    new_values: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None
    notification_refs: list[str] | None = None
    created_at: datetime

    @field_validator("changed_fields", mode="before")
    @classmethod
    def _coerce_changed_fields(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, list):
                raise ValueError("changed_fields must decode to a list")
            return [str(x) for x in parsed]
        if isinstance(value, list):
            return [str(x) for x in value]
        raise TypeError(f"Unsupported changed_fields type: {type(value).__name__}")

    @field_validator("previous_values", "new_values", mode="before")
    @classmethod
    def _coerce_value_dicts(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, dict):
                raise ValueError("history value map must decode to a dict")
            return parsed
        if isinstance(value, dict):
            return value
        raise TypeError(f"Unsupported history value map type: {type(value).__name__}")

    @field_validator("notification_refs", mode="before")
    @classmethod
    def _coerce_notification_refs(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        if isinstance(value, str):
            parsed = json.loads(value)
            if not isinstance(parsed, list):
                raise ValueError("notification_refs must decode to a list")
            return [str(x) for x in parsed]
        if isinstance(value, list):
            return [str(x) for x in value]
        raise TypeError(f"Unsupported notification_refs type: {type(value).__name__}")


_CAUSE_COLUMNS = """
    id,
    title,
    tagline,
    description,
    target_amount,
    current_amount,
    currency,
    linked_performances_count,
    organizer_name,
    organizer_type,
    organizer_verified,
    focus_area,
    image_url,
    is_demonstration,
    organizer_id,
    status,
    updated_at,
    paused_at,
    withdrawn_at,
    status_reason,
    created_at
"""

_HISTORY_COLUMNS = """
    id,
    cause_id,
    actor_id,
    actor_name,
    actor_role,
    change_type,
    changed_fields,
    previous_values,
    new_values,
    reason,
    notification_refs,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


def _quantize_money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


class CausesRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``causes`` and ``cause_change_history``.

    Strictly transaction-neutral: never calls ``commit()``, ``rollback()``,
    notifications, or outbox writes. Callers coordinate cause updates,
    ``record_change_history(...)``, and ``OutboxRepository.record_event(...)``
    within one ``AsyncSession`` transaction.
    """

    async def create_cause(
        self,
        *,
        title: str,
        tagline: str,
        description: str,
        target_amount: Decimal | int | float | str,
        organizer_name: str,
        organizer_type: str,
        focus_area: str,
        image_url: str,
        current_amount: Decimal | int | float | str = Decimal("0.00"),
        currency: str = "₹",
        linked_performances_count: int = 0,
        organizer_verified: bool = True,
        is_demonstration: bool = True,
        organizer_id: str | None = None,
        status: CauseStatus = "active",
        status_reason: str | None = None,
        cause_id: str | None = None,
        on_conflict_ignore: bool = False,
    ) -> CauseRecord | None:
        """Create a cause campaign in ``causes``."""
        if status not in _VALID_CAUSE_STATUSES:
            raise ValueError(f"Invalid cause status '{status}'")

        cid = cause_id or f"cause-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        conflict_clause = "ON CONFLICT DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO causes (
                id,
                title,
                tagline,
                description,
                target_amount,
                current_amount,
                currency,
                linked_performances_count,
                organizer_name,
                organizer_type,
                organizer_verified,
                focus_area,
                image_url,
                is_demonstration,
                organizer_id,
                status,
                status_reason
            )
            VALUES (
                :id,
                :title,
                :tagline,
                :description,
                :target_amount,
                :current_amount,
                :currency,
                :linked_performances_count,
                :organizer_name,
                :organizer_type,
                :organizer_verified,
                :focus_area,
                :image_url,
                :is_demonstration,
                :organizer_id,
                :status,
                :status_reason
            )
            {conflict_clause}
            RETURNING {_CAUSE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": cid,
                    "title": title,
                    "tagline": tagline,
                    "description": description,
                    "target_amount": _quantize_money(target_amount),
                    "current_amount": _quantize_money(current_amount),
                    "currency": currency,
                    "linked_performances_count": linked_performances_count,
                    "organizer_name": organizer_name,
                    "organizer_type": organizer_type,
                    "organizer_verified": organizer_verified,
                    "focus_area": focus_area,
                    "image_url": image_url,
                    "is_demonstration": is_demonstration,
                    "organizer_id": organizer_id,
                    "status": status,
                    "status_reason": status_reason,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("Cause", f"id={cid}, title={title}") from exc
            raise RepositoryIntegrityError("create_cause", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("create_cause", type(exc).__name__) from exc

        return CauseRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, cause_id: str) -> CauseRecord | None:
        """Retrieve a cause by ``id``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_CAUSE_COLUMNS}
            FROM causes
            WHERE id = :cause_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"cause_id": cause_id},
            operation="get_cause_by_id",
        )
        return CauseRecord.model_validate(row) if row is not None else None

    async def get_by_title_ci(self, title: str) -> CauseRecord | None:
        """Case-insensitive lookup by cause ``title``."""
        stmt = text(
            f"""
            SELECT {_CAUSE_COLUMNS}
            FROM causes
            WHERE LOWER(title) = LOWER(:title)
            LIMIT 1
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"title": title.strip()},
            operation="get_cause_by_title_ci",
        )
        return CauseRecord.model_validate(row) if row is not None else None

    async def list_causes(
        self,
        *,
        organizer_id: str | None = None,
        status: CauseStatus | None = None,
        focus_area: str | None = None,
        organizer_verified: bool | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CauseRecord]:
        """List causes with optional organizer, status, focus area, verification, and text filters."""
        search_pattern = f"%{search.strip()}%" if search and search.strip() else None
        stmt = text(
            f"""
            SELECT {_CAUSE_COLUMNS}
            FROM causes
            WHERE (CAST(:organizer_id AS text) IS NULL OR organizer_id = CAST(:organizer_id AS text))
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
              AND (CAST(:focus_area AS text) IS NULL OR focus_area = CAST(:focus_area AS text))
              AND (CAST(:organizer_verified AS boolean) IS NULL OR organizer_verified = CAST(:organizer_verified AS boolean))
              AND (
                  CAST(:search_pattern AS text) IS NULL
                  OR title ILIKE CAST(:search_pattern AS text)
                  OR tagline ILIKE CAST(:search_pattern AS text)
                  OR focus_area ILIKE CAST(:search_pattern AS text)
                  OR organizer_name ILIKE CAST(:search_pattern AS text)
              )
            ORDER BY created_at ASC, id ASC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "organizer_id": organizer_id,
                "status": status,
                "focus_area": focus_area,
                "organizer_verified": organizer_verified,
                "search_pattern": search_pattern,
                "limit": limit,
                "offset": offset,
            },
            operation="list_causes",
        )
        return [CauseRecord.model_validate(row) for row in rows]

    async def update_cause(
        self,
        *,
        cause_id: str,
        updates: CauseUpdate,
        organizer_id: str | None = None,
    ) -> CauseRecord | None:
        """Apply partial updates to ``causes`` (owner-scoped when ``organizer_id`` is provided)."""
        fields_set = updates.model_fields_set
        if not fields_set:
            if organizer_id is None:
                return await self.get_by_id(cause_id)
            stmt_check = text(
                f"""
                SELECT {_CAUSE_COLUMNS}
                FROM causes
                WHERE id = :cause_id
                  AND organizer_id = :organizer_id
                """
            )
            row = await self._fetch_one_mapping(
                stmt_check,
                {"cause_id": cause_id, "organizer_id": organizer_id},
                operation="get_owned_cause",
            )
            return CauseRecord.model_validate(row) if row is not None else None

        set_clauses: list[str] = []
        params: dict[str, Any] = {"cause_id": cause_id}
        scalar_fields = (
            "title",
            "tagline",
            "description",
            "currency",
            "organizer_name",
            "organizer_type",
            "organizer_verified",
            "focus_area",
            "image_url",
            "status_reason",
        )
        for field_name in scalar_fields:
            if field_name in fields_set:
                set_clauses.append(f"{field_name} = :{field_name}")
                params[field_name] = getattr(updates, field_name)

        if "target_amount" in fields_set:
            if updates.target_amount is None:
                raise ValueError("target_amount is NOT NULL and cannot be cleared to None")
            set_clauses.append("target_amount = :target_amount")
            params["target_amount"] = _quantize_money(updates.target_amount)

        set_clauses.append("updated_at = NOW()")
        owner_clause = ""
        if organizer_id is not None:
            owner_clause = "AND organizer_id = :owner_organizer_id"
            params["owner_organizer_id"] = organizer_id

        stmt = text(
            f"""
            UPDATE causes
            SET {', '.join(set_clauses)}
            WHERE id = :cause_id
              {owner_clause}
            RETURNING {_CAUSE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("Cause", f"title={updates.title}") from exc
            raise RepositoryIntegrityError("update_cause", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("update_cause", type(exc).__name__) from exc

        return CauseRecord.model_validate(row) if row is not None else None

    async def transition_status(
        self,
        *,
        cause_id: str,
        status: CauseStatus,
        status_reason: str | None = None,
        organizer_id: str | None = None,
    ) -> CauseRecord | None:
        """Transition cause campaign status and update lifecycle timestamps."""
        if status not in _VALID_CAUSE_STATUSES:
            raise ValueError(f"Invalid cause status '{status}'")

        owner_clause = "AND organizer_id = :organizer_id" if organizer_id is not None else ""
        params: dict[str, Any] = {
            "cause_id": cause_id,
            "status": status,
            "status_reason": status_reason,
        }
        if organizer_id is not None:
            params["organizer_id"] = organizer_id

        stmt = text(
            f"""
            UPDATE causes
            SET status = :status,
                status_reason = COALESCE(CAST(:status_reason AS text), status_reason),
                paused_at = CASE
                    WHEN :status = 'paused' THEN NOW()
                    WHEN :status = 'active' THEN NULL
                    ELSE paused_at
                END,
                withdrawn_at = CASE
                    WHEN :status = 'withdrawn' THEN NOW()
                    ELSE withdrawn_at
                END,
                updated_at = NOW()
            WHERE id = :cause_id
              {owner_clause}
            RETURNING {_CAUSE_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(stmt, params)
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            raise RepositoryIntegrityError("transition_cause_status", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("transition_cause_status", type(exc).__name__) from exc

        return CauseRecord.model_validate(row) if row is not None else None

    async def increment_current_amount(
        self,
        *,
        cause_id: str,
        amount: Decimal | int | float | str,
    ) -> CauseRecord | None:
        """Atomically increment ``current_amount`` by ``amount``."""
        stmt = text(
            f"""
            UPDATE causes
            SET current_amount = current_amount + :amount,
                updated_at = NOW()
            WHERE id = :cause_id
            RETURNING {_CAUSE_COLUMNS}
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"cause_id": cause_id, "amount": _quantize_money(amount)},
            operation="increment_cause_current_amount",
        )
        return CauseRecord.model_validate(row) if row is not None else None

    async def record_change_history(
        self,
        *,
        cause_id: str,
        actor_id: str,
        actor_role: str,
        change_type: CauseChangeType,
        changed_fields: list[str],
        previous_values: dict[str, Any],
        new_values: dict[str, Any],
        actor_name: str | None = None,
        reason: str | None = None,
        notification_refs: list[str] | None = None,
        change_id: str | None = None,
    ) -> CauseChangeHistoryRecord:
        """Append an audit row to ``cause_change_history`` within the caller's transaction."""
        if change_type not in _VALID_CHANGE_TYPES:
            raise ValueError(f"Invalid cause change_type '{change_type}'")

        chid = change_id or f"cchg-{uuid.uuid4().hex[:12]}"
        notif_json = json.dumps(notification_refs) if notification_refs is not None else None
        stmt = text(
            f"""
            INSERT INTO cause_change_history (
                id,
                cause_id,
                actor_id,
                actor_name,
                actor_role,
                change_type,
                changed_fields,
                previous_values,
                new_values,
                reason,
                notification_refs
            )
            VALUES (
                :id,
                :cause_id,
                :actor_id,
                :actor_name,
                :actor_role,
                :change_type,
                CAST(:changed_fields AS jsonb),
                CAST(:previous_values AS jsonb),
                CAST(:new_values AS jsonb),
                :reason,
                CAST(:notification_refs AS jsonb)
            )
            RETURNING {_HISTORY_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": chid,
                    "cause_id": cause_id,
                    "actor_id": actor_id,
                    "actor_name": actor_name,
                    "actor_role": actor_role,
                    "change_type": change_type,
                    "changed_fields": json.dumps(changed_fields),
                    "previous_values": json.dumps(previous_values, default=str),
                    "new_values": json.dumps(new_values, default=str),
                    "reason": reason,
                    "notification_refs": notif_json,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError("CauseChangeHistory", f"id={chid}") from exc
            raise RepositoryIntegrityError("record_cause_change_history", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("record_cause_change_history", type(exc).__name__) from exc

        if row is None:
            raise RepositoryQueryError("record_cause_change_history", "Insert did not return a row")
        return CauseChangeHistoryRecord.model_validate(row)

    async def get_change_history(
        self,
        *,
        cause_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[CauseChangeHistoryRecord]:
        """Retrieve chronological change history for ``cause_id`` ordered newest first."""
        stmt = text(
            f"""
            SELECT {_HISTORY_COLUMNS}
            FROM cause_change_history
            WHERE cause_id = :cause_id
            ORDER BY created_at DESC, id DESC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"cause_id": cause_id, "limit": limit, "offset": offset},
            operation="get_cause_change_history",
        )
        return [CauseChangeHistoryRecord.model_validate(row) for row in rows]
