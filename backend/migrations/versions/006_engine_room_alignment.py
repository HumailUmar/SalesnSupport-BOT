"""Engine Room alignment: add missing automation_executions columns.

Revision ID: 006_engine_room_alignment
Revises: 005_add_question_bank_templates
Create Date: 2026-07-08

Adds columns required by AutomationExecution model that were missing from
the initial engine_room migration:
  - order_id
  - stopped_at
  - stop_reason
  - context_data (JSONB)
  - notes
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic
revision = '006_engine_room_alignment'
down_revision = '005_add_question_bank_templates'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add missing columns to automation_executions."""
    # Use IF NOT EXISTS-style guards by inspecting the table first.
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("automation_executions")}

    if "order_id" not in existing_cols:
        op.add_column(
            "automation_executions",
            sa.Column("order_id", sa.String(255), nullable=True, index=True),
        )
        op.create_index(
            "ix_automation_executions_order_id",
            "automation_executions",
            ["order_id"],
        )

    if "stopped_at" not in existing_cols:
        op.add_column(
            "automation_executions",
            sa.Column("stopped_at", sa.DateTime, nullable=True),
        )

    if "stop_reason" not in existing_cols:
        op.add_column(
            "automation_executions",
            sa.Column("stop_reason", sa.String(100), nullable=True),
        )

    if "context_data" not in existing_cols:
        op.add_column(
            "automation_executions",
            sa.Column("context_data", postgresql.JSONB, nullable=True),
        )

    if "notes" not in existing_cols:
        op.add_column(
            "automation_executions",
            sa.Column("notes", sa.Text, nullable=True),
        )


def downgrade() -> None:
    """Remove added columns."""
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("automation_executions")}

    if "notes" in existing_cols:
        op.drop_column("automation_executions", "notes")
    if "context_data" in existing_cols:
        op.drop_column("automation_executions", "context_data")
    if "stop_reason" in existing_cols:
        op.drop_column("automation_executions", "stop_reason")
    if "stopped_at" in existing_cols:
        op.drop_column("automation_executions", "stopped_at")
    if "order_id" in existing_cols:
        try:
            op.drop_index("ix_automation_executions_order_id", table_name="automation_executions")
        except Exception:
            pass
        op.drop_column("automation_executions", "order_id")
