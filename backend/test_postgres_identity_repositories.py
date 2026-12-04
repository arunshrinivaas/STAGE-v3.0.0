"""Tests for PostgreSQL UserRepository and UserSessionRepository (Task 10B)."""
import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app import postgres as pg
from app.repositories import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
    UserAuthRecord,
    UserRecord,
    UserRepository,
    UserSessionRecord,
    UserSessionRepository,
)

LIVE_URL = os.getenv("LIVE_POSTGRES_TEST_URL") or "postgresql+asyncpg://arun@127.0.0.1:5432/stage_v3_mig_test"


def _sha256(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def test_unit_exception_propagation_and_no_repo_commit():
    session = MagicMock()
    session.execute = AsyncMock(side_effect=OperationalError("SELECT 1", {}, Exception("db down")))
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    user_repo = UserRepository(session)
    with pytest.raises(RepositoryQueryError) as exc_u:
        asyncio.run(user_repo.get_by_id("usr-1"))
    assert exc_u.value.__cause__ is not None

    sess_repo = UserSessionRepository(session)
    with pytest.raises(RepositoryQueryError) as exc_s:
        asyncio.run(sess_repo.get_by_id("sess-1"))
    assert exc_s.value.__cause__ is not None

    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_unit_duplicate_error_preserves_integrity_cause():
    session = MagicMock()
    orig = IntegrityError("INSERT", {}, Exception("duplicate key value violates unique constraint"))
    session.execute = AsyncMock(side_effect=orig)

    user_repo = UserRepository(session)
    with pytest.raises(DuplicateEntityError) as exc_info:
        asyncio.run(
            user_repo.create(
                user_id="usr-dup",
                name="Dup",
                email="dup@example.test",
                role="performer",
            )
        )
    assert exc_info.value.__cause__ is orig


@pytest.mark.skipif(
    not os.getenv("LIVE_POSTGRES_TEST_URL"),
    reason="LIVE_POSTGRES_TEST_URL not set; live identity repository suite skipped.",
)
def test_live_identity_repositories_full_lifecycle():
    url = os.environ["LIVE_POSTGRES_TEST_URL"]
    assert "stage_v3_mig_test" in url, "Live identity repo tests must target stage_v3_mig_test only."

    async def _run():
        pg._engine = None
        pg._session_factory = None
        engine = pg.init_postgres_engine(database_url=url)
        assert engine is not None
        factory = pg.get_session_factory()
        assert factory is not None

        uid1 = f"usr-t10b-{uuid.uuid4().hex[:8]}"
        uid2 = f"usr-t10b-{uuid.uuid4().hex[:8]}"
        email1 = f"  {uid1.upper()}@Example.Test  "
        norm_email1 = f"{uid1}@example.test"

        try:
            # 1. Create user & lookup by ID / normalized email / exists_by_email
            async with factory() as session:
                u_repo = UserRepository(session)
                created = await u_repo.create(
                    user_id=uid1,
                    name="Aarav Test",
                    email=email1,
                    role="performer",
                    password_hash="$2b$12$synthetic_bcrypt_hash",
                    bio="Original bio",
                )
                await session.commit()

            assert isinstance(created, UserRecord)
            assert not isinstance(created, UserAuthRecord)
            assert not hasattr(created, "password_hash")
            assert created.email == norm_email1

            async with factory() as session:
                u_repo = UserRepository(session)
                by_id = await u_repo.get_by_id(uid1)
                by_email = await u_repo.get_by_email(f"  {norm_email1.upper()} ")
                auth_rec = await u_repo.get_auth_by_email(norm_email1)
                exists = await u_repo.exists_by_email(norm_email1)
                missing = await u_repo.get_by_id("usr-nonexistent-t10b")

            assert by_id is not None and by_id.id == uid1
            assert by_email is not None and by_email.id == uid1
            assert isinstance(auth_rec, UserAuthRecord)
            assert auth_rec.password_hash == "$2b$12$synthetic_bcrypt_hash"
            assert exists is True
            assert missing is None

            # 2. Duplicate identity handling (case-insensitive email & duplicate ID)
            with pytest.raises(DuplicateEntityError) as dup_exc:
                async with factory() as session:
                    u_repo = UserRepository(session)
                    await u_repo.create(
                        user_id=uid2,
                        name="Dup Email",
                        email=norm_email1.upper(),
                        role="audience",
                    )
                    await session.commit()
            assert isinstance(dup_exc.value.__cause__, IntegrityError)

            # 3. Profile update
            async with factory() as session:
                u_repo = UserRepository(session)
                updated = await u_repo.update_profile(
                    uid1,
                    name="Aarav Updated",
                    bio="Updated bio",
                    avatar_url="https://example.test/a.png",
                )
                await session.commit()
            assert updated is not None
            assert updated.name == "Aarav Updated"
            assert updated.bio == "Updated bio"
            assert updated.avatar_url == "https://example.test/a.png"

            # 4. Transaction rollback test (uncommitted user insert disappears on rollback)
            async with factory() as session:
                u_repo = UserRepository(session)
                await u_repo.create(
                    user_id=uid2,
                    name="Rollback User",
                    email=f"{uid2}@example.test",
                    role="audience",
                )
                await session.rollback()

            async with factory() as session:
                u_repo = UserRepository(session)
                assert await u_repo.get_by_id(uid2) is None

            # 5. Session creation, no plaintext token stored, token_hash lookup
            now = datetime.now(timezone.utc)
            raw_tok_1 = f"stg_tok_{uuid.uuid4().hex}"
            raw_tok_2 = f"stg_tok_{uuid.uuid4().hex}"
            raw_tok_exp = f"stg_tok_{uuid.uuid4().hex}"
            h1, h2, h_exp = _sha256(raw_tok_1), _sha256(raw_tok_2), _sha256(raw_tok_exp)
            sid1 = f"sess-{uuid.uuid4().hex[:8]}"
            sid2 = f"sess-{uuid.uuid4().hex[:8]}"
            sid_exp = f"sess-{uuid.uuid4().hex[:8]}"

            async with factory() as session:
                s_repo = UserSessionRepository(session)
                s1 = await s_repo.create_session(
                    session_id=sid1,
                    user_id=uid1,
                    token_hash=h1,
                    role="performer",
                    expires_at=now + timedelta(days=14),
                )
                await s_repo.create_session(
                    session_id=sid2,
                    user_id=uid1,
                    token_hash=h2,
                    role="performer",
                    expires_at=now + timedelta(days=14),
                )
                await s_repo.create_session(
                    session_id=sid_exp,
                    user_id=uid1,
                    token_hash=h_exp,
                    role="performer",
                    expires_at=now - timedelta(minutes=5),
                )
                await session.commit()

            assert isinstance(s1, UserSessionRecord)
            assert s1.token_hash == h1

            # Verify legacy `token` column is NULL (no plaintext token stored)
            async with factory() as session:
                raw_col = (
                    await session.execute(
                        text("SELECT token FROM user_sessions WHERE id = :sid"),
                        {"sid": sid1},
                    )
                ).scalar()
                assert raw_col is None

                s_repo = UserSessionRepository(session)
                found_s1 = await s_repo.get_by_token_hash(h1)
                found_by_id = await s_repo.get_by_id(sid1)
                expired_rejected = await s_repo.get_by_token_hash(h_exp, active_only=True)
                expired_audit = await s_repo.get_by_token_hash(h_exp, active_only=False)
                active_list = await s_repo.get_active_sessions_for_user(uid1)

            assert found_s1 is not None and found_s1.id == sid1
            assert found_by_id is not None and found_by_id.user_id == uid1
            assert expired_rejected is None
            assert expired_audit is not None and expired_audit.id == sid_exp
            assert {s.id for s in active_list} == {sid1, sid2}

            # 6. Update last_used_at
            ts_used = now - timedelta(seconds=1)
            async with factory() as session:
                s_repo = UserSessionRepository(session)
                touched = await s_repo.update_last_used(sid1, timestamp=ts_used)
                await session.commit()
            assert touched is not None and touched.last_used_at is not None

            # 7. Individual session revocation & revoked rejection
            async with factory() as session:
                s_repo = UserSessionRepository(session)
                revoked = await s_repo.revoke_session(sid1, reason="logout")
                await session.commit()
            assert revoked is not None and revoked.revoked_at is not None
            assert revoked.revoked_reason == "logout"

            async with factory() as session:
                s_repo = UserSessionRepository(session)
                assert await s_repo.get_by_token_hash(h1, active_only=True) is None
                active_after_one = await s_repo.get_active_sessions_for_user(uid1)
            assert [s.id for s in active_after_one] == [sid2]

            # 8. Revoke all remaining sessions for user
            async with factory() as session:
                s_repo = UserSessionRepository(session)
                revoked_count = await s_repo.revoke_all_for_user(uid1, reason="password_change")
                await session.commit()
            assert revoked_count >= 1

            async with factory() as session:
                s_repo = UserSessionRepository(session)
                assert await s_repo.get_active_sessions_for_user(uid1) == []

            # 9. FK integrity check (session for nonexistent user fails)
            with pytest.raises(RepositoryIntegrityError):
                async with factory() as session:
                    s_repo = UserSessionRepository(session)
                    await s_repo.create_session(
                        session_id=f"sess-fk-{uuid.uuid4().hex[:6]}",
                        user_id="usr-nonexistent-fk",
                        token_hash=_sha256("x"),
                        role="audience",
                        expires_at=now + timedelta(days=1),
                    )
                    await session.commit()
        finally:
            async with engine.begin() as conn:
                await conn.execute(text("DELETE FROM users WHERE id IN (:u1, :u2)"), {"u1": uid1, "u2": uid2})
            await pg.dispose_postgres_engine()

    asyncio.run(_run())
