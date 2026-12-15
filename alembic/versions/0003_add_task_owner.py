"""add tasks.owner_id

Existing-data strategy: the column is added as NULLABLE and no row is
modified, so the upgrade is non-destructive and works on a populated table.
Legacy rows keep owner_id NULL; only administrators can see them until an
operator assigns them with `python -m app.cli assign-legacy-tasks`. New tasks
always receive an owner from the service layer.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("owner_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_tasks_owner_id_users"),
        "tasks",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_tasks_owner_id", "tasks", ["owner_id"])


def downgrade() -> None:
    # Only the ownership link is dropped; the tasks themselves are preserved.
    op.drop_index("ix_tasks_owner_id", table_name="tasks")
    op.drop_constraint(op.f("fk_tasks_owner_id_users"), "tasks", type_="foreignkey")
    op.drop_column("tasks", "owner_id")
