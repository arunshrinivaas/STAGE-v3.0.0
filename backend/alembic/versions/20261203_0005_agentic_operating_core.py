"""Add PostgreSQL tables for STAGE Agentic Operating Core (Task 21A).

Revision ID: 0005_agentic_operating_core
Revises: 0004_users_username
Create Date: 2026-12-03 21:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_agentic_operating_core"
down_revision: Union[str, Sequence[str], None] = "0004_users_username"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agentic_tasks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'SUBMITTED'"), nullable=False),
        sa.Column("current_step_index", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default=sa.text("2"), nullable=False),
        sa.Column(
            "context_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("plan_summary", sa.Text(), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("execution_mode", sa.Text(), server_default=sa.text("'deterministic_adk'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('SUBMITTED', 'PLANNING', 'AWAITING_APPROVAL', 'READY', 'RUNNING', "
            "'VERIFYING', 'COMPLETED', 'FAILED', 'CANCELLED', 'PAUSED', 'REQUIRES_INPUT')",
            name="status",
        ),
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_agentic_tasks_user_idem
        ON agentic_tasks (user_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL
        """
    )
    op.create_index("idx_agentic_tasks_user_status", "agentic_tasks", ["user_id", "status", "created_at"])

    op.create_table(
        "agentic_task_steps",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("specialist_agent", sa.Text(), nullable=False),
        sa.Column("action_category", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=True),
        sa.Column(
            "depends_on_step_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "input_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("output_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'AWAITING_APPROVAL', 'READY', 'RUNNING', 'COMPLETED', "
            "'FAILED', 'SKIPPED', 'CANCELLED')",
            name="status",
        ),
    )
    op.create_index("idx_agentic_steps_task_order", "agentic_task_steps", ["task_id", "step_order"])

    op.create_table(
        "agentic_approvals",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.Text(), sa.ForeignKey("agentic_task_steps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_category", sa.Text(), nullable=False),
        sa.Column("specialist_agent", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("consequence", sa.Text(), nullable=False),
        sa.Column(
            "proposed_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="status",
        ),
    )
    op.create_index("idx_agentic_approvals_user_status", "agentic_approvals", ["user_id", "status", "created_at"])

    op.create_table(
        "agentic_policies",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), server_default=sa.text("'global'"), nullable=False),
        sa.Column("action_category", sa.Text(), nullable=False),
        sa.Column("autonomy_level", sa.Text(), server_default=sa.text("'REQUIRE_APPROVAL'"), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "conditions_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "autonomy_level IN ('AUTO_ALLOW', 'REQUIRE_APPROVAL', 'DENY')",
            name="autonomy_level",
        ),
    )
    op.create_index("idx_agentic_policies_user", "agentic_policies", ["user_id", "action_category"])

    op.create_table(
        "agentic_audit_logs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.Text(), nullable=True),
        sa.Column("approval_id", sa.Text(), nullable=True),
        sa.Column("policy_id", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("previous_status", sa.Text(), nullable=True),
        sa.Column("new_status", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_agentic_audit_task_created", "agentic_audit_logs", ["task_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_agentic_audit_task_created", table_name="agentic_audit_logs")
    op.drop_table("agentic_audit_logs")
    op.drop_index("idx_agentic_policies_user", table_name="agentic_policies")
    op.drop_table("agentic_policies")
    op.drop_index("idx_agentic_approvals_user_status", table_name="agentic_approvals")
    op.drop_table("agentic_approvals")
    op.drop_index("idx_agentic_steps_task_order", table_name="agentic_task_steps")
    op.drop_table("agentic_task_steps")
    op.drop_index("idx_agentic_tasks_user_status", table_name="agentic_tasks")
    op.execute("DROP INDEX IF EXISTS uq_agentic_tasks_user_idem")
    op.drop_table("agentic_tasks")
