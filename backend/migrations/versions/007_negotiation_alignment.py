"""Align negotiation_states with model (TRD 6.1).

Revision ID: 007_negotiation_alignment
Revises: 006_engine_room_alignment
Create Date: 2026-07-08

Adds columns present in the `NegotiationState` SQLAlchemy model that were
missing from the initial `001_add_engine_room_models` migration:

  - initial_price
  - agreed_price
  - instalment_offered, instalment_stage
  - negotiation_result
  - has_university_exception, university_exception_notes
  - is_module_pricing (adds new; keep existing is_module_bundle for backward compat)
  - module_tasks
  - notes
  - escalation_reason
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic
revision = '007_negotiation_alignment'
down_revision = '006_engine_room_alignment'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_COLUMNS = [
    ("initial_price", sa.Column("initial_price", sa.Float, nullable=True)),
    ("agreed_price", sa.Column("agreed_price", sa.Float, nullable=True)),
    ("instalment_offered", sa.Column("instalment_offered", sa.Boolean, nullable=True, server_default=sa.false())),
    ("instalment_stage", sa.Column("instalment_stage", sa.Integer, nullable=True)),
    ("negotiation_result", sa.Column("negotiation_result", sa.String(50), nullable=True)),
    ("has_university_exception", sa.Column("has_university_exception", sa.Boolean, nullable=True, server_default=sa.false())),
    ("university_exception_notes", sa.Column("university_exception_notes", sa.Text, nullable=True)),
    ("is_module_pricing", sa.Column("is_module_pricing", sa.Boolean, nullable=True, server_default=sa.false())),
    ("module_tasks", sa.Column("module_tasks", postgresql.JSONB, nullable=True)),
    ("notes", sa.Column("notes", sa.Text, nullable=True)),
    ("escalation_reason", sa.Column("escalation_reason", sa.Text, nullable=True)),
]


def upgrade() -> None:
    """Add missing columns to negotiation_states."""
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("negotiation_states")}

    for name, col in NEW_COLUMNS:
        if name not in existing_cols:
            op.add_column("negotiation_states", col)

    # Backfill initial_price from current_price for existing rows so it is populated.
    conn.execute(sa.text(
        "UPDATE negotiation_states SET initial_price = current_price "
        "WHERE initial_price IS NULL"
    ))


def downgrade() -> None:
    """Remove added columns."""
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns("negotiation_states")}

    for name, _col in reversed(NEW_COLUMNS):
        if name in existing_cols:
            op.drop_column("negotiation_states", name)
