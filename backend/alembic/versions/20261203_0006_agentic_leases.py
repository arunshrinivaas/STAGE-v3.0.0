"""Add durable lease columns and execution_mode to agentic_tasks (Task 21A.1).

Revision ID: 0006_agentic_leases
Revises: 0005_agentic_operating_core
Create Date: 2026-12-03 21:50:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_agentic_leases"
down_revision: Union[str, Sequence[str], None] = "0005_agentic_operating_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agentic_tasks", sa.Column("locked_by", sa.Text(), nullable=True))
    op.add_column("agentic_tasks", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agentic_tasks", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_agentic_tasks_status_lease",
        "agentic_tasks",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_agentic_tasks_status_lease", table_name="agentic_tasks")
    op.drop_column("agentic_tasks", "heartbeat_at")
    op.drop_column("agentic_tasks", "lease_expires_at")
    op.drop_column("agentic_tasks", "locked_by")
