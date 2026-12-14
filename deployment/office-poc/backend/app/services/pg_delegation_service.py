"""Persistent, scoped cross-principal delegation & consent enforcement (Task 27.10)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, FrozenSet, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS
from app.agents.communications.pg_tools import COMMUNICATIONS_PG_TOOLS
from app.agents.impact_flow.pg_tools import IMPACT_FLOW_PG_TOOLS
from app.agents.local_operator.pg_tools import LOCAL_OPERATOR_PG_TOOLS
from app.agents.performer_ops.pg_tools import PERFORMER_OPS_PG_TOOLS
from app.agents.pg_tools_base import SpecialistToolSpec
from app.agents.provider_ops.pg_tools import PROVIDER_OPS_PG_TOOLS
from app.agents.stage_match.pg_tools import STAGE_MATCH_PG_TOOLS
from app.repositories.delegations import PrincipalDelegationRecord, PrincipalDelegationRepository
from app.repositories.users import UserRecord, UserRepository

_DELEGATION_TOOL_REGISTRY: Dict[str, SpecialistToolSpec] = {
    spec.metadata.tool_name: spec
    for spec in (
        *STAGE_MATCH_PG_TOOLS,
        *CIVIC_ASSIST_PG_TOOLS,
        *IMPACT_FLOW_PG_TOOLS,
        *LOCAL_OPERATOR_PG_TOOLS,
        *COMMUNICATIONS_PG_TOOLS,
        *PROVIDER_OPS_PG_TOOLS,
        *PERFORMER_OPS_PG_TOOLS,
    )
}

_GRANTING_ROLES_BY_SPECIALIST: Dict[str, FrozenSet[str]] = {
    "performer_ops": frozenset({"performer", "admin"}),
    "stage_provider_ops": frozenset({"provider", "admin"}),
    "stage_match": frozenset({"organiser", "provider", "admin"}),
    "civic_assist": frozenset({"organiser", "admin"}),
    "impact_flow": frozenset({"organiser", "provider", "admin"}),
    "communications": frozenset({"organiser", "admin"}),
    "local_operator": frozenset({"organiser", "admin"}),
}


class DelegationService:
    """Manages explicit, scoped, revocable cross-principal delegations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = PrincipalDelegationRepository(session)
        self.users = UserRepository(session)

    async def request_delegation(
        self,
        *,
        requesting_user: UserRecord,
        target_user_id: str,
        specialist_agent: str,
        permitted_actions: List[str],
        expires_in_minutes: int = 60,
        resource_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        objective_scope: Optional[str] = None,
    ) -> PrincipalDelegationRecord:
        if target_user_id == requesting_user.id:
            raise HTTPException(
                status_code=400,
                detail="Cannot request a cross-principal delegation to yourself.",
            )
        if specialist_agent not in _GRANTING_ROLES_BY_SPECIALIST:
            raise HTTPException(status_code=400, detail=f"Unsupported specialist agent '{specialist_agent}'.")
        if not permitted_actions:
            raise HTTPException(status_code=400, detail="At least one permitted action must be specified.")
        if expires_in_minutes < 1 or expires_in_minutes > 60 * 24 * 30:
            raise HTTPException(status_code=400, detail="expires_in_minutes must be between 1 and 43200.")

        target_user = await self.users.get_by_id(target_user_id)
        if target_user is None or not getattr(target_user, "is_active", True):
            raise HTTPException(status_code=404, detail="Target principal not found or inactive.")

        allowed_grant_roles = _GRANTING_ROLES_BY_SPECIALIST[specialist_agent]
        if target_user.role not in allowed_grant_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Target principal role '{target_user.role}' cannot grant '{specialist_agent}' delegations.",
            )

        for action in permitted_actions:
            spec = _DELEGATION_TOOL_REGISTRY.get(action)
            if spec is None or spec.metadata.specialist_owner != specialist_agent:
                raise HTTPException(
                    status_code=400,
                    detail=f"Action '{action}' is not a valid tool for specialist '{specialist_agent}'.",
                )
            if target_user.role not in spec.metadata.required_permissions:
                raise HTTPException(
                    status_code=403,
                    detail=f"Target principal role '{target_user.role}' is not authorized for action '{action}'.",
                )

        # Prevent duplicate pending/active delegation for identical scope
        existing = await self.repo.list_delegations_for_user(requesting_user.id, limit=100)
        for d in existing:
            if (
                d.receiving_user_id == requesting_user.id
                and d.target_user_id == target_user_id
                and d.specialist_agent == specialist_agent
                and d.resource_id == resource_id
                and d.objective_scope == objective_scope
                and set(d.permitted_actions_json) == set(permitted_actions)
                and d.status in ("PENDING", "ACTIVE")
                and d.expires_at > datetime.now(timezone.utc)
            ):
                return d

        expires_at = datetime.now(timezone.utc) + timedelta(minutes=expires_in_minutes)
        return await self.repo.create_delegation(
            granting_user_id=target_user.id,
            receiving_user_id=requesting_user.id,
            target_user_id=target_user.id,
            specialist_agent=specialist_agent,
            permitted_actions=permitted_actions,
            expires_at=expires_at,
            resource_type=resource_type,
            resource_id=resource_id,
            objective_scope=objective_scope,
        )

    async def grant_delegation(
        self,
        *,
        delegation_id: str,
        granting_user: UserRecord,
        consent_note: Optional[str] = None,
    ) -> PrincipalDelegationRecord:
        dlg = await self.repo.get_delegation(delegation_id)
        if dlg is None:
            raise HTTPException(status_code=404, detail="Delegation not found.")
        if granting_user.id == dlg.receiving_user_id:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Requesting principal cannot approve their own delegation request.",
            )
        if granting_user.id != dlg.granting_user_id and granting_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden: Only the granting principal may authorize this delegation.")
        if dlg.status != "PENDING":
            raise HTTPException(status_code=409, detail=f"Cannot approve delegation in '{dlg.status}' status.")
        if dlg.expires_at <= datetime.now(timezone.utc):
            await self.repo.mark_expired(dlg.id)
            raise HTTPException(status_code=409, detail="Cannot approve an expired delegation.")

        evidence = {
            "consented_by": granting_user.id,
            "consented_role": granting_user.role,
            "consented_at": datetime.now(timezone.utc).isoformat(),
            "consent_method": "explicit_principal_grant",
            "consent_note": (consent_note or "")[:500],
        }
        updated = await self.repo.activate_delegation(dlg.id, consent_evidence=evidence)
        if updated is None:
            raise HTTPException(status_code=409, detail="Delegation could not be activated.")
        return updated

    async def revoke_delegation(
        self,
        *,
        delegation_id: str,
        actor_user: UserRecord,
        reason: Optional[str] = None,
    ) -> PrincipalDelegationRecord:
        dlg = await self.repo.get_delegation(delegation_id)
        if dlg is None:
            raise HTTPException(status_code=404, detail="Delegation not found.")
        if actor_user.id not in (dlg.granting_user_id, dlg.receiving_user_id) and actor_user.role != "admin":
            raise HTTPException(status_code=403, detail="Forbidden: Not authorized to revoke this delegation.")
        if dlg.status in ("REVOKED", "EXPIRED"):
            return dlg
        entry = {
            "revoked_by": actor_user.id,
            "revoked_role": actor_user.role,
            "revoked_at": datetime.now(timezone.utc).isoformat(),
            "reason": (reason or "Explicit principal revocation")[:500],
        }
        updated = await self.repo.revoke_delegation(dlg.id, revocation_entry=entry)
        if updated is None:
            raise HTTPException(status_code=409, detail="Delegation could not be revoked.")
        return updated

    async def validate_and_resolve_delegation(
        self,
        *,
        delegation_id: str,
        requesting_user: UserRecord,
        specialist_agent: str,
        tool_name: str,
        target_user_id: Optional[str] = None,
        resource_id: Optional[str] = None,
        objective_scope: Optional[str] = None,
    ) -> Tuple[PrincipalDelegationRecord, UserRecord]:
        dlg = await self.repo.get_delegation(delegation_id)
        if dlg is None:
            raise PermissionError(f"Delegation '{delegation_id}' not found.")
        if dlg.receiving_user_id != requesting_user.id:
            raise PermissionError("Delegation receiving principal does not match requesting user.")
        if dlg.status == "PENDING":
            raise PermissionError("Delegation has not been explicitly approved by the granting principal.")
        if dlg.status == "REVOKED":
            raise PermissionError("Delegation has been revoked.")
        if dlg.status == "EXPIRED" or dlg.expires_at <= datetime.now(timezone.utc):
            if dlg.status in ("PENDING", "ACTIVE"):
                await self.repo.mark_expired(dlg.id)
            raise PermissionError("Delegation has expired.")
        if dlg.specialist_agent != specialist_agent:
            raise PermissionError(
                f"Delegation specialist '{dlg.specialist_agent}' does not permit '{specialist_agent}'."
            )
        if tool_name not in dlg.permitted_actions_json:
            raise PermissionError(f"Tool '{tool_name}' is outside delegation '{dlg.id}' permitted actions.")
        if target_user_id is not None and dlg.target_user_id != target_user_id:
            raise PermissionError("Delegation target principal mismatch.")
        if dlg.resource_id is not None and resource_id != dlg.resource_id:
            raise PermissionError("Delegation resource scope mismatch.")
        if dlg.objective_scope is not None and objective_scope != dlg.objective_scope:
            raise PermissionError("Delegation objective scope mismatch.")

        target_user = await self.users.get_by_id(dlg.target_user_id)
        if target_user is None or not getattr(target_user, "is_active", True):
            raise PermissionError("Delegation target principal is missing or inactive.")
        if target_user.role not in _GRANTING_ROLES_BY_SPECIALIST.get(specialist_agent, frozenset()):
            raise PermissionError("Delegation target principal role is no longer authorized.")
        return dlg, target_user
