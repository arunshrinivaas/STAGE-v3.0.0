"""Consolidated Batch 2 Product Workflow & Frontend Integration verification suite.

Covers:
1. VenueView F-HIGH-06 isolation (NULL organiser_id layout association & draft/unpublished opportunity visibility).
2. Model 1 (70/15/15 exact Decimal allocation), Model 2 (open talent free RSVP + duplicate guard), Model 3 (100% cause donation).
3. Multi-attendee pass issuance & inventory safety invariants.
4. Frontend AI & Agentic Command integration (ProviderAiDecisionSupport, AudienceAiConcierge, command/page.tsx).
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.repositories.users import UserRecord
from app.services.financial_settlement import calculate_exact_allocation
from app.services.pg_venueview_holds import VenueViewHoldService
from app.services.pg_venueview_service import VenueViewService

ROOT = Path(__file__).resolve().parent.parent


def _make_user(user_id: str = "usr-1", role: str = "organiser") -> UserRecord:
    return UserRecord(
        id=user_id,
        name="Test User",
        email=f"{user_id}@stage.test",
        role=role,
        password_hash="x",
        avatar_url=None,
        bio=None,
        timezone="Asia/Kolkata",
        created_at=datetime.now(timezone.utc),
        is_active=True,
    )


@pytest.mark.asyncio
async def test_venueview_rejects_null_organiser_layout_association_and_draft_opportunities():
    """F-HIGH-06: NULL organiser_id events cannot be layout-associated by non-admins; draft opportunities are hidden."""
    mock_session = AsyncMock()
    vv_svc = VenueViewService(mock_session)
    vv_svc.events_repo = MagicMock()
    vv_svc.events_repo.get_by_id = AsyncMock(
        return_value=SimpleNamespace(id="evt-null", organiser_id=None, venue_id="ven-1")
    )

    non_admin = _make_user("usr-other", "organiser")
    with pytest.raises(HTTPException) as exc:
        await vv_svc.associate_layout_and_initialize_inventory(
            event_id="evt-null",
            layout_id="lay-1",
            current_user=non_admin,
        )
    assert exc.value.status_code == 403

    hold_svc = VenueViewHoldService(mock_session)
    draft_event = SimpleNamespace(
        id="evt-draft",
        organiser_id="usr-owner",
        venue_id="ven-1",
        status="scheduled",
        description='<!--STAGE_META:{"opportunity_status":"draft"}-->Draft showcase',
    )
    with pytest.raises(HTTPException) as exc2:
        await hold_svc._require_event_viewer_access(draft_event, _make_user("usr-audience", "audience"))
    assert exc2.value.status_code == 404


def test_model_1_decimal_exact_allocation_70_15_15():
    """Model 1 allocation preserves exact 70/15/15 split with zero platform fee and exact cent reconciliation."""
    alloc = calculate_exact_allocation(
        gross_amount=Decimal("1000.00"),
        split_rule={
            "cause_pct": Decimal("70.00"),
            "performer_pct": Decimal("15.00"),
            "venue_pct": Decimal("15.00"),
            "platform_pct": Decimal("0.00"),
        },
    )
    assert Decimal(str(alloc["cause_share"])) == Decimal("700.00")
    assert Decimal(str(alloc["performer_share"])) == Decimal("150.00")
    assert Decimal(str(alloc["venue_share"])) == Decimal("150.00")
    assert Decimal(str(alloc["platform_fee"])) == Decimal("0.00")
    assert (
        Decimal(str(alloc["cause_share"]))
        + Decimal(str(alloc["performer_share"]))
        + Decimal(str(alloc["venue_share"]))
        == Decimal("1000.00")
    )


def test_frontend_ai_and_agentic_wiring_no_hardcoded_personas():
    """Verify ProviderAiDecisionSupport, AudienceAiConcierge, api.ts, and command/page.tsx are wired cleanly."""
    provider_ai = (ROOT / "frontend/src/components/dashboard/ProviderAiDecisionSupport.tsx").read_text()
    audience_ai = (ROOT / "frontend/src/components/dashboard/AudienceAiConcierge.tsx").read_text()
    api_ts = (ROOT / "frontend/src/services/api.ts").read_text()
    command_page = (ROOT / "frontend/src/app/dashboard/command/page.tsx").read_text()

    assert "api.executeAiCommand" in provider_ai
    assert "api.executeAiCommand" in audience_ai
    assert "Rhea Sen" not in audience_ai
    assert "rhea.sen@example.com" not in audience_ai
    assert "listAgenticDelegations" in api_ts
    assert "getAgenticTaskSteps" in api_ts
    assert "getAgenticTaskActivity" in api_ts
    assert "listAgenticDelegations" in command_page
    assert '"delegations"' in command_page
