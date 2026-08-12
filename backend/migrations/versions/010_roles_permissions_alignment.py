"""Align roles table with Role model and seed system roles.

Revision ID: 010_roles_permissions_alignment
Revises: 009_seed_automation_sequences
Create Date: 2026-07-10

The initial migration created roles.is_system_role and a NOT NULL tenant_id,
but the Role model expects is_system, is_default, and nullable tenant_id for
platform-wide system roles. Registration fails without this alignment.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision = "010_roles_permissions_alignment"
down_revision = "009_seed_automation_sequences"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    role_cols = {c["name"] for c in inspector.get_columns("roles")}

    if "is_system_role" in role_cols and "is_system" not in role_cols:
        op.alter_column("roles", "is_system_role", new_column_name="is_system")

    role_cols = {c["name"] for c in sa.inspect(conn).get_columns("roles")}
    if "is_default" not in role_cols:
        op.add_column(
            "roles",
            sa.Column(
                "is_default",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
                comment="Whether this is the default role for new users",
            ),
        )

    tenant_id_col = next(c for c in sa.inspect(conn).get_columns("roles") if c["name"] == "tenant_id")
    if not tenant_id_col.get("nullable", True):
        op.alter_column("roles", "tenant_id", nullable=True)

    role_indexes = {idx["name"] for idx in sa.inspect(conn).get_indexes("roles")}
    if "ix_roles_name" not in role_indexes:
        op.create_index("ix_roles_name", "roles", ["name"], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    role_cols = {c["name"] for c in inspector.get_columns("roles")}

    role_indexes = {idx["name"] for idx in inspector.get_indexes("roles")}
    if "ix_roles_name" in role_indexes:
        op.drop_index("ix_roles_name", table_name="roles")

    if "is_default" in role_cols:
        op.drop_column("roles", "is_default")

    if "is_system" in role_cols and "is_system_role" not in role_cols:
        op.alter_column("roles", "is_system", new_column_name="is_system_role")

    tenant_id_col = next(c for c in sa.inspect(conn).get_columns("roles") if c["name"] == "tenant_id")
    if tenant_id_col.get("nullable", False):
        op.alter_column("roles", "tenant_id", nullable=False)
