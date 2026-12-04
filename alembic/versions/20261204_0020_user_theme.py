"""add the users.theme column.

Revision ID: 20261204_0020
Revises: 20261203_0019
Create Date: 2026-12-04

``users.theme`` stores one staff account's UI theme choice
("light"/"dark"/"system").  NULL means the system default, so every
existing account keeps the current behaviour without a backfill.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261204_0020"
down_revision: str | None = "20261203_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _user_columns() -> set[str]:
    """Return the current ``users`` column names.

    Returns:
        The column names present on the table.
    """
    return {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("users")
    }


def upgrade() -> None:
    """Add the nullable ``users.theme`` column when it is missing."""
    if "theme" not in _user_columns():
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.add_column(sa.Column("theme", sa.Text(), nullable=True))


def downgrade() -> None:
    """Drop ``users.theme`` when it is present."""
    if "theme" in _user_columns():
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.drop_column("theme")
