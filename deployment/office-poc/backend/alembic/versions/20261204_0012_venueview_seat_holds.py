"""Add venueview_holds table for concurrency-safe temporary seat & GA holds (Task 22C).

Revision ID: 0012_venueview_seat_holds
Revises: 0011_venueview_foundation
Create Date: 2026-12-04 12:50:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012_venueview_seat_holds"
down_revision = "0011_venueview_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "venueview_holds",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("admission_type", sa.Text(), nullable=False),
        sa.Column("seat_ids_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_vv_hold_qty_pos"),
        sa.CheckConstraint("status IN ('active', 'confirmed', 'released', 'expired')", name="ck_vv_hold_status"),
        sa.UniqueConstraint("user_id", "event_id", "idempotency_key", name="uq_vv_hold_user_event_idem"),
    )
    op.create_index("ix_vv_holds_event_status", "venueview_holds", ["event_id", "status"])
    op.create_index("ix_vv_holds_user_event", "venueview_holds", ["user_id", "event_id"])


def downgrade() -> None:
    op.drop_index("ix_vv_holds_user_event", table_name="venueview_holds")
    op.drop_index("ix_vv_holds_event_status", table_name="venueview_holds")
    op.drop_table("venueview_holds")
