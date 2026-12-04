"""Add PostgreSQL tables for STAGE Autonomous Communications & Correspondence Engine (Task 21C).

Revision ID: 0008_autonomous_communications
Revises: 0007_autonomous_scheduling
Create Date: 2026-12-03 22:25:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_autonomous_communications"
down_revision: Union[str, Sequence[str], None] = "0007_autonomous_scheduling"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "communication_accounts",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.Text(), server_default=sa.text("'gmail'"), nullable=False),
        sa.Column("account_email", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("scopes_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'CONNECTED'"), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_accounts_user_status", "communication_accounts", ["user_id", "status"])

    op.create_table(
        "communication_contacts",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("channel", sa.Text(), server_default=sa.text("'email'"), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("verification_status", sa.Text(), server_default=sa.text("'UNVERIFIED'"), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_contacts_user_type", "communication_contacts", ["user_id", "contact_type"])

    op.create_table(
        "communication_threads",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Text(), sa.ForeignKey("communication_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_id", sa.Text(), nullable=True),
        sa.Column("provider_thread_id", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("recipient_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'ACTIVE'"), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_threads_user_task", "communication_threads", ["user_id", "task_id"])

    op.create_table(
        "communication_messages",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("thread_id", sa.Text(), sa.ForeignKey("communication_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Text(), sa.ForeignKey("communication_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.Text(), sa.ForeignKey("agentic_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("step_id", sa.Text(), sa.ForeignKey("agentic_task_steps.id", ondelete="SET NULL"), nullable=True),
        sa.Column("direction", sa.Text(), server_default=sa.text("'OUTBOUND'"), nullable=False),
        sa.Column("recipient_email", sa.Text(), nullable=True),
        sa.Column("recipient_name", sa.Text(), nullable=True),
        sa.Column("recipient_type", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("attachments_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("action_category", sa.Text(), server_default=sa.text("'external_email_send'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'DRAFTED'"), nullable=False),
        sa.Column("approval_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("provider_message_id", sa.Text(), nullable=True),
        sa.Column("provider_thread_id", sa.Text(), nullable=True),
        sa.Column("dispatch_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("classification", sa.Text(), nullable=True),
        sa.Column("extracted_metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("response_summary", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_messages_user_status", "communication_messages", ["user_id", "status"])
    op.create_index("ix_comm_messages_thread", "communication_messages", ["thread_id", "created_at"])
    op.create_index(
        "uq_comm_messages_user_idem",
        "communication_messages",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "communication_followups",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("thread_id", sa.Text(), sa.ForeignKey("communication_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.Text(), sa.ForeignKey("communication_messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("schedule_item_id", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_followups", sa.Integer(), server_default=sa.text("2"), nullable=False),
        sa.Column("min_interval_hours", sa.Integer(), server_default=sa.text("48"), nullable=False),
        sa.Column("business_hours_only", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("timezone", sa.Text(), server_default=sa.text("'Asia/Kolkata'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'SCHEDULED'"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_comm_followups_user_status", "communication_followups", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_comm_followups_user_status", table_name="communication_followups")
    op.drop_table("communication_followups")
    op.drop_index("uq_comm_messages_user_idem", table_name="communication_messages")
    op.drop_index("ix_comm_messages_thread", table_name="communication_messages")
    op.drop_index("ix_comm_messages_user_status", table_name="communication_messages")
    op.drop_table("communication_messages")
    op.drop_index("ix_comm_threads_user_task", table_name="communication_threads")
    op.drop_table("communication_threads")
    op.drop_index("ix_comm_contacts_user_type", table_name="communication_contacts")
    op.drop_table("communication_contacts")
    op.drop_index("ix_comm_accounts_user_status", table_name="communication_accounts")
    op.drop_table("communication_accounts")
