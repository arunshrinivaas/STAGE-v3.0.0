"""Add Gmail incremental history_cursor and CSRF-protected communication_oauth_states (Task 21C.1).

Revision ID: 0009_gmail_history_sync
Revises: 0008_autonomous_communications
Create Date: 2026-12-04 10:12:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_gmail_history_sync"
down_revision: Union[str, Sequence[str], None] = "0008_autonomous_communications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("communication_accounts", sa.Column("history_cursor", sa.Text(), nullable=True))
    op.add_column(
        "communication_accounts",
        sa.Column("last_history_sync_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "communication_oauth_states",
        sa.Column("state", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.Text(), server_default=sa.text("'gmail'"), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_oauth_states_user", "communication_oauth_states", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_comm_oauth_states_user", table_name="communication_oauth_states")
    op.drop_table("communication_oauth_states")
    op.drop_column("communication_accounts", "last_history_sync_at")
    op.drop_column("communication_accounts", "history_cursor")
