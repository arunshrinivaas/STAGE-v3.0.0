"""PostgreSQL-backed Communications specialist toolset (Task 24D.2).

Reuses AutonomousCommsService and AgenticCommsRepository.
STRICT SECURITY:
- Draft preparation is NOT dispatch authorization.
- Never sets a message to APPROVED or calls decide_approval().
- Never invokes any email provider send method or exposes OAuth tokens.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.repositories.agentic import AgenticRepository
from app.schemas.agentic_execution import ToolMetadata
from app.services.pg_comms_engine import AutonomousCommsService, compute_message_content_hash


class DiscoverContactsInput(BaseModel):
    city: Optional[str] = Field(default=None, max_length=100)
    contact_type: Optional[Literal["performer", "venue", "civic_authority"]] = None
    limit: int = Field(default=15, ge=1, le=25)


class VerifiedContactItem(BaseModel):
    id: str
    contact_type: str
    name: str
    email: Optional[str] = None
    city: Optional[str] = None
    verified: bool


class DiscoverContactsOutput(BaseModel):
    contacts_found: int = Field(..., ge=0)
    contacts: List[VerifiedContactItem] = Field(default_factory=list)


class PrepareMessageDraftInput(BaseModel):
    recipient_type: Literal["performer", "venue", "civic_authority", "other"]
    recipient_name: str = Field(..., min_length=1, max_length=200)
    recipient_email: Optional[str] = Field(default=None, max_length=254)
    subject: str = Field(..., min_length=2, max_length=240)
    body_text: str = Field(..., min_length=5, max_length=8000)
    action_category: Literal["external_email_send", "civic_authority_correspondence"] = "external_email_send"
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class MessageDraftPreviewOutput(BaseModel):
    message_id: str
    approval_id: Optional[str] = None
    approval_status: Optional[str] = None
    message_status: str
    recipient_type: str
    recipient_name: str
    recipient_email: Optional[str] = None
    subject: str
    body_text: str
    content_hash: str
    requires_explicit_approval: bool = True
    dispatched: bool = False


class GetMessageDraftStatusInput(BaseModel):
    message_id: str = Field(..., min_length=1, max_length=120)


async def _handle_discover_contacts(ctx: TrustedToolContext, params: DiscoverContactsInput) -> ToolHandlerOutput:
    comms = AutonomousCommsService(ctx.session, provider=ctx.email_provider)
    contacts = await comms.discover_verified_contacts(user_id=ctx.current_user.id, city=params.city)
    if params.contact_type:
        contacts = [c for c in contacts if c.contact_type == params.contact_type]
    bounded = contacts[: params.limit]
    items = [
        VerifiedContactItem(
            id=c.id,
            contact_type=c.contact_type,
            name=c.name,
            email=c.email,
            city=str(c.metadata_json.get("city")) if c.metadata_json.get("city") else None,
            verified=(c.verification_status == "VERIFIED"),
        )
        for c in bounded
    ]
    return ToolHandlerOutput(
        data=DiscoverContactsOutput(contacts_found=len(items), contacts=items),
        sources=["postgresql:communication_contacts", "postgresql:performer_profiles", "postgresql:stage_venues"],
    )


async def _handle_prepare_message_draft(
    ctx: TrustedToolContext, params: PrepareMessageDraftInput
) -> ToolHandlerOutput:
    comms = AutonomousCommsService(ctx.session, provider=ctx.email_provider)
    draft = await comms.prepare_draft(
        current_user=ctx.current_user,
        recipient_type=params.recipient_type,
        recipient_name=params.recipient_name,
        recipient_email=params.recipient_email,
        subject=params.subject,
        body_text=params.body_text,
        task_id=ctx.task_id,
        step_id=ctx.step_id,
        action_category=params.action_category,
        idempotency_key=params.idempotency_key,
    )
    content_hash = compute_message_content_hash(
        recipient_email=draft.recipient_email,
        subject=draft.subject,
        body_text=draft.body_text,
        attachments=draft.attachments_json,
    )
    approval_status: Optional[str] = None
    if draft.approval_id:
        appr = await AgenticRepository(ctx.session).get_approval(draft.approval_id)
        if appr is not None:
            approval_status = appr.status
    return ToolHandlerOutput(
        data=MessageDraftPreviewOutput(
            message_id=draft.id,
            approval_id=draft.approval_id,
            approval_status=approval_status,
            message_status=draft.status,
            recipient_type=draft.recipient_type,
            recipient_name=draft.recipient_name or "",
            recipient_email=draft.recipient_email,
            subject=draft.subject,
            body_text=draft.body_text,
            content_hash=content_hash,
            requires_explicit_approval=True,
            dispatched=False,
        ),
        sources=["postgresql:communication_messages", "postgresql:agentic_approvals"],
    )


async def _handle_get_message_draft_status(
    ctx: TrustedToolContext, params: GetMessageDraftStatusInput
) -> ToolHandlerOutput:
    comms = AutonomousCommsService(ctx.session, provider=ctx.email_provider)
    msg = await comms.comms_repo.get_message(params.message_id)
    if msg is None:
        raise ValueError(f"Communication message '{params.message_id}' not found.")
    if ctx.current_user.role != "admin" and msg.user_id != ctx.current_user.id:
        raise PermissionError("Forbidden: You do not own this communication message.")

    content_hash = compute_message_content_hash(
        recipient_email=msg.recipient_email,
        subject=msg.subject,
        body_text=msg.body_text,
        attachments=msg.attachments_json,
    )
    approval_status: Optional[str] = None
    if msg.approval_id:
        appr = await AgenticRepository(ctx.session).get_approval(msg.approval_id)
        if appr is not None:
            approval_status = appr.status

    return ToolHandlerOutput(
        data=MessageDraftPreviewOutput(
            message_id=msg.id,
            approval_id=msg.approval_id,
            approval_status=approval_status,
            message_status=msg.status,
            recipient_type=msg.recipient_type,
            recipient_name=msg.recipient_name or "",
            recipient_email=msg.recipient_email,
            subject=msg.subject,
            body_text=msg.body_text,
            content_hash=content_hash,
            requires_explicit_approval=True,
            dispatched=(msg.status == "SENT"),
        ),
        sources=["postgresql:communication_messages", "postgresql:agentic_approvals"],
    )


COMMUNICATIONS_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_discover_verified_contacts",
            specialist_owner="communications",
            purpose="Discover verified STAGE performers, venues, and civic contacts without exposing OAuth tokens.",
            input_schema_name="DiscoverContactsInput",
            output_schema_name="DiscoverContactsOutput",
            data_sources=["postgresql:communication_contacts", "postgresql:performer_profiles", "postgresql:stage_venues"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=DiscoverContactsInput,
        output_model=DiscoverContactsOutput,
        handler=_handle_discover_contacts,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_prepare_message_draft",
            specialist_owner="communications",
            purpose="Prepare a personalised outbound draft in AWAITING_APPROVAL with SHA-256 content_hash (never dispatches).",
            input_schema_name="PrepareMessageDraftInput",
            output_schema_name="MessageDraftPreviewOutput",
            data_sources=["postgresql:communication_messages", "postgresql:agentic_approvals"],
            required_permissions=["organiser", "admin"],
            action_kind="proposed_action",
            requires_approval=True,
        ),
        input_model=PrepareMessageDraftInput,
        output_model=MessageDraftPreviewOutput,
        handler=_handle_prepare_message_draft,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_message_draft_status",
            specialist_owner="communications",
            purpose="Retrieve exact draft preview, SHA-256 content_hash, and approval status for an owned message.",
            input_schema_name="GetMessageDraftStatusInput",
            output_schema_name="MessageDraftPreviewOutput",
            data_sources=["postgresql:communication_messages", "postgresql:agentic_approvals"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetMessageDraftStatusInput,
        output_model=MessageDraftPreviewOutput,
        handler=_handle_get_message_draft_status,
    ),
]


def get_communications_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(COMMUNICATIONS_PG_TOOLS, ctx_provider=ctx_provider)
