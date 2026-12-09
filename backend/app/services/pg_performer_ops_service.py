"""PostgreSQL Autonomous Performer Operations Service (Task 27.3).

Coordinates performer career profiles, portfolio asset ownership, deterministic
opportunity discovery & monitoring, Model 2 application lifecycle integration,
calendar commitments & travel/timezone coordination, communications follow-ups,
and deterministic Model 1/2/3 earnings & settlement tracking.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.pg_tools_base import verify_persisted_approval
from app.repositories.events import EventsRepository
from app.repositories.financial_settlements import FinancialSettlementsRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.performer_operations import (
    CommitmentType,
    PerformerApplicationWorkflowRecord,
    PerformerCalendarCommitmentRecord,
    PerformerCalendarConflictError,
    PerformerOperationsProfileRecord,
    PerformerOperationsRepository,
    PerformerOpportunityMatchRecord,
    PerformerPortfolioAssetRecord,
)
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.talent_applications import TalentApplicationsRepository
from app.repositories.user_reminders import UserRemindersRepository
from app.repositories.users import UserRecord, UserRepository
from app.schemas.request import TalentApplicationCreate
from app.services.pg_comms_engine import AutonomousCommsService, EmailProviderProtocol
from app.services.pg_talent import PostgresTalentService
from app.services.timezone_service import get_user_timezone, parse_local_date_time_to_utc, utc_to_local


class PerformerOperationsService:
    """Orchestrates autonomous performer operations within explicit performer boundaries."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        email_provider: Optional[EmailProviderProtocol] = None,
    ) -> None:
        self.session = session
        self.ops_repo = PerformerOperationsRepository(session)
        self.profiles_repo = PerformerProfilesRepository(session)
        self.events_repo = EventsRepository(session)
        self.talent_apps_repo = TalentApplicationsRepository(session)
        self.talent_svc = PostgresTalentService(session)
        self.settlements_repo = FinancialSettlementsRepository(session)
        self.reminders_repo = UserRemindersRepository(session)
        self.notifications_repo = NotificationRepository(session)
        self.users_repo = UserRepository(session)
        self.comms_svc = AutonomousCommsService(session, provider=email_provider)

    # --- 1. Career Profile ---
    async def get_profile(self, *, current_user: UserRecord) -> Dict[str, Any]:
        ops_profile = await self.ops_repo.get_profile(current_user.id)
        base_profile = await self.profiles_repo.get_by_user_id(current_user.id)
        return {
            "user_id": current_user.id,
            "base_profile": base_profile,
            "operations_profile": ops_profile,
        }

    async def upsert_profile(
        self,
        *,
        current_user: UserRecord,
        fields: Dict[str, Any],
    ) -> PerformerOperationsProfileRecord:
        base_profile = await self.profiles_repo.get_by_user_id(current_user.id)
        if base_profile and not fields.get("performer_profile_id"):
            fields["performer_profile_id"] = base_profile.id
        return await self.ops_repo.upsert_profile(user_id=current_user.id, fields=fields)

    # --- 2. Portfolio & Document Management ---
    async def add_portfolio_asset(
        self,
        *,
        current_user: UserRecord,
        asset_type: str,
        title: str,
        description: Optional[str] = None,
        url_or_ref: Optional[str] = None,
        tags: Optional[List[str]] = None,
        is_private: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PerformerPortfolioAssetRecord:
        return await self.ops_repo.create_asset(
            user_id=current_user.id,
            asset_type=asset_type,
            title=title,
            description=description,
            url_or_ref=url_or_ref,
            tags=tags,
            is_private=is_private,
            metadata=metadata,
        )

    async def get_portfolio_asset(
        self,
        *,
        asset_id: str,
        current_user: UserRecord,
    ) -> PerformerPortfolioAssetRecord:
        asset = await self.ops_repo.get_asset(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Portfolio asset not found.")
        if current_user.role != "admin" and asset.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this portfolio asset.")
        return asset

    async def list_portfolio_assets(self, *, current_user: UserRecord) -> List[PerformerPortfolioAssetRecord]:
        return await self.ops_repo.list_assets(current_user.id)

    # --- 3. Deterministic Opportunity Discovery & Monitoring ---
    async def discover_opportunities(
        self,
        *,
        current_user: UserRecord,
        notify_new: bool = False,
    ) -> Dict[str, Any]:
        profile = await self.ops_repo.get_profile(current_user.id)
        base_profile = await self.profiles_repo.get_by_user_id(current_user.id)
        commitments = await self.ops_repo.list_commitments(current_user.id, active_only=True)

        genres = {g.lower() for g in (profile.genres_json if profile else [])}
        categories = {c.lower() for c in (profile.categories_json if profile else [])}
        if base_profile:
            genres.add(base_profile.art_form.lower())
            if base_profile.sub_genre:
                genres.add(base_profile.sub_genre.lower())
        pref_city = (profile.city or "").lower() if profile else ""

        res = await self.session.execute(
            text(
                """
                SELECT id, title, art_form, sub_genre, date, time, date_time_iso,
                       venue_name, city, event_model, ticketing_type, status, total_seats, available_seats
                FROM events
                WHERE status IN ('scheduled', 'published')
                ORDER BY date ASC, created_at DESC
                LIMIT 50
                """
            )
        )
        events = [dict(r) for r in res.mappings().all()]

        results: List[Dict[str, Any]] = []
        new_count = 0

        for ev in events:
            score = 0.0
            factors: List[str] = []
            missing: List[str] = []
            conflicts: List[str] = []

            ev_art = str(ev.get("art_form") or "").lower()
            ev_sub = str(ev.get("sub_genre") or "").lower()
            ev_city = str(ev.get("city") or "").lower()
            ev_date = str(ev.get("date") or "")

            if not genres and not categories:
                missing.append("Performer genres/categories are not configured in profile.")
            elif any(g in ev_art or g in ev_sub or ev_art in g for g in (genres | categories) if g):
                score += 0.40
                factors.append(f"Art form/genre matches ({ev.get('art_form')} / {ev.get('sub_genre')}).")
            else:
                missing.append(f"Event art form '{ev.get('art_form')}' outside configured genres.")

            if pref_city and ev_city == pref_city:
                score += 0.25
                factors.append(f"Location matches city '{ev.get('city')}'.")
            elif pref_city:
                missing.append(f"Location in {ev.get('city')} (performer city: {profile.city if profile else ''}).")
            else:
                score += 0.15

            if ev.get("event_model") == "model_2_open_talent":
                score += 0.20
                factors.append("Model 2 Open-Talent opportunity.")
            else:
                score += 0.10

            # Availability check against active calendar commitments
            has_conflict = False
            for c in commitments:
                if c.start_utc.date().isoformat() == ev_date:
                    has_conflict = True
                    conflicts.append(f"Calendar conflict on {ev_date} with '{c.title}'.")
            if not has_conflict:
                score += 0.15
                factors.append("No active calendar conflicts on event date.")

            eligible = len(conflicts) == 0 and score >= 0.40
            action = (
                "prepare_application"
                if eligible
                else ("resolve_conflict_or_missing_info" if conflicts else "review_low_match")
            )

            match_rec, is_new = await self.ops_repo.upsert_match(
                user_id=current_user.id,
                event_id=ev["id"],
                match_score=round(min(score, 1.0), 3),
                eligible=eligible,
                matching_factors=factors,
                missing_requirements=missing,
                conflicts=conflicts,
                recommended_action=action,
            )
            if is_new:
                new_count += 1
                if notify_new and (profile is None or profile.monitoring_enabled) and eligible:
                    await self.notifications_repo.create_notification(
                        role="performer",
                        title=f"New Opportunity Match: {ev['title']}",
                        message=f"Match score {match_rec.match_score:.2f} in {ev['city']} on {ev_date}.",
                        notif_type="opportunity_match",
                        recipient_id=current_user.id,
                        source_entity_id=ev["id"],
                    )
                    await self.ops_repo.mark_match_notified(match_rec.id)

            results.append(
                {
                    "match": match_rec,
                    "is_new": is_new,
                    "event_title": ev["title"],
                    "event_date": ev_date,
                    "city": ev["city"],
                    "event_model": ev["event_model"],
                }
            )

        return {
            "total_evaluated": len(results),
            "new_opportunities": new_count,
            "monitoring_enabled": profile.monitoring_enabled if profile else True,
            "matches": results,
        }

    # --- 4. Autonomous Application Management (Model 2 Integration) ---
    async def prepare_application_workflow(
        self,
        *,
        event_id: str,
        current_user: UserRecord,
        statement_override: Optional[str] = None,
        technical_requirements_override: Optional[str] = None,
    ) -> PerformerApplicationWorkflowRecord:
        existing = await self.ops_repo.get_workflow_by_event(current_user.id, event_id)
        if existing is not None:
            return existing

        ev = await self.events_repo.get_by_id(event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Opportunity/Event not found.")

        profile = await self.ops_repo.get_profile(current_user.id)
        base_profile = await self.profiles_repo.get_by_user_id(current_user.id)
        assets = await self.ops_repo.list_assets(current_user.id)
        commitments = await self.ops_repo.list_commitments(current_user.id, active_only=True)

        missing_info: List[str] = []
        if not profile and not base_profile:
            missing_info.append("Performer profile is not yet configured.")
        if not assets:
            missing_info.append("No portfolio assets or sample recordings attached.")

        conflicts = [
            f"Calendar conflict with '{c.title}' on {ev.date}"
            for c in commitments
            if c.start_utc.date().isoformat() == ev.date
        ]
        if conflicts:
            missing_info.extend(conflicts)

        # Recommend relevant portfolio assets
        selected_ids = [
            a.id
            for a in assets
            if not a.is_private
            and (
                not a.tags_json
                or any(t.lower() in (ev.art_form or "").lower() or t.lower() in (ev.sub_genre or "").lower() for t in a.tags_json)
            )
        ][:5]
        if not selected_ids and assets:
            selected_ids = [a.id for a in assets if not a.is_private][:3]

        verified_bio = (base_profile.bio if base_profile and base_profile.bio else None) or (
            profile.career_objectives if profile and profile.career_objectives else None
        )
        draft_statement = statement_override or (
            f"Application for '{ev.title}' ({ev.art_form}). "
            + (f"Verified Bio: {verified_bio}" if verified_bio else "[Artist statement required — do not fabricate credentials]")
        )
        draft_tech = technical_requirements_override or (
            profile.technical_rider if profile and profile.technical_rider else None
        )

        status = "NEEDS_INFORMATION" if missing_info else "DRAFT_PREPARED"
        return await self.ops_repo.create_or_get_workflow(
            user_id=current_user.id,
            event_id=event_id,
            status=status,  # type: ignore[arg-type]
            eligibility_report={
                "event_id": event_id,
                "event_model": ev.event_model,
                "conflicts": conflicts,
                "eligible": len(conflicts) == 0,
            },
            missing_information=missing_info,
            selected_asset_ids=selected_ids,
            draft_statement=draft_statement,
            draft_technical_requirements=draft_tech,
            last_status_note=f"Prepared application workflow ({status}).",
        )

    async def submit_application_workflow(
        self,
        *,
        workflow_id: str,
        current_user: UserRecord,
        approval_id: Optional[str] = None,
    ) -> PerformerApplicationWorkflowRecord:
        wf = await self.ops_repo.get_workflow(workflow_id)
        if wf is None:
            raise HTTPException(status_code=404, detail="Application workflow not found.")
        if current_user.role != "admin" and wf.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this application workflow.")

        if wf.status in ("SUBMITTED", "UNDER_REVIEW", "SHORTLISTED", "ACCEPTED"):
            return wf

        if not approval_id:
            await self.ops_repo.update_workflow(
                workflow_id=wf.id,
                status="AWAITING_APPROVAL",
                last_status_note="Awaiting explicit performer approval before submission.",
            )
            raise HTTPException(
                status_code=409,
                detail="Performer approval (approval_id) is required to submit this application.",
            )
        async with self.session.begin_nested():
            await verify_persisted_approval(
                self.session,
                approval_id=approval_id,
                authorized_user_ids=[wf.user_id],
                expected_tool_name="pg_submit_performer_application",
                expected_specialist_agent="performer_ops",
                expected_action_categories=("application_submission", "performer_application_submission"),
                expected_resource_keys={"workflow_id": wf.id},
                consume=True,
            )

            ev = await self.events_repo.get_by_id(wf.event_id)
            if ev is None:
                raise HTTPException(status_code=404, detail="Opportunity/Event not found.")

            base_profile = await self.profiles_repo.get_by_user_id(wf.user_id)
            art_form = (
                (base_profile.art_form if base_profile else None)
                or (profile.categories_json[0] if profile and profile.categories_json else None)
                or ev.art_form
                or "Music"
            )
            sample_url: Optional[str] = None
            if wf.selected_asset_ids_json:
                first_asset = await self.ops_repo.get_asset(wf.selected_asset_ids_json[0])
                if first_asset and first_asset.url_or_ref:
                    sample_url = first_asset.url_or_ref

            talent_app = await self.talent_svc.submit_application(
                event_id=wf.event_id,
                payload=TalentApplicationCreate(
                    artForm=art_form,
                    sampleWorkUrl=sample_url,
                    statement=wf.draft_statement,
                    technicalRequirements=wf.draft_technical_requirements,
                ),
                current_user=current_user,
            )

        # Note: Do NOT block performer's calendar on SUBMITTED; only ACCEPTED/CONFIRMED blocks calendar!
        return await self.ops_repo.update_workflow(
            workflow_id=wf.id,
            status="SUBMITTED",
            talent_application_id=talent_app.id,
            approval_id=approval_id,
            last_status_note=f"Submitted via STAGE Model 2 application workflow ({talent_app.id}).",
        )

    # --- 5. Application Follow-Up Communications ---
    async def prepare_followup_email(
        self,
        *,
        workflow_id: str,
        current_user: UserRecord,
        recipient_email: str,
        subject: Optional[str] = None,
        body_text: Optional[str] = None,
    ) -> Dict[str, Any]:
        wf = await self.ops_repo.get_workflow(workflow_id)
        if wf is None:
            raise HTTPException(status_code=404, detail="Application workflow not found.")
        if current_user.role != "admin" and wf.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="Forbidden: You do not own this application workflow.")
        if not recipient_email or "@" not in recipient_email:
            raise HTTPException(status_code=400, detail="A verified recipient_email is required.")

        draft = await self.comms_svc.prepare_draft(
            current_user=current_user,
            recipient_type="organiser",
            recipient_name="Event Organiser",
            recipient_email=recipient_email,
            subject=subject or f"Application Follow-up — Opportunity {wf.event_id}",
            body_text=body_text
            or (
                f"Hello,\n\nI am following up on my performer application "
                f"(ref: {wf.talent_application_id or wf.id}) for opportunity {wf.event_id}.\n\n"
                f"Thank you,\n{current_user.name}"
            ),
            event_id=wf.event_id,
            action_category="external_email_send",
            idempotency_key=f"perf-followup:{wf.id}:{recipient_email}",
        )
        msg_ids = list(wf.comms_message_ids_json or [])
        if draft.id not in msg_ids:
            msg_ids.append(draft.id)
        updated_wf = await self.ops_repo.update_workflow(
            workflow_id=wf.id,
            comms_message_ids=msg_ids,
            last_status_note=f"Prepared follow-up email draft ({draft.id}) — requires approval before send.",
        )
        return {"workflow": updated_wf, "message": draft}

    # --- 6. Calendar & Timezone Coordination ---
    async def schedule_commitment(
        self,
        *,
        current_user: UserRecord,
        commitment_type: CommitmentType,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        event_id: Optional[str] = None,
        application_workflow_id: Optional[str] = None,
        venue_name: Optional[str] = None,
        travel_minutes: Optional[int] = None,
        travel_verified: bool = False,
        schedule_reminder: bool = True,
    ) -> PerformerCalendarCommitmentRecord:
        reminder_id: Optional[str] = None
        if schedule_reminder:
            user_tz = await get_user_timezone(self.session, current_user.id)
            local_dt = utc_to_local(start_utc, user_tz)
            rem = await self.reminders_repo.create_reminder(
                reminder_id=f"rem-{uuid.uuid4().hex[:12]}",
                user_id=current_user.id,
                title=f"[{commitment_type}] {title}",
                category="schedule",
                target_date=local_dt.date().isoformat(),
                target_time=local_dt.strftime("%H:%M"),
                target_timestamp=start_utc.isoformat(),
                venue=venue_name or "",
                status="pending",
                advance_hours=24,
            )
            reminder_id = rem.id

        try:
            return await self.ops_repo.create_commitment_atomic(
                user_id=current_user.id,
                commitment_type=commitment_type,
                title=title,
                start_utc=start_utc,
                end_utc=end_utc,
                event_id=event_id,
                application_workflow_id=application_workflow_id,
                venue_name=venue_name,
                travel_minutes=travel_minutes,
                travel_verified=travel_verified,
                reminder_id=reminder_id,
            )
        except PerformerCalendarConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def cancel_commitment(
        self,
        *,
        commitment_id: str,
        current_user: UserRecord,
    ) -> PerformerCalendarCommitmentRecord:
        rows = await self.ops_repo.list_commitments(current_user.id, active_only=False)
        target = next((c for c in rows if c.id == commitment_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Calendar commitment not found or forbidden.")
        updated = await self.ops_repo.cancel_commitment(commitment_id)
        assert updated is not None
        return updated

    # --- 7. Earnings & Settlement Tracking (Model 1/2/3) ---
    async def get_performer_earnings_summary(self, *, current_user: UserRecord) -> Dict[str, Any]:
        res = await self.session.execute(
            text(
                """
                SELECT id, title, event_model, status
                FROM events
                WHERE performer_id = :uid OR LOWER(performer_name) = LOWER(:uname)
                ORDER BY created_at DESC
                """
            ),
            {"uid": current_user.id, "uname": current_user.name},
        )
        events = [dict(r) for r in res.mappings().all()]

        total_performer_earnings = Decimal("0.00")
        total_cause_impact = Decimal("0.00")
        event_breakdowns: List[Dict[str, Any]] = []
        discrepancies: List[str] = []

        for ev in events:
            settlements = await self.settlements_repo.list_by_event(event_id=ev["id"])
            ev_perf = Decimal("0.00")
            ev_cause = Decimal("0.00")
            for s in settlements:
                alloc = await self.settlements_repo.get_allocation(s.id)
                if alloc is None:
                    discrepancies.append(f"Settlement {s.id} for event {ev['id']} is missing allocation.")
                    continue
                if ev["event_model"] == "model_1_commercial":
                    ev_perf += Decimal(str(alloc.performer_share))
                    ev_cause += Decimal(str(alloc.cause_share))
                elif ev["event_model"] == "model_3_cause_driven":
                    # 100% of voluntary donations go to cause endowment; never performer earnings
                    ev_cause += Decimal(str(alloc.cause_share))
                    if Decimal(str(alloc.performer_share)) > Decimal("0.00"):
                        discrepancies.append(
                            f"Model 3 event {ev['id']} has non-zero performer_share in settlement {s.id}."
                        )
                # Model 2 free-entry events generate 0.00 artificial ticket revenue

            total_performer_earnings += ev_perf
            total_cause_impact += ev_cause
            event_breakdowns.append(
                {
                    "event_id": ev["id"],
                    "title": ev["title"],
                    "event_model": ev["event_model"],
                    "performer_earnings": str(ev_perf),
                    "cause_impact": str(ev_cause),
                    "settlement_count": len(settlements),
                }
            )

        return {
            "user_id": current_user.id,
            "total_performer_earnings": str(total_performer_earnings),
            "total_cause_impact": str(total_cause_impact),
            "event_breakdowns": event_breakdowns,
            "discrepancies": discrepancies,
            "simulated_ledger_only": True,
            "notice": "Figures reflect deterministic PostgreSQL settlement allocations. No live bank payout is executed.",
        }
