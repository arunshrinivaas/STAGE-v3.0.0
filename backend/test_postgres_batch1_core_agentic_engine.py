"""Consolidated Batch 1 Core Agentic Engine verification suite.

Tests authentication & ADK ctx_provider propagation, orchestrator/specialist
registration, planning-safe tool registry integrity, autonomy-flag bypass
prevention, civic approval non-consumption on MANUAL_ACTION_REQUIRED, and
worker lease clock_timestamp / no-fallback fencing.
"""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.agents.orchestrator import create_stage_orchestrator
from app.agents.pg_tools_base import (
    PLANNING_SAFE_READ_ONLY_TOOLS,
    TrustedToolContext,
    execute_specialist_tool,
)
from app.database import init_db
from app.main import app
from app.repositories.agentic import AgenticRepository
from app.repositories.civic_cases import CivicPermissionCaseRecord
from app.repositories.users import UserRecord
from app.services.agent_service import StageAgentService
from app.services.pg_agentic_orchestrator import (
    _ALLOWED_AGENTS,
    _SPECIALIST_TOOL_REGISTRY,
    AgenticOrchestratorService,
)
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_performer_ops_service import PerformerOperationsService
from app.services.pg_provider_ops_service import ProviderOperationsService


def _make_user(user_id: str = "usr-org-1", role: str = "organiser") -> UserRecord:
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


def test_planning_safe_read_only_tools_has_no_phantoms_and_all_read_only():
    """Every PLANNING_SAFE_READ_ONLY_TOOLS entry must exist in _SPECIALIST_TOOL_REGISTRY and be read_only."""
    missing = PLANNING_SAFE_READ_ONLY_TOOLS - set(_SPECIALIST_TOOL_REGISTRY.keys())
    assert not missing, f"Phantom tools in PLANNING_SAFE_READ_ONLY_TOOLS: {sorted(missing)}"

    for name in PLANNING_SAFE_READ_ONLY_TOOLS:
        spec = _SPECIALIST_TOOL_REGISTRY[name]
        assert spec.metadata.action_kind == "read_only", f"{name} is not read_only"
        assert spec.metadata.requires_approval is False, f"{name} requires approval"


def test_orchestrator_registers_all_eight_agents_and_planning_only_strips_mutations():
    """Orchestrator exposes all 7 specialists and planning_only=True filters tools to PLANNING_SAFE_READ_ONLY_TOOLS."""
    orch = create_stage_orchestrator(planning_only=True)
    assert orch.name == "stage_orchestrator"
    sub_names = {sa.name for sa in (orch.sub_agents or [])}
    assert sub_names == (_ALLOWED_AGENTS - {"stage_orchestrator"})

    for sa in orch.sub_agents or []:
        for tool in sa.tools or []:
            assert getattr(tool, "name", "") in PLANNING_SAFE_READ_ONLY_TOOLS


def test_ai_command_auth_fail_closed_and_cross_user_rejected(tmp_path, monkeypatch):
    """POST /api/ai/command fails closed (401) for unauthenticated live calls and rejects cross-user spoofing (403)."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "batch1_test.db"))
    init_db()
    client = TestClient(app)

    # Unauthenticated non-mock request -> 401
    r_unauth = client.post(
        "/api/ai/command",
        json={"user_id": "usr-aarav", "message": "Find a stage", "force_mock": False},
    )
    assert r_unauth.status_code == 401

    # Invalid Bearer token -> 401
    r_bad = client.post(
        "/api/ai/command",
        headers={"Authorization": "Bearer invalid-token-xyz"},
        json={"user_id": "usr-aarav", "message": "Find a stage", "force_mock": True},
    )
    assert r_bad.status_code == 401

    # Cross-user spoofing with valid SQLite user token -> 403
    with patch("app.routers.ai.get_session_factory", return_value=None), patch(
        "app.routers.ai.get_user_by_token",
        return_value={"id": "usr-aarav", "role": "performer", "name": "Aarav"},
    ):
        r_spoof = client.post(
            "/api/ai/command",
            headers={"Authorization": "Bearer valid-sqlite-token"},
            json={"user_id": "usr-other", "message": "Find a stage", "force_mock": True},
        )
        assert r_spoof.status_code == 403


@pytest.mark.asyncio
async def test_stage_agent_service_live_ctx_provider_fail_closed_and_propagates():
    """StageAgentService._build_live_ctx_provider fails closed when unauthenticated and binds principal when authenticated."""
    svc = StageAgentService()

    # Unauthenticated -> PermissionError
    fail_provider, sess = await svc._build_live_ctx_provider(user_id="usr-1", is_authenticated=False)
    assert sess is None
    with pytest.raises(PermissionError):
        fail_provider()

    # Authenticated user -> bound TrustedToolContext; mismatched user -> PermissionError
    user = _make_user("usr-1", "organiser")
    mock_session = AsyncMock()
    ok_provider, _ = await svc._build_live_ctx_provider(
        user_id="usr-1",
        ctx_provider=lambda: TrustedToolContext(
            session=mock_session,
            current_user=user,
            requesting_user_id=user.id,
            executing_user_id=user.id,
        ),
        is_authenticated=True,
    )
    ctx = ok_provider()
    assert ctx.current_user.id == "usr-1"
    assert ctx.executing_user_id == "usr-1"

    mismatch_provider, _ = await svc._build_live_ctx_provider(
        user_id="usr-other",
        ctx_provider=lambda: TrustedToolContext(
            session=mock_session,
            current_user=user,
            requesting_user_id=user.id,
            executing_user_id=user.id,
        ),
        is_authenticated=True,
    )
    with pytest.raises(PermissionError):
        mismatch_provider()


@pytest.mark.asyncio
async def test_stage_agent_service_deterministic_reaches_all_specialists(tmp_path, monkeypatch):
    """Deterministic fallback routes to communications, stage_provider_ops, and performer_ops as well as core 4."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "batch1_det.db"))
    init_db()
    svc = StageAgentService()
    for prompt, expected_agent in [
        ("Draft an outreach email to venue host", "communications"),
        ("Check venue availability and infrastructure checklist", "stage_provider_ops"),
        ("Check my performer profile and open talent opportunities", "performer_ops"),
    ]:
        res = await svc.execute_command(user_id="usr-test", message=prompt, force_mock=True)
        assert res.execution_status == "completed"
        assert expected_agent in res.selected_specialist_agents


def test_agentic_repo_renew_lease_uses_clock_timestamp():
    """AgenticRepository.renew_lease and transition_task must use clock_timestamp() rather than frozen NOW()."""
    renew_src = inspect.getsource(AgenticRepository.renew_lease)
    trans_src = inspect.getsource(AgenticRepository.transition_task)
    assert "clock_timestamp()" in renew_src
    assert "NOW()" not in renew_src
    assert "clock_timestamp()" in trans_src


@pytest.mark.asyncio
async def test_orchestrator_aborts_when_hb_session_lease_renewal_fails():
    """_run_task_cycle_inner must abort immediately if hb_session.renew_lease returns False (no exec_session fallback)."""
    mock_session = AsyncMock()
    orch = AgenticOrchestratorService(mock_session)
    task_rec = SimpleNamespace(
        id="task-1",
        status="RUNNING",
        max_retries=2,
    )
    orch.repo = MagicMock()
    orch.repo.get_task = AsyncMock(return_value=task_rec)
    orch.repo.list_steps = AsyncMock(return_value=[])
    orch.repo.renew_lease = AsyncMock(return_value=True)

    hb_session = AsyncMock()
    hb_session.__aenter__ = AsyncMock(return_value=hb_session)
    hb_session.__aexit__ = AsyncMock(return_value=None)
    hb_factory = MagicMock(return_value=hb_session)

    with patch("app.services.pg_agentic_orchestrator.get_session_factory", return_value=hb_factory), patch(
        "app.services.pg_agentic_orchestrator.AgenticRepository"
    ) as repo_cls:
        repo_cls.return_value.renew_lease = AsyncMock(return_value=False)
        res = await orch._run_task_cycle_inner(task_id="task-1", worker_id="worker-a")

    assert res.id == "task-1"
    # exec_session fallback must NOT be called
    orch.repo.renew_lease.assert_not_called()


@pytest.mark.asyncio
async def test_autonomy_flags_cannot_bypass_approval_in_performer_or_provider_ops():
    """Autonomy policy flags (auto_submit_predefined_model2 / auto_confirm_routine_bookings) cannot skip approval_id."""
    mock_session = AsyncMock()
    perf_user = _make_user("usr-perf-1", "performer")
    perf_svc = PerformerOperationsService(mock_session)
    perf_svc.ops_repo = MagicMock()
    perf_svc.ops_repo.get_workflow = AsyncMock(
        return_value=SimpleNamespace(id="wf-1", user_id="usr-perf-1", status="DRAFT_PREPARED")
    )
    perf_svc.ops_repo.get_profile = AsyncMock(
        return_value=SimpleNamespace(autonomy_policy_json={"auto_submit_predefined_model2": True})
    )
    perf_svc.ops_repo.update_workflow = AsyncMock()

    with pytest.raises(HTTPException) as exc1:
        await perf_svc.submit_application_workflow(
            workflow_id="wf-1",
            current_user=perf_user,
            approval_id=None,
        )
    assert exc1.value.status_code == 409

    prov_user = _make_user("usr-prov-1", "provider")
    prov_svc = ProviderOperationsService(mock_session)
    prov_svc.ops_repo = MagicMock()
    prov_svc.ops_repo.get_booking_request = AsyncMock(
        return_value=SimpleNamespace(
            id="breq-1",
            venue_id="ven-1",
            provider_id="usr-prov-1",
            status="REQUESTED",
            slot_id=None,
            start_utc=datetime.now(timezone.utc),
            end_utc=datetime.now(timezone.utc) + timedelta(hours=2),
            expected_attendance=50,
            event_category="Music",
            commercial_terms_json={},
        )
    )
    prov_svc.ops_repo.get_profile = AsyncMock(
        return_value=SimpleNamespace(autonomy_policy_json={"auto_confirm_routine_bookings": True})
    )
    prov_svc.ops_repo.update_booking_request_status = AsyncMock()
    prov_svc.check_availability = AsyncMock(
        return_value={"available": True, "setup_buffer_minutes": 15, "teardown_buffer_minutes": 15}
    )

    with pytest.raises(HTTPException) as exc2:
        await prov_svc.confirm_booking_request(
            booking_request_id="breq-1",
            current_user=prov_user,
            approval_id=None,
        )
    assert exc2.value.status_code == 409

    with pytest.raises(HTTPException) as exc3:
        await prov_svc.reschedule_booking_request(
            booking_request_id="breq-1",
            current_user=prov_user,
            new_start_utc=datetime.now(timezone.utc) + timedelta(days=1),
            new_end_utc=datetime.now(timezone.utc) + timedelta(days=1, hours=2),
            approval_id=None,
        )
    assert exc3.value.status_code == 409


@pytest.mark.asyncio
async def test_civic_submit_does_not_consume_approval_on_manual_action_required():
    """CivicPermissionService.submit_permission_case must not consume approval when channel returns MANUAL_ACTION_REQUIRED."""
    mock_session = MagicMock()
    mock_session.begin_nested = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock()))
    svc = CivicPermissionService(mock_session)
    org_user = _make_user("usr-org-1", "organiser")
    now = datetime.now(timezone.utc)
    case_rec = CivicPermissionCaseRecord(
        id="case-1",
        user_id="usr-org-1",
        title="Test Civic Case",
        authority_id=None,
        city="Chennai",
        jurisdiction="Chennai",
        venue_category="public_park",
        status="PREPARED",
        document_ids_json=[],
        correspondence_refs_json=[],
        created_at=now,
        updated_at=now,
    )
    svc.cases_repo = MagicMock()
    svc.cases_repo.get_case = AsyncMock(return_value=case_rec)
    svc.cases_repo.transition_case = AsyncMock(return_value=case_rec)
    svc.cases_repo.append_activity = AsyncMock()
    svc.policy = MagicMock()
    svc.policy.evaluate_action = AsyncMock(return_value=SimpleNamespace(allowed=True, reason="ok"))
    svc.authorities_repo = MagicMock()
    svc.authorities_repo.find_best_for_jurisdiction = AsyncMock(return_value=None)

    consume_calls = []

    async def _fake_verify(*args, **kwargs):
        consume_calls.append(kwargs.get("consume"))
        return SimpleNamespace(id="app-1")

    with patch("app.services.pg_civic_permission_service.verify_persisted_approval", side_effect=_fake_verify):
        await svc.submit_permission_case(
            case_id="case-1",
            current_user=org_user,
            channel="verified_portal",
            approval_id="app-1",
        )

    assert consume_calls == [False], f"Expected only consume=False on MANUAL_ACTION_REQUIRED, got {consume_calls}"
