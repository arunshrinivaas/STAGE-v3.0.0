"""Add PostgreSQL tables for VenueView Digital Twin Foundation (Task 22A).

Revision ID: 0011_venueview_foundation
Revises: 0010_civic_permission_cases
Create Date: 2026-12-04 12:10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0011_venueview_foundation"
down_revision: Union[str, Sequence[str], None] = "0010_civic_permission_cases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "venue_layout_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("venue_id", sa.Text(), sa.ForeignKey("stage_venues.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("admission_mode", sa.Text(), server_default=sa.text("'reserved_seating'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'DRAFT'"), nullable=False),
        sa.Column("coordinate_system", sa.Text(), server_default=sa.text("'right_handed_y_up'"), nullable=False),
        sa.Column("unit", sa.Text(), server_default=sa.text("'meters'"), nullable=False),
        sa.Column("calibration_status", sa.Text(), server_default=sa.text("'architectural_plan'"), nullable=False),
        sa.Column("origin_json", postgresql.JSONB(), server_default=sa.text("'{\"x\": 0.0, \"y\": 0.0, \"z\": 0.0}'::jsonb"), nullable=False),
        sa.Column("transform_json", postgresql.JSONB(), server_default=sa.text("'{\"scale\": 1.0, \"yaw_deg\": 0.0}'::jsonb"), nullable=False),
        sa.Column("bounds_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("validated_capacity", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("version_number > 0", name="ck_vv_layout_version_pos"),
        sa.CheckConstraint("validated_capacity >= 0", name="ck_vv_layout_cap_nonneg"),
        sa.CheckConstraint("admission_mode IN ('reserved_seating', 'general_admission', 'hybrid')", name="ck_vv_layout_admission"),
        sa.CheckConstraint("status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')", name="ck_vv_layout_status"),
        sa.UniqueConstraint("venue_id", "version_number", name="uq_vv_layout_venue_ver"),
    )
    op.create_index("ix_vv_layout_venue_status", "venue_layout_versions", ["venue_id", "status"])

    op.create_table(
        "venue_geometry_assets",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_type", sa.Text(), nullable=False),
        sa.Column("storage_uri", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.Text(), nullable=False),
        sa.Column("asset_version", sa.Text(), server_default=sa.text("'1.0.0'"), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("size_bytes > 0", name="ck_vv_asset_size_pos"),
    )
    op.create_index("ix_vv_assets_layout", "venue_geometry_assets", ["layout_version_id"])

    op.create_table(
        "venue_levels",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("level_index", sa.Integer(), nullable=False),
        sa.Column("elevation_m", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("bounds_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("layout_version_id", "level_index", name="uq_vv_level_layout_idx"),
    )

    op.create_table(
        "venue_sections",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("level_id", sa.Text(), sa.ForeignKey("venue_levels.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("admission_type", sa.Text(), nullable=False),
        sa.Column("capacity", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("pricing_tier", sa.Text(), nullable=True),
        sa.Column("default_price", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("is_accessible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position_json", postgresql.JSONB(), server_default=sa.text("'{\"x\": 0.0, \"y\": 0.0, \"z\": 0.0}'::jsonb"), nullable=False),
        sa.Column("dimensions_json", postgresql.JSONB(), server_default=sa.text("'{\"width_m\": 1.0, \"depth_m\": 1.0, \"height_m\": 1.0}'::jsonb"), nullable=False),
        sa.Column("display_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("capacity >= 0", name="ck_vv_section_cap_nonneg"),
        sa.CheckConstraint("admission_type IN ('reserved_seating', 'general_admission', 'hybrid')", name="ck_vv_section_admission"),
        sa.UniqueConstraint("layout_version_id", "code", name="uq_vv_section_layout_code"),
    )

    op.create_table(
        "venue_zones",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("zone_type", sa.Text(), server_default=sa.text("'standing'"), nullable=False),
        sa.Column("capacity", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("area_sqm", sa.Float(), server_default=sa.text("1.0"), nullable=False),
        sa.Column("position_json", postgresql.JSONB(), server_default=sa.text("'{\"x\": 0.0, \"y\": 0.0, \"z\": 0.0}'::jsonb"), nullable=False),
        sa.Column("dimensions_json", postgresql.JSONB(), server_default=sa.text("'{\"width_m\": 1.0, \"depth_m\": 1.0}'::jsonb"), nullable=False),
        sa.Column("is_accessible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("capacity >= 0", name="ck_vv_zone_cap_nonneg"),
        sa.CheckConstraint("area_sqm > 0", name="ck_vv_zone_area_pos"),
    )

    op.create_table(
        "venue_seating_rows",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_label", sa.Text(), nullable=False),
        sa.Column("row_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("elevation_m", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("section_id", "row_label", name="uq_vv_row_sec_label"),
    )

    op.create_table(
        "venue_seats",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_id", sa.Text(), sa.ForeignKey("venue_seating_rows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seat_label", sa.Text(), nullable=False),
        sa.Column("seat_code", sa.Text(), nullable=False),
        sa.Column("x_m", sa.Float(), nullable=False),
        sa.Column("y_m", sa.Float(), nullable=False),
        sa.Column("z_m", sa.Float(), nullable=False),
        sa.Column("yaw_deg", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("pitch_deg", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("is_accessible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("restricted_view", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("obstruction_note", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("layout_version_id", "seat_code", name="uq_vv_seat_layout_code"),
    )
    op.create_index("ix_vv_seats_section_row", "venue_seats", ["section_id", "row_id"])

    op.create_table(
        "venue_spatial_features",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("level_id", sa.Text(), sa.ForeignKey("venue_levels.id", ondelete="SET NULL"), nullable=True),
        sa.Column("feature_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("x_m", sa.Float(), nullable=False),
        sa.Column("y_m", sa.Float(), nullable=False),
        sa.Column("z_m", sa.Float(), nullable=False),
        sa.Column("dimensions_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "venue_sightline_metadata",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seat_id", sa.Text(), sa.ForeignKey("venue_seats.id", ondelete="CASCADE"), nullable=True),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("eye_height_m", sa.Float(), server_default=sa.text("1.15"), nullable=False),
        sa.Column("stage_focal_distance_m", sa.Float(), nullable=False),
        sa.Column("visibility_score", sa.Float(), nullable=False),
        sa.Column("obstruction_level", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("visibility_score >= 0.0 AND visibility_score <= 1.0", name="ck_vv_sightline_score"),
        sa.CheckConstraint("obstruction_level IN ('none', 'minor', 'partial', 'severe')", name="ck_vv_sightline_obs"),
    )

    op.create_table(
        "event_inventory_sections",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("admission_type", sa.Text(), nullable=False),
        sa.Column("total_capacity", sa.Integer(), nullable=False),
        sa.Column("available_capacity", sa.Integer(), nullable=False),
        sa.Column("held_capacity", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reserved_capacity", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("price_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("total_capacity >= 0 AND available_capacity >= 0", name="ck_vv_ev_sec_cap"),
        sa.UniqueConstraint("event_id", "section_id", name="uq_vv_ev_sec"),
    )

    op.create_table(
        "event_seat_inventory",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("event_id", sa.Text(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("layout_version_id", sa.Text(), sa.ForeignKey("venue_layout_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("section_id", sa.Text(), sa.ForeignKey("venue_sections.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seat_id", sa.Text(), sa.ForeignKey("venue_seats.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'available'"), nullable=False),
        sa.Column("price_amount", sa.Numeric(14, 2), server_default=sa.text("0.00"), nullable=False),
        sa.Column("hold_id", sa.Text(), nullable=True),
        sa.Column("hold_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("booking_id", sa.Text(), sa.ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('available', 'held', 'reserved', 'blocked')", name="ck_vv_ev_seat_status"),
        sa.UniqueConstraint("event_id", "seat_id", name="uq_vv_ev_seat"),
    )
    op.create_index("ix_vv_ev_seat_event_status", "event_seat_inventory", ["event_id", "status"])

    op.add_column(
        "events",
        sa.Column(
            "venue_layout_version_id",
            sa.Text(),
            sa.ForeignKey("venue_layout_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("events", "venue_layout_version_id")
    op.drop_index("ix_vv_ev_seat_event_status", table_name="event_seat_inventory")
    op.drop_table("event_seat_inventory")
    op.drop_table("event_inventory_sections")
    op.drop_table("venue_sightline_metadata")
    op.drop_table("venue_spatial_features")
    op.drop_index("ix_vv_seats_section_row", table_name="venue_seats")
    op.drop_table("venue_seats")
    op.drop_table("venue_seating_rows")
    op.drop_table("venue_zones")
    op.drop_table("venue_sections")
    op.drop_table("venue_levels")
    op.drop_index("ix_vv_assets_layout", table_name="venue_geometry_assets")
    op.drop_table("venue_geometry_assets")
    op.drop_index("ix_vv_layout_venue_status", table_name="venue_layout_versions")
    op.drop_table("venue_layout_versions")
