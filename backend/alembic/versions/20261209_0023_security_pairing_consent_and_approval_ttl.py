"""Add durable MCP bridge pairing/consent tables and approval TTL/digest columns (Task 27.12.2).

Revision ID: 0023_sec_pairing_consent_ttl
Revises: 0022_principal_delegations
Create Date: 2026-12-09
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0023_sec_pairing_consent_ttl"
down_revision: Union[str, Sequence[str], None] = "0022_principal_delegations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mcp_bridge_pairing_challenges",
        sa.Column("challenge_id", sa.String(length=80), primary_key=True),
        sa.Column("challenge_hash", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.String(length=80), nullable=False),
        sa.Column("client_name", sa.String(length=120), nullable=False),
        sa.Column("session_id", sa.String(length=120), nullable=True),
        sa.Column("confirmed_by_user", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("consumed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index(
        "ix_mcp_bridge_pairing_challenges_user_device",
        "mcp_bridge_pairing_challenges",
        ["user_id", "device_id"],
    )

    op.create_table(
        "mcp_bridge_paired_devices",
        sa.Column("device_id", sa.String(length=80), primary_key=True),
        sa.Column("user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False, unique=True),
        sa.Column(
            "delegation_id",
            sa.String(length=80),
            sa.ForeignKey("principal_delegations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index(
        "ix_mcp_bridge_paired_devices_user",
        "mcp_bridge_paired_devices",
        ["user_id"],
    )

    op.create_table(
        "mcp_bridge_consents",
        sa.Column("id", sa.String(length=80), primary_key=True),
        sa.Column("user_id", sa.String(length=80), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.String(length=80), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("action_scope", sa.String(length=120), nullable=False),
        sa.Column("resource_id", sa.String(length=120), nullable=True),
        sa.Column("consent_digest", sa.String(length=128), nullable=False),
        sa.Column("single_use", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("consumed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index(
        "ix_mcp_bridge_consents_lookup",
        "mcp_bridge_consents",
        ["user_id", "device_id", "tool_name", "consumed", "revoked"],
    )

    op.add_column("agentic_approvals", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agentic_approvals", sa.Column("payload_digest", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("agentic_approvals", "payload_digest")
    op.drop_column("agentic_approvals", "expires_at")
    op.drop_index("ix_mcp_bridge_consents_lookup", table_name="mcp_bridge_consents")
    op.drop_table("mcp_bridge_consents")
    op.drop_index("ix_mcp_bridge_paired_devices_user", table_name="mcp_bridge_paired_devices")
    op.drop_table("mcp_bridge_paired_devices")
    op.drop_index("ix_mcp_bridge_pairing_challenges_user_device", table_name="mcp_bridge_pairing_challenges")
    op.drop_table("mcp_bridge_pairing_challenges")
