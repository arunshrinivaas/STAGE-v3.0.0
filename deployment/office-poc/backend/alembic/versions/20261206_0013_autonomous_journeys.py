"""Add PostgreSQL tables for Milestone 25 Autonomous Cross-Application Coordination Engine.

Revision ID: 0013_autonomous_journeys
Revises: 0012_venueview_seat_holds
Create Date: 2026-12-06 10:52:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0013_autonomous_journeys"
down_revision = "0012_venueview_seat_holds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_journeys",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("booking_code", sa.Text(), nullable=False),
        sa.Column("execution_plan_id", sa.Text(), nullable=True),
        sa.Column("source_outbox_event_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'AWAITING_APPROVAL'"), nullable=False),
        sa.Column("event_title", sa.Text(), nullable=False),
        sa.Column("event_start_iso", sa.Text(), nullable=False),
        sa.Column("event_end_iso", sa.Text(), nullable=False),
        sa.Column("venue_id", sa.Text(), nullable=True),
        sa.Column("venue_name", sa.Text(), nullable=False),
        sa.Column("venue_address", sa.Text(), nullable=True),
        sa.Column("venue_lat", sa.Float(), nullable=True),
        sa.Column("venue_lng", sa.Float(), nullable=True),
        sa.Column("origin_label", sa.Text(), nullable=True),
        sa.Column("origin_lat", sa.Float(), nullable=True),
        sa.Column("origin_lng", sa.Float(), nullable=True),
        sa.Column("travel_mode", sa.Text(), server_default=sa.text("'driving'"), nullable=False),
        sa.Column("travel_duration_min", sa.Integer(), nullable=True),
        sa.Column("arrival_buffer_min", sa.Integer(), server_default=sa.text("30"), nullable=False),
        sa.Column("recommended_arrival_iso", sa.Text(), nullable=True),
        sa.Column("departure_iso", sa.Text(), nullable=True),
        sa.Column("maps_url", sa.Text(), nullable=True),
        sa.Column("calendar_external_id", sa.Text(), nullable=True),
        sa.Column("reminder_external_ids_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("notes_external_id", sa.Text(), nullable=True),
        sa.Column("email_message_ids_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('PREPARING_ITINERARY','AWAITING_APPROVAL','EXECUTING','SYNCHRONIZED','PARTIAL_ATTENTION','CANCELLED','FAILED')",
            name="ck_event_journey_status",
        ),
    )
    op.create_index("ix_event_journeys_user_created", "event_journeys", ["user_id", "created_at"])
    op.create_index("ix_event_journeys_event", "event_journeys", ["event_id"])

    op.create_table(
        "journey_actions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("journey_id", sa.Text(), sa.ForeignKey("event_journeys.id", ondelete="CASCADE"), nullable=False),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_app", sa.Text(), nullable=False),
        sa.Column("operation_type", sa.Text(), nullable=False),
        sa.Column("specialist_agent", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("preview_summary", sa.Text(), nullable=False),
        sa.Column("approval_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False, unique=True),
        sa.Column("payload_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.Column("requires_location", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("requires_external_email", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("requires_os_permission", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("approved_by_user", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING_APPROVAL'"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_object_id", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING_APPROVAL','APPROVED','RUNNING','COMPLETED','RETRY_PENDING','FAILED','CANCELLED','SKIPPED','REQUIRES_PERMISSION')",
            name="ck_journey_action_status",
        ),
    )
    op.create_index("ix_journey_actions_journey", "journey_actions", ["journey_id", "created_at"])
    op.create_index("ix_journey_actions_status", "journey_actions", ["status", "next_retry_at"])

    op.create_table(
        "journey_approvals",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("journey_id", sa.Text(), sa.ForeignKey("event_journeys.id", ondelete="CASCADE"), nullable=False),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("approved_action_ids_json", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("approval_hash", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "decision IN ('approved_all','approved_selected','deferred','revoked')",
            name="ck_journey_approval_decision",
        ),
    )
    op.create_index("ix_journey_approvals_journey", "journey_approvals", ["journey_id", "created_at"])

    op.create_table(
        "journey_policies",
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("auto_calendar", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("auto_reminders", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("auto_notes", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("auto_maps", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("require_email_approval", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("auto_update_on_change", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("ask_before_delete", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("preserve_notes_on_cancel", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("default_arrival_buffer_min", sa.Integer(), server_default=sa.text("30"), nullable=False),
        sa.Column("default_travel_mode", sa.Text(), server_default=sa.text("'driving'"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "journey_audit_logs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("journey_id", sa.Text(), sa.ForeignKey("event_journeys.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_id", sa.Text(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_journey_audit_journey", "journey_audit_logs", ["journey_id", "created_at"])


def downgrade() -> None:
    op.drop_table("journey_audit_logs")
    op.drop_table("journey_policies")
    op.drop_table("journey_approvals")
    op.drop_table("journey_actions")
    op.drop_table("event_journeys")
