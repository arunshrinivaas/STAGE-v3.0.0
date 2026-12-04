"""PostgreSQL + CivicAssist Autonomous Permission Management Service (Task 21D)."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.agents.civic_assist.tools import classify_venue, generate_permission_checklist
from app.repositories.agentic import AgenticRepository
from app.repositories.civic_cases import (
    CivicCaseActivityRecord,
    CivicCaseStatus,
    CivicCasesRepository,
    CivicPermissionCaseRecord,
)
from app.repositories.events import EventsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.stage_venues import StageVenuesRepository
from app.repositories.users import UserRecord
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_comms_engine import AutonomousCommsService, EmailProviderProtocol, classify_incoming_reply
from app.services.pg_scheduling_engine import AutonomousSchedulingService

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
    ) -> Dict[str, Any]:
        """Ground permission requirements in CivicAssist RAG without fabricating missing facts."""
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
        query = (
            f"{resolved_city or ''} {resolved_venue_type} performance sound curfew "
            "municipal permission clearance"
        ).strip()
        rag = retrieve_civic_guidance_rag(
            query=query,
            city=resolved_city,
            max_evidence_items=3,
        )

        evidence_items = rag.get("retrieved_evidence") or []
        insufficient = bool(rag.get("insufficient_evidence", True)) or not evidence_items
        # Also mark insufficient if city was provided but zero evidence matches that city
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
        verified_authority: Optional[str] = None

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
                status_val = "confirmed" if score >= 0.45 else "potentially_applicable"
                requirements.append(
                    {
                        "name": str(ev.get("heading") or ev.get("document_title") or "Civic Clearance"),
                        "applicability_status": status_val,
                        "supporting_document": f"{ev.get('document_id')}: {ev.get('document_title')}",
                        "source_excerpt": str(ev.get("excerpt") or "")[:320],
                        "jurisdiction": str(ev.get("jurisdiction") or resolved_city or "Municipal"),
                        "confidence": round(score, 3),
                        "missing_information": list(missing_info),
                        "recommended_next_action": "Prepare required supporting documents and request organiser review before correspondence.",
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
            "authority_name": verified_authority,
            "authority_email": None,  # Never invented
            "insufficient_evidence": insufficient,
            "retrieval_mode": rag.get("retrieval_mode"),
            "requirements": requirements,
            "required_documents": required_docs,
            "missing_information": missing_info,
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
            title=title,
        )
        if not authority_email:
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
            authority_name=assessment["authority_name"],
            authority_email=authority_email,
            requirements_json=assessment["requirements"],
            required_documents_json=assessment["required_documents"],
            missing_information_json=assessment["missing_information"],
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
            if dec.requires_approval and not (approval_evidence and approval_evidence.get("approval_id")):
                raise HTTPException(
                    status_code=409,
                    detail="Official civic submission requires explicit organiser approval (approval_id).",
                )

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
