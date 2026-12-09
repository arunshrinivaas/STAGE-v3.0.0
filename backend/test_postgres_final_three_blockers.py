"""Focused regression tests for the Final Three Security Blockers:
1. Unapproved provisional booking holds (ProviderOperationsService.submit_booking_request).
2. SQLite/PostgreSQL device ownership split-brain (booking_productivity._verify_authoritative_device_ownership).
3. Device bridge pre-consent input validation (device_bridge.py).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.database import get_db, init_db
from app.mcp_server.device_bridge import (
    CalendarEventRequest,
    LocalReminderRequest,
    MapsNavRequest,
    PairedDeviceContext,
    SharePassRequest,
    create_calendar_event,
    create_local_reminder,
    open_maps_navigation,
    share_pass,
)
from app.repositories.provider_operations import VenueSlotConflictError
from app.repositories.users import UserRecord
from app.routers.v3_provider_ops import BookingRequestCreatePayload
from app.services.booking_productivity import (
    _verify_authoritative_device_ownership,
    execute_booking_productivity_sync,
)
from app.services.pg_provider_ops_service import ProviderOperationsService
from app.ucg.security import record_audit_log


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


def _setup_provider_ops_service():
    mock_session = MagicMock()
    tx_entered = []
    tx_exited_with_exc = []

    class _NestedTx:
        async def __aenter__(self):
            tx_entered.append(True)
            return self

        async def __aexit__(self, exc_type, exc, tb):
            tx_exited_with_exc.append(exc is not None)
            return False

    mock_session.begin_nested = MagicMock(return_value=_NestedTx())
    svc = ProviderOperationsService(mock_session)
    svc.venues_repo = MagicMock()
    svc.venues_repo.get_by_id = AsyncMock(
        return_value=SimpleNamespace(
            id="ven-1",
            name="Test Stage",
            provider_id="usr-prov-1",
            is_published=True,
            status="published",
        )
    )
    svc.check_availability = AsyncMock(
        return_value={
            "available": True,
            "setup_buffer_minutes": 15,
            "teardown_buffer_minutes": 15,
            "conflicts": [],
            "constraint_violations": [],
        }
    )
    svc.ops_repo = MagicMock()
    svc.ops_repo.create_slot_atomic = AsyncMock(return_value=SimpleNamespace(id="slot-1"))
    svc.ops_repo.create_booking_request = AsyncMock(
        side_effect=lambda **kw: SimpleNamespace(id="breq-1", **kw)
    )
    return svc, tx_exited_with_exc


@pytest.mark.asyncio
async def test_finding1_provisional_hold_requires_valid_approval_and_rolls_back():
    """Finding 1: hold_provisional=True requires valid approval, binds resource, and rolls back on failure."""
    org = _make_user("usr-org-1", "organiser")
    start = datetime.now(timezone.utc) + timedelta(days=5)
    end = start + timedelta(hours=2)

    # Router payload exposes approval_id
    payload = BookingRequestCreatePayload(
        title="Show", start_utc=start, end_utc=end, hold_provisional=True, approval_id="app-1"
    )
    assert payload.approval_id == "app-1"

    # 1. No approval -> 409, no slot created
    svc, _ = _setup_provider_ops_service()
    with pytest.raises(HTTPException) as exc1:
        await svc.submit_booking_request(
            venue_id="ven-1", requester=org, title="Show", start_utc=start, end_utc=end, hold_provisional=True
        )
    assert exc1.value.status_code == 409
    svc.ops_repo.create_slot_atomic.assert_not_called()

    # 2/3/4. Expired / wrong user / reused approval -> fails closed, no slot created
    for err_detail in ("Approval expired.", "Approval does not belong to authorized user.", "Approval already consumed."):
        svc, _ = _setup_provider_ops_service()
        with patch(
            "app.services.pg_provider_ops_service.verify_persisted_approval",
            side_effect=HTTPException(status_code=409, detail=err_detail),
        ):
            with pytest.raises(HTTPException) as exc_bad:
                await svc.submit_booking_request(
                    venue_id="ven-1",
                    requester=org,
                    title="Show",
                    start_utc=start,
                    end_utc=end,
                    hold_provisional=True,
                    approval_id="app-bad",
                )
            assert exc_bad.value.status_code == 409
            svc.ops_repo.create_slot_atomic.assert_not_called()

    # 5. Valid approval -> creates PROVISIONAL_HOLD slot & consumes approval inside nested tx
    svc, tx_exited = _setup_provider_ops_service()
    with patch(
        "app.services.pg_provider_ops_service.verify_persisted_approval",
        new=AsyncMock(return_value=SimpleNamespace(id="app-ok")),
    ) as mock_verify:
        breq = await svc.submit_booking_request(
            venue_id="ven-1",
            requester=org,
            title="Show",
            start_utc=start,
            end_utc=end,
            hold_provisional=True,
            approval_id="app-ok",
        )
    assert breq.status == "PROVISIONAL"
    assert breq.slot_id == "slot-1"
    assert mock_verify.await_args.kwargs["consume"] is True
    assert mock_verify.await_args.kwargs["expected_resource_keys"] == {"venue_id": "ven-1"}
    assert tx_exited == [False]

    # 6. Slot creation failure -> nested tx rolls back (exc=True), 409 raised
    svc, tx_exited = _setup_provider_ops_service()
    svc.ops_repo.create_slot_atomic = AsyncMock(side_effect=VenueSlotConflictError("Slot conflict"))
    with patch(
        "app.services.pg_provider_ops_service.verify_persisted_approval",
        new=AsyncMock(return_value=SimpleNamespace(id="app-ok")),
    ):
        with pytest.raises(HTTPException) as exc_roll:
            await svc.submit_booking_request(
                venue_id="ven-1",
                requester=org,
                title="Show",
                start_utc=start,
                end_utc=end,
                hold_provisional=True,
                approval_id="app-ok",
            )
    assert exc_roll.value.status_code == 409
    assert tx_exited == [True]

    # 7. Non-mutating proposal (hold_provisional=False) still succeeds without approval_id
    svc, _ = _setup_provider_ops_service()
    req_only = await svc.submit_booking_request(
        venue_id="ven-1", requester=org, title="Proposal", start_utc=start, end_utc=end, hold_provisional=False
    )
    assert req_only.status == "REQUESTED"
    assert req_only.slot_id is None


@pytest.mark.asyncio
async def test_finding2_authoritative_pg_device_ownership_no_sqlite_fallback(tmp_path, monkeypatch):
    """Finding 2: PostgreSQL device ownership is authoritative when configured; no stale SQLite fallback."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "f2_split_brain.db"))
    init_db()

    # Seed device in SQLite owned by usr-alice as active
    with get_db() as conn:
        conn.execute(
            "INSERT INTO users (id, name, email, role, password_hash) VALUES (?, ?, ?, ?, ?);",
            ("usr-alice", "Alice", "alice@stage.test", "audience", "x"),
        )
        conn.execute(
            "INSERT INTO user_devices (id, user_id, device_name, platform, device_token_hash, is_active) VALUES (?, ?, ?, ?, ?, 1);",
            ("dev-1", "usr-alice", "Alice Mac", "darwin", "h1"),
        )
    record_audit_log(
        operation_id="op-1",
        user_id="usr-alice",
        device_id="dev-1",
        adapter_name="calendar",
        action="sync",
        idempotency_key="idem-f2",
        status="success",
        details={"booking_code": "BKG-1", "results": []},
    )

    def _pg_factory_returning(row_dict):
        pg_sess = AsyncMock()
        res_mock = MagicMock()
        res_mock.mappings.return_value.first.return_value = row_dict
        pg_sess.execute = AsyncMock(return_value=res_mock)
        pg_sess.__aenter__ = AsyncMock(return_value=pg_sess)
        pg_sess.__aexit__ = AsyncMock(return_value=None)
        return MagicMock(return_value=pg_sess)

    # 1. Correct owner & active in PG -> passes (even if absent in SQLite)
    with patch(
        "app.services.booking_productivity.get_session_factory",
        return_value=_pg_factory_returning({"id": "dev-pg-only", "user_id": "usr-bob", "is_active": True}),
    ):
        await _verify_authoritative_device_ownership("usr-bob", "dev-pg-only")

    # 2. Wrong owner in PG (even though SQLite says usr-alice owns dev-1) -> 403
    with patch(
        "app.services.booking_productivity.get_session_factory",
        return_value=_pg_factory_returning({"id": "dev-1", "user_id": "usr-other", "is_active": True}),
    ):
        with pytest.raises(HTTPException) as exc_wrong:
            await execute_booking_productivity_sync(
                user_id="usr-alice",
                approval_token="tok-1",
                idempotency_key="idem-f2",
                device_id="dev-1",
            )
        assert exc_wrong.value.status_code == 403

    # 3. Revoked/inactive in PG (even though active in SQLite) -> 403
    with patch(
        "app.services.booking_productivity.get_session_factory",
        return_value=_pg_factory_returning({"id": "dev-1", "user_id": "usr-alice", "is_active": False}),
    ):
        with pytest.raises(HTTPException) as exc_revoked:
            await _verify_authoritative_device_ownership("usr-alice", "dev-1")
        assert exc_revoked.value.status_code == 403

    # 4. Absent in PG (even though present in SQLite) -> 403
    with patch(
        "app.services.booking_productivity.get_session_factory",
        return_value=_pg_factory_returning(None),
    ):
        with pytest.raises(HTTPException) as exc_absent:
            await _verify_authoritative_device_ownership("usr-alice", "dev-1")
        assert exc_absent.value.status_code == 403

    # 5. PG repository error -> fail closed 503 (never falls back to SQLite)
    err_sess = AsyncMock()
    err_sess.execute = AsyncMock(side_effect=RuntimeError("PG down"))
    err_sess.__aenter__ = AsyncMock(return_value=err_sess)
    err_sess.__aexit__ = AsyncMock(return_value=None)
    with patch(
        "app.services.booking_productivity.get_session_factory",
        return_value=MagicMock(return_value=err_sess),
    ):
        with pytest.raises(HTTPException) as exc_down:
            await _verify_authoritative_device_ownership("usr-alice", "dev-1")
        assert exc_down.value.status_code == 503


@pytest.mark.asyncio
async def test_finding3_device_bridge_rejects_control_chars_before_consent():
    """Finding 3: Device bridge rejects control chars BEFORE _enforce_tool_consent_and_principal is called."""
    ctx = PairedDeviceContext(device_id="dev-1", user_id="usr-1")

    with patch(
        "app.mcp_server.device_bridge._enforce_tool_consent_and_principal",
        new=AsyncMock(),
    ) as mock_consent:
        # 1. Calendar event with \r\n injection in title -> 422 before consent
        with pytest.raises(HTTPException) as exc_cal:
            await create_calendar_event(
                CalendarEventRequest(
                    title="Show\r\nSUMMARY:Injected",
                    start_iso="2026-12-20T18:00:00Z",
                    end_iso="2026-12-20T20:00:00Z",
                    location="Main Hall",
                    consent_id="c-1",
                ),
                device_ctx=ctx,
            )
        assert exc_cal.value.status_code == 422
        mock_consent.assert_not_called()

        # 2. Local reminder with \u2028 -> 422 before consent
        with pytest.raises(HTTPException) as exc_rem:
            await create_local_reminder(
                LocalReminderRequest(
                    title="Valid Title",
                    target_datetime_iso="2026-12-20T17:00:00Z",
                    note="Note\u2028Injected",
                    consent_id="c-2",
                ),
                device_ctx=ctx,
            )
        assert exc_rem.value.status_code == 422
        mock_consent.assert_not_called()

        # 3. Maps navigation with \x00 -> 422 before consent
        with pytest.raises(HTTPException) as exc_map:
            await open_maps_navigation(
                MapsNavRequest(
                    venue_name="Hall\x00Name",
                    address="123 Main St",
                    city="Chennai",
                    consent_id="c-3",
                ),
                device_ctx=ctx,
            )
        assert exc_map.value.status_code == 422
        mock_consent.assert_not_called()

        # 4. Share pass with \n in event_title -> 422 before consent
        with pytest.raises(HTTPException) as exc_share:
            await share_pass(
                SharePassRequest(
                    booking_code="BKG-1",
                    verification_url="https://stage.live/verify-pass?t=abc",
                    event_title="Show\nInjected",
                    consent_id="c-4",
                ),
                device_ctx=ctx,
            )
        assert exc_share.value.status_code == 422
        mock_consent.assert_not_called()

        # 5. Clean calendar event passes exact payload to consent check (no post-consent transform)
        res = await create_calendar_event(
            CalendarEventRequest(
                title="Clean Concert",
                start_iso="2026-12-20T18:00:00Z",
                end_iso="2026-12-20T20:00:00Z",
                location="Main Hall",
                description="Acoustic evening",
                consent_id="c-5",
            ),
            device_ctx=ctx,
        )
        assert res["status"] == "success"
        mock_consent.assert_awaited_once()
        assert mock_consent.await_args.kwargs["action_payload"]["title"] == "Clean Concert"
