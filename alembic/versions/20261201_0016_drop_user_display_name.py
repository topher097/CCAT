"""drop the users display_name column.

Revision ID: 20261201_0016
Revises: 20261130_0015
Create Date: 2026-12-01

A staff account carries one human name: its username.  The separate
``users.display_name`` column is unused by the API and the SPA, so it
is dropped.  Sponsor, manual-match, address-check, and screening
``display_name`` values are different concepts and stay untouched.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261201_0016"
down_revision: str | None = "20261130_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop ``users.display_name`` when the column is still there.

    A database already migrated by this revision (the deployment runs
    one branch's migrations against a shared volume) must still take
    the revision.
    """
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("users")
    }
    if "display_name" in existing:
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.drop_column("display_name")


def downgrade() -> None:
    """Restore the nullable column."""
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("users")
    }
    if "display_name" not in existing:
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.add_column(sa.Column("display_name", sa.Text()))
