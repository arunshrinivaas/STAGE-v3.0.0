"""Add PostgreSQL tables for Autonomous Stage Provider Operations Agent (Task 27.2).

Revision ID: 0020_provider_ops
Revises: 0019_civic_lifecycle
Create Date: 2026-12-08
"""
from __future__ import annotations

from alembic import op


revision = "0020_provider_ops"
down_revision = "0019_civic_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_operations_profiles (
            venue_id TEXT PRIMARY KEY REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            verified_address TEXT,
            latitude DOUBLE PRECISION,
            longitude DOUBLE PRECISION,
            coords_verified BOOLEAN NOT NULL DEFAULT FALSE,
            venue_category TEXT,
            max_capacity INTEGER,
            indoor_outdoor TEXT,
            performance_areas_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            stage_dimensions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            sound_lighting_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            available_equipment_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            accessibility_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            operating_hours_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            noise_restrictions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            permitted_categories_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            operating_constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            setup_buffer_minutes INTEGER NOT NULL DEFAULT 60,
            teardown_buffer_minutes INTEGER NOT NULL DEFAULT 45,
            min_booking_notice_hours INTEGER NOT NULL DEFAULT 24,
            cancellation_rules_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            commercial_terms_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            autonomy_policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_recurring_availability (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day_of_week INTEGER NOT NULL CHECK (day_of_week >= 0 AND day_of_week <= 6),
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            is_available BOOLEAN NOT NULL DEFAULT TRUE,
            notes TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_availability_slots (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            slot_type TEXT NOT NULL,
            start_utc TIMESTAMPTZ NOT NULL,
            end_utc TIMESTAMPTZ NOT NULL,
            setup_minutes INTEGER NOT NULL DEFAULT 0,
            teardown_minutes INTEGER NOT NULL DEFAULT 0,
            effective_start_utc TIMESTAMPTZ NOT NULL,
            effective_end_utc TIMESTAMPTZ NOT NULL,
            booking_request_id TEXT,
            event_id TEXT,
            external_calendar_uid TEXT,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            reason TEXT,
            idempotency_key TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_venue_avail_slots_window
        ON venue_availability_slots (venue_id, status, effective_start_utc, effective_end_utc)
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_booking_requests (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            requester_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT,
            performance_request_id TEXT,
            title TEXT NOT NULL,
            event_category TEXT,
            expected_attendance INTEGER,
            start_utc TIMESTAMPTZ NOT NULL,
            end_utc TIMESTAMPTZ NOT NULL,
            status TEXT NOT NULL DEFAULT 'REQUESTED',
            assessment_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            proposal_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            commercial_terms_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            approval_id TEXT,
            slot_id TEXT,
            calendar_schedule_id TEXT,
            idempotency_key TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_venue_booking_req_idem
        ON venue_booking_requests (provider_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_compliance_documents (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            doc_type TEXT NOT NULL,
            title TEXT NOT NULL,
            issuing_authority TEXT,
            licence_number TEXT,
            issued_date TEXT,
            expiry_date TEXT,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            file_reference TEXT,
            notes TEXT,
            reminder_id TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_preparation_checklists (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT,
            booking_request_id TEXT,
            title TEXT NOT NULL,
            items_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            missing_infrastructure_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            readiness_status TEXT NOT NULL DEFAULT 'PENDING',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS venue_staff_tasks (
            id TEXT PRIMARY KEY,
            venue_id TEXT NOT NULL REFERENCES stage_venues(id) ON DELETE CASCADE,
            provider_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_id TEXT,
            checklist_id TEXT,
            assignee_id TEXT,
            assignee_name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            category TEXT NOT NULL DEFAULT 'general',
            due_utc TIMESTAMPTZ,
            status TEXT NOT NULL DEFAULT 'PENDING',
            reminder_id TEXT,
            confirmed_by TEXT,
            confirmed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS venue_staff_tasks")
    op.execute("DROP TABLE IF EXISTS venue_preparation_checklists")
    op.execute("DROP TABLE IF EXISTS venue_compliance_documents")
    op.execute("DROP INDEX IF EXISTS uq_venue_booking_req_idem")
    op.execute("DROP TABLE IF EXISTS venue_booking_requests")
    op.execute("DROP INDEX IF EXISTS ix_venue_avail_slots_window")
    op.execute("DROP TABLE IF EXISTS venue_availability_slots")
    op.execute("DROP TABLE IF EXISTS venue_recurring_availability")
    op.execute("DROP TABLE IF EXISTS venue_operations_profiles")
