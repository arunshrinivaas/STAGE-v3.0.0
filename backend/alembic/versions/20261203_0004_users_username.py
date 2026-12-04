"""Add nullable unique username column to users table.

Revision ID: 0004_users_username
Revises: 0003_identity_sessions
Create Date: 2026-12-03 21:05:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_users_username"
down_revision: Union[str, Sequence[str], None] = "0003_identity_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.Text(), nullable=True))

    # Guard against any pre-existing case-insensitive username collisions
    conn = op.get_bind()
    dup = conn.execute(
        sa.text(
            """
            SELECT LOWER(username) AS uname, COUNT(*) AS cnt
            FROM users
            WHERE username IS NOT NULL
            GROUP BY LOWER(username)
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if dup is not None:
        raise RuntimeError(
            f"Cannot create unique username index: duplicate username '{dup[0]}' exists."
        )

    op.execute(
        """
        CREATE UNIQUE INDEX uq_users_username_ci
        ON users (LOWER(username))
        WHERE username IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_username_ci")
    op.drop_column("users", "username")
