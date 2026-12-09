"""Add PostgreSQL tables for Autonomous Performer Operations Agent (Task 27.3).

Revision ID: 0021_performer_ops
Revises: 0020_provider_ops
Create Date: 2026-12-08
"""
from __future__ import annotations

from alembic import op


revision = "0021_performer_ops"
down_revision = "0020_provider_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS performer_operations_profiles (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            performer_profile_id TEXT REFERENCES performer_profiles(id) ON DELETE SET NULL,
            stage_name TEXT,
            categories_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            genres_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            styles_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            experience_level TEXT,
            years_experience INTEGER,
            city TEXT,
            service_area TEXT,
            latitude DOUBLE PRECISION,
            longitude DOUBLE PRECISION,
            coords_verified BOOLEAN NOT NULL DEFAULT FALSE,
            languages_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            formats_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            is_group BOOLEAN NOT NULL DEFAULT FALSE,
            group_members_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            equipment_requirements_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            technical_rider TEXT,
            preferred_venue_categories_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            preferred_event_categories_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            min_compensation NUMERIC(12, 2),
            compensation_currency TEXT NOT NULL DEFAULT '₹',
            availability_prefs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            travel_prefs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            career_objectives TEXT,
            monitoring_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            autonomy_policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS performer_portfolio_assets (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            asset_type TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            url_or_ref TEXT,
            tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            is_private BOOLEAN NOT NULL DEFAULT FALSE,
            version INTEGER NOT NULL DEFAULT 1,
            metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS performer_opportunity_matches (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT NOT NULL,
            match_score DOUBLE PRECISION NOT NULL,
            eligible BOOLEAN NOT NULL DEFAULT FALSE,
            matching_factors_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            missing_requirements_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            conflicts_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            recommended_action TEXT,
            review_status TEXT NOT NULL DEFAULT 'NEW',
            notified_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_perf_opp_match
        ON performer_opportunity_matches (user_id, event_id)
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS performer_application_workflows (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT NOT NULL,
            talent_application_id TEXT,
            status TEXT NOT NULL DEFAULT 'DISCOVERED',
            eligibility_report_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            missing_information_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            selected_asset_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            draft_statement TEXT,
            draft_technical_requirements TEXT,
            approval_id TEXT,
            comms_message_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            last_status_note TEXT,
            idempotency_key TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_perf_app_wf_event
        ON performer_application_workflows (user_id, event_id)
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS performer_calendar_commitments (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT,
            application_workflow_id TEXT,
            commitment_type TEXT NOT NULL,
            title TEXT NOT NULL,
            start_utc TIMESTAMPTZ NOT NULL,
            end_utc TIMESTAMPTZ NOT NULL,
            venue_name TEXT,
            travel_minutes INTEGER,
            travel_verified BOOLEAN NOT NULL DEFAULT FALSE,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            calendar_schedule_id TEXT,
            reminder_id TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS performer_calendar_commitments")
    op.execute("DROP INDEX IF EXISTS uq_perf_app_wf_event")
    op.execute("DROP TABLE IF EXISTS performer_application_workflows")
    op.execute("DROP INDEX IF EXISTS uq_perf_opp_match")
    op.execute("DROP TABLE IF EXISTS performer_opportunity_matches")
    op.execute("DROP TABLE IF EXISTS performer_portfolio_assets")
    op.execute("DROP TABLE IF EXISTS performer_operations_profiles")
