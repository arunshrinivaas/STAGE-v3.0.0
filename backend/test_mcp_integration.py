"""Focused unit and integration test suite for STAGE Local MCP Integration & Security (Task 27.10).

Separates:
1. Current MCP security boundary tests (device_bridge token & consent enforcement,
   venue_server error propagation, and PostgreSQL orchestrator isolation from legacy SQLite MCP).
2. Legacy SQLite MCP venue_server & StageAgentService stdio lifecycle tests, modernized
   for pytest-asyncio without requiring external network services or modifying production DBs.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.agents.orchestrator import create_stage_orchestrator
from app.agents.stage_match.agent import build_venue_mcp_toolset, create_stage_match_agent
from app.agents.stage_match.tools import (
    calculate_match_score,
    get_performer_requests,
    get_stage_details as direct_get_stage_details,
    search_stages as direct_search_stages,
)
from app.database import init_db
from app.main import app, lifespan
from app.mcp_server import device_bridge
from app.mcp_server.venue_server import venue_server
from app.services.agent_service import StageAgentService, agent_service
from app.services.seed_data import seed_database


@pytest.fixture
def _isolated_sqlite_mcp_db(tmp_path: Path, monkeypatch):
    """Ensure legacy SQLite MCP tests run against an isolated temp DB, never stage.db."""
    import app.database as db_mod
    from app.config import settings

    db_file = tmp_path / "mcp_legacy_test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setattr(settings, "database_path", str(db_file))
    if hasattr(db_mod, "DB_PATH"):
        monkeypatch.setattr(db_mod, "DB_PATH", str(db_file))
    init_db()
    seed_database()
    return db_file


# ---------------------------------------------------------------------------
# 1. Current MCP Security Boundary & Error Propagation Tests
# ---------------------------------------------------------------------------


def test_mcp_device_bridge_requires_valid_token_and_explicit_consent():
    """device_bridge /tools/* must reject missing/invalid tokens (401) and missing consent (400)."""
    device_bridge.reset_bridge_state_for_tests()
    client = TestClient(device_bridge.companion_app)

    challenge = device_bridge.issue_pairing_challenge(
        user_id="usr-mcp-test",
        device_id="dev-mcp-test",
        client_name="MCP Integration Test",
    )
    device_bridge.confirm_pairing_challenge(
        challenge_id=challenge["challenge_id"],
        user_id="usr-mcp-test",
    )
    pair_res = client.post(
        "/pair",
        json={
            "client_name": "MCP Integration Test",
            "session_id": "sess-mcp-test",
            "user_id": "usr-mcp-test",
            "device_id": "dev-mcp-test",
            "challenge_id": challenge["challenge_id"],
            "challenge_secret": challenge["challenge_secret"],
        },
    )
    assert pair_res.status_code == 200
    paired_token = pair_res.json()["bridge_token"]

    # Missing token -> 401
    res_no_tok = client.post(
        "/tools/device_create_calendar_event",
        json={
            "title": "Rehearsal",
            "start_iso": "2026-12-20T18:00:00Z",
            "location": "Chennai",
            "user_consent_granted": True,
        },
    )
    assert res_no_tok.status_code == 401

    # Invalid token -> 401
    res_bad_tok = client.post(
        "/tools/device_open_maps_navigation",
        headers={"X-STAGE-Bridge-Token": "forged-token"},
        json={"venue_name": "Hall", "address": "1 Main", "city": "Chennai", "user_consent_granted": True},
    )
    assert res_bad_tok.status_code == 401

    # Valid token + client boolean True WITHOUT verifiable consent_id -> 400
    res_no_consent = client.post(
        "/tools/device_create_calendar_event",
        headers={"X-STAGE-Bridge-Token": paired_token},
        json={
            "title": "Rehearsal",
            "start_iso": "2026-12-20T18:00:00Z",
            "location": "Chennai",
            "user_consent_granted": True,
        },
    )
    assert res_no_consent.status_code == 400

    # Valid token + verifiable consent_id -> 200 (and single-use replay -> 409)
    cal_payload = {
        "title": "Rehearsal",
        "start_iso": "2026-12-20T18:00:00Z",
        "end_iso": None,
        "location": "Chennai",
        "description": "",
    }
    consent = device_bridge.issue_device_consent(
        user_id="usr-mcp-test",
        device_id="dev-mcp-test",
        tool_name="device_create_calendar_event",
        payload=cal_payload,
    )
    res_ok = client.post(
        "/tools/device_create_calendar_event",
        headers={"X-STAGE-Bridge-Token": paired_token},
        json={**cal_payload, "consent_id": consent["consent_id"]},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["user_consent_verified"] is True

    res_replay = client.post(
        "/tools/device_create_calendar_event",
        headers={"X-STAGE-Bridge-Token": paired_token},
        json={**cal_payload, "consent_id": consent["consent_id"]},
    )
    assert res_replay.status_code == 409


@pytest.mark.asyncio
async def test_mcp_venue_server_error_propagation_and_pg_orchestrator_isolation(_isolated_sqlite_mcp_db):
    """Nonexistent venue returns structured error/None without fabricating data; PG orchestrator stays isolated."""
    res = await venue_server.call_tool("get_stage_details", {"venue_id": "nonexistent-venue-999"})
    payload = res.structured_content or {}
    assert payload.get("result") in (None, {}) or "error" in str(payload).lower()

    # PostgreSQL orchestrator defaults to pg_tools (not legacy SQLite MCP) and fails closed without ctx_provider
    orch = create_stage_orchestrator()
    sm = next(sa for sa in orch.sub_agents if sa.name == "stage_match")
    assert all(t.name.startswith("pg_") for t in sm.tools)
    search_tool = next(t for t in sm.tools if t.name == "pg_search_venues")
    with pytest.raises(PermissionError):
        await search_tool.func(city="Chennai")


# ---------------------------------------------------------------------------
# 2. Legacy SQLite MCP Venue Server & Stdio Lifecycle Tests (Pytest Asyncio)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_server_exposes_exactly_two_tools(_isolated_sqlite_mcp_db):
    """Verify legacy venue MCP server exposes exactly search_stages and get_stage_details."""
    tools = await venue_server.list_tools()
    tool_names = [t.name for t in tools]
    assert len(tools) == 2, f"Expected exactly 2 tools, got {len(tools)}: {tool_names}"
    assert set(tool_names) == {"search_stages", "get_stage_details"}

    search_tool = next(t for t in tools if t.name == "search_stages")
    props = search_tool.input_schema.get("properties", {})
    assert {"city", "art_form", "min_capacity", "max_capacity"}.issubset(props.keys())

    details_tool = next(t for t in tools if t.name == "get_stage_details")
    assert "venue_id" in details_tool.input_schema.get("properties", {})
    assert "venue_id" in details_tool.input_schema.get("required", [])


@pytest.mark.asyncio
async def test_mcp_tools_match_direct_python_functions(_isolated_sqlite_mcp_db):
    """Verify legacy MCP tools return identical results to direct SQLite Python functions."""
    mcp_search_res = await venue_server.call_tool("search_stages", {"city": "Kolkata"})
    mcp_search_venues = mcp_search_res.structured_content.get("result", [])
    direct_search_venues = direct_search_stages(city="Kolkata")
    assert [v["id"] for v in mcp_search_venues] == [v["id"] for v in direct_search_venues]

    mcp_details_res = await venue_server.call_tool("get_stage_details", {"venue_id": "venue-01"})
    mcp_venue = mcp_details_res.structured_content.get("result", {})
    direct_venue = direct_get_stage_details("venue-01")
    assert mcp_venue["id"] == direct_venue["id"]
    assert mcp_venue["name"] == direct_venue["name"]
    assert mcp_venue["city"] == direct_venue["city"]


@pytest.mark.asyncio
async def test_stagematch_registers_mcp_tools_and_retains_direct_tools(_isolated_sqlite_mcp_db):
    """Verify StageMatch registers McpToolset when explicitly passed without ctx_provider."""
    toolset = build_venue_mcp_toolset()
    try:
        agent = create_stage_match_agent(mcp_toolset=toolset)
        assert len(agent.tools) == 3
        assert toolset in agent.tools
        assert calculate_match_score in agent.tools
        assert get_performer_requests in agent.tools
        assert direct_search_stages not in agent.tools
        assert direct_get_stage_details not in agent.tools

        canonical = await agent.canonical_tools()
        canonical_names = {t.name for t in canonical}
        assert {"search_stages", "get_stage_details", "calculate_match_score", "get_performer_requests"}.issubset(
            canonical_names
        )
    finally:
        await toolset.close()


@pytest.mark.asyncio
async def test_mcp_stdio_client_server_smoke(_isolated_sqlite_mcp_db):
    """Smoke test launching local venue server via stdio transport, querying tools and executing."""
    toolset = build_venue_mcp_toolset()
    try:
        tools = await toolset.get_tools()
        names = [t.name for t in tools]
        assert "search_stages" in names
        assert "get_stage_details" in names

        search_tool = next(t for t in tools if t.name == "search_stages")
        res = await search_tool.run_async(args={"city": "Kolkata"}, tool_context=None)
        assert res.get("isError") is False
        venues = res.get("structuredContent", {}).get("result", [])
        assert len(venues) > 0
        assert any(v.get("city") == "Kolkata" for v in venues)

        details_tool = next(t for t in tools if t.name == "get_stage_details")
        res_d = await details_tool.run_async(args={"venue_id": "venue-01"}, tool_context=None)
        assert res_d.get("isError") is False
        venue = res_d.get("structuredContent", {}).get("result", {})
        assert venue.get("id") == "venue-01"
    finally:
        await toolset.close()


@pytest.mark.asyncio
async def test_lifecycle_initializes_once_and_closes_once(_isolated_sqlite_mcp_db):
    """Verify StageAgentService initialize runs once (idempotent) and shutdown closes cleanly."""
    service = StageAgentService()
    assert service.is_mcp_active is False
    assert service.mcp_toolset is None

    try:
        await service.initialize()
        assert service.is_mcp_active is True
        assert service.mcp_toolset is not None
        initial_toolset = service.mcp_toolset

        await service.initialize()
        assert service.is_mcp_active is True
        assert service.mcp_toolset is initial_toolset

        await service.shutdown()
        assert service.is_mcp_active is False
        assert service.mcp_toolset is None
    finally:
        if service.is_mcp_active:
            await service.shutdown()


@pytest.mark.asyncio
async def test_fastapi_lifespan_integration(_isolated_sqlite_mcp_db, monkeypatch):
    """Verify FastAPI lifespan context manager initializes and cleanly shuts down MCP."""
    import app.postgres as pg_mod
    from app.config import settings

    await pg_mod.dispose_postgres_engine()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "kafka_enabled", False)

    if agent_service.is_mcp_active:
        await agent_service.shutdown()

    assert agent_service.is_mcp_active is False
    async with lifespan(app):
        assert agent_service.is_mcp_active is True
        assert agent_service.mcp_toolset is not None

    assert agent_service.is_mcp_active is False
    assert agent_service.mcp_toolset is None
    await pg_mod.dispose_postgres_engine()
