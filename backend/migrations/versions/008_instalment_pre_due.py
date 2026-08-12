"""Add pre_due_reminder_sent column to instalment_schedules.

Revision ID: 008_instalment_pre_due
Revises: 007_negotiation_alignment
Create Date: 2026-07-08

Adds a column used by the daily overdue-instalment task to track whether the
pre-due (3 days before due date) reminder has already been sent, per TRD
§4.4.7 (missed instalment handling — follow-up begins BEFORE due date).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision = '008_instalment_pre_due'
down_revision = '007_negotiation_alignment'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("instalment_schedules")}
    if "pre_due_reminder_sent" not in existing_cols:
        op.add_column(
            "instalment_schedules",
            sa.Column(
                "pre_due_reminder_sent",
                sa.Boolean(),
                nullable=True,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("instalment_schedules")}
    if "pre_due_reminder_sent" in existing_cols:
        op.drop_column("instalment_schedules", "pre_due_reminder_sent")
