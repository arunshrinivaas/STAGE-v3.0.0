"""Add PostgreSQL tables for STAGE Autonomous Productivity & Scheduling Engine (Task 21B).

Revision ID: 0007_autonomous_scheduling
Revises: 0006_agentic_leases
Create Date: 2026-12-03 22:05:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_autonomous_scheduling"
down_revision: Union[str, Sequence[str], None] = "0006_agentic_leases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agentic_schedules",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("timezone", sa.Text(), server_default=sa.text("'Asia/Kolkata'"), nullable=False),
        sa.Column("anchor_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("working_hours_start", sa.Integer(), server_default=sa.text("9"), nullable=False),
        sa.Column("working_hours_end", sa.Integer(), server_default=sa.text("21"), nullable=False),
        sa.Column("allow_outside_working_hours", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'DRAFT'"), nullable=False),
        sa.Column("clarification_question", sa.Text(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_agentic_schedules_user_status", "agentic_schedules", ["user_id", "status"])
    op.create_index("ix_agentic_schedules_task_id", "agentic_schedules", ["task_id"])

    op.create_table(
        "agentic_schedule_items",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("schedule_id", sa.Text(), sa.ForeignKey("agentic_schedules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("step_id", sa.Text(), sa.ForeignKey("agentic_task_steps.id", ondelete="SET NULL"), nullable=True),
        sa.Column("item_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("offset_days", sa.Integer(), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("list_name", sa.Text(), nullable=True),
        sa.Column("calendar_name", sa.Text(), nullable=True),
        sa.Column("depends_on_item_ids", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("internal_reminder_id", sa.Text(), nullable=True),
        sa.Column("target_adapter", sa.Text(), server_default=sa.text("'internal'"), nullable=False),
        sa.Column("sync_status", sa.Text(), server_default=sa.text("'PLANNED'"), nullable=False),
        sa.Column("external_calendar_id", sa.Text(), nullable=True),
        sa.Column("external_reminder_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("approval_id", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("conflict_detected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("conflict_details", postgresql.JSONB(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_agentic_schedule_items_schedule", "agentic_schedule_items", ["schedule_id", "scheduled_at"])
    op.create_index("ix_agentic_schedule_items_user_sync", "agentic_schedule_items", ["user_id", "sync_status"])
    op.create_index(
        "uq_agentic_schedule_items_user_idem",
        "agentic_schedule_items",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_agentic_schedule_items_user_idem", table_name="agentic_schedule_items")
    op.drop_index("ix_agentic_schedule_items_user_sync", table_name="agentic_schedule_items")
    op.drop_index("ix_agentic_schedule_items_schedule", table_name="agentic_schedule_items")
    op.drop_table("agentic_schedule_items")
    op.drop_index("ix_agentic_schedules_task_id", table_name="agentic_schedules")
    op.drop_index("ix_agentic_schedules_user_status", table_name="agentic_schedules")
    op.drop_table("agentic_schedules")
