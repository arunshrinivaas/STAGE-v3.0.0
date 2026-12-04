"""Extend user_sessions additively for hashed opaque bearer tokens and revocation.

Revision ID: 0003_identity_sessions
Revises: 0002_core_schema
Create Date: 2026-12-03 15:10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_identity_sessions"
down_revision: Union[str, Sequence[str], None] = "0002_core_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add additive columns as nullable first for safe backfill if rows exist
    op.add_column("user_sessions", sa.Column("id", sa.Text(), nullable=True))
    op.add_column("user_sessions", sa.Column("token_hash", sa.Text(), nullable=True))
    op.add_column(
        "user_sessions",
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_sessions",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("user_sessions", sa.Column("revoked_reason", sa.Text(), nullable=True))

    # 2. Deterministically backfill any pre-existing rows using built-in PostgreSQL sha256(bytea)
    op.execute(
        """
        UPDATE user_sessions
        SET id = COALESCE(id, 'sess_' || encode(sha256(convert_to(token, 'UTF8')), 'hex')),
            token_hash = COALESCE(token_hash, encode(sha256(convert_to(token, 'UTF8')), 'hex'))
        WHERE id IS NULL OR token_hash IS NULL;
        """
    )

    # 3. Enforce NOT NULL on id and token_hash
    op.alter_column("user_sessions", "id", nullable=False)
    op.alter_column("user_sessions", "token_hash", nullable=False)

    # 4. Move primary key from plaintext token to id, and allow token to be NULL
    op.drop_constraint("pk_user_sessions", "user_sessions", type_="primary")
    op.alter_column("user_sessions", "token", nullable=True)
    op.create_primary_key("pk_user_sessions", "user_sessions", ["id"])

    # 5. Add unique token_hash constraint and lookup/expiry/revocation indexes
    op.create_unique_constraint("uq_user_sessions_token_hash", "user_sessions", ["token_hash"])
    op.create_index(
        "idx_user_sessions_user_active",
        "user_sessions",
        ["user_id", "revoked_at", "expires_at"],
    )
    op.create_index("idx_user_sessions_expires_at", "user_sessions", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_user_sessions_expires_at", table_name="user_sessions")
    op.drop_index("idx_user_sessions_user_active", table_name="user_sessions")
    op.drop_constraint("uq_user_sessions_token_hash", "user_sessions", type_="unique")

    op.drop_constraint("pk_user_sessions", "user_sessions", type_="primary")
    op.execute("UPDATE user_sessions SET token = token_hash WHERE token IS NULL;")
    op.alter_column("user_sessions", "token", nullable=False)
    op.create_primary_key("pk_user_sessions", "user_sessions", ["token"])

    op.drop_column("user_sessions", "revoked_reason")
    op.drop_column("user_sessions", "revoked_at")
    op.drop_column("user_sessions", "last_used_at")
    op.drop_column("user_sessions", "token_hash")
    op.drop_column("user_sessions", "id")
