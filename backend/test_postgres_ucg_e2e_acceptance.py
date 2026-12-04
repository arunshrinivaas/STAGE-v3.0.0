"""UCG Local Device Daemon & Real macOS Calendar/Reminders E2E Acceptance Tests (Task 21B.1)."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import uvicorn
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.postgres as pg_mod
from app.database import get_db, init_db
from app.main import app
from app.repositories.users import UserRepository
from app.services.pg_scheduling_engine import AutonomousSchedulingService
from app.ucg.gateway import ucg_gateway
from app.ucg.security import (
    authenticate_device_token,
    confirm_pairing_code,
    create_pairing_code_for_user,
    revoke_device,
)
from daemon.stage_daemon import STAGELocalDaemon


def _get_live_url() -> str | None:
    return os.getenv("LIVE_POSTGRES_TEST_URL")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _cleanup_sqlite_device(device_id: str, user_id: str) -> None:
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM device_adapter_permissions WHERE device_id = ?;", (device_id,))
        cur.execute("DELETE FROM user_devices WHERE id = ?;", (device_id,))
        cur.execute("DELETE FROM users WHERE id = ?;", (user_id,))


async def _cleanup_pg_user(user_id: str) -> None:
    factory = pg_mod.get_session_factory()
    if factory is None:
        return
    async with factory() as session:
        await session.execute(text("DELETE FROM agentic_schedule_items WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_schedules WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_tasks WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM agentic_policies WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM user_reminders WHERE user_id = :uid"), {"uid": user_id})
        await session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
        await session.commit()


class _ServerHandle:
    def __init__(self, port: int) -> None:
        self.port = port
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self.server = uvicorn.Server(config)
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "_ServerHandle":
        self._task = asyncio.create_task(self.server.serve())
        for _ in range(60):
            if self.server.started:
                break
            await asyncio.sleep(0.1)
        return self

    async def __aexit__(self, *args: object) -> None:
        self.server.should_exit = True
        if self._task is not None:
            await self._task


async def _run_daemon_ws_loop(daemon: STAGELocalDaemon, ready_evt: asyncio.Event) -> None:
    import websockets

    ws_url = f"{daemon.gateway_url}/api/ucg/ws?token={daemon.token}"
    async with websockets.connect(ws_url, proxy=None) as ws:
        daemon.ws = ws
        ready_evt.set()
        try:
            async for raw_msg in ws:
                reply = await daemon.handle_message(raw_msg)
                if reply:
                    await ws.send(reply)
        except asyncio.CancelledError:
            pass
        finally:
            daemon.ws = None


@pytest.mark.asyncio
async def test_ucg_daemon_lifecycle_ws_permissions_disconnect_reconnect(monkeypatch, tmp_path):
    """Verify pairing, WS auth, heartbeat, capabilities, scope revocation, disconnect/reconnect & idempotency."""
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL UCG E2E tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ucg_mock_test.db"))
    monkeypatch.setenv("KAFKA_ENABLED", "false")
    init_db()
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-ucg-{uuid.uuid4().hex[:8]}"
    device_id = ""
    port = _find_free_port()

    try:
        # Ensure user exists in both SQLite (for UCG device FK) and PostgreSQL
        with get_db() as conn:
            conn.cursor().execute(
                "INSERT INTO users (id, name, email, role, password_hash) VALUES (?, ?, ?, ?, ?);",
                (uid, "UCG Test Organiser", f"{uid}@example.com", "organiser", "x"),
            )
        async with factory() as session:
            user = await UserRepository(session).create(
                user_id=uid,
                name="UCG Test Organiser",
                email=f"{uid}@example.com",
                password_hash="x",
                role="organiser",
                username=uid,
            )
            await session.commit()

        # 1. Pair device
        code, _, _ = create_pairing_code_for_user(user_id=uid, device_name="Test-MacBook", platform="darwin")
        pair_res = confirm_pairing_code(
            pairing_code=code,
            device_name="Test-MacBook",
            platform="darwin",
            capabilities={"calendar": {"supported": True}, "reminders": {"supported": True}},
        )
        assert pair_res is not None
        device_id, paired_uid, raw_token = pair_res
        assert paired_uid == uid
        assert authenticate_device_token(raw_token) is not None

        async with _ServerHandle(port):
            daemon = STAGELocalDaemon(
                gateway_url=f"ws://127.0.0.1:{port}",
                token=raw_token,
                device_name="Test-MacBook",
                mock_mode=True,
            )
            daemon.device_id = device_id
            ready = asyncio.Event()
            ws_task = asyncio.create_task(_run_daemon_ws_loop(daemon, ready))
            await asyncio.wait_for(ready.wait(), timeout=5.0)
            await asyncio.sleep(0.1)

            # 2. Verify gateway connection + capabilities + heartbeat
            assert ucg_gateway.is_device_connected(device_id)
            caps = await ucg_gateway.dispatch(device_id, "capabilities", {})
            assert "calendar" in caps["adapters"]
            pong_raw = await daemon.handle_message(json.dumps({"method": "ping"}))
            assert pong_raw is not None and json.loads(pong_raw)["method"] == "pong"

            # 3. Create schedule and revoke calendar mutate permission -> must fail with PermissionError
            async with factory() as session:
                svc = AutonomousSchedulingService(session)
                sched, items = await svc.create_schedule_from_objective(
                    current_user=user,
                    objective="Concert on 2026-12-24. Remind me 5 days before about sound check. Add to Apple Calendar.",
                    timezone_name="Asia/Kolkata",
                )
                target_item = next(it for it in items if it.target_adapter in ("calendar", "both"))

                # Revoke mutate permission in SQLite
                with get_db() as conn:
                    conn.cursor().execute(
                        "UPDATE device_adapter_permissions SET allow_mutate = 0 WHERE device_id = ? AND adapter_name = 'calendar';",
                        (device_id,),
                    )
                failed = await svc.sync_schedule_item(
                    item_id=target_item.id,
                    current_user=user,
                    auto_approve_for_authorized_step=True,
                )
                assert failed.sync_status == "FAILED"
                assert "lacks mutate permission" in (failed.last_error or "").lower()

                # Restore mutate permission & disconnect daemon -> must fail cleanly
                with get_db() as conn:
                    conn.cursor().execute(
                        "UPDATE device_adapter_permissions SET allow_mutate = 1 WHERE device_id = ? AND adapter_name = 'calendar';",
                        (device_id,),
                    )
                ws_task.cancel()
                try:
                    await ws_task
                except asyncio.CancelledError:
                    pass
                await asyncio.sleep(0.1)
                assert not ucg_gateway.is_device_connected(device_id)

                disconnected_fail = await svc.sync_schedule_item(
                    item_id=target_item.id,
                    current_user=user,
                    auto_approve_for_authorized_step=True,
                )
                assert disconnected_fail.sync_status == "FAILED"

                # 4. Reconnect daemon -> retry succeeds and stores external ID without duplicates
                ready2 = asyncio.Event()
                ws_task2 = asyncio.create_task(_run_daemon_ws_loop(daemon, ready2))
                await asyncio.wait_for(ready2.wait(), timeout=5.0)
                await asyncio.sleep(0.1)

                synced = await svc.sync_schedule_item(
                    item_id=target_item.id,
                    current_user=user,
                    auto_approve_for_authorized_step=True,
                )
                assert synced.sync_status == "SYNCED"
                assert synced.external_calendar_id is not None

                # Idempotent retry does not duplicate
                before_count = len(daemon.calendar_adapter._mock_events)
                await svc.sync_schedule_item(
                    item_id=target_item.id,
                    current_user=user,
                    auto_approve_for_authorized_step=True,
                )
                assert len(daemon.calendar_adapter._mock_events) == before_count
                await session.commit()

            ws_task2.cancel()
            try:
                await ws_task2
            except asyncio.CancelledError:
                pass
            assert revoke_device(device_id=device_id, user_id=uid)
            assert authenticate_device_token(raw_token) is None
    finally:
        if device_id:
            _cleanup_sqlite_device(device_id, uid)
        await _cleanup_pg_user(uid)
        await pg_mod.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_real_macos_calendar_and_reminders_via_ucg_daemon(monkeypatch, tmp_path):
    """Live macOS Calendar + Reminders E2E test over UCG WebSocket with strict isolated cleanup."""
    if sys.platform != "darwin":
        pytest.skip("Real macOS Calendar/Reminders test requires darwin.")
    live_url = _get_live_url()
    if not live_url:
        pytest.skip("Set LIVE_POSTGRES_TEST_URL to run live PostgreSQL UCG E2E tests.")

    monkeypatch.setenv("DATABASE_URL", live_url)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ucg_live_test.db"))
    monkeypatch.setenv("KAFKA_ENABLED", "false")
    init_db()
    await pg_mod.dispose_postgres_engine()
    pg_mod.init_postgres_engine()
    factory = pg_mod.get_session_factory()
    assert factory is not None

    uid = f"usr-mac-{uuid.uuid4().hex[:8]}"
    device_id = ""
    created_cal_ids: list[str] = []
    created_rem_ids: list[str] = []
    port = _find_free_port()

    with get_db() as conn:
        conn.cursor().execute(
            "INSERT INTO users (id, name, email, role, password_hash) VALUES (?, ?, ?, ?, ?);",
            (uid, "Live macOS Test", f"{uid}@example.com", "organiser", "x"),
        )
    async with factory() as session:
        user = await UserRepository(session).create(
            user_id=uid,
            name="Live macOS Test",
            email=f"{uid}@example.com",
            password_hash="x",
            role="organiser",
            username=uid,
        )
        await session.commit()

    code, _, _ = create_pairing_code_for_user(user_id=uid, device_name="Live-MacBook", platform="darwin")
    pair_res = confirm_pairing_code(pairing_code=code, device_name="Live-MacBook", platform="darwin")
    assert pair_res is not None
    device_id, _, raw_token = pair_res

    daemon = STAGELocalDaemon(
        gateway_url=f"ws://127.0.0.1:{port}",
        token=raw_token,
        device_name="Live-MacBook",
        mock_mode=False,
    )
    daemon.device_id = device_id

    try:
        async with _ServerHandle(port):
            ready = asyncio.Event()
            ws_task = asyncio.create_task(_run_daemon_ws_loop(daemon, ready))
            await asyncio.wait_for(ready.wait(), timeout=5.0)
            await asyncio.sleep(0.1)

            # 1. Real Apple Calendar: create -> read/search -> update -> conflict check -> delete
            ist = ZoneInfo("Asia/Kolkata")
            start_dt = (datetime.now(ist) + timedelta(days=20)).replace(hour=15, minute=0, second=0, microsecond=0)
            end_dt = start_dt + timedelta(hours=2)
            cal_create = await ucg_gateway.dispatch(
                device_id,
                "calendar.create_event",
                {
                    "title": "[STAGE_TEST_21B1] Concert Prep Check",
                    "start_iso": start_dt.isoformat(),
                    "end_iso": end_dt.isoformat(),
                    "description": "Automated isolated test event",
                    "calendar_name": "Calendar",
                },
            )
            cal_id = cal_create.get("event_id")
            assert cal_id
            created_cal_ids.append(cal_id)

            cal_upd = await ucg_gateway.dispatch(
                device_id,
                "calendar.update_event",
                {
                    "event_id": cal_id,
                    "title": "[STAGE_TEST_21B1] Concert Prep Check (Updated)",
                },
            )
            assert cal_upd["status"] == "updated"

            conflict_res = await ucg_gateway.dispatch(
                device_id,
                "calendar.check_conflicts",
                {
                    "start_iso": start_dt.isoformat(),
                    "end_iso": end_dt.isoformat(),
                    "calendar_name": "Calendar",
                },
            )
            assert isinstance(conflict_res.get("has_conflict"), bool)

            # 2. Real Apple Reminders: create -> update -> complete -> delete
            rem_create = await ucg_gateway.dispatch(
                device_id,
                "reminders.create_reminder",
                {
                    "title": "[STAGE_TEST_21B1] Verify Civic Permit",
                    "notes": "Automated isolated test reminder",
                    "due_date_iso": start_dt.isoformat(),
                    "priority": 1,
                    "list_name": "Reminders",
                },
            )
            rem_id = rem_create.get("reminder_id")
            assert rem_id
            created_rem_ids.append(rem_id)

            rem_upd = await ucg_gateway.dispatch(
                device_id,
                "reminders.update_reminder",
                {
                    "reminder_id": rem_id,
                    "title": "[STAGE_TEST_21B1] Verify Civic Permit (Updated)",
                    "due_date_iso": (start_dt + timedelta(days=1)).isoformat(),
                },
            )
            assert rem_upd["status"] == "updated"

            rem_comp = await ucg_gateway.dispatch(
                device_id,
                "reminders.complete_reminder",
                {"reminder_id": rem_id},
            )
            assert rem_comp["status"] == "completed"

            # Clean up ONLY the isolated test records created above
            for cid in list(created_cal_ids):
                del_cal = await ucg_gateway.dispatch(
                    device_id, "calendar.delete_event", {"event_id": cid, "confirm": True}
                )
                assert del_cal["status"] == "deleted"
                created_cal_ids.remove(cid)

            for rid in list(created_rem_ids):
                del_rem = await ucg_gateway.dispatch(
                    device_id, "reminders.delete_reminder", {"reminder_id": rid, "confirm": True}
                )
                assert del_rem["status"] == "deleted"
                created_rem_ids.remove(rid)

            ws_task.cancel()
            try:
                await ws_task
            except asyncio.CancelledError:
                pass
    finally:
        # Best-effort cleanup if test aborted before explicit deletion
        for cid in created_cal_ids:
            try:
                await daemon.calendar_adapter.delete_event({"event_id": cid, "confirm": True})
            except Exception:
                pass
        for rid in created_rem_ids:
            try:
                await daemon.reminders_adapter.delete_reminder({"reminder_id": rid, "confirm": True})
            except Exception:
                pass
        if device_id:
            _cleanup_sqlite_device(device_id, uid)
        await _cleanup_pg_user(uid)
        await pg_mod.dispose_postgres_engine()
