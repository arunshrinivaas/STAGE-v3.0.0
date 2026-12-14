"""Add principal_delegations table and step delegation_id column (Task 27.10).

Revision ID: 0022_principal_delegations
Revises: 0021_performer_ops
Create Date: 2026-12-08
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0022_principal_delegations"
down_revision: Union[str, Sequence[str], None] = "0021_performer_ops"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "principal_delegations",
        sa.Column("id", sa.String(length=80), primary_key=True),
        sa.Column("granting_user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("receiving_user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("specialist_agent", sa.String(length=64), nullable=False),
        sa.Column(
            "permitted_actions_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("resource_type", sa.String(length=64), nullable=True),
        sa.Column("resource_id", sa.String(length=120), nullable=True),
        sa.Column("objective_scope", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column(
            "consent_evidence_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "revocation_history_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'REVOKED', 'EXPIRED')",
            name="ck_principal_delegations_status",
        ),
    )
    op.create_index(
        "ix_principal_delegations_recv_target_status",
        "principal_delegations",
        ["receiving_user_id", "target_user_id", "status"],
    )
    op.create_index(
        "ix_principal_delegations_granting_status",
        "principal_delegations",
        ["granting_user_id", "status"],
    )

    op.add_column(
        "agentic_task_steps",
        sa.Column(
            "delegation_id",
            sa.String(length=80),
            sa.ForeignKey("principal_delegations.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("agentic_task_steps", "delegation_id")
    op.drop_index("ix_principal_delegations_granting_status", table_name="principal_delegations")
    op.drop_index("ix_principal_delegations_recv_target_status", table_name="principal_delegations")
    op.drop_table("principal_delegations")
