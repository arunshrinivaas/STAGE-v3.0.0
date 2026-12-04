"""Add PostgreSQL tables for CivicAssist Autonomous Permission Management (Task 21D).

Revision ID: 0010_civic_permission_cases
Revises: 0009_gmail_history_sync
Create Date: 2026-12-04 10:28:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_civic_permission_cases"
down_revision: Union[str, Sequence[str], None] = "0009_gmail_history_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "civic_permission_cases",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("schedule_id", sa.Text(), sa.ForeignKey("agentic_schedules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("jurisdiction", sa.Text(), nullable=True),
        sa.Column("authority_name", sa.Text(), nullable=True),
        sa.Column("authority_email", sa.Text(), nullable=True),
        sa.Column("permission_type", sa.Text(), server_default=sa.text("'event_civic_clearance'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'DISCOVERED'"), nullable=False),
        sa.Column("requirements_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("required_documents_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("missing_information_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("approval_evidence_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_civic_cases_user_status", "civic_permission_cases", ["user_id", "status"])
    op.create_index("ix_civic_cases_event", "civic_permission_cases", ["event_id"])
    op.create_index(
        "uq_civic_cases_user_idem",
        "civic_permission_cases",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "civic_permission_case_activities",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("case_id", sa.Text(), sa.ForeignKey("civic_permission_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("previous_status", sa.Text(), nullable=True),
        sa.Column("new_status", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_civic_case_activities_case", "civic_permission_case_activities", ["case_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_civic_case_activities_case", table_name="civic_permission_case_activities")
    op.drop_table("civic_permission_case_activities")
    op.drop_index("uq_civic_cases_user_idem", table_name="civic_permission_cases")
    op.drop_index("ix_civic_cases_event", table_name="civic_permission_cases")
    op.drop_index("ix_civic_cases_user_status", table_name="civic_permission_cases")
    op.drop_table("civic_permission_cases")
