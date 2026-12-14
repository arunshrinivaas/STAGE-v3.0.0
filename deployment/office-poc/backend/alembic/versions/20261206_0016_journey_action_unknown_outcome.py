"""Add UNKNOWN_OUTCOME to journey_actions status check constraint (Task 25.7.3).

Revision ID: 0016_journey_action_unknown_outcome
Revises: 0015_gmail_hardening
Create Date: 2026-12-06 15:58:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0016_journey_unknown_outcome"
down_revision: Union[str, Sequence[str], None] = "0015_gmail_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_STATUSES = (
    "'PENDING_APPROVAL','APPROVED','RUNNING','COMPLETED',"
    "'RETRY_PENDING','FAILED','CANCELLED','SKIPPED','REQUIRES_PERMISSION'"
)
_NEW_STATUSES = f"{_OLD_STATUSES},'UNKNOWN_OUTCOME'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE journey_actions DROP CONSTRAINT IF EXISTS ck_journey_actions_ck_journey_action_status"
    )
    op.execute(
        f"""
        ALTER TABLE journey_actions
        ADD CONSTRAINT ck_journey_actions_ck_journey_action_status
        CHECK (status IN ({_NEW_STATUSES}))
        """
    )


def downgrade() -> None:
    op.execute(
        "UPDATE journey_actions SET status = 'FAILED' WHERE status = 'UNKNOWN_OUTCOME'"
    )
    op.execute(
        "ALTER TABLE journey_actions DROP CONSTRAINT IF EXISTS ck_journey_actions_ck_journey_action_status"
    )
    op.execute(
        f"""
        ALTER TABLE journey_actions
        ADD CONSTRAINT ck_journey_actions_ck_journey_action_status
        CHECK (status IN ({_OLD_STATUSES}))
        """
    )
