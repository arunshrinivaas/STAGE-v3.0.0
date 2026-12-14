"""PostgreSQL repository for persistent cross-principal delegations (Task 27.10)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import text

from app.repositories.base import BaseAsyncRepository

DelegationStatus = Literal["PENDING", "ACTIVE", "REVOKED", "EXPIRED"]


class PrincipalDelegationRecord(BaseModel):
    id: str
    granting_user_id: str
    receiving_user_id: str
    target_user_id: str
    specialist_agent: str
    permitted_actions_json: List[str] = Field(default_factory=list)
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    objective_scope: Optional[str] = None
    status: DelegationStatus
    consent_evidence_json: Dict[str, Any] = Field(default_factory=dict)
    revocation_history_json: List[Dict[str, Any]] = Field(default_factory=list)
    expires_at: datetime
    approved_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


def _row_to_delegation(row: Any) -> PrincipalDelegationRecord:
    m = dict(row._mapping)
    for k in ("permitted_actions_json", "revocation_history_json"):
        if isinstance(m.get(k), str):
            m[k] = json.loads(m[k])
        elif m.get(k) is None:
            m[k] = []
    if isinstance(m.get("consent_evidence_json"), str):
        m["consent_evidence_json"] = json.loads(m["consent_evidence_json"])
    elif m.get("consent_evidence_json") is None:
        m["consent_evidence_json"] = {}
    return PrincipalDelegationRecord(**m)


class PrincipalDelegationRepository(BaseAsyncRepository):
    """Async repository for ``principal_delegations`` (never commits/rollbacks)."""

    async def create_delegation(
        self,
        *,
        granting_user_id: str,
        receiving_user_id: str,
        target_user_id: str,
        specialist_agent: str,
        permitted_actions: List[str],
        expires_at: datetime,
        resource_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        objective_scope: Optional[str] = None,
        delegation_id: Optional[str] = None,
    ) -> PrincipalDelegationRecord:
        did = delegation_id or f"dlg-{uuid.uuid4().hex[:12]}"
        res = await self.session.execute(
            text(
                """
                INSERT INTO principal_delegations (
                    id, granting_user_id, receiving_user_id, target_user_id,
                    specialist_agent, permitted_actions_json, resource_type,
                    resource_id, objective_scope, status, expires_at
                ) VALUES (
                    :id, :granting_user_id, :receiving_user_id, :target_user_id,
                    :specialist_agent, CAST(:permitted_actions AS jsonb), :resource_type,
                    :resource_id, :objective_scope, 'PENDING', :expires_at
                )
                RETURNING *
                """
            ),
            {
                "id": did,
                "granting_user_id": granting_user_id,
                "receiving_user_id": receiving_user_id,
                "target_user_id": target_user_id,
                "specialist_agent": specialist_agent,
                "permitted_actions": json.dumps(list(dict.fromkeys(permitted_actions))),
                "resource_type": resource_type,
                "resource_id": resource_id,
                "objective_scope": objective_scope,
                "expires_at": expires_at,
            },
        )
        return _row_to_delegation(res.one())

    async def get_delegation(self, delegation_id: str) -> Optional[PrincipalDelegationRecord]:
        res = await self.session.execute(
            text("SELECT * FROM principal_delegations WHERE id = :id"),
            {"id": delegation_id},
        )
        row = res.first()
        return _row_to_delegation(row) if row is not None else None

    async def list_delegations_for_user(
        self,
        user_id: str,
        *,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[PrincipalDelegationRecord]:
        clauses = ["(granting_user_id = :uid OR receiving_user_id = :uid OR target_user_id = :uid)"]
        params: Dict[str, Any] = {"uid": user_id, "limit": max(1, min(limit, 200))}
        if status:
            clauses.append("status = :status")
            params["status"] = status
        sql = (
            "SELECT * FROM principal_delegations WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC LIMIT :limit"
        )
        res = await self.session.execute(text(sql), params)
        return [_row_to_delegation(r) for r in res.all()]

    async def activate_delegation(
        self,
        delegation_id: str,
        *,
        consent_evidence: Dict[str, Any],
    ) -> Optional[PrincipalDelegationRecord]:
        now = datetime.now(timezone.utc)
        res = await self.session.execute(
            text(
                """
                UPDATE principal_delegations
                SET status = 'ACTIVE',
                    consent_evidence_json = CAST(:evidence AS jsonb),
                    approved_at = :now,
                    updated_at = :now
                WHERE id = :id AND status = 'PENDING'
                RETURNING *
                """
            ),
            {
                "id": delegation_id,
                "evidence": json.dumps(consent_evidence),
                "now": now,
            },
        )
        row = res.first()
        return _row_to_delegation(row) if row is not None else None

    async def revoke_delegation(
        self,
        delegation_id: str,
        *,
        revocation_entry: Dict[str, Any],
    ) -> Optional[PrincipalDelegationRecord]:
        now = datetime.now(timezone.utc)
        existing = await self.get_delegation(delegation_id)
        if existing is None:
            return None
        history = list(existing.revocation_history_json)
        history.append(revocation_entry)
        res = await self.session.execute(
            text(
                """
                UPDATE principal_delegations
                SET status = 'REVOKED',
                    revocation_history_json = CAST(:history AS jsonb),
                    revoked_at = :now,
                    updated_at = :now
                WHERE id = :id AND status IN ('PENDING', 'ACTIVE')
                RETURNING *
                """
            ),
            {
                "id": delegation_id,
                "history": json.dumps(history),
                "now": now,
            },
        )
        row = res.first()
        return _row_to_delegation(row) if row is not None else None

    async def mark_expired(self, delegation_id: str) -> Optional[PrincipalDelegationRecord]:
        now = datetime.now(timezone.utc)
        res = await self.session.execute(
            text(
                """
                UPDATE principal_delegations
                SET status = 'EXPIRED', updated_at = :now
                WHERE id = :id AND status IN ('PENDING', 'ACTIVE')
                RETURNING *
                """
            ),
            {"id": delegation_id, "now": now},
        )
        row = res.first()
        return _row_to_delegation(row) if row is not None else None
