"""PostgreSQL Autonomous Civic Permission Lifecycle Tests (Task 27.1)."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.agents.civic_assist.pg_tools import CIVIC_ASSIST_PG_TOOLS
from app.repositories.agentic import AgenticRepository
from app.repositories.civic_authorities import CivicAuthoritiesRepository
from app.repositories.user_settings import UserSettingsRepository, UserSettingsUpdate
from app.repositories.users import UserRepository
from app.routers.v3_agentic import router as v3_agentic_router
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_comms_engine import EmailProviderProtocol


class _MockEmailProvider(EmailProviderProtocol):
    async def send_email(
        self,
        *,
        user_id: str,
        recipient_email: str,
        subject: str,
        body_text: str,
        thread_id: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return {
            "status": "SENT",
            "provider_message_id": f"mock-gmail-{uuid.uuid4().hex[:8]}",
            "thread_id": thread_id or "thr-mock-1",
        }


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user_and_auth(user_ids: List[str], auth_ids: List[str]) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        for uid in user_ids:
            await session.execute(text("DELETE FROM civic_permission_cases WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM municipal_intimation_documents WHERE organiser_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM user_settings WHERE user_id = :uid"), {"uid": uid})
            await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        for aid in auth_ids:
            await session.execute(text("DELETE FROM civic_authorities WHERE id = :aid"), {"aid": aid})
        await session.commit()


@pytest.mark.asyncio
async def test_task27_1_authority_registry_assessment_docs_and_channels(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL Task 27.1 tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid1 = f"usr-271-a-{uuid.uuid4().hex[:8]}"
    uid2 = f"usr-271-b-{uuid.uuid4().hex[:8]}"
    aid_verified = f"cauth-ver-{uuid.uuid4().hex[:8]}"
    aid_unverified = f"cauth-unv-{uuid.uuid4().hex[:8]}"

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            owner = await users_repo.create(
                user_id=uid1,
                name="Organiser One",
                email=f"{uid1}@example.com",
                password_hash="x",
                role="organiser",
                username=uid1,
            )
            other = await users_repo.create(
                user_id=uid2,
                name="Organiser Two",
                email=f"{uid2}@example.com",
                password_hash="x",
                role="organiser",
                username=uid2,
            )
            settings_repo = UserSettingsRepository(session)
            await settings_repo.update_settings(
                owner.id,
                UserSettingsUpdate(timezone="America/New_York"),
            )

            auth_repo = CivicAuthoritiesRepository(session)
            ver_auth = await auth_repo.upsert_authority(
                authority_id=aid_verified,
                jurisdiction="Chennai",
                authority_name="Greater Chennai Corporation Licensing Cell",
                department="Revenue & Public Events",
                official_contact={"email": "events-licensing@chennaicorp.example.gov"},
                verified_application_url="https://chennaicorporation.example.gov/events",
                verification_status="VERIFIED",
                verification_source="GCC-CIRCULAR-2026",
            )
            unver_auth = await auth_repo.upsert_authority(
                authority_id=aid_unverified,
                jurisdiction="NowhereVille",
                authority_name="Unverified Local Office",
                official_contact={"email": "unverified@nowhere.example"},
                verification_status="UNVERIFIED",
            )
            assert ver_auth.verification_status == "VERIFIED"
            assert unver_auth.verification_status == "UNVERIFIED"

            svc = CivicPermissionService(session, email_provider=_MockEmailProvider())

            # 1. Grounded assessment with Task 27.1 expanded inputs
            assessment = await svc.assess_event_permissions(
                current_user=owner,
                city="Chennai",
                venue_type="Coastal Heritage Amphitheatre",
                expected_attendance=250,
                event_date="2026-12-20",
                event_time="18:30",
                duration_hours=3.5,
                indoor_outdoor="outdoor",
                event_type="concert",
                event_model="model_3_cause_driven",
                performance_category="folk_music",
                uses_amplified_sound=True,
                has_temporary_structures=True,
                has_food_or_fundraising=True,
                title="Chennai Coastal Folk Night",
            )
            assert assessment["authority_id"] == ver_auth.id
            assert assessment["authority_email"] == "events-licensing@chennaicorp.example.gov"
            assert assessment["authority_verification_status"] == "VERIFIED"
            req_names = [r["name"] for r in assessment["requirements"]]
            assert any("Temporary Structure" in n for n in req_names)
            assert any("Food Stall" in n for n in req_names)
            assert all("confidence" in r for r in assessment["requirements"])

            # 2. Unverified authority never leaks email as verified
            unver_assess = await svc.assess_event_permissions(
                current_user=owner,
                city="NowhereVille",
                venue_type="Outdoor Plaza",
                title="Unverified Town Event",
            )
            assert unver_assess["authority_email"] is None
            assert unver_assess["authority_verification_status"] == "UNVERIFIED"

            # 3. Create case + Task 27.1 transitions
            case = await svc.create_case_from_assessment(
                current_user=owner,
                city="Chennai",
                venue_type="Coastal Heritage Amphitheatre",
                expected_attendance=250,
                event_date="2026-12-20",
                has_temporary_structures=True,
                title="Chennai Coastal Folk Night",
                idempotency_key=f"idem-{uuid.uuid4().hex[:8]}",
            )
            assert case.authority_id == ver_auth.id

            # 4. Prepare application document (reuses MunicipalDocumentsRepository)
            doc_res = await svc.prepare_application_document(
                case_id=case.id,
                current_user=owner,
                application_data={"organiser_contact_name": "Arun Organiser"},
            )
            doc = doc_res["document"]
            case = doc_res["case"]
            assert case.status == "PREPARED"
            assert doc.id in case.document_ids_json
            assert "[VENUE ADDRESS REQUIRED]" in doc.rendered_text
            assert doc_res["validation_report"]["fabricated_signatures_or_licences"] is False
            listed_docs = await svc.list_case_documents(case_id=case.id, current_user=owner)
            assert [d.id for d in listed_docs] == [doc.id]

            # 5. Ownership check blocks non-owner
            with pytest.raises(HTTPException) as exc_own:
                await svc.prepare_application_document(case_id=case.id, current_user=other)
            assert exc_own.value.status_code == 403

            # 6. Submission blocked without approval_id
            with pytest.raises(HTTPException) as exc_appr:
                await svc.submit_permission_case(
                    case_id=case.id,
                    current_user=owner,
                    channel="manual",
                    approval_id=None,
                )
            assert exc_appr.value.status_code == 409

            async def _make_approved_id(tag: str) -> str:
                arepo = AgenticRepository(session)
                t = await arepo.create_task(
                    user_id=uid1,
                    title=f"Civic submit approval {tag}",
                    objective=f"Civic submit approval {tag}",
                )
                s = await arepo.create_step(
                    task_id=t.id,
                    step_order=1,
                    specialist_agent="civic_assist",
                    title=f"Civic submit {tag}",
                    description=f"Civic submit {tag}",
                    action_category="application_submission",
                    requires_approval=True,
                )
                a = await arepo.create_approval(
                    task_id=t.id,
                    step_id=s.id,
                    user_id=uid1,
                    action_category="application_submission",
                    specialist_agent="civic_assist",
                    title=f"Approve civic submission {tag}",
                    reason="Test approval",
                    consequence="Submits civic case",
                    proposed_payload={"case_id": case.id},
                )
                await arepo.decide_approval(approval_id=a.id, status="APPROVED", decided_by=uid1)
                return a.id

            # 7. Manual channel stops at MANUAL_ACTION_REQUIRED
            manual_res = await svc.submit_permission_case(
                case_id=case.id,
                current_user=owner,
                channel="manual",
                approval_id=await _make_approved_id("manual"),
            )
            assert manual_res["case"].status == "MANUAL_ACTION_REQUIRED"
            assert manual_res["submission_result"]["outcome_status"] == "MANUAL_ACTION_REQUIRED"

            # 8. Portal channel with CAPTCHA/OTP stops at MANUAL_ACTION_REQUIRED
            portal_res = await svc.submit_permission_case(
                case_id=case.id,
                current_user=owner,
                channel="verified_portal",
                approval_id=await _make_approved_id("portal"),
                portal_flags={"requires_captcha": True, "requires_otp": True},
            )
            assert portal_res["case"].status == "MANUAL_ACTION_REQUIRED"
            assert "requires_captcha" in (portal_res["submission_result"]["manual_action_reason"] or "")

            # 9. Official API unconfigured fails closed -> MANUAL_ACTION_REQUIRED
            api_unconf = await svc.submit_permission_case(
                case_id=case.id,
                current_user=owner,
                channel="official_api",
                approval_id=await _make_approved_id("api-unconf"),
            )
            assert api_unconf["case"].status == "MANUAL_ACTION_REQUIRED"

            # 10. Official API mocked UNKNOWN_OUTCOME -> SUBMISSION_PENDING
            async def _mock_unknown_api(_req):
                return {"status": "UNKNOWN_OUTCOME"}

            api_unk = await svc.submit_permission_case(
                case_id=case.id,
                current_user=owner,
                channel="official_api",
                approval_id=await _make_approved_id("api-unk"),
                api_callback=_mock_unknown_api,
            )
            assert api_unk["case"].status == "SUBMISSION_PENDING"

            # 11. Official API mocked SUBMITTED -> SUBMITTED with reference
            async def _mock_ok_api(_req):
                return {"status": "SUBMITTED", "submission_reference": "GCC-REF-2026-99"}

            api_ok = await svc.submit_permission_case(
                case_id=case.id,
                current_user=owner,
                channel="official_api",
                approval_id=await _make_approved_id("api-ok"),
                api_callback=_mock_ok_api,
            )
            assert api_ok["case"].status == "SUBMITTED"
            assert api_ok["case"].submission_reference == "GCC-REF-2026-99"

            # 12. Transition to ACKNOWLEDGED, then APPROVED requires evidence
            ack_case = await svc.transition_case(
                case_id=case.id,
                new_status="ACKNOWLEDGED",
                current_user=owner,
                note="Receipt acknowledged by GCC",
            )
            assert ack_case.status == "ACKNOWLEDGED"

            with pytest.raises(HTTPException) as exc_ev:
                await svc.transition_case(
                    case_id=case.id,
                    new_status="APPROVED",
                    current_user=owner,
                )
            assert exc_ev.value.status_code == 400

            approved_case = await svc.transition_case(
                case_id=case.id,
                new_status="APPROVED",
                current_user=owner,
                approval_evidence={"reference_id": "GCC-PERMIT-777"},
            )
            assert approved_case.status == "APPROVED"

            # 13. Reminder scheduling uses Task 26.4 user timezone
            rem_res = await svc.schedule_case_followup_reminder(
                case_id=case.id,
                current_user=owner,
                title="Collect physical permit copy",
                target_date="2026-12-15",
                target_time="10:00",
            )
            assert rem_res["timezone"] == "America/New_York"
            assert len(rem_res["case"].deadlines_json.get("reminders") or []) == 1

            await session.commit()
    finally:
        await _cleanup_user_and_auth([uid1, uid2], [aid_verified, aid_unverified])


def test_task27_1_adk_tools_and_v3_routes_registered():
    tool_names = {t.metadata.tool_name for t in CIVIC_ASSIST_PG_TOOLS}
    assert "pg_prepare_civic_application_document" in tool_names
    assert "pg_submit_civic_permission_case" in tool_names

    route_paths = {getattr(r, "path", "") for r in v3_agentic_router.routes}
    assert "/api/v3/agentic/civic-authorities" in route_paths
    assert "/api/v3/agentic/civic-cases/{case_id}/documents" in route_paths
    assert "/api/v3/agentic/civic-cases/{case_id}/submit" in route_paths
    assert "/api/v3/agentic/civic-cases/{case_id}/reminders" in route_paths
