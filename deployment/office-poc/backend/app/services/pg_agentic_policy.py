"""Server-side Policy Engine for STAGE Agentic Operating Core (Task 21A).

Enforces user-owned autonomy policies and explicit instruction restrictions
before any specialist tool executes. LLMs never grant themselves permissions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.agentic import AgenticPolicyRecord, AgenticRepository

DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "name": "Discover Venues & Performers",
        "description": "Allow StageMatch to search registered venues, performers, and causes.",
        "action_category": "discovery_read",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "Research Civic Permissions",
        "description": "Allow CivicAssist to research municipal guidelines and generate checklists.",
        "action_category": "compliance_research",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "Analyze Cause & Revenue Impact",
        "description": "Allow ImpactFlow to evaluate verified causes and allocation rules.",
        "action_category": "impact_analysis",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "Create Internal Checklists & Reminders",
        "description": "Automatically schedule internal preparation checklists and deadline reminders.",
        "action_category": "reminder_scheduling",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "External Communications",
        "description": "Require explicit user approval before contacting performers, venues, or authorities.",
        "action_category": "external_communication",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Official Application Submissions",
        "description": "Require explicit user approval before submitting venue pitches or civic applications.",
        "action_category": "application_submission",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Financial Commitments",
        "description": "Require explicit user approval before any budget commitment or disbursement.",
        "action_category": "financial_commitment",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Apple Calendar & Reminders Sync",
        "description": "Require approval before writing events or reminders to connected Apple Calendar / Reminders.",
        "action_category": "external_calendar_write",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Delete External Calendar / Reminder Items",
        "description": "Never delete existing Apple Calendar events or Reminders without explicit approval.",
        "action_category": "external_calendar_delete",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Send External Calendar Invitations",
        "description": "Require explicit approval before sending calendar invitations to external attendees.",
        "action_category": "external_invitation_send",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "External Email Sending",
        "description": "Prepare outreach drafts freely, but require explicit approval before sending external emails.",
        "action_category": "external_email_send",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Internal Notifications",
        "description": "Automatically send internal task and workflow notifications to the organiser.",
        "action_category": "internal_notification",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "Reply to Existing Threads",
        "description": "Require explicit approval before sending replies to existing email threads.",
        "action_category": "thread_reply",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Send Email Attachments",
        "description": "Require approval and path validation before attaching files to outbound emails.",
        "action_category": "external_attachment_send",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Contact Discovery",
        "description": "Allow resolving verified STAGE contacts and public authority channels.",
        "action_category": "contact_discovery",
        "autonomy_level": "AUTO_ALLOW",
        "requires_approval": False,
    },
    {
        "name": "Follow-up Messages",
        "description": "Require approval before dispatching automated follow-up messages.",
        "action_category": "followup_message",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
    {
        "name": "Civic Authority Correspondence",
        "description": "Never send civic authority enquiries or applications without explicit human approval.",
        "action_category": "civic_authority_correspondence",
        "autonomy_level": "REQUIRE_APPROVAL",
        "requires_approval": True,
    },
]

_MANDATORY_APPROVAL_CATEGORIES = frozenset(
    {
        "external_email_send",
        "civic_authority_correspondence",
    }
)

_ALWAYS_APPROVAL_KEYWORDS = (
    ("external_communication", ("do not contact", "don't contact", "without my approval", "no external")),
    ("external_email_send", ("do not contact", "don't contact", "without my approval", "no external")),
    ("application_submission", ("do not submit", "don't submit", "submit any application", "without my approval")),
    ("civic_authority_correspondence", ("do not submit", "don't submit", "submit any application", "without my approval")),
    ("financial_commitment", ("without explicit approval", "no financial", "never exceed")),
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_approval: bool
    autonomy_level: str
    policy_id: Optional[str]
    reason: str


class PolicyEngineService:
    """Deterministic server-side policy evaluator."""

    def __init__(self, session: AsyncSession) -> None:
        self.repo = AgenticRepository(session)

    async def get_or_create_default_policies(self, user_id: str) -> List[AgenticPolicyRecord]:
        existing = await self.repo.list_policies_for_user(user_id)
        existing_categories = {p.action_category for p in existing}
        created: List[AgenticPolicyRecord] = list(existing)
        for p in DEFAULT_POLICIES:
            if p["action_category"] in existing_categories:
                continue
            created.append(
                await self.repo.create_policy(
                    user_id=user_id,
                    name=p["name"],
                    description=p["description"],
                    action_category=p["action_category"],
                    autonomy_level=p["autonomy_level"],
                    requires_approval=p["requires_approval"],
                    scope="global",
                    enabled=True,
                )
            )
        return created

    async def evaluate_action(
        self,
        *,
        user_id: str,
        action_category: str,
        objective_text: str = "",
        instructions_text: str = "",
    ) -> PolicyDecision:
        policies = await self.get_or_create_default_policies(user_id)
        matching = [
            p for p in policies if p.enabled and p.action_category == action_category
        ]

        # 1. Strictest DENY always blocks execution
        for p in matching:
            if p.autonomy_level == "DENY":
                return PolicyDecision(
                    allowed=False,
                    requires_approval=False,
                    autonomy_level="DENY",
                    policy_id=p.id,
                    reason=f"Blocked by policy '{p.name}'.",
                )

        # 2. Mandatory approval categories cannot be bypassed by AUTO_ALLOW
        if action_category in _MANDATORY_APPROVAL_CATEGORIES:
            pid = matching[0].id if matching else None
            return PolicyDecision(
                allowed=True,
                requires_approval=True,
                autonomy_level="REQUIRE_APPROVAL",
                policy_id=pid,
                reason=f"Mandatory server-side approval enforced for '{action_category}'.",
            )

        # 3. User-instruction keyword overrides
        combined_text = f"{objective_text}\n{instructions_text}".lower()
        for cat, phrases in _ALWAYS_APPROVAL_KEYWORDS:
            if action_category == cat and any(ph in combined_text for ph in phrases):
                pid = matching[0].id if matching else None
                return PolicyDecision(
                    allowed=True,
                    requires_approval=True,
                    autonomy_level="REQUIRE_APPROVAL",
                    policy_id=pid,
                    reason="User instructions explicitly require approval before executing this action.",
                )

        if not matching:
            # Fail-safe default: unknown or unconfigured categories require approval
            return PolicyDecision(
                allowed=True,
                requires_approval=True,
                autonomy_level="REQUIRE_APPROVAL",
                policy_id=None,
                reason=f"No enabled auto-allow policy for '{action_category}'; approval required.",
            )

        # 4. Remaining enabled rules: REQUIRE_APPROVAL > AUTO_ALLOW
        for p in matching:
            if p.autonomy_level == "REQUIRE_APPROVAL" or p.requires_approval:
                return PolicyDecision(
                    allowed=True,
                    requires_approval=True,
                    autonomy_level="REQUIRE_APPROVAL",
                    policy_id=p.id,
                    reason=f"Approval required by policy '{p.name}'.",
                )

        first = matching[0]
        return PolicyDecision(
            allowed=True,
            requires_approval=False,
            autonomy_level="AUTO_ALLOW",
            policy_id=first.id,
            reason=f"Permitted automatically by policy '{first.name}'.",
        )
