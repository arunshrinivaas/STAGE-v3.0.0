"""Add civic_authorities registry and extend civic_permission_cases for Task 27.1."""
from alembic import op

revision = "0019_civic_lifecycle"
down_revision = "0018_user_timezone"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS civic_authorities (
            id TEXT PRIMARY KEY,
            authority_name TEXT NOT NULL,
            department TEXT NULL,
            jurisdiction TEXT NOT NULL,
            geographic_coverage TEXT NULL,
            permission_categories_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            official_website TEXT NULL,
            verified_application_url TEXT NULL,
            official_contact_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            supported_submission_channels_json JSONB NOT NULL DEFAULT '["manual"]'::jsonb,
            verification_source TEXT NULL,
            last_verified_at TIMESTAMPTZ NULL,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_civic_authorities_jurisdiction ON civic_authorities(LOWER(jurisdiction))"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS authority_id TEXT NULL REFERENCES civic_authorities(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS submission_channel TEXT NULL"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS submission_reference TEXT NULL"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS application_data_json JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS deadlines_json JSONB NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS correspondence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS document_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS assessment_inputs_json JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "ALTER TABLE civic_permission_cases ADD COLUMN IF NOT EXISTS last_status_note TEXT NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS last_status_note")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS assessment_inputs_json")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS document_ids_json")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS correspondence_refs_json")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS deadlines_json")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS application_data_json")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS submission_reference")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS submission_channel")
    op.execute("ALTER TABLE civic_permission_cases DROP COLUMN IF EXISTS authority_id")
    op.execute("DROP TABLE IF EXISTS civic_authorities")
