"""Add IANA timezone preference column to user_settings (Task 26.4)."""
from alembic import op

revision = "0018_user_timezone"
down_revision = "0017_comms_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE user_settings DROP COLUMN IF EXISTS timezone")
