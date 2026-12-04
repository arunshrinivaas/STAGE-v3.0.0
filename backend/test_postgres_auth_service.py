"""Comprehensive tests for Task 10C PostgreSQL authentication service & v3 endpoints."""
import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import postgres as pg
from app.repositories import UserRepository
from app.routers.v3_auth import router as v3_auth_router
from app.services.pg_auth import (
    PostgresAuthService,
    get_pg_current_user,
    hash_bearer_token,
    require_pg_role,
)


def _legacy_sha256_hash(plain: str) -> str:
    salt = "stage_live_platform_salt_2026"
    return hashlib.sha256(f"{salt}_{plain}".encode("utf-8")).hexdigest()


def _build_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v3_auth_router)

    @app.get("/api/v3/admin-only")
    async def admin_only(user=Depends(require_pg_role(["admin"]))):
        return {"ok": True, "user_id": user.id, "role": user.role}

    @app.get("/api/v3/performer-only")
    async def performer_only(user=Depends(require_pg_role(["performer"]))):
        return {"ok": True, "user_id": user.id, "role": user.role}

    return app


def test_pg_unavailable_fails_closed_without_sqlite_fallback(monkeypatch):
    monkeypatch.setattr(pg, "_session_factory", None)
    app = _build_test_app()
    client = TestClient(app)

    r_login = client.post(
        "/api/v3/auth/login",
        json={"email": "anyone@example.test", "password": "secret"},
    )
    assert r_login.status_code == 503

    r_me = client.get("/api/v3/auth/me", headers={"Authorization": "Bearer stg_tok_fake"})
    assert r_me.status_code == 503


def test_role_header_spoofing_rejected_401(monkeypatch):
    # Even if PG is configured, X-STAGE-Role and ADMIN_DEV_SECRET must be rejected (401)
    dummy_session = MagicMock()
    dummy_session.commit = AsyncMock()
    dummy_session.rollback = AsyncMock()

    class _DummyCM:
        async def __aenter__(self):
            return dummy_session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pg, "_session_factory", lambda: _DummyCM())
    app = _build_test_app()
    client = TestClient(app)

    r1 = client.get("/api/v3/auth/me", headers={"X-STAGE-Role": "performer"})
    assert r1.status_code == 401

    r2 = client.get(
        "/api/v3/admin-only",
        headers={
            "X-STAGE-Role": "admin",
            "X-STAGE-Admin-Secret": "stage_admin_key_2026",
        },
    )
    assert r2.status_code == 401


@pytest.mark.skipif(
    not os.getenv("LIVE_POSTGRES_TEST_URL"),
    reason="LIVE_POSTGRES_TEST_URL not set; live PostgreSQL auth service suite skipped.",
)
def test_live_pg_auth_end_to_end_and_security():
    url = os.environ["LIVE_POSTGRES_TEST_URL"]
    assert "stage_v3_mig_test" in url, "Live auth tests must target stage_v3_mig_test only."

    async def _run():
        pg._engine = None
        pg._session_factory = None
        engine = pg.init_postgres_engine(database_url=url)
        assert engine is not None

        app = _build_test_app()
        transport = httpx.ASGITransport(app=app)
        tag = uuid.uuid4().hex[:8]
        perf_email = f"t10c_perf_{tag}@example.test"
        legacy_email = f"t10c_legacy_{tag}@example.test"
        legacy_uid = f"usr-leg-{tag}"
        created_emails = [perf_email, legacy_email]

        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Privilege escalation on self-registration rejected (403)
                r_admin_reg = await client.post(
                    "/api/v3/auth/register",
                    json={
                        "name": "Evil Admin",
                        "email": f"evil_{tag}@example.test",
                        "password": "password123",
                        "role": "admin",
                    },
                )
                assert r_admin_reg.status_code == 403

                # 2. Registration success (opaque stg_tok_, SHA-256 hash stored, token=NULL)
                r_reg = await client.post(
                    "/api/v3/auth/register",
                    json={
                        "name": "Performer One",
                        "email": perf_email,
                        "password": "InitialPass123",
                        "role": "performer",
                        "bio": "Acoustic sitar",
                    },
                )
                assert r_reg.status_code == 201
                reg_data = r_reg.json()
                tok1 = reg_data["token"]
                uid1 = reg_data["user"]["id"]
                assert tok1.startswith("stg_tok_")
                assert reg_data["user"]["role"] == "performer"

                # 3. Duplicate registration rejected (400)
                r_dup = await client.post(
                    "/api/v3/auth/register",
                    json={
                        "name": "Dup",
                        "email": perf_email.upper(),
                        "password": "InitialPass123",
                        "role": "audience",
                    },
                )
                assert r_dup.status_code == 400

                # 4. Verify SHA-256 token_hash & NULL plaintext token in PostgreSQL
                factory = pg.get_session_factory()
                async with factory() as sess:
                    row = (
                        await sess.execute(
                            text(
                                "SELECT token, token_hash, expires_at, created_at "
                                "FROM user_sessions WHERE user_id = :uid"
                            ),
                            {"uid": uid1},
                        )
                    ).mappings().first()
                    assert row is not None
                    assert row["token"] is None
                    assert row["token_hash"] == hash_bearer_token(tok1)
                    delta = row["expires_at"] - row["created_at"]
                    assert 13 <= delta.days <= 14

                # 5. Authenticated /me + role enforcement
                r_me = await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok1}"})
                assert r_me.status_code == 200
                assert r_me.json()["id"] == uid1

                assert (await client.get("/api/v3/performer-only", headers={"Authorization": f"Bearer {tok1}"})).status_code == 200
                assert (await client.get("/api/v3/admin-only", headers={"Authorization": f"Bearer {tok1}"})).status_code == 403

                # 6. Profile update (owner derived from authenticated token)
                r_prof = await client.put(
                    "/api/v3/users/me/profile",
                    headers={"Authorization": f"Bearer {tok1}"},
                    json={"name": "Performer Updated", "bio": "Updated bio"},
                )
                assert r_prof.status_code == 200
                assert r_prof.json()["name"] == "Performer Updated"
                assert r_prof.json()["bio"] == "Updated bio"

                # 7. Login wrong password (401) & correct bcrypt password (200)
                r_bad = await client.post(
                    "/api/v3/auth/login",
                    json={"email": perf_email, "password": "WrongPassword"},
                )
                assert r_bad.status_code == 401

                r_login = await client.post(
                    "/api/v3/auth/login",
                    json={"email": perf_email, "password": "InitialPass123"},
                )
                assert r_login.status_code == 200
                tok2 = r_login.json()["token"]
                assert tok2.startswith("stg_tok_") and tok2 != tok1

                # 8. Logout revokes tok2; subsequent use rejected (401), tok1 still valid
                r_out = await client.post("/api/v3/auth/logout", headers={"Authorization": f"Bearer {tok2}"})
                assert r_out.status_code == 200
                assert (await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok2}"})).status_code == 401
                assert (await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok1}"})).status_code == 200

                # 9. Password change: wrong current password rejected (400), valid change revokes all sessions
                r_pw_bad = await client.post(
                    "/api/v3/users/me/change-password",
                    headers={"Authorization": f"Bearer {tok1}"},
                    json={"current_password": "Wrong", "new_password": "NewSecurePass456"},
                )
                assert r_pw_bad.status_code == 400

                r_pw_ok = await client.post(
                    "/api/v3/users/me/change-password",
                    headers={"Authorization": f"Bearer {tok1}"},
                    json={"current_password": "InitialPass123", "new_password": "NewSecurePass456"},
                )
                assert r_pw_ok.status_code == 200
                assert r_pw_ok.json()["revoked_sessions"] >= 1

                # Old token tok1 is now revoked -> 401; old password fails -> 401; new password succeeds -> 200
                assert (await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok1}"})).status_code == 401
                assert (await client.post("/api/v3/auth/login", json={"email": perf_email, "password": "InitialPass123"})).status_code == 401
                r_new_login = await client.post("/api/v3/auth/login", json={"email": perf_email, "password": "NewSecurePass456"})
                assert r_new_login.status_code == 200

                # 10. Legacy salted SHA-256 password compatibility & expired session rejection
                async with factory() as sess:
                    u_repo = UserRepository(sess)
                    await u_repo.create(
                        user_id=legacy_uid,
                        name="Legacy User",
                        email=legacy_email,
                        role="audience",
                        password_hash=_legacy_sha256_hash("legacyPass99"),
                    )
                    exp_tok = f"stg_tok_exp_{tag}"
                    await sess.execute(
                        text(
                            "INSERT INTO user_sessions (id, token, user_id, token_hash, role, expires_at) "
                            "VALUES (:sid, NULL, :uid, :th, 'audience', :exp)"
                        ),
                        {
                            "sid": f"sess-exp-{tag}",
                            "uid": legacy_uid,
                            "th": hash_bearer_token(exp_tok),
                            "exp": datetime.now(timezone.utc) - timedelta(minutes=10),
                        },
                    )
                    await sess.commit()

                assert (await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {exp_tok}"})).status_code == 401

                r_leg_login = await client.post(
                    "/api/v3/auth/login",
                    json={"email": legacy_email, "password": "legacyPass99"},
                )
                assert r_leg_login.status_code == 200
                assert r_leg_login.json()["user"]["id"] == legacy_uid

                # 11. Transaction rollback test on update_password_hash
                async with factory() as sess:
                    u_repo = UserRepository(sess)
                    ok = await u_repo.update_password_hash(legacy_uid, "rolled_back_hash")
                    assert ok is True
                    await sess.rollback()
                async with factory() as sess:
                    u_repo = UserRepository(sess)
                    rec = await u_repo.get_auth_by_email(legacy_email)
                    assert rec is not None
                    assert rec.password_hash == _legacy_sha256_hash("legacyPass99")
        finally:
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM users WHERE email = ANY(:emails)"),
                    {"emails": created_emails},
                )
            await pg.dispose_postgres_engine()

    asyncio.run(_run())
