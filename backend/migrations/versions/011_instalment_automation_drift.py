"""Add columns declared on the ORM models but missing from the database.

Revision ID: 011_instalment_automation_drift
Revises: 010_roles_permissions_alignment
Create Date: 2026-07-13

InstalmentPlan.missed_instalments_count / last_missed_instalment_date /
follow_up_sequence_triggered and AutomationSequence.extra_metadata were added
to the SQLAlchemy models without a matching migration, so any ORM query that
selects the full entity (e.g. GET /instalments/{plan_id}) fails with
asyncpg.exceptions.UndefinedColumnError. This brings the schema in line with
the models.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision = '011_instalment_automation_drift'
down_revision = '010_roles_permissions_alignment'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    plan_cols = {c["name"] for c in inspector.get_columns("instalment_plans")}
    if "missed_instalments_count" not in plan_cols:
        op.add_column(
            "instalment_plans",
            sa.Column("missed_instalments_count", sa.Integer(), nullable=True, server_default="0"),
        )
    if "last_missed_instalment_date" not in plan_cols:
        op.add_column(
            "instalment_plans",
            sa.Column("last_missed_instalment_date", sa.Date(), nullable=True),
        )
    if "follow_up_sequence_triggered" not in plan_cols:
        op.add_column(
            "instalment_plans",
            sa.Column("follow_up_sequence_triggered", sa.Boolean(), nullable=True, server_default=sa.false()),
        )

    sequence_cols = {c["name"] for c in inspector.get_columns("automation_sequences")}
    if "extra_metadata" not in sequence_cols:
        op.add_column(
            "automation_sequences",
            sa.Column("extra_metadata", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    plan_cols = {c["name"] for c in inspector.get_columns("instalment_plans")}
    if "follow_up_sequence_triggered" in plan_cols:
        op.drop_column("instalment_plans", "follow_up_sequence_triggered")
    if "last_missed_instalment_date" in plan_cols:
        op.drop_column("instalment_plans", "last_missed_instalment_date")
    if "missed_instalments_count" in plan_cols:
        op.drop_column("instalment_plans", "missed_instalments_count")

    sequence_cols = {c["name"] for c in inspector.get_columns("automation_sequences")}
    if "extra_metadata" in sequence_cols:
        op.drop_column("automation_sequences", "extra_metadata")
