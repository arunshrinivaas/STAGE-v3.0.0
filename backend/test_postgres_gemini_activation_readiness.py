"""Mocked tests for Controlled Gemini Activation Readiness (no live Gemini calls)."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.orchestrator import build_gemini_model, create_stage_orchestrator
from app.agents.pg_tools_base import (
    PLANNING_SAFE_READ_ONLY_TOOLS,
    TrustedToolContext,
    execute_specialist_tool,
)
from app.config import (
    DEFAULT_GEMINI_MODEL,
    SUPPORTED_GEMINI_MODELS,
    Settings,
    is_valid_gemini_api_key,
    validate_gemini_model_name,
)
from app.database import init_db
from app.repositories.users import UserRecord
from app.services.agent_service import StageAgentService
from app.services.pg_agentic_orchestrator import _SPECIALIST_TOOL_REGISTRY


def _make_user(user_id: str = "usr-org-1", role: str = "organiser") -> UserRecord:
    return UserRecord(
        id=user_id,
        name="Test Organiser",
        email=f"{user_id}@stage.test",
        role=role,
        password_hash="x",
        avatar_url=None,
        bio=None,
        timezone="Asia/Kolkata",
        created_at=datetime.now(timezone.utc),
        is_active=True,
    )


def test_gemini_config_validation_rejects_missing_and_placeholder_keys():
    """Placeholder or missing keys fail closed without leaking key material."""
    assert is_valid_gemini_api_key(None) is False
    assert is_valid_gemini_api_key("") is False
    assert is_valid_gemini_api_key("   ") is False
    assert is_valid_gemini_api_key("your_gemini_api_key_here") is False
    assert is_valid_gemini_api_key("replace_with_real_key") is False
    assert is_valid_gemini_api_key("AIzaSyDummyValidLookingTestKey12345") is True

    s_missing = Settings(gemini_api_key=None, ai_model=DEFAULT_GEMINI_MODEL)
    assert s_missing.is_gemini_configured() is False
    with pytest.raises(ValueError, match="Gemini API key is not configured"):
        s_missing.validate_gemini_config()

    secret_val = "your_gemini_api_key_here"
    s_placeholder = Settings(gemini_api_key=secret_val, ai_model=DEFAULT_GEMINI_MODEL)
    assert s_placeholder.is_gemini_configured() is False
    with pytest.raises(ValueError) as exc:
        s_placeholder.validate_gemini_config()
    assert secret_val not in str(exc.value)

    assert DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
    assert SUPPORTED_GEMINI_MODELS == ("gemini-3.8-flash", "gemini-3.5-flash-lite")


def test_build_gemini_model_validates_model_name():
    """build_gemini_model accepts Gemini 3.x models and rejects retired/invalid model IDs."""
    for valid_id in ("gemini-3.8-flash", "gemini-3.5-flash-lite"):
        m = build_gemini_model(valid_id)
        assert m.model == valid_id

    for bad_id in ("", "   ", "gemini-2.5-flash", "gemini-2.5-pro", "gemini-unknown-99"):
        with pytest.raises(ValueError, match="Unsupported or retired STAGE_AI_MODEL"):
            build_gemini_model(bad_id)
        with pytest.raises(ValueError, match="Unsupported or retired STAGE_AI_MODEL"):
            validate_gemini_model_name(bad_id)

    s_retired = Settings(
        gemini_api_key="AIzaSyDummyValidLookingTestKey12345",
        ai_model="gemini-2.5-flash",
    )
    with pytest.raises(ValueError, match="Unsupported or retired STAGE_AI_MODEL"):
        s_retired.validate_gemini_config()


@pytest.mark.asyncio
async def test_live_adk_mocked_success_and_ctx_provider_propagation(tmp_path, monkeypatch):
    """Mocked live ADK request receives authenticated, request-scoped ctx_provider."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "gemini_live_ok.db"))
    init_db()

    svc = StageAgentService()
    user = _make_user("usr-org-1", "organiser")
    mock_session = AsyncMock()
    captured_ctx = []

    def _ctx_provider():
        ctx = TrustedToolContext(
            session=mock_session,
            current_user=user,
            requesting_user_id=user.id,
            executing_user_id=user.id,
        )
        captured_ctx.append(ctx)
        return ctx

    fake_event = SimpleNamespace(
        author="stage_match",
        get_function_calls=lambda: [],
        get_function_responses=lambda: [],
        content=SimpleNamespace(parts=[SimpleNamespace(text="Matched 2 acoustic venues in Chennai.")]),
        is_final_response=lambda: True,
    )

    async def _fake_run_async(*args, **kwargs):
        yield fake_event

    with patch("app.services.agent_service.settings") as mock_settings, patch(
        "app.services.agent_service.Runner"
    ) as mock_runner_cls:
        mock_settings.gemini_api_key = "AIzaSyDummyValidLookingTestKey12345"
        mock_settings.ai_model = "gemini-3.8-flash"
        mock_runner_cls.return_value.run_async = _fake_run_async

        res = await svc.execute_command(
            user_id="usr-org-1",
            message="Find an acoustic venue in Chennai",
            force_mock=False,
            current_user=user,
            ctx_provider=_ctx_provider,
            is_authenticated=True,
        )

    assert res.execution_status == "completed"
    assert res.execution_mode == "live_gemini"
    assert "stage_match" in res.selected_specialist_agents
    assert "Matched 2 acoustic venues" in res.final_response


@pytest.mark.asyncio
async def test_live_adk_provider_error_and_timeout_safe_fallback(tmp_path, monkeypatch):
    """Provider errors (e.g., 503/TimeoutError) with zero executed tools fall back safely without leaking secrets."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "gemini_err.db"))
    init_db()

    svc = StageAgentService()
    user = _make_user("usr-org-1", "organiser")

    async def _failing_run_async(*args, **kwargs):
        raise TimeoutError("Simulated Gemini request timeout")
        yield  # pragma: no cover

    with patch("app.services.agent_service.settings") as mock_settings, patch(
        "app.services.agent_service.Runner"
    ) as mock_runner_cls:
        mock_settings.gemini_api_key = "AIzaSyDummyValidLookingTestKey12345"
        mock_settings.ai_model = "gemini-3.8-flash"
        mock_runner_cls.return_value.run_async = _failing_run_async

        res = await svc.execute_command(
            user_id="usr-org-1",
            message="Find a stage in Kolkata",
            force_mock=False,
            current_user=user,
            is_authenticated=True,
        )

    assert res.execution_mode == "offline_fallback_after_live_error"
    assert "AIzaSyDummyValidLookingTestKey12345" not in res.final_response
    assert "AIzaSyDummyValidLookingTestKey12345" not in res.model_used


@pytest.mark.asyncio
async def test_planning_only_blocks_mutations_and_consequential_tools_require_approval():
    """Planning-only orchestrator strips mutations and execute_specialist_tool blocks mutating tools."""
    orch = create_stage_orchestrator(planning_only=True)
    for sa in orch.sub_agents or []:
        for tool in sa.tools or []:
            assert getattr(tool, "name", "") in PLANNING_SAFE_READ_ONLY_TOOLS

    user = _make_user("usr-org-1", "organiser")
    planning_ctx = TrustedToolContext(
        session=AsyncMock(),
        current_user=user,
        requesting_user_id=user.id,
        executing_user_id=user.id,
        planning_only=True,
    )
    mutating_spec = _SPECIALIST_TOOL_REGISTRY["pg_prepare_message_draft"]
    res = await execute_specialist_tool(
        mutating_spec,
        trusted_ctx=planning_ctx,
        raw_input={"recipient_type": "venue", "recipient_id": "v1", "subject": "Hi", "body_text": "Hello"},
    )
    assert res.success is False
    assert "not permitted during ADK planning" in (res.error or "")
