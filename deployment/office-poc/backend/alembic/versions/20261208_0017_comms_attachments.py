"""Add communication_attachments table for owner-isolated Gmail MIME attachments (Task 26.3)."""
from alembic import op
import sqlalchemy as sa

revision = "0017_comms_attachments"
down_revision = "0016_journey_unknown_outcome"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS communication_attachments (
            id TEXT PRIMARY KEY,
            message_id TEXT NOT NULL REFERENCES communication_messages(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            filename TEXT NOT NULL,
            detected_mime_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256_digest TEXT NOT NULL,
            content_bytes BYTEA NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_comm_att_msg_user
            ON communication_attachments(message_id, user_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS communication_attachments;")
