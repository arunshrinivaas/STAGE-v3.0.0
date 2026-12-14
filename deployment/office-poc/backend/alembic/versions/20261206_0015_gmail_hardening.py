"""Gmail OAuth & Communications Hardening (Task 25.7.2).

Revision ID: 0015_gmail_hardening
Revises: 0014_travel_intelligence
Create Date: 2026-12-06 14:55:00

Safety notes:
- Adds a partial unique index on active (non-REVOKED) communication_accounts
  so reconnecting Gmail updates the active row while preserving historical
  REVOKED accounts.
- Adds rfc_message_id and dispatch_attempt_id columns to communication_messages
  for durable RFC Message-ID tracking and uncertain-outcome reconciliation.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015_gmail_hardening"
down_revision: Union[str, Sequence[str], None] = "0014_travel_intelligence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("communication_messages", sa.Column("rfc_message_id", sa.Text(), nullable=True))
    op.add_column("communication_messages", sa.Column("dispatch_attempt_id", sa.Text(), nullable=True))
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_comm_accounts_active_user_provider_email
        ON communication_accounts (user_id, provider, LOWER(account_email))
        WHERE status != 'REVOKED'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_comm_accounts_active_user_provider_email")
    op.drop_column("communication_messages", "dispatch_attempt_id")
    op.drop_column("communication_messages", "rfc_message_id")
