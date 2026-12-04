"""Create STAGE v3.0.0 core PostgreSQL application schema (32 tables).

Revision ID: 0002_core_schema
Revises: 0001_enable_pgvector
Create Date: 2026-12-03 13:28:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_core_schema"
down_revision: Union[str, Sequence[str], None] = "0001_enable_pgvector"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Users
    op.create_table(
        "users",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "role IN ('performer', 'provider', 'audience', 'organiser', 'admin')",
            name="role",
        ),
    )

    # 2. User Sessions
    op.create_table(
        "user_sessions",
        sa.Column("token", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("idx_sessions_user_id", "user_sessions", ["user_id"])

    # 3. User Settings
    op.create_table(
        "user_settings",
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("theme", sa.Text(), server_default=sa.text("'system'"), nullable=False),
        sa.Column("layout_density", sa.Text(), server_default=sa.text("'comfortable'"), nullable=False),
        sa.Column("email_notifications", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("booking_confirmations", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("request_status_updates", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("cause_updates", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("ai_recommendations", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("proactive_ai_assistance", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("ai_notification_preferences", sa.Text(), server_default=sa.text("'all'"), nullable=False),
        sa.Column(
            "preferred_recommendation_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[\"Music\", \"Theatre\", \"Dance\", \"Spoken Word\"]'::jsonb"),
            nullable=False,
        ),
        sa.Column("calendar_sync_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("calendar_provider", sa.Text(), server_default=sa.text("'download_ics'"), nullable=False),
        sa.Column("reminder_advance_hours", sa.Integer(), server_default=sa.text("24"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 4. Performer Profiles
    op.create_table(
        "performer_profiles",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("handle", sa.Text(), nullable=False, unique=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("art_form", sa.Text(), nullable=False),
        sa.Column("sub_genre", sa.Text(), nullable=True),
        sa.Column("verified", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 5. Stage Venues
    op.create_table(
        "stage_venues",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("venue_type", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("neighborhood", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=False),
        sa.Column("seated_capacity", sa.Integer(), nullable=False),
        sa.Column("standing_capacity", sa.Integer(), nullable=False),
        sa.Column("formatted_capacity", sa.Text(), nullable=False),
        sa.Column("suitable_categories", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("amenities", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("availability_notice", sa.Text(), nullable=False),
        sa.Column("availability_status", sa.Text(), server_default=sa.text("'open_slots'"), nullable=False),
        sa.Column("host_name", sa.Text(), nullable=False),
        sa.Column("host_role", sa.Text(), nullable=False),
        sa.Column("host_policy", sa.Text(), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=False),
        sa.Column("is_demonstration", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("provider_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'published'"), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column(
            "status_history",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('published', 'unpublished', 'archived')",
            name="status",
        ),
    )
    op.create_index("idx_stage_venues_provider", "stage_venues", ["provider_id"])
    op.create_index("idx_stage_venues_published", "stage_venues", ["is_published", "status"])

    # 6. Performance Requests
    op.create_table(
        "performance_requests",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("performer_id", sa.Text(), nullable=False),
        sa.Column("performer_name", sa.Text(), nullable=False),
        sa.Column("performer_handle", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("art_form", sa.Text(), nullable=False),
        sa.Column("preferred_location", sa.Text(), nullable=False),
        sa.Column("venue_id", sa.Text(), sa.ForeignKey("stage_venues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("venue_name", sa.Text(), nullable=True),
        sa.Column("date", sa.Text(), nullable=False),
        sa.Column("time", sa.Text(), nullable=True),
        sa.Column("expected_audience_size", sa.Integer(), nullable=False),
        sa.Column("budget", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("technical_rider", sa.Text(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), server_default=sa.text("60"), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status_history",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawal_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'returned', 'withdrawn')",
            name="status",
        ),
    )

    # 7. Causes
    op.create_table(
        "causes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False, unique=True),
        sa.Column("tagline", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("target_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("current_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("linked_performances_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("organizer_name", sa.Text(), nullable=False),
        sa.Column("organizer_type", sa.Text(), nullable=False),
        sa.Column("organizer_verified", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("focus_area", sa.Text(), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=False),
        sa.Column("is_demonstration", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("organizer_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'completed', 'withdrawn')",
            name="status",
        ),
    )
    op.create_index("idx_causes_status", "causes", ["status"])
    op.create_index("idx_causes_organizer_id", "causes", ["organizer_id"])

    # 8. Cause Change History
    op.create_table(
        "cause_change_history",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("cause_id", sa.Text(), sa.ForeignKey("causes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_name", sa.Text(), nullable=True),
        sa.Column("actor_role", sa.Text(), nullable=False),
        sa.Column("change_type", sa.Text(), nullable=False),
        sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("previous_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("new_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("notification_refs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "change_type IN ('status_change', 'details_update', 'created')",
            name="type",
        ),
    )
    op.create_index("idx_cause_change_history_cause", "cause_change_history", ["cause_id"])

    # 9. Events (including Slice 1 discriminators & canonical matrix constraint)
    op.create_table(
        "events",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("performer_id", sa.Text(), nullable=True),
        sa.Column("performer_name", sa.Text(), nullable=False),
        sa.Column("performer_handle", sa.Text(), nullable=False),
        sa.Column("performer_avatar_url", sa.Text(), nullable=True),
        sa.Column("performer_bio", sa.Text(), nullable=True),
        sa.Column("art_form", sa.Text(), nullable=False),
        sa.Column("sub_genre", sa.Text(), nullable=False),
        sa.Column("date", sa.Text(), nullable=False),
        sa.Column("time", sa.Text(), nullable=False),
        sa.Column("date_time_iso", sa.Text(), nullable=False),
        sa.Column("venue_id", sa.Text(), sa.ForeignKey("stage_venues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("venue_name", sa.Text(), nullable=False),
        sa.Column("neighborhood", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=False),
        sa.Column("is_indoor", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("total_seats", sa.Integer(), nullable=False),
        sa.Column("available_seats", sa.Integer(), nullable=False),
        sa.Column("price_label", sa.Text(), nullable=False),
        sa.Column("seat_status", sa.Text(), server_default=sa.text("'available'"), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("cause_id", sa.Text(), sa.ForeignKey("causes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cause_name", sa.Text(), nullable=True),
        sa.Column("cause_percentage", sa.Numeric(5, 2), server_default=sa.text("0.00"), nullable=True),
        sa.Column("featured", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_demonstration", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("organiser_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'scheduled'"), nullable=False),
        sa.Column("event_model", sa.Text(), nullable=False),
        sa.Column("ticketing_type", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('scheduled', 'rescheduled', 'completed', 'cancelled')",
            name="status",
        ),
        sa.CheckConstraint(
            "event_model IN ('model_1_commercial', 'model_2_open_talent', 'model_3_cause_driven')",
            name="model",
        ),
        sa.CheckConstraint(
            "ticketing_type IN ('paid_pass', 'free_rsvp', 'open_walkin')",
            name="ticketing_type",
        ),
        sa.CheckConstraint(
            "(event_model = 'model_1_commercial' AND ticketing_type = 'paid_pass') OR "
            "(event_model = 'model_2_open_talent' AND ticketing_type IN ('free_rsvp', 'open_walkin')) OR "
            "(event_model = 'model_3_cause_driven' AND ticketing_type IN ('free_rsvp', 'open_walkin', 'paid_pass'))",
            name="canonical_matrix",
        ),
    )
    op.create_index("idx_events_organiser_id", "events", ["organiser_id"])
    op.create_index("idx_events_status", "events", ["status"])

    # 10. Performer Talent Applications
    op.create_table(
        "performer_talent_applications",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("performer_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("performer_name", sa.Text(), nullable=False),
        sa.Column("performer_handle", sa.Text(), nullable=True),
        sa.Column("art_form", sa.Text(), nullable=False),
        sa.Column("sample_work_url", sa.Text(), nullable=True),
        sa.Column("statement", sa.Text(), nullable=True),
        sa.Column("technical_requirements", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'submitted'"), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("event_id", "performer_id", name="uq_talent_apps_event_performer"),
        sa.CheckConstraint(
            "status IN ('submitted', 'under_review', 'accepted', 'rejected', 'withdrawn')",
            name="status",
        ),
    )
    op.create_index("idx_talent_apps_event", "performer_talent_applications", ["event_id"])
    op.create_index("idx_talent_apps_performer", "performer_talent_applications", ["performer_id"])

    # 11. Municipal Benefit Intimation Documents
    op.create_table(
        "municipal_intimation_documents",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("cause_id", sa.Text(), sa.ForeignKey("causes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("venue_id", sa.Text(), sa.ForeignKey("stage_venues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("organiser_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'Draft'"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("structured_data_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rendered_text", sa.Text(), nullable=False),
        sa.Column("validation_report_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rag_sources_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generation_mode", sa.Text(), server_default=sa.text("'deterministic_template'"), nullable=False),
        sa.Column("model_used", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status_history_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('Draft', 'Reviewed by organiser', 'Submitted', 'Acknowledged', 'Approved', 'Rejected')",
            name="status",
        ),
    )
    op.create_index("idx_municipal_docs_organiser", "municipal_intimation_documents", ["organiser_id"])
    op.create_index("idx_municipal_docs_cause", "municipal_intimation_documents", ["cause_id"])

    # 12. Bookings
    op.create_table(
        "bookings",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("booking_code", sa.Text(), nullable=False, unique=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("event_title", sa.Text(), nullable=False),
        sa.Column("event_art_form", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Text(), nullable=False),
        sa.Column("event_time", sa.Text(), nullable=False),
        sa.Column("venue_name", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=False),
        sa.Column("ticket_count", sa.Integer(), nullable=False),
        sa.Column("total_paid", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("attendee_name", sa.Text(), nullable=False),
        sa.Column("attendee_email", sa.Text(), nullable=False),
        sa.Column("linked_cause_name", sa.Text(), nullable=True),
        sa.Column("cause_contribution_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("booked_at", sa.Text(), nullable=False),
        sa.Column("qr_code_placeholder", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'confirmed'"), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("refund_status", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("refund_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
    )
    op.create_index("idx_bookings_user_id", "bookings", ["user_id"])
    op.create_index("idx_bookings_event_status", "bookings", ["event_id", "status"])

    # 13. Digital Passes (one pass per attendee/ticket)
    op.create_table(
        "digital_passes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("booking_code", sa.Text(), nullable=False),
        sa.Column("pass_index", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("attendee_name", sa.Text(), nullable=True),
        sa.Column("attendee_email", sa.Text(), nullable=True),
        sa.Column("attendee_age", sa.Integer(), nullable=True),
        sa.Column("verification_token", sa.Text(), nullable=False, unique=True),
        sa.Column("token_signature", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'valid'"), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_scanner", sa.Text(), nullable=True),
        sa.Column("checkin_device_id", sa.Text(), nullable=True),
        sa.UniqueConstraint("booking_id", "pass_index", name="uq_digital_passes_booking_index"),
        sa.CheckConstraint(
            "status IN ('valid', 'used', 'cancelled', 'revoked')",
            name="status",
        ),
    )
    op.create_index("idx_passes_token", "digital_passes", ["verification_token"])
    op.create_index("idx_passes_booking", "digital_passes", ["booking_id"])

    # 14. Pass Check-in Audit Trail
    op.create_table(
        "pass_checkins",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("pass_id", sa.Text(), sa.ForeignKey("digital_passes.id"), nullable=False),
        sa.Column("scanner_user_id", sa.Text(), nullable=True),
        sa.Column("scanner_role", sa.Text(), nullable=True),
        sa.Column("scanned_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("device_info", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "action IN ('admitted', 'duplicate_rejected', 'tampered_rejected', 'revoked_rejected', 'cancelled_rejected')",
            name="action",
        ),
    )
    op.create_index("idx_checkins_pass", "pass_checkins", ["pass_id"])

    # 15. Contributions
    op.create_table(
        "contributions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("cause_id", sa.Text(), sa.ForeignKey("causes.id"), nullable=False),
        sa.Column("cause_title", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("event_title", sa.Text(), nullable=False),
        sa.Column("performer_name", sa.Text(), nullable=False),
        sa.Column("venue_name", sa.Text(), nullable=False),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("date", sa.Text(), nullable=False),
        sa.Column("tickets_sold", sa.Integer(), nullable=False),
        sa.Column("gross_proceeds", sa.Numeric(14, 2), nullable=False),
        sa.Column("pledged_percentage", sa.Numeric(5, 2), nullable=False),
        sa.Column("impact_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 16. Financial Settlements
    op.create_table(
        "financial_settlements",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("contribution_id", sa.Text(), sa.ForeignKey("contributions.id"), nullable=False),
        sa.Column("campaign_id", sa.Text(), sa.ForeignKey("causes.id"), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("gross_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("refunds_and_deductions", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("net_distributable_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("performer_share", sa.Numeric(14, 2), nullable=False),
        sa.Column("venue_share", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("cause_share", sa.Numeric(14, 2), nullable=False),
        sa.Column("platform_fee", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("rounding_remainder", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("cause_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("performer_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("venue_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("platform_pct", sa.Numeric(5, 2), server_default=sa.text("0.00"), nullable=True),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("calculation_version", sa.Text(), server_default=sa.text("'model_1_70_15_15_v1'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconciled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'settled', 'failed', 'reversed')",
            name="status",
        ),
    )
    op.create_index("idx_settlements_status", "financial_settlements", ["status"])

    # 17. Settlement Allocations
    op.create_table(
        "settlement_allocations",
        sa.Column(
            "settlement_id",
            sa.Text(),
            sa.ForeignKey("financial_settlements.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("gross_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("refunds_and_deductions", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("net_distributable_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("cause_share", sa.Numeric(14, 2), nullable=False),
        sa.Column("performer_share", sa.Numeric(14, 2), nullable=False),
        sa.Column("venue_share", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("platform_fee", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("cause_pct", sa.Numeric(5, 2), nullable=False),
        sa.Column("performer_pct", sa.Numeric(5, 2), nullable=False),
        sa.Column("venue_pct", sa.Numeric(5, 2), nullable=False),
        sa.Column("platform_pct", sa.Numeric(5, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("calculation_version", sa.Text(), nullable=False),
        sa.Column("revenue_base", sa.Text(), server_default=sa.text("'net_distributable_revenue'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 18. Settlement Ledger (Append-Only Journal)
    op.create_table(
        "settlement_ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("settlement_id", sa.Text(), sa.ForeignKey("financial_settlements.id"), nullable=False),
        sa.Column("entry_type", sa.Text(), nullable=False),
        sa.Column("account", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'₹'"), nullable=False),
        sa.Column("balance_after", sa.Numeric(14, 2), nullable=False),
        sa.Column("narrative", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "entry_type IN ('credit', 'debit', 'allocation', 'payout', 'reversal')",
            name="entry_type",
        ),
        sa.CheckConstraint(
            "account IN ('escrow', 'performer_payout', 'venue_payout', 'cause_endowment', 'platform_operations')",
            name="account",
        ),
    )
    op.create_index("idx_ledger_settlement", "settlement_ledger", ["settlement_id"])

    # 19. Notifications
    op.create_table(
        "notifications",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.Text(), nullable=False),
        sa.Column("read", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("recipient_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("source_entity_id", sa.Text(), nullable=True),
        sa.Column("source_entity_type", sa.Text(), nullable=True),
        sa.Column("dedup_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_notifications_recipient", "notifications", ["recipient_id"])
    op.create_index(
        "idx_notifications_recipient_dedup",
        "notifications",
        ["recipient_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("recipient_id IS NOT NULL AND dedup_key IS NOT NULL"),
    )
    op.create_index(
        "idx_notifications_role_dedup",
        "notifications",
        ["role", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("recipient_id IS NULL AND dedup_key IS NOT NULL"),
    )

    # 20. User Notification Reads
    op.create_table(
        "user_notification_reads",
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "notification_id",
            sa.Text(),
            sa.ForeignKey("notifications.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_user_notif_reads_user", "user_notification_reads", ["user_id"])
    op.create_index("idx_user_notif_reads_notif", "user_notification_reads", ["notification_id"])

    # 21. Platform Cache Metadata
    op.create_table(
        "platform_cache_metadata",
        sa.Column("namespace", sa.Text(), primary_key=True),
        sa.Column("generation", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 22. Transactional Event Outbox
    op.create_table(
        "event_outbox",
        sa.Column("event_id", sa.Text(), primary_key=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("aggregate_type", sa.Text(), nullable=False),
        sa.Column("aggregate_id", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'claimed', 'published', 'dead_letter')",
            name="status",
        ),
    )
    op.create_index("idx_outbox_published", "event_outbox", ["published_at"])
    op.create_index("idx_outbox_status_claim", "event_outbox", ["status", "claim_expires_at", "attempts"])
    op.create_index("idx_outbox_aggregate", "event_outbox", ["aggregate_id", "created_at"])

    # 23. Outbox Redrive History
    op.create_table(
        "outbox_redrive_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("event_outbox.event_id", ondelete="CASCADE"), nullable=False),
        sa.Column("redriven_by", sa.Text(), nullable=False),
        sa.Column("redriven_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("previous_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("previous_last_error", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.create_index("idx_redrive_event", "outbox_redrive_history", ["event_id"])

    # 24. Idempotent Consumer Processed Events
    op.create_table(
        "processed_events",
        sa.Column("consumer_group", sa.Text(), primary_key=True),
        sa.Column("event_id", sa.Text(), primary_key=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 25. Event Analytics Ledger
    op.create_table(
        "event_analytics",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("aggregate_type", sa.Text(), nullable=False),
        sa.Column("aggregate_id", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_event_analytics_event_id", "event_analytics", ["event_id"], unique=True)
    op.create_index("idx_analytics_event_type", "event_analytics", ["event_type"])

    # 26. Consumer Dead-Letter Events
    op.create_table(
        "consumer_dead_letter_events",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("consumer_group", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=True),
        sa.Column("aggregate_type", sa.Text(), nullable=True),
        sa.Column("aggregate_id", sa.Text(), nullable=True),
        sa.Column("failure_category", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'unresolved'"), nullable=False),
        sa.Column("resolved_by", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
    )
    op.create_index("idx_consumer_dlq_group", "consumer_dead_letter_events", ["consumer_group"])
    op.create_index("idx_consumer_dlq_category", "consumer_dead_letter_events", ["failure_category"])
    op.create_index("idx_consumer_dlq_status", "consumer_dead_letter_events", ["status"])
    op.create_index(
        "idx_consumer_dlq_event",
        "consumer_dead_letter_events",
        ["consumer_group", "event_id", "failure_category"],
        unique=True,
    )

    # 27. User Reminders
    op.create_table(
        "user_reminders",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("target_date", sa.Text(), nullable=False),
        sa.Column("target_time", sa.Text(), nullable=True),
        sa.Column("target_timestamp", sa.Text(), nullable=True),
        sa.Column("venue", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("advance_hours", sa.Integer(), server_default=sa.text("24"), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=True, unique=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint(
            "category IN ('booking', 'schedule', 'request_deadline', 'civic_deadline', 'campaign_milestone', 'settlement', 'custom')",
            name="category",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'missed', 'cancelled')",
            name="status",
        ),
    )
    op.create_index("idx_reminders_user_status", "user_reminders", ["user_id", "status"])

    # 28. User Devices (UCG)
    op.create_table(
        "user_devices",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_name", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("os_version", sa.Text(), nullable=True),
        sa.Column("architecture", sa.Text(), nullable=True),
        sa.Column("daemon_version", sa.Text(), nullable=True),
        sa.Column("capabilities_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("device_token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("pairing_code", sa.Text(), nullable=True),
        sa.Column("pairing_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_devices_user", "user_devices", ["user_id"])
    op.create_index("idx_devices_token_hash", "user_devices", ["device_token_hash"])
    op.create_index("idx_devices_pairing_code", "user_devices", ["pairing_code"])

    # 29. Device Adapter Permissions
    op.create_table(
        "device_adapter_permissions",
        sa.Column("device_id", sa.Text(), sa.ForeignKey("user_devices.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("adapter_name", sa.Text(), primary_key=True),
        sa.Column("allow_read", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("allow_mutate", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("scoped_root_path", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # 30. UCG Approval Tokens
    op.create_table(
        "ucg_approval_tokens",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.Text(), sa.ForeignKey("user_devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("action_digest", sa.Text(), nullable=False),
        sa.Column("preview_payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_used", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_approval_tokens_user", "ucg_approval_tokens", ["user_id"])
    op.create_index("idx_approval_tokens_device", "ucg_approval_tokens", ["device_id"])
    op.create_index("idx_approval_tokens_digest", "ucg_approval_tokens", ["action_digest"])

    # 31. UCG Audit Ledger
    op.create_table(
        "ucg_audit_ledger",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("operation_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("device_id", sa.Text(), sa.ForeignKey("user_devices.id"), nullable=False),
        sa.Column("adapter_name", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True, unique=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("external_ref_id", sa.Text(), nullable=True),
        sa.Column("details_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_ucg_audit_user", "ucg_audit_ledger", ["user_id"])
    op.create_index("idx_ucg_audit_device", "ucg_audit_ledger", ["device_id"])
    op.create_index("idx_ucg_audit_idempotency", "ucg_audit_ledger", ["idempotency_key"])
    op.create_index("idx_ucg_audit_op", "ucg_audit_ledger", ["operation_id"])

    # 32. User Saved Events
    op.create_table(
        "user_saved_events",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.UniqueConstraint("user_id", "event_id", name="uq_saved_events_user_event"),
    )
    op.create_index("idx_saved_events_user", "user_saved_events", ["user_id"])
    op.create_index("idx_saved_events_event", "user_saved_events", ["event_id"])


def downgrade() -> None:
    op.drop_table("user_saved_events")
    op.drop_table("ucg_audit_ledger")
    op.drop_table("ucg_approval_tokens")
    op.drop_table("device_adapter_permissions")
    op.drop_table("user_devices")
    op.drop_table("user_reminders")
    op.drop_table("consumer_dead_letter_events")
    op.drop_table("event_analytics")
    op.drop_table("processed_events")
    op.drop_table("outbox_redrive_history")
    op.drop_table("event_outbox")
    op.drop_table("platform_cache_metadata")
    op.drop_table("user_notification_reads")
    op.drop_table("notifications")
    op.drop_table("settlement_ledger")
    op.drop_table("settlement_allocations")
    op.drop_table("financial_settlements")
    op.drop_table("contributions")
    op.drop_table("pass_checkins")
    op.drop_table("digital_passes")
    op.drop_table("bookings")
    op.drop_table("municipal_intimation_documents")
    op.drop_table("performer_talent_applications")
    op.drop_table("events")
    op.drop_table("cause_change_history")
    op.drop_table("causes")
    op.drop_table("performance_requests")
    op.drop_table("stage_venues")
    op.drop_table("performer_profiles")
    op.drop_table("user_settings")
    op.drop_table("user_sessions")
    op.drop_table("users")
