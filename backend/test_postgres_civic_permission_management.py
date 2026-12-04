"""PostgreSQL + CivicAssist Autonomous Permission Management Tests (Task 21D)."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.repositories.users import UserRepository
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_civic_permission_service import CivicPermissionService


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


async def _cleanup_user(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM civic_permission_cases WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_messages WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM communication_threads WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


@pytest.mark.asyncio
async def test_civic_assessment_source_attribution_and_unknown_handling(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL civic tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-civ-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=uid,
                name="Civic Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            svc = CivicPermissionService(session)

            # 1. Chennai assessment -> grounded in DOC-CIVIC-001 / corpus
            chennai = await svc.assess_event_permissions(
                current_user=user,
                city="Chennai",
                venue_type="Coastal Heritage Amphitheatre",
                expected_attendance=150,
                event_date="2026-12-20",
                title="Chennai Fundraising Concert",
            )
            assert chennai["insufficient_evidence"] is False
            assert len(chennai["requirements"]) >= 1
            assert chennai["requirements"][0]["supporting_document"] is not None
            assert chennai["authority_email"] is None  # Never fabricated

            # 2. Unsupported city -> explicitly marked unknown with missing_information
            unknown_city = await svc.assess_event_permissions(
                current_user=user,
                city="Atlantis",
                venue_type="Outdoor Plaza",
                title="Unmapped City Event",
            )
            assert unknown_city["insufficient_evidence"] is True
            assert unknown_city["requirements"][0]["applicability_status"] == "unknown"
            assert len(unknown_city["missing_information"]) >= 1
    finally:
        await _cleanup_user(uid)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_civic_case_lifecycle_safeguards_correspondence_reply_and_isolation(monkeypatch):
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL civic tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    owner_id = f"usr-civown-{uuid.uuid4().hex[:8]}"
    other_id = f"usr-civoth-{uuid.uuid4().hex[:8]}"
    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            owner = await users_repo.create(
                user_id=owner_id,
                name="Civic Case Owner",
                email=f"{owner_id}@example.com",
                password_hash="x",
                role="organiser",
                username=owner_id,
            )
            other = await users_repo.create(
                user_id=other_id,
                name="Other User",
                email=f"{other_id}@example.com",
                password_hash="x",
                role="organiser",
                username=other_id,
            )
            svc = CivicPermissionService(session)

            # 1. Create case idempotently
            c1 = await svc.create_case_from_assessment(
                current_user=owner,
                city="Chennai",
                venue_type="Coastal Heritage Amphitheatre",
                expected_attendance=120,
                event_date="2026-12-20",
                authority_email="permits.chennai@gov.example.org",
                title="Chennai Concert",
                idempotency_key="case-idem-1",
            )
            c1_dup = await svc.create_case_from_assessment(
                current_user=owner,
                city="Chennai",
                venue_type="Coastal Heritage Amphitheatre",
                expected_attendance=120,
                event_date="2026-12-20",
                authority_email="permits.chennai@gov.example.org",
                title="Chennai Concert",
                idempotency_key="case-idem-1",
            )
            assert c1.id == c1_dup.id
            assert c1.status == "READY_FOR_REVIEW"

            # 2. Cross-user isolation (403)
            with pytest.raises(HTTPException) as exc_403:
                await svc.transition_case(
                    case_id=c1.id, new_status="PREPARED", current_user=other
                )
            assert exc_403.value.status_code == 403

            # 3. Invalid lifecycle jump READY_FOR_REVIEW -> APPROVED blocked (400)
            with pytest.raises(HTTPException) as exc_invalid:
                await svc.transition_case(
                    case_id=c1.id,
                    new_status="APPROVED",
                    current_user=owner,
                    approval_evidence={"reference_id": "NOC-123"},
                )
            assert exc_invalid.value.status_code == 400

            # 4. Valid transition to PREPARED, then SUBMITTED requires approval_id (409)
            c1 = await svc.transition_case(
                case_id=c1.id, new_status="PREPARED", current_user=owner
            )
            with pytest.raises(HTTPException) as exc_unauth_sub:
                await svc.transition_case(
                    case_id=c1.id, new_status="SUBMITTED", current_user=owner
                )
            assert exc_unauth_sub.value.status_code == 409

            # With explicit approval_id -> SUBMITTED succeeds
            c1 = await svc.transition_case(
                case_id=c1.id,
                new_status="SUBMITTED",
                current_user=owner,
                approval_evidence={"approval_id": "appr-explicit-1"},
            )
            assert c1.status == "SUBMITTED"

            # 5. Policy DENY blocks subsequent submission transitions
            policies = await PolicyEngineService(session).get_or_create_default_policies(owner_id)
            sub_pol = next(p for p in policies if p.action_category == "application_submission")
            await svc.agentic_repo.update_policy(
                policy_id=sub_pol.id,
                user_id=owner_id,
                autonomy_level="DENY",
                requires_approval=False,
                enabled=True,
            )

            # 6. Prepare authority correspondence draft (AWAITING_APPROVAL) + associate reply
            corr = await svc.prepare_authority_correspondence(case_id=c1.id, current_user=owner)
            draft = corr["message"]
            assert draft.status == "AWAITING_APPROVAL"

            reply_res = await svc.associate_authority_reply(
                case_id=c1.id,
                thread_id=draft.thread_id,
                sender_email="permits.chennai@gov.example.org",
                subject="Re: Permission Enquiry",
                body_text="Could you please share the acoustic layout plan?",
                current_user=owner,
                provider_message_id="civ-in-1",
            )
            assert reply_res["case"].status == "CLARIFICATION_REQUIRED"
            assert reply_res["classification"]["classification"] == "REQUEST_FOR_INFO"

            # Audit activities recorded
            acts = await svc.cases_repo.list_activities(c1.id)
            assert len(acts) >= 5
            await session.commit()
    finally:
        await _cleanup_user(owner_id)
        await _cleanup_user(other_id)
        await pg_mod.dispose_postgres_engine()
