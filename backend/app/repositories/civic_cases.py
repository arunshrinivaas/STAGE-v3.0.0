"""PostgreSQL repository for CivicAssist Autonomous Permission Management (Task 21D)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import DuplicateEntityError, RepositoryIntegrityError

CivicCaseStatus = Literal[
    "DISCOVERED",
    "ASSESSING",
    "INFORMATION_REQUIRED",
    "READY_FOR_REVIEW",
    "AWAITING_APPROVAL",
    "PREPARED",
    "SUBMITTED",
    "UNDER_REVIEW",
    "APPROVED",
    "REJECTED",
    "CLARIFICATION_REQUIRED",
    "WITHDRAWN",
]

VALID_CASE_TRANSITIONS: dict[str, frozenset[str]] = {
    "DISCOVERED": frozenset({"ASSESSING", "WITHDRAWN"}),
    "ASSESSING": frozenset({"INFORMATION_REQUIRED", "READY_FOR_REVIEW", "WITHDRAWN"}),
    "INFORMATION_REQUIRED": frozenset({"ASSESSING", "READY_FOR_REVIEW", "WITHDRAWN"}),
    "READY_FOR_REVIEW": frozenset({"AWAITING_APPROVAL", "PREPARED", "INFORMATION_REQUIRED", "WITHDRAWN"}),
    "AWAITING_APPROVAL": frozenset({"PREPARED", "READY_FOR_REVIEW", "WITHDRAWN"}),
    "PREPARED": frozenset({"AWAITING_APPROVAL", "SUBMITTED", "WITHDRAWN"}),
    "SUBMITTED": frozenset({"UNDER_REVIEW", "CLARIFICATION_REQUIRED", "APPROVED", "REJECTED", "WITHDRAWN"}),
    "UNDER_REVIEW": frozenset({"CLARIFICATION_REQUIRED", "APPROVED", "REJECTED", "WITHDRAWN"}),
    "CLARIFICATION_REQUIRED": frozenset({"READY_FOR_REVIEW", "PREPARED", "SUBMITTED", "WITHDRAWN"}),
    "APPROVED": frozenset(),
    "REJECTED": frozenset({"READY_FOR_REVIEW", "WITHDRAWN"}),
    "WITHDRAWN": frozenset(),
}


def _coerce_list(v: Any) -> list[Any]:
    if v is None:
        return []
    if isinstance(v, str):
        parsed = json.loads(v) if v.strip() else []
        return parsed if isinstance(parsed, list) else []
    return v if isinstance(v, list) else []


def _coerce_dict(v: Any) -> dict[str, Any]:
    if v is None:
        return {}
    if isinstance(v, str):
        return json.loads(v) if v.strip() else {}
    return v if isinstance(v, dict) else {}


class CivicPermissionCaseRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    event_id: str | None = None
    task_id: str | None = None
    schedule_id: str | None = None
    title: str
    city: str | None = None
    jurisdiction: str | None = None
    authority_name: str | None = None
    authority_email: str | None = None
    permission_type: str = "event_civic_clearance"
    status: CivicCaseStatus = "DISCOVERED"
    requirements_json: list[dict[str, Any]] = Field(default_factory=list)
    required_documents_json: list[dict[str, Any]] = Field(default_factory=list)
    missing_information_json: list[str] = Field(default_factory=list)
    approval_evidence_json: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("requirements_json", "required_documents_json", mode="before")
    @classmethod
    def _v_list_dicts(cls, v: Any) -> list[dict[str, Any]]:
        return [x for x in _coerce_list(v) if isinstance(x, dict)]

    @field_validator("missing_information_json", mode="before")
    @classmethod
    def _v_list_str(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]

    @field_validator("approval_evidence_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class CivicCaseActivityRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    case_id: str
    user_id: str
    actor_id: str
    event_type: str
    previous_status: str | None = None
    new_status: str | None = None
    message: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


_CASE_COLS = """
    id, user_id, event_id, task_id, schedule_id, title, city, jurisdiction,
    authority_name, authority_email, permission_type, status,
    requirements_json, required_documents_json, missing_information_json,
    approval_evidence_json, idempotency_key, created_at, updated_at
"""
_ACT_COLS = """
    id, case_id, user_id, actor_id, event_type, previous_status,
    new_status, message, metadata_json, created_at
"""


class CivicCasesRepository(BaseAsyncRepository):
    """PostgreSQL repository for persistent civic permission cases and audit activities."""

    async def get_by_idempotency(
        self, *, user_id: str, idempotency_key: str
    ) -> CivicPermissionCaseRecord | None:
        row = await self._fetch_one_mapping(
            text(
                f"SELECT {_CASE_COLS} FROM civic_permission_cases "
                "WHERE user_id = :uid AND idempotency_key = :idem LIMIT 1"
            ),
            {"uid": user_id, "idem": idempotency_key},
            operation="civic_cases.get_by_idempotency",
        )
        return CivicPermissionCaseRecord.model_validate(row) if row is not None else None

    async def create_case(
        self,
        *,
        user_id: str,
        title: str,
        event_id: str | None = None,
        task_id: str | None = None,
        schedule_id: str | None = None,
        city: str | None = None,
        jurisdiction: str | None = None,
        authority_name: str | None = None,
        authority_email: str | None = None,
        permission_type: str = "event_civic_clearance",
        status: CivicCaseStatus = "DISCOVERED",
        requirements_json: list[dict[str, Any]] | None = None,
        required_documents_json: list[dict[str, Any]] | None = None,
        missing_information_json: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> CivicPermissionCaseRecord:
        if idempotency_key:
            existing = await self.get_by_idempotency(
                user_id=user_id, idempotency_key=idempotency_key
            )
            if existing is not None:
                return existing

        cid = f"ccase-{uuid.uuid4().hex[:12]}"
        try:
            row = await self._fetch_one_mapping(
                text(
                    f"""
                    INSERT INTO civic_permission_cases (
                        id, user_id, event_id, task_id, schedule_id, title, city,
                        jurisdiction, authority_name, authority_email, permission_type, status,
                        requirements_json, required_documents_json, missing_information_json,
                        idempotency_key
                    )
                    VALUES (
                        :id, :uid, :eid, :tid, :sid, :title, :city,
                        :juris, :aname, :aemail, :ptype, :status,
                        CAST(:reqs AS jsonb), CAST(:docs AS jsonb), CAST(:missing AS jsonb),
                        :idem
                    )
                    RETURNING {_CASE_COLS}
                    """
                ),
                {
                    "id": cid,
                    "uid": user_id,
                    "eid": event_id,
                    "tid": task_id,
                    "sid": schedule_id,
                    "title": title,
                    "city": city,
                    "juris": jurisdiction,
                    "aname": authority_name,
                    "aemail": authority_email,
                    "ptype": permission_type,
                    "status": status,
                    "reqs": json.dumps(requirements_json or [], default=str),
                    "docs": json.dumps(required_documents_json or [], default=str),
                    "missing": json.dumps(missing_information_json or [], default=str),
                    "idem": idempotency_key,
                },
                operation="civic_cases.create_case",
            )
            return CivicPermissionCaseRecord.model_validate(row)
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique" in err or "duplicate" in err:
                raise DuplicateEntityError("CivicPermissionCase", f"idempotency_key={idempotency_key}") from exc
            raise RepositoryIntegrityError("civic_cases.create_case", type(exc).__name__) from exc

    async def get_case(self, case_id: str) -> CivicPermissionCaseRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_CASE_COLS} FROM civic_permission_cases WHERE id = :cid LIMIT 1"),
            {"cid": case_id},
            operation="civic_cases.get_case",
        )
        return CivicPermissionCaseRecord.model_validate(row) if row is not None else None

    async def list_cases_for_user(
        self,
        *,
        user_id: str,
        event_id: str | None = None,
        status: CivicCaseStatus | None = None,
        limit: int = 50,
    ) -> list[CivicPermissionCaseRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_CASE_COLS}
                FROM civic_permission_cases
                WHERE user_id = :uid
                  AND (CAST(:eid AS text) IS NULL OR event_id = CAST(:eid AS text))
                  AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"uid": user_id, "eid": event_id, "status": status, "limit": limit},
            operation="civic_cases.list_cases_for_user",
        )
        return [CivicPermissionCaseRecord.model_validate(r) for r in rows]

    async def transition_case(
        self,
        *,
        case_id: str,
        new_status: CivicCaseStatus,
        approval_evidence_json: dict[str, Any] | None = None,
    ) -> CivicPermissionCaseRecord:
        current = await self.get_case(case_id)
        if current is None:
            raise ValueError(f"Civic permission case '{case_id}' not found.")
        if current.status != new_status and new_status not in VALID_CASE_TRANSITIONS.get(current.status, frozenset()):
            raise ValueError(f"Invalid civic case transition: {current.status} -> {new_status}")

        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE civic_permission_cases
                SET status = :new_status,
                    approval_evidence_json = COALESCE(CAST(:ev AS jsonb), approval_evidence_json),
                    updated_at = NOW()
                WHERE id = :cid
                RETURNING {_CASE_COLS}
                """
            ),
            {
                "cid": case_id,
                "new_status": new_status,
                "ev": json.dumps(approval_evidence_json, default=str) if approval_evidence_json is not None else None,
            },
            operation="civic_cases.transition_case",
        )
        return CivicPermissionCaseRecord.model_validate(row)

    async def update_case_data(
        self,
        *,
        case_id: str,
        jurisdiction: str | None = None,
        authority_name: str | None = None,
        authority_email: str | None = None,
        requirements_json: list[dict[str, Any]] | None = None,
        required_documents_json: list[dict[str, Any]] | None = None,
        missing_information_json: list[str] | None = None,
        schedule_id: str | None = None,
    ) -> CivicPermissionCaseRecord:
        row = await self._fetch_one_mapping(
            text(
                f"""
                UPDATE civic_permission_cases
                SET jurisdiction = COALESCE(CAST(:juris AS text), jurisdiction),
                    authority_name = COALESCE(CAST(:aname AS text), authority_name),
                    authority_email = COALESCE(CAST(:aemail AS text), authority_email),
                    requirements_json = COALESCE(CAST(:reqs AS jsonb), requirements_json),
                    required_documents_json = COALESCE(CAST(:docs AS jsonb), required_documents_json),
                    missing_information_json = COALESCE(CAST(:missing AS jsonb), missing_information_json),
                    schedule_id = COALESCE(CAST(:sid AS text), schedule_id),
                    updated_at = NOW()
                WHERE id = :cid
                RETURNING {_CASE_COLS}
                """
            ),
            {
                "cid": case_id,
                "juris": jurisdiction,
                "aname": authority_name,
                "aemail": authority_email,
                "reqs": json.dumps(requirements_json, default=str) if requirements_json is not None else None,
                "docs": json.dumps(required_documents_json, default=str) if required_documents_json is not None else None,
                "missing": json.dumps(missing_information_json, default=str) if missing_information_json is not None else None,
                "sid": schedule_id,
            },
            operation="civic_cases.update_case_data",
        )
        if row is None:
            raise ValueError(f"Civic permission case '{case_id}' not found.")
        return CivicPermissionCaseRecord.model_validate(row)

    async def append_activity(
        self,
        *,
        case_id: str,
        user_id: str,
        actor_id: str,
        event_type: str,
        message: str,
        previous_status: str | None = None,
        new_status: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> CivicCaseActivityRecord:
        aid = f"cact-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO civic_permission_case_activities (
                    id, case_id, user_id, actor_id, event_type,
                    previous_status, new_status, message, metadata_json
                )
                VALUES (
                    :id, :cid, :uid, :actor, :etype,
                    :prev, :new, :msg, CAST(:meta AS jsonb)
                )
                RETURNING {_ACT_COLS}
                """
            ),
            {
                "id": aid,
                "cid": case_id,
                "uid": user_id,
                "actor": actor_id,
                "etype": event_type,
                "prev": previous_status,
                "new": new_status,
                "msg": message,
                "meta": json.dumps(metadata_json or {}, default=str),
            },
            operation="civic_cases.append_activity",
        )
        return CivicCaseActivityRecord.model_validate(row)

    async def list_activities(self, case_id: str) -> list[CivicCaseActivityRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"SELECT {_ACT_COLS} FROM civic_permission_case_activities "
                "WHERE case_id = :cid ORDER BY created_at ASC, id ASC"
            ),
            {"cid": case_id},
            operation="civic_cases.list_activities",
        )
        return [CivicCaseActivityRecord.model_validate(r) for r in rows]
