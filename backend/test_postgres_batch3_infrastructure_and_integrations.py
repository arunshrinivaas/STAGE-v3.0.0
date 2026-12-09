"""Consolidated Batch 3 Infrastructure & Integration verification suite.

Covers:
1. UCG F-HIGH-03: user_id-scoped check_idempotency_key, device_id check before idempotency, AND is_used = 0.
2. Device Bridge F-HIGH-05: _strip_crlf control character sanitization (\x00, \r, \n, \u2028, \u2029).
3. Redis fallback safety (venue_cache.py).
4. ChromaDB / Civic RAG corpus retrieval (DOC-CIVIC-001..004) with source attribution.
5. Travel & Civic fail-closed behavior (missing coords, unconfigured portal/API).
6. Gmail OAuth fail-closed behavior when credentials are unconfigured.
"""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.database import get_db, init_db
from app.mcp_server.device_bridge import _strip_crlf
from app.services.booking_productivity import execute_booking_productivity_sync
from app.services.civic_submission_channels import (
    OfficialApiSubmissionChannel,
    SubmissionChannelRequest,
    VerifiedPortalSubmissionChannel,
)
from app.services.pg_comms_engine import GmailOAuthProvider
from app.services.travel_intelligence import OSRMProvider
from app.services.venue_cache import get_cached_search, get_cache_stats
from app.ucg.security import (
    check_idempotency_key,
    record_audit_log,
    verify_and_consume_approval_token,
)


def test_ucg_security_atomic_token_consumption_and_user_scoped_idempotency(tmp_path, monkeypatch):
    """F-HIGH-03: verify_and_consume_approval_token enforces AND is_used = 0 and check_idempotency_key scopes by user_id."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "batch3_ucg.db"))
    init_db()

    src = inspect.getsource(verify_and_consume_approval_token)
    assert "AND is_used = 0" in src

    with get_db() as conn:
        conn.execute(
            "INSERT INTO users (id, name, email, role, password_hash) VALUES (?, ?, ?, ?, ?);",
            ("usr-alice", "Alice", "alice@stage.test", "audience", "x"),
        )
        conn.execute(
            "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, ?, ?, ?, 1);",
            ("dev-alice", "usr-alice", "Alice Mac", "darwin", "hash-alice"),
        )

    record_audit_log(
        operation_id="op-1",
        user_id="usr-alice",
        device_id="dev-alice",
        adapter_name="calendar",
        action="sync",
        idempotency_key="idem-shared-1",
        status="success",
        details={"booking_code": "BKG-ALICE", "results": []},
    )
    assert check_idempotency_key("idem-shared-1", user_id="usr-alice") is not None
    assert check_idempotency_key("idem-shared-1", user_id="usr-bob") is None


@pytest.mark.asyncio
async def test_booking_productivity_rejects_foreign_device_before_idempotency(tmp_path, monkeypatch):
    """F-HIGH-03: execute_booking_productivity_sync must reject unowned device_id before idempotency hit."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "batch3_prod.db"))
    init_db()

    with get_db() as conn:
        conn.execute(
            "INSERT INTO users (id, name, email, role, password_hash) VALUES (?, ?, ?, ?, ?);",
            ("usr-alice", "Alice", "alice@stage.test", "audience", "x"),
        )
        conn.execute(
            "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, ?, ?, ?, 1);",
            ("dev-alice", "usr-alice", "Alice Mac", "darwin", "hash-alice"),
        )

    record_audit_log(
        operation_id="op-alice",
        user_id="usr-alice",
        device_id="dev-alice",
        adapter_name="calendar",
        action="sync",
        idempotency_key="idem-alice-1",
        status="success",
        details={"booking_code": "BKG-ALICE", "results": []},
    )

    with pytest.raises(HTTPException) as exc:
        await execute_booking_productivity_sync(
            user_id="usr-bob",
            approval_token="tok-123",
            idempotency_key="idem-alice-1",
            device_id="dev-nonexistent-or-foreign",
        )
    assert exc.value.status_code == 403


def test_device_bridge_strip_crlf_removes_control_and_unicode_line_separators():
    """F-HIGH-05: _strip_crlf strips NUL, CR, LF, U+2028, and U+2029."""
    raw = "Stage\x00 Title\r\nNext\u2028Line\u2029End"
    cleaned = _strip_crlf(raw)
    assert "\x00" not in cleaned
    assert "\r" not in cleaned
    assert "\n" not in cleaned
    assert "\u2028" not in cleaned
    assert "\u2029" not in cleaned
    assert cleaned == "Stage Title  Next Line End"


def test_redis_graceful_fallback_when_unavailable():
    """Redis cache reads degrade gracefully to None without raising when Redis is offline."""
    with patch("app.services.venue_cache.get_redis_client", return_value=None):
        assert get_cached_search("Chennai", "Music", 100) is None
        stats = get_cache_stats()
        assert "backend" in stats


def test_civic_rag_retrieval_returns_grounded_sources():
    """CivicAssist RAG returns source-grounded guidance for Chennai/Kolkata/Public Parks/Acoustic Venues."""
    res = retrieve_civic_guidance_rag("Chennai public park acoustic curfew permissions", max_evidence_items=2)
    assert res["retrieval_mode"] in ("chromadb_semantic", "keyword_fallback")
    assert len(res["retrieved_evidence"]) >= 1
    first = res["retrieved_evidence"][0]
    assert "chunk_id" in first or "document_title" in first
    assert "citation" in first


@pytest.mark.asyncio
async def test_osrm_and_civic_channels_fail_closed_without_coords_or_config():
    """OSRM fails closed without numeric coordinates; Civic channels fail closed at MANUAL_ACTION_REQUIRED."""
    osrm = OSRMProvider(base_url="https://router.project-osrm.org")
    estimate = await osrm.compute_route(
        origin_lat=None,
        origin_lng=None,
        origin_address=None,
        dest_lat=13.0827,
        dest_lng=80.2707,
        dest_address="Chennai",
        travel_mode="DRIVE",
    )
    assert estimate["status"] in ("AWAITING_ORIGIN", "UNAVAILABLE")

    from app.repositories.civic_cases import CivicPermissionCaseRecord

    now = datetime.now(timezone.utc)
    case_rec = CivicPermissionCaseRecord(
        id="case-b3",
        user_id="usr-1",
        title="Park Concert",
        city="Chennai",
        jurisdiction="Chennai",
        venue_category="public_park",
        status="PREPARED",
        created_at=now,
        updated_at=now,
    )
    req = SubmissionChannelRequest(case=case_rec)

    portal_res = await VerifiedPortalSubmissionChannel().submit(req)
    assert portal_res.outcome_status == "MANUAL_ACTION_REQUIRED"

    api_res = await OfficialApiSubmissionChannel(api_callback=None).submit(req)
    assert api_res.outcome_status == "MANUAL_ACTION_REQUIRED"


def test_gmail_oauth_fails_closed_when_unconfigured():
    """GmailOAuthProvider raises HTTP 503 when OAuth credentials are not configured."""
    with patch("app.services.pg_comms_engine.settings") as mock_settings:
        mock_settings.google_oauth_client_id = None
        mock_settings.google_oauth_client_secret = None
        mock_settings.stage_token_encryption_key = None
        provider = GmailOAuthProvider()
        with pytest.raises(HTTPException) as exc:
            provider.build_authorization_url(redirect_uri="http://localhost:3000/auth/gmail/callback", state="st-1")
        assert exc.value.status_code == 503
