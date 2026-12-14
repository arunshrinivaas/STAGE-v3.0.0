"""Official submission channel abstractions for civic permission cases (Task 27.1).

Supports:
- ManualSubmissionChannel: prepares package for organiser manual filing.
- OfficialEmailSubmissionChannel: routes through STAGE AutonomousCommsService / Gmail OAuth.
- VerifiedPortalSubmissionChannel: halts safely at MANUAL_ACTION_REQUIRED for CAPTCHA/OTP/payment/signature.
- OfficialApiSubmissionChannel: fails closed unless a verified official API provider is configured.

Never fabricates submission references, delivery confirmations, or authority approvals.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from app.repositories.civic_authorities import CivicAuthorityRecord
from app.repositories.civic_cases import CivicPermissionCaseRecord
from app.services.pg_comms_engine import AutonomousCommsService


SubmissionOutcomeStatus = Literal[
    "SUBMITTED",
    "SUBMISSION_PENDING",
    "MANUAL_ACTION_REQUIRED",
]


class SubmissionChannelRequest(BaseModel):
    case: CivicPermissionCaseRecord
    authority: CivicAuthorityRecord | None = None
    subject: str | None = None
    body: str | None = None
    attachment_document_ids: list[str] = Field(default_factory=list)
    portal_flags: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None
    dispatch_immediately: bool = False


class SubmissionChannelResult(BaseModel):
    channel: str
    outcome_status: SubmissionOutcomeStatus
    submission_reference: str | None = None
    comms_message_id: str | None = None
    manual_action_reason: str | None = None
    note: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class SubmissionChannelProvider(ABC):
    channel_name: str

    @abstractmethod
    async def submit(self, request: SubmissionChannelRequest) -> SubmissionChannelResult:
        """Execute or prepare submission via this channel without fabricating outcomes."""


class ManualSubmissionChannel(SubmissionChannelProvider):
    channel_name = "manual"

    async def submit(self, request: SubmissionChannelRequest) -> SubmissionChannelResult:
        portal_url = (
            (request.authority.verified_application_url or request.authority.official_website)
            if request.authority
            else None
        )
        office_addr = (
            request.authority.official_contact_json.get("address")
            if request.authority and request.authority.official_contact_json
            else None
        )
        target_hint = portal_url or office_addr or request.case.authority_name or "relevant civic authority"
        return SubmissionChannelResult(
            channel=self.channel_name,
            outcome_status="MANUAL_ACTION_REQUIRED",
            manual_action_reason="manual_filing_required",
            note=(
                f"Application package is prepared for manual submission to {target_hint}. "
                "STAGE does not mark the case SUBMITTED until you file it and record the receipt/reference."
            ),
            evidence={
                "portal_url": portal_url,
                "office_address": office_addr,
                "document_ids": request.attachment_document_ids,
            },
        )


class OfficialEmailSubmissionChannel(SubmissionChannelProvider):
    channel_name = "official_email"

    def __init__(self, comms_service: AutonomousCommsService) -> None:
        self._comms = comms_service

    async def submit(self, request: SubmissionChannelRequest) -> SubmissionChannelResult:
        case = request.case
        recipient = (
            (request.authority.official_contact_json.get("email") if request.authority else None)
            or case.authority_email
        )
        if not recipient or "@" not in recipient:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                manual_action_reason="missing_verified_authority_email",
                note=(
                    "No verified official authority email is on record for this case. "
                    "Verify the authority email or submit manually."
                ),
            )

        if request.authority is not None and request.authority.verification_status != "VERIFIED":
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                manual_action_reason="authority_contact_needs_verification",
                note=(
                    f"Authority contact '{recipient}' has verification_status='{request.authority.verification_status}'. "
                    "Verify official authority contact before sending."
                ),
            )

        subject = request.subject or f"Civic Permission Application — {case.title} ({case.permission_type})"
        body = request.body or (
            f"Dear {case.authority_name or 'Authority Officer'},\n\n"
            f"Please find attached the civic permission application details for '{case.title}' "
            f"in {case.jurisdiction or case.city or 'your jurisdiction'}.\n\n"
            f"Case Reference: {case.id}\n"
            f"Permission Type: {case.permission_type}\n"
        )

        msg = await self._comms.prepare_outbox_message(
            user_id=case.user_id,
            channel="gmail",
            recipient_email=recipient,
            subject=subject,
            body_text=body,
            event_id=case.event_id,
            task_id=case.task_id,
            idempotency_key=request.idempotency_key or f"civic-submit:{case.id}",
            metadata={
                "civic_case_id": case.id,
                "permission_type": case.permission_type,
                "attachment_document_ids": request.attachment_document_ids,
            },
        )

        if not request.dispatch_immediately:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMISSION_PENDING",
                comms_message_id=msg.id,
                note=(
                    f"Submission email drafted in outbox ({msg.id}) for {recipient}. "
                    "Awaiting Gmail dispatch confirmation."
                ),
                evidence={"comms_message_id": msg.id, "recipient": recipient, "comms_status": msg.status},
            )

        try:
            dispatched = await self._comms.dispatch_message(
                user_id=case.user_id,
                message_id=msg.id,
            )
        except Exception as exc:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                comms_message_id=msg.id,
                manual_action_reason="gmail_dispatch_blocked",
                note=f"Gmail dispatch could not complete automatically ({exc}). Complete or reconnect Gmail OAuth.",
                evidence={"comms_message_id": msg.id, "recipient": recipient, "error": str(exc)},
            )

        if dispatched.status == "SENT":
            ref = dispatched.provider_message_id or dispatched.id
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMITTED",
                submission_reference=ref,
                comms_message_id=dispatched.id,
                note=f"Submitted to {recipient} via connected Gmail (ref: {ref}).",
                evidence={
                    "comms_message_id": dispatched.id,
                    "provider_message_id": dispatched.provider_message_id,
                    "recipient": recipient,
                },
            )

        if dispatched.status == "UNKNOWN_OUTCOME":
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMISSION_PENDING",
                comms_message_id=dispatched.id,
                note=(
                    "Email dispatch outcome is uncertain (UNKNOWN_OUTCOME). "
                    "STAGE will not mark the case SUBMITTED until delivery is verified."
                ),
                evidence={"comms_message_id": dispatched.id, "comms_status": dispatched.status},
            )

        return SubmissionChannelResult(
            channel=self.channel_name,
            outcome_status="MANUAL_ACTION_REQUIRED",
            comms_message_id=dispatched.id,
            manual_action_reason=f"comms_status_{dispatched.status.lower()}",
            note=f"Email message is in state '{dispatched.status}' and requires organiser action.",
            evidence={"comms_message_id": dispatched.id, "comms_status": dispatched.status},
        )


class VerifiedPortalSubmissionChannel(SubmissionChannelProvider):
    channel_name = "verified_portal"

    async def submit(self, request: SubmissionChannelRequest) -> SubmissionChannelResult:
        portal_url = (
            (request.authority.verified_application_url or request.authority.official_website)
            if request.authority
            else None
        )
        if not portal_url or (request.authority and request.authority.verification_status != "VERIFIED"):
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                manual_action_reason="unverified_or_missing_portal_url",
                note=(
                    "Official portal URL is missing or unverified. "
                    "STAGE will not guess portal URLs or submit automatically."
                ),
            )

        flags = request.portal_flags or {}
        blocking_gates = [
            gate
            for gate in ("requires_captcha", "requires_otp", "requires_payment", "requires_signature", "requires_login")
            if flags.get(gate)
        ]
        # Fail-closed default: external government portals require human interactive session unless explicitly automated
        if blocking_gates or not flags.get("automated_portal_supported"):
            reason = ",".join(blocking_gates) if blocking_gates else "interactive_portal_steps_required"
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                manual_action_reason=reason,
                note=(
                    f"Portal submission at {portal_url} requires manual human intervention "
                    f"({reason}). Complete the portal steps and record the receipt reference."
                ),
                evidence={"portal_url": portal_url, "blocking_gates": blocking_gates},
            )

        return SubmissionChannelResult(
            channel=self.channel_name,
            outcome_status="MANUAL_ACTION_REQUIRED",
            manual_action_reason="portal_automation_not_configured",
            note=f"No automated portal adapter is configured for {portal_url}; submit manually.",
            evidence={"portal_url": portal_url},
        )


OfficialApiCallback = Callable[[SubmissionChannelRequest], Awaitable[dict[str, Any]]]


class OfficialApiSubmissionChannel(SubmissionChannelProvider):
    channel_name = "official_api"

    def __init__(self, api_callback: OfficialApiCallback | None = None) -> None:
        self._api_callback = api_callback

    async def submit(self, request: SubmissionChannelRequest) -> SubmissionChannelResult:
        if self._api_callback is None:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="MANUAL_ACTION_REQUIRED",
                manual_action_reason="official_api_not_configured",
                note=(
                    "No official municipal submission API integration is configured for this jurisdiction. "
                    "Use official_email or manual submission."
                ),
            )

        try:
            resp = await self._api_callback(request)
        except Exception as exc:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMISSION_PENDING",
                manual_action_reason="official_api_uncertain_error",
                note=f"Official API call returned an uncertain error ({exc}); status set to SUBMISSION_PENDING.",
                evidence={"error": str(exc)},
            )

        status = str(resp.get("status") or "").upper()
        ref = resp.get("submission_reference")
        if status == "SUBMITTED" and ref:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMITTED",
                submission_reference=str(ref),
                note=f"Submitted via official API (reference: {ref}).",
                evidence=resp,
            )
        if status in {"UNKNOWN_OUTCOME", "PENDING", "SUBMISSION_PENDING"}:
            return SubmissionChannelResult(
                channel=self.channel_name,
                outcome_status="SUBMISSION_PENDING",
                submission_reference=str(ref) if ref else None,
                note="Official API returned pending/uncertain outcome; awaiting confirmation.",
                evidence=resp,
            )
        return SubmissionChannelResult(
            channel=self.channel_name,
            outcome_status="MANUAL_ACTION_REQUIRED",
            manual_action_reason=str(resp.get("reason") or "official_api_rejected"),
            note=str(resp.get("note") or "Official API submission did not complete; manual follow-up required."),
            evidence=resp,
        )
