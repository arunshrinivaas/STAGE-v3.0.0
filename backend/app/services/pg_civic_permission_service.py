"""PostgreSQL + CivicAssist Autonomous Permission Management Service (Task 21D)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.pg_tools_base import verify_persisted_approval
from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.agents.civic_assist.tools import classify_venue, generate_permission_checklist
from app.repositories.agentic import AgenticRepository
from app.repositories.civic_authorities import CivicAuthoritiesRepository, CivicAuthorityRecord
from app.repositories.civic_cases import (
    CivicCaseActivityRecord,
    CivicCaseStatus,
    CivicCasesRepository,
    CivicPermissionCaseRecord,
)
from app.repositories.events import EventsRepository
from app.repositories.municipal_documents import MunicipalDocumentRecord, MunicipalDocumentsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord
from app.services.civic_submission_channels import (
    ManualSubmissionChannel,
    OfficialApiCallback,
    OfficialApiSubmissionChannel,
    OfficialEmailSubmissionChannel,
    SubmissionChannelRequest,
    SubmissionChannelResult,
    VerifiedPortalSubmissionChannel,
)
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import AutonomousCommsService, EmailProviderProtocol, classify_incoming_reply
from app.services.pg_scheduling_engine import AutonomousSchedulingService
from app.services.timezone_service import get_user_timezone, parse_local_date_time_to_utc, utc_to_local

logger = logging.getLogger("stage.civic_cases")


class CivicPermissionService:
    """Orchestrates grounded civic permission assessment, case lifecycle, and legal safeguards."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        email_provider: Optional[EmailProviderProtocol] = None,
    ) -> None:
        self.session = session
        self.cases_repo = CivicCasesRepository(session)
        self.authorities_repo = CivicAuthoritiesRepository(session)
        self.municipal_docs_repo = MunicipalDocumentsRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.events_repo = EventsRepository(session)
        self.venues_repo = StageVenuesRepository(session)
        self.agentic_repo = AgenticRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.outbox_repo = OutboxRepository(session)
        self.policy = PolicyEngineService(session)
        self.comms_svc = AutonomousCommsService(session, provider=email_provider)
        self.sched_svc = AutonomousSchedulingService(session)

    async def assess_event_permissions(
        self,
        *,
        current_user: UserRecord,
        event_id: Optional[str] = None,
        city: Optional[str] = None,
        venue_type: Optional[str] = None,
        expected_attendance: Optional[int] = None,
        event_date: Optional[str] = None,
        uses_amplified_sound: bool = True,
        title: Optional[str] = None,
        event_type: Optional[str] = None,
        event_model: Optional[str] = None,
        indoor_outdoor: Optional[str] = None,
        performance_category: Optional[str] = None,
        event_time: Optional[str] = None,
        duration_hours: Optional[float] = None,
        has_temporary_structures: bool = False,
        has_food_or_fundraising: bool = False,
    ) -> Dict[str, Any]:
        """Ground permission requirements in CivicAssist RAG and CivicAuthoritiesRepository without fabricating missing facts."""
        resolved_city = city
        resolved_venue_type = venue_type or "Acoustic Hall"
        resolved_attendance = expected_attendance
        resolved_date = event_date
        resolved_title = title or "STAGE Cultural Event"

        if event_id:
            ev = await self.events_repo.get_by_id(event_id)
            if ev is None:
                raise HTTPException(status_code=404, detail="Event not found.")
            if current_user.role != "admin" and ev.organiser_id and ev.organiser_id != current_user.id:
                raise HTTPException(status_code=403, detail="Forbidden: You do not own this event.")
            resolved_title = title or ev.title
            resolved_city = resolved_city or ev.city
            resolved_date = resolved_date or ev.date
            resolved_attendance = resolved_attendance or ev.total_capacity
            if ev.venue_id:
                ven = await self.venues_repo.get_by_id(ev.venue_id)
                if ven is not None and not venue_type:
                    resolved_venue_type = ven.venue_type or ven.name

        missing_info: List[str] = []
        if not resolved_city:
            missing_info.append("Event city/municipality is required to determine local civic jurisdiction.")
        if not resolved_date:
            missing_info.append("Target event date is missing; lead-time compliance cannot be verified.")
        if resolved_attendance is None:
            missing_info.append("Expected attendance count is missing; crowd-safety tier is unverified.")

        classification = classify_venue(venue_type=resolved_venue_type, is_public_space=None)
        resolved_jurisdiction = str(classification.get("jurisdiction") or resolved_city or "Municipal")

        # Look up persisted authority registry entry (never invent emails/URLs)
        matched_authority: Optional[CivicAuthorityRecord] = None
        if resolved_city or resolved_jurisdiction:
            matched_authority = await self.authorities_repo.find_best_for_jurisdiction(
                jurisdiction=resolved_city or resolved_jurisdiction,
            )

        extra_terms = " ".join(
            t for t in [
                event_type or "",
                indoor_outdoor or "",
                performance_category or "",
                "temporary structures" if has_temporary_structures else "",
                "food fundraising" if has_food_or_fundraising else "",
                "amplified sound" if uses_amplified_sound else "",
            ]
            if t
        )
        query = (
            f"{resolved_city or ''} {resolved_venue_type} {extra_terms} performance sound curfew "
            "municipal permission clearance"
        ).strip()
        rag = retrieve_civic_guidance_rag(
            query=query,
            city=resolved_city,
            max_evidence_items=3,
        )

        evidence_items = rag.get("retrieved_evidence") or []
        insufficient = bool(rag.get("insufficient_evidence", True)) or not evidence_items
        if resolved_city and evidence_items:
            city_lower = resolved_city.lower()
            city_matched = any(
                city_lower in str(ev.get("document_title", "")).lower()
                or city_lower in str(ev.get("excerpt", "")).lower()
                or city_lower in str(ev.get("jurisdiction", "")).lower()
                for ev in evidence_items
            )
            if not city_matched and "park" not in resolved_venue_type.lower() and "private" not in resolved_venue_type.lower():
                insufficient = True

        requirements: List[Dict[str, Any]] = []
        verified_authority: Optional[str] = (
            matched_authority.authority_name if matched_authority else None
        )
        verified_email: Optional[str] = (
            matched_authority.official_contact_json.get("email")
            if matched_authority and matched_authority.verification_status == "VERIFIED"
            else None
        )

        if matched_authority and matched_authority.verification_status != "VERIFIED":
            missing_info.append(
                f"Authority '{matched_authority.authority_name}' has verification_status='{matched_authority.verification_status}'; "
                "official contact details require verification."
            )

        if insufficient:
            missing_info.append(
                f"No verified civic guideline document in corpus covers '{resolved_city or 'unspecified city'}' "
                f"for '{resolved_venue_type}'. Official municipal contact and fee schedule remain unknown."
            )
            requirements.append(
                {
                    "name": "Local Municipal & Sound Permission Assessment",
                    "applicability_status": "unknown",
                    "supporting_document": None,
                    "source_excerpt": None,
                    "source_date_or_version": None,
                    "jurisdiction": resolved_city or "Unknown",
                    "confidence": 0.0,
                    "missing_information": list(missing_info),
                    "recommended_next_action": "Verify local municipal authority requirements and provide official contact channel.",
                }
            )
        else:
            for ev in evidence_items:
                auth = ev.get("issuing_authority")
                if auth and not verified_authority:
                    verified_authority = str(auth)
                score = float(ev.get("similarity_score") or 0.0)
                if matched_authority and matched_authority.verification_status != "VERIFIED":
                    status_val = "NEEDS_VERIFICATION"
                elif score >= 0.45:
                    status_val = "confirmed"
                else:
                    status_val = "potentially_applicable"
                requirements.append(
                    {
                        "name": str(ev.get("heading") or ev.get("document_title") or "Civic Clearance"),
                        "applicability_status": status_val,
                        "supporting_document": f"{ev.get('document_id')}: {ev.get('document_title')}",
                        "source_excerpt": str(ev.get("excerpt") or "")[:320],
                        "source_date_or_version": str(
                            ev.get("effective_date") or ev.get("version") or ev.get("document_date") or "corpus-indexed"
                        ),
                        "jurisdiction": str(ev.get("jurisdiction") or resolved_city or "Municipal"),
                        "confidence": round(score, 3),
                        "missing_information": list(missing_info),
                        "recommended_next_action": "Prepare required supporting documents and request organiser review before correspondence.",
                    }
                )

        if has_temporary_structures:
            requirements.append(
                {
                    "name": "Temporary Structure / Stage Safety Clearance",
                    "applicability_status": "NEEDS_VERIFICATION" if insufficient else "potentially_applicable",
                    "supporting_document": None,
                    "source_excerpt": "Temporary stages, tents, or rigging typically require structural stability / fire NOC.",
                    "source_date_or_version": None,
                    "jurisdiction": resolved_city or resolved_jurisdiction,
                    "confidence": 0.5,
                    "missing_information": ["Structural engineer certificate / temporary stage layout plan"],
                    "recommended_next_action": "Confirm local municipal/fire department requirements for temporary structures.",
                }
            )

        if has_food_or_fundraising:
            requirements.append(
                {
                    "name": "Food Stall / Fundraising Clearance",
                    "applicability_status": "NEEDS_VERIFICATION",
                    "supporting_document": None,
                    "source_excerpt": "Food distribution or public fundraising may require municipal health/charity clearance.",
                    "source_date_or_version": None,
                    "jurisdiction": resolved_city or resolved_jurisdiction,
                    "confidence": 0.4,
                    "missing_information": ["Food vendor hygiene details or fundraising permit confirmation"],
                    "recommended_next_action": "Verify whether FSSAI/municipal health or fundraising clearance applies.",
                }
            )

        checklist = generate_permission_checklist(
            venue_name=resolved_title,
            venue_type=resolved_venue_type,
            expected_audience=resolved_attendance or 100,
            uses_amplified_sound=uses_amplified_sound,
        )
        required_docs = [
            {
                "name": str(item.get("item") if isinstance(item, dict) else item),
                "status": "missing",
                "source_ref": None,
            }
            for item in (checklist.get("checklist") or [])[:5]
        ]

        return {
            "event_id": event_id,
            "title": resolved_title,
            "city": resolved_city,
            "jurisdiction": classification.get("jurisdiction"),
            "authority_id": matched_authority.id if matched_authority else None,
            "authority_name": verified_authority,
            "authority_email": verified_email,
            "official_portal_url": (
                (matched_authority.verified_application_url or matched_authority.official_website)
                if matched_authority and matched_authority.verification_status == "VERIFIED"
                else None
            ),
            "authority_verification_status": (
                matched_authority.verification_status if matched_authority else "NEEDS_VERIFICATION"
            ),
            "insufficient_evidence": insufficient,
            "retrieval_mode": rag.get("retrieval_mode"),
            "requirements": requirements,
            "required_documents": required_docs,
            "missing_information": missing_info,
            "assessment_inputs": {
                "venue_type": resolved_venue_type,
                "expected_attendance": resolved_attendance,
                "event_date": resolved_date,
                "event_time": event_time,
                "duration_hours": duration_hours,
                "uses_amplified_sound": uses_amplified_sound,
                "event_type": event_type,
                "event_model": event_model,
                "indoor_outdoor": indoor_outdoor,
                "performance_category": performance_category,
                "has_temporary_structures": has_temporary_structures,
                "has_food_or_fundraising": has_food_or_fundraising,
            },
            "legal_disclaimer": (
                "Assessment is grounded strictly in retrieved STAGE civic guidance. "
                "Preparation or enquiry drafts do not constitute official submission or approval."
            ),
        }

    async def create_case_from_assessment(
        self,
        *,
        current_user: UserRecord,
        event_id: Optional[str] = None,
        task_id: Optional[str] = None,
        city: Optional[str] = None,
        venue_type: Optional[str] = None,
        expected_attendance: Optional[int] = None,
        event_date: Optional[str] = None,
        authority_email: Optional[str] = None,
        title: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        uses_amplified_sound: bool = True,
        event_type: Optional[str] = None,
        event_model: Optional[str] = None,
        indoor_outdoor: Optional[str] = None,
        performance_category: Optional[str] = None,
        event_time: Optional[str] = None,
        duration_hours: Optional[float] = None,
        has_temporary_structures: bool = False,
        has_food_or_fundraising: bool = False,
        submission_channel: Optional[str] = None,
        deadlines: Optional[Dict[str, Any]] = None,
    ) -> CivicPermissionCaseRecord:
        if idempotency_key:
            existing = await self.cases_repo.get_by_idempotency(
                user_id=current_user.id, idempotency_key=idempotency_key
            )
            if existing is not None:
                return existing

        assessment = await self.assess_event_permissions(
            current_user=current_user,
            event_id=event_id,
            city=city,
            venue_type=venue_type,
            expected_attendance=expected_attendance,
            event_date=event_date,
            uses_amplified_sound=uses_amplified_sound,
            title=title,
            event_type=event_type,
            event_model=event_model,
            indoor_outdoor=indoor_outdoor,
            performance_category=performance_category,
            event_time=event_time,
            duration_hours=duration_hours,
            has_temporary_structures=has_temporary_structures,
            has_food_or_fundraising=has_food_or_fundraising,
        )
        effective_email = authority_email or assessment.get("authority_email")
        if not effective_email:
            assessment["missing_information"].append(
                "Verified civic authority email address is missing; provide one before preparing external correspondence."
            )

        case = await self.cases_repo.create_case(
            user_id=current_user.id,
            title=f"Civic Permissions: {assessment['title']}",
            event_id=event_id,
            task_id=task_id,
            city=assessment["city"],
            jurisdiction=assessment["jurisdiction"],
            authority_id=assessment.get("authority_id"),
            authority_name=assessment["authority_name"],
            authority_email=effective_email,
            submission_channel=submission_channel,
            requirements_json=assessment["requirements"],
            required_documents_json=assessment["required_documents"],
            missing_information_json=assessment["missing_information"],
            deadlines_json=deadlines or {},
            assessment_inputs_json=assessment.get("assessment_inputs") or {},
            status="DISCOVERED",
            idempotency_key=idempotency_key,
        )
        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=current_user.id,
            actor_id="civic_assist",
            event_type="case.discovered",
            new_status="DISCOVERED",
            message=f"Initialized civic permission case for '{assessment['title']}'.",
        )
        case = await self.cases_repo.transition_case(case_id=case.id, new_status="ASSESSING")
        target_status: CivicCaseStatus = (
            "INFORMATION_REQUIRED" if assessment["missing_information"] else "READY_FOR_REVIEW"
        )
        case = await self.cases_repo.transition_case(case_id=case.id, new_status=target_status)
        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=current_user.id,
            actor_id="civic_assist",
            event_type="case.assessed",
            previous_status="ASSESSING",
            new_status=target_status,
            message=(
                f"Assessed {len(assessment['requirements'])} requirement(s); "
                f"{len(assessment['missing_information'])} missing item(s)."
            ),
        )
        return case

    async def transition_case(
        self,
        *,
        case_id: str,
        new_status: CivicCaseStatus,
        current_user: UserRecord,
        note: Optional[str] = None,
        approval_evidence: Optional[Dict[str, Any]] = None,
    ) -> CivicPermissionCaseRecord:
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        # Phase 5 Legal Safeguards:
        if new_status == "APPROVED":
            if not approval_evidence or not approval_evidence.get("reference_id"):
                raise HTTPException(
                    status_code=400,
                    detail="Cannot mark civic case APPROVED without verifiable approval_evidence (reference_id required).",
                )
        if new_status == "SUBMITTED":
            dec = await self.policy.evaluate_action(
                user_id=case.user_id, action_category="application_submission"
            )
            if not dec.allowed:
                raise HTTPException(status_code=403, detail=dec.reason)
            appr_id = approval_evidence.get("approval_id") if approval_evidence else None
            if not appr_id:
                raise HTTPException(
                    status_code=409,
                    detail="Official civic submission requires explicit organiser approval (approval_id).",
                )
            async with self.session.begin_nested():
                await verify_persisted_approval(
                    self.session,
                    approval_id=str(appr_id),
                    authorized_user_ids=[case.user_id],
                    expected_tool_name="pg_submit_civic_permission_case",
                    expected_specialist_agent="civic_assist",
                    expected_action_categories=("application_submission", "civic_permission_submission"),
                    expected_resource_keys={"case_id": case.id},
                    consume=True,
                )
                try:
                    updated = await self.cases_repo.transition_case(
                        case_id=case_id,
                        new_status=new_status,
                        approval_evidence_json=approval_evidence,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            try:
                updated = await self.cases_repo.transition_case(
                    case_id=case_id,
                    new_status=new_status,
                    approval_evidence_json=approval_evidence,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        await self.cases_repo.append_activity(
            case_id=case_id,
            user_id=case.user_id,
            actor_id=current_user.id,
            event_type="case.status_changed",
            previous_status=case.status,
            new_status=new_status,
            message=note or f"Case transitioned {case.status} -> {new_status}.",
        )
        return updated

    async def prepare_authority_correspondence(
        self,
        *,
        case_id: str,
        current_user: UserRecord,
        recipient_email: Optional[str] = None,
    ) -> Dict[str, Any]:
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        target_email = recipient_email or case.authority_email
        draft = await self.comms_svc.prepare_draft(
            current_user=current_user,
            recipient_type="civic_authority",
            recipient_name=case.authority_name or f"{case.city or 'Municipal'} Civic Authority",
            recipient_email=target_email,
            subject=f"Permission Enquiry: {case.title} ({case.city or 'Municipal'})",
            body_text=(
                f"Dear {case.authority_name or 'Municipal Officer'},\n\n"
                f"We are preparing a cultural event ({case.title}) and kindly enquire about the applicable "
                "civic permissions, required documents, and submission timeline.\n\n"
                "Note: This is an enquiry draft pending organiser approval."
            ),
            task_id=case.task_id,
            event_id=case.event_id,
            action_category="civic_authority_correspondence",
            idempotency_key=f"civic_case_draft:{case.id}",
        )
        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=case.user_id,
            actor_id="communications",
            event_type="case.correspondence_drafted",
            message=f"Prepared civic enquiry draft '{draft.id}' (status={draft.status}).",
            metadata_json={"message_id": draft.id},
        )
        return {"case_id": case.id, "message": draft}

    async def associate_authority_reply(
        self,
        *,
        case_id: str,
        thread_id: str,
        sender_email: str,
        subject: str,
        body_text: str,
        current_user: UserRecord,
        provider_message_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        inbound = await self.comms_svc.process_incoming_reply(
            thread_id=thread_id,
            sender_email=sender_email,
            subject=subject,
            body_text=body_text,
            provider_message_id=provider_message_id,
            current_user=current_user,
        )
        intel = classify_incoming_reply(body_text)
        # Never auto-approve from an email alone; move to UNDER_REVIEW or CLARIFICATION_REQUIRED or REJECTED
        next_status: Optional[CivicCaseStatus] = None
        if case.status in ("SUBMITTED", "UNDER_REVIEW"):
            if intel["classification"] == "REJECTED":
                next_status = "REJECTED"
            elif intel["classification"] == "REQUEST_FOR_INFO":
                next_status = "CLARIFICATION_REQUIRED"
            elif case.status == "SUBMITTED":
                next_status = "UNDER_REVIEW"

        if next_status and next_status != case.status:
            case = await self.cases_repo.transition_case(case_id=case.id, new_status=next_status)

        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=case.user_id,
            actor_id="civic_assist",
            event_type="case.authority_reply_processed",
            new_status=case.status,
            message=f"Processed authority reply ({intel['classification']}): {intel['summary']}",
            metadata_json={"message_id": inbound.id, "classification": intel["classification"]},
        )
        return {"case": case, "reply": inbound, "classification": intel}

    async def prepare_application_document(
        self,
        *,
        case_id: str,
        current_user: UserRecord,
        document_title: Optional[str] = None,
        application_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Prepare a grounded civic permission application draft via MunicipalDocumentsRepository.

        Never fabricates signatures, licence numbers, or official approvals.
        """
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        merged_data = dict(case.application_data_json or {})
        if application_data:
            merged_data.update(application_data)

        missing_fields = list(case.missing_information_json or [])
        if not merged_data.get("organiser_contact_name"):
            missing_fields.append("Organiser authorized signatory name (organiser_contact_name)")
        if not merged_data.get("venue_address"):
            missing_fields.append("Exact venue address (venue_address)")
        # Deduplicate while preserving order
        missing_fields = list(dict.fromkeys(missing_fields))

        rag_sources = [
            {
                "name": req.get("name"),
                "supporting_document": req.get("supporting_document"),
                "source_date_or_version": req.get("source_date_or_version"),
                "applicability_status": req.get("applicability_status"),
            }
            for req in (case.requirements_json or [])
        ]

        doc_title = document_title or f"Application Draft — {case.title}"
        req_lines = "\n".join(
            f"- {r.get('name')} [{r.get('applicability_status')}] (Source: {r.get('supporting_document') or 'Unverified'})"
            for r in (case.requirements_json or [])
        ) or "- No verified requirements on record"
        missing_lines = "\n".join(f"- [MISSING] {m}" for m in missing_fields) or "- None"

        rendered_text = (
            f"# {doc_title}\n"
            f"Case ID: {case.id}\n"
            f"Jurisdiction: {case.jurisdiction or case.city or 'Unspecified'}\n"
            f"Authority: {case.authority_name or 'Unverified Authority'}\n"
            f"Organiser Signatory: {merged_data.get('organiser_contact_name') or '[SIGNATURE / NAME REQUIRED]'}\n"
            f"Venue Address: {merged_data.get('venue_address') or '[VENUE ADDRESS REQUIRED]'}\n\n"
            f"## Applicable Requirements\n{req_lines}\n\n"
            f"## Missing Information / Pre-Submission Placeholders\n{missing_lines}\n\n"
            f"---\n"
            f"Notice: Draft generated by STAGE for organiser review. Does NOT constitute official filing or approval.\n"
        )

        validation_report = {
            "ready_for_submission": len(missing_fields) == 0,
            "missing_fields": missing_fields,
            "placeholders_present": any("[" in line for line in rendered_text.splitlines()),
            "fabricated_signatures_or_licences": False,
        }

        doc: MunicipalDocumentRecord = await self.municipal_docs_repo.create_document(
            organiser_id=case.user_id,
            event_id=case.event_id,
            title=doc_title,
            structured_data_json={
                "case_id": case.id,
                "permission_type": case.permission_type,
                "authority_name": case.authority_name,
                "authority_email": case.authority_email,
                "application_data": merged_data,
            },
            rendered_text=rendered_text,
            validation_report_json=validation_report,
            rag_sources_json=rag_sources,
            status="Draft",
            generation_mode="deterministic_template",
            status_history_json=[
                {
                    "status": "Draft",
                    "actor_id": current_user.id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "note": f"Prepared from civic case {case.id}",
                }
            ],
        )

        doc_ids = list(case.document_ids_json or [])
        if doc.id not in doc_ids:
            doc_ids.append(doc.id)

        updated_case = await self.cases_repo.update_case_data(
            case_id=case.id,
            application_data_json=merged_data,
            document_ids_json=doc_ids,
            last_status_note=f"Prepared application document {doc.id}.",
        )
        if updated_case.status in ("DISCOVERED", "ASSESSING", "INFORMATION_REQUIRED", "NEEDS_INFORMATION", "NEEDS_VERIFICATION", "READY_FOR_REVIEW"):
            try:
                updated_case = await self.cases_repo.transition_case(
                    case_id=case.id,
                    new_status="PREPARED",
                    last_status_note=f"Application draft {doc.id} prepared.",
                )
            except ValueError:
                pass

        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=case.user_id,
            actor_id=current_user.id,
            event_type="case.document_prepared",
            new_status=updated_case.status,
            message=f"Prepared application document '{doc.title}' ({doc.id}).",
            metadata_json={"document_id": doc.id, "ready_for_submission": validation_report["ready_for_submission"]},
        )
        return {"case": updated_case, "document": doc, "validation_report": validation_report}

    async def list_case_documents(
        self,
        *,
        case_id: str,
        current_user: UserRecord,
    ) -> List[MunicipalDocumentRecord]:
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        docs: List[MunicipalDocumentRecord] = []
        for did in (case.document_ids_json or []):
            doc = await self.municipal_docs_repo.get_by_id(did)
            if doc is not None:
                docs.append(doc)
        return docs

    async def submit_permission_case(
        self,
        *,
        case_id: str,
        current_user: UserRecord,
        channel: str = "manual",
        approval_id: Optional[str] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        portal_flags: Optional[Dict[str, Any]] = None,
        dispatch_immediately: bool = False,
        idempotency_key: Optional[str] = None,
        api_callback: Optional[OfficialApiCallback] = None,
    ) -> Dict[str, Any]:
        """Submit or prepare official submission for a civic permission case using channel abstractions."""
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        dec = await self.policy.evaluate_action(
            user_id=case.user_id, action_category="application_submission"
        )
        if not dec.allowed:
            raise HTTPException(status_code=403, detail=dec.reason)
        if not approval_id:
            raise HTTPException(
                status_code=409,
                detail="Official civic submission requires explicit organiser approval (approval_id).",
            )
        await verify_persisted_approval(
            self.session,
            approval_id=approval_id,
            authorized_user_ids=[case.user_id],
            expected_tool_name="pg_submit_civic_permission_case",
            expected_specialist_agent="civic_assist",
            expected_action_categories=("application_submission", "civic_permission_submission"),
            expected_resource_keys={"case_id": case.id},
            consume=False,
        )

        authority: Optional[CivicAuthorityRecord] = None
        if case.authority_id:
            authority = await self.authorities_repo.get_by_id(case.authority_id)
        elif case.city or case.jurisdiction:
            authority = await self.authorities_repo.find_best_for_jurisdiction(
                jurisdiction=case.city or case.jurisdiction,
            )

        req = SubmissionChannelRequest(
            case=case,
            authority=authority,
            subject=subject,
            body=body,
            attachment_document_ids=list(case.document_ids_json or []),
            portal_flags=portal_flags or {},
            idempotency_key=idempotency_key,
            dispatch_immediately=dispatch_immediately,
        )

        norm_channel = channel.strip().lower()
        if norm_channel == "official_email":
            provider = OfficialEmailSubmissionChannel(self.comms_svc)
        elif norm_channel == "verified_portal":
            provider = VerifiedPortalSubmissionChannel()
        elif norm_channel == "official_api":
            provider = OfficialApiSubmissionChannel(api_callback=api_callback)
        else:
            provider = ManualSubmissionChannel()

        result: SubmissionChannelResult = await provider.submit(req)

        if result.outcome_status != "MANUAL_ACTION_REQUIRED":
            async with self.session.begin_nested():
                await verify_persisted_approval(
                    self.session,
                    approval_id=approval_id,
                    authorized_user_ids=[case.user_id],
                    expected_tool_name="pg_submit_civic_permission_case",
                    expected_specialist_agent="civic_assist",
                    expected_action_categories=("application_submission", "civic_permission_submission"),
                    expected_resource_keys={"case_id": case.id},
                    consume=True,
                )

        corr_refs = list(case.correspondence_refs_json or [])
        if result.comms_message_id:
            corr_refs.append(
                {
                    "type": "submission_email",
                    "comms_message_id": result.comms_message_id,
                    "channel": result.channel,
                    "recorded_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            await self.cases_repo.update_case_data(
                case_id=case.id,
                correspondence_refs_json=corr_refs,
            )

        updated_case = await self.cases_repo.transition_case(
            case_id=case.id,
            new_status=result.outcome_status,
            approval_evidence_json={"approval_id": approval_id, **result.evidence} if approval_id else result.evidence,
            last_status_note=result.note,
            submission_channel=result.channel,
            submission_reference=result.submission_reference,
        )
        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=case.user_id,
            actor_id=current_user.id,
            event_type="case.submission_attempted",
            previous_status=case.status,
            new_status=updated_case.status,
            message=result.note,
            metadata_json={
                "channel": result.channel,
                "outcome_status": result.outcome_status,
                "submission_reference": result.submission_reference,
                "manual_action_reason": result.manual_action_reason,
            },
        )
        return {"case": updated_case, "submission_result": result.model_dump()}

    async def schedule_case_followup_reminder(
        self,
        *,
        case_id: str,
        current_user: UserRecord,
        title: str,
        target_date: str,
        target_time: str = "09:00",
        advance_hours: int = 24,
    ) -> Dict[str, Any]:
        """Schedule a deadline/follow-up reminder using Task 26.4 user timezone conversion."""
        case = await self.cases_repo.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Civic permission case not found.")
        if current_user.role != "admin" and case.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic permission case.")

        user_tz = await get_user_timezone(self.session, current_user.id)
        utc_dt = parse_local_date_time_to_utc(target_date, target_time, user_tz)
        local_dt = utc_to_local(utc_dt, user_tz)

        reminder = await self.reminders_repo.create_reminder(
            reminder_id=f"rem-{uuid.uuid4().hex[:12]}",
            user_id=case.user_id,
            title=f"[{case.permission_type}] {title}",
            category="civic_deadline",
            target_date=target_date,
            target_time=target_time,
            target_timestamp=utc_dt.isoformat(),
            venue=case.authority_name or case.jurisdiction or case.city or "",
            status="pending",
            advance_hours=advance_hours,
        )

        deadlines = dict(case.deadlines_json or {})
        items = list(deadlines.get("reminders") or [])
        items.append(
            {
                "reminder_id": reminder.id,
                "title": title,
                "local_date": target_date,
                "local_time": target_time,
                "timezone": user_tz,
                "utc_iso": utc_dt.isoformat(),
                "local_iso": local_dt.isoformat(),
            }
        )
        deadlines["reminders"] = items
        updated_case = await self.cases_repo.update_case_data(
            case_id=case.id,
            deadlines_json=deadlines,
            last_status_note=f"Scheduled follow-up reminder for {target_date} {target_time} ({user_tz}).",
        )
        await self.cases_repo.append_activity(
            case_id=case.id,
            user_id=case.user_id,
            actor_id=current_user.id,
            event_type="case.reminder_scheduled",
            new_status=updated_case.status,
            message=f"Scheduled reminder '{title}' at {target_date} {target_time} {user_tz}.",
            metadata_json={"reminder_id": reminder.id, "utc_iso": utc_dt.isoformat(), "timezone": user_tz},
        )
        return {
            "case": updated_case,
            "reminder_id": reminder.id,
            "timezone": user_tz,
            "utc_iso": utc_dt.isoformat(),
            "local_iso": local_dt.isoformat(),
        }
