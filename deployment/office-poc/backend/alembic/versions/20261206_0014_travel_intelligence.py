"""Add travel intelligence provenance columns and user_travel_origins table (Task 25.6).

Revision ID: 0014_travel_intelligence
Revises: 0013_autonomous_journeys
Create Date: 2026-12-06 13:56:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0014_travel_intelligence"
down_revision = "0013_autonomous_journeys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("event_journeys", sa.Column("road_distance_km", sa.Numeric(10, 2), nullable=True))
    op.add_column("event_journeys", sa.Column("traffic_duration_min", sa.Integer(), nullable=True))
    op.add_column("event_journeys", sa.Column("travel_provider", sa.Text(), nullable=True))
    op.add_column("event_journeys", sa.Column("travel_calculated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "event_journeys",
        sa.Column("travel_provenance_status", sa.Text(), server_default=sa.text("'UNAVAILABLE'"), nullable=False),
    )
    op.add_column("event_journeys", sa.Column("travel_failure_reason", sa.Text(), nullable=True))

    op.create_table(
        "user_travel_origins",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origin_type", sa.Text(), server_default=sa.text("'home'"), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lng", sa.Float(), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("consent_granted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("origin_type IN ('home','work','custom')", name="ck_user_travel_origin_type"),
    )
    op.create_index("ix_user_travel_origins_user", "user_travel_origins", ["user_id", "is_default"])


def downgrade() -> None:
    op.drop_index("ix_user_travel_origins_user", table_name="user_travel_origins")
    op.drop_table("user_travel_origins")
    op.drop_column("event_journeys", "travel_failure_reason")
    op.drop_column("event_journeys", "travel_provenance_status")
    op.drop_column("event_journeys", "travel_calculated_at")
    op.drop_column("event_journeys", "travel_provider")
    op.drop_column("event_journeys", "traffic_duration_min")
    op.drop_column("event_journeys", "road_distance_km")
