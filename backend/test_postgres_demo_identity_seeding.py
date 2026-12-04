from __future__ import annotations

import os
import re
import uuid

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app import postgres as pg
from app.repositories.exceptions import DuplicateEntityError
from app.repositories.users import UserRepository
from app.routers.v3_auth import router as v3_auth_router

EXPECTED_DEMO_ACCOUNTS = [
    ("usr-aarav", "aarav@stage.live", "aarav", "Aarav Mehta", "performer", "/avatars/aarav.svg"),
    ("usr-heritage", "priya@heritagestages.live", "priya", "Priya Sanghavi", "provider", "/avatars/priya.svg"),
    ("usr-rhea", "rhea.sen@example.com", "rhea.sen", "Rhea Sen", "audience", "/avatars/rhea.svg"),
    ("usr-delta", "organizer@deltamelody.org", "delta.melody", "Delta Melody Foundation", "organiser", "/avatars/delta-melody.svg"),
    ("usr-admin", "admin@stage.live", "admin", "STAGE Admin", "admin", "/avatars/stage-admin.svg"),
]


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _load_demo_password() -> str:
    seed_path = os.path.join(os.path.dirname(__file__), "app", "services", "seed_data.py")
    with open(seed_path, "r", encoding="utf-8") as fh:
        match = re.search(r'hash_password\("([^"]+)"\)', fh.read())
    assert match is not None, "Original demo password not found in seed_data.py"
    return match.group(1)


@pytest.mark.asyncio
async def test_live_five_demo_accounts_auth_avatars_and_username_uniqueness() -> None:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")

    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    demo_pw = _load_demo_password()
    app = FastAPI()
    app.include_router(v3_auth_router)

    temp_user_id = f"usr-uname-tmp-{uuid.uuid4().hex[:8]}"
    created_session_user_ids = [row[0] for row in EXPECTED_DEMO_ACCOUNTS]
    repo_root = os.path.dirname(os.path.dirname(__file__))

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for uid, email, username, display_name, role, avatar_path in EXPECTED_DEMO_ACCOUNTS:
                # 1. Local static avatar asset exists
                local_asset = os.path.join(repo_root, "frontend", "public", avatar_path.lstrip("/"))
                assert os.path.isfile(local_asset), f"Missing avatar asset: {local_asset}"

                # 2. Incorrect password rejected -> 401
                r_bad = await client.post(
                    "/api/v3/auth/login",
                    json={"email": email, "password": "IncorrectPassword!999"},
                )
                assert r_bad.status_code == 401

                # 3. Original password authenticates -> 200
                r_ok = await client.post(
                    "/api/v3/auth/login",
                    json={"email": email, "password": demo_pw},
                )
                assert r_ok.status_code == 200, r_ok.text
                data = r_ok.json()
                tok1 = data["token"]
                assert data["user"]["id"] == uid
                assert data["user"]["email"] == email
                assert data["user"]["username"] == username
                assert data["user"]["name"] == display_name
                assert data["user"]["role"] == role
                assert data["user"]["avatarUrl"] == avatar_path

                # 4. /api/v3/auth/me returns matching identity
                r_me = await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok1}"})
                assert r_me.status_code == 200
                me = r_me.json()
                assert me["id"] == uid
                assert me["email"] == email
                assert me["username"] == username
                assert me["name"] == display_name
                assert me["role"] == role
                assert me["avatarUrl"] == avatar_path

                # 5. Logout revokes session, revoked token rejected (401), fresh login succeeds
                r_out = await client.post("/api/v3/auth/logout", headers={"Authorization": f"Bearer {tok1}"})
                assert r_out.status_code == 200
                assert (
                    await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok1}"})
                ).status_code == 401

                r_relogin = await client.post(
                    "/api/v3/auth/login",
                    json={"email": email, "password": demo_pw},
                )
                assert r_relogin.status_code == 200
                tok2 = r_relogin.json()["token"]
                assert tok2 != tok1
                assert (
                    await client.get("/api/v3/auth/me", headers={"Authorization": f"Bearer {tok2}"})
                ).status_code == 200

        # 6. Case-insensitive username uniqueness enforced & backward-compatible nullable username works
        async with factory() as session:
            users_repo = UserRepository(session)
            with pytest.raises(DuplicateEntityError):
                await users_repo.create(
                    user_id=temp_user_id,
                    name="Duplicate Username",
                    email=f"dup-{uuid.uuid4().hex[:6]}@example.test",
                    username="AARAV",
                    role="audience",
                )
            await session.rollback()

            # Backward compatibility: creating a user without username (None) succeeds
            created_null = await users_repo.create(
                user_id=temp_user_id,
                name="No Username User",
                email=f"noname-{uuid.uuid4().hex[:6]}@example.test",
                role="audience",
            )
            assert created_null.username is None
            await session.commit()
    finally:
        async with factory() as session:
            await session.execute(
                text("DELETE FROM user_sessions WHERE user_id = ANY(:uids)"),
                {"uids": created_session_user_ids},
            )
            await session.execute(
                text("DELETE FROM users WHERE id = :uid"),
                {"uid": temp_user_id},
            )
            await session.commit()
        await pg.dispose_postgres_engine()
