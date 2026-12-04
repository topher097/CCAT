"""add the imported sponsor budget/packet flags to the raw snapshot.

Revision ID: 20261204_0021
Revises: 20261204_0020
Create Date: 2026-12-04

The Zite sponsor table carries ``Elevated Angel Budget`` and
``Physical Sponsor Packet Request`` checkboxes.  Acquisition keeps raw
values verbatim, so ``raw_sponsor`` gains the same two nullable boolean
columns the persistent ``final_sponsor`` store already has.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261204_0021"
down_revision: str | None = "20261204_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: New raw-sponsor flag columns.
_COLUMNS: tuple[str, ...] = ("elevated_budget", "physical_packet")


def _raw_columns() -> set[str]:
    """Return the current ``raw_sponsor`` column names.

    Returns:
        The column names present on the table.
    """
    return {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("raw_sponsor")
    }


def upgrade() -> None:
    """Add the missing raw-sponsor flag columns."""
    existing = _raw_columns()
    with op.batch_alter_table("raw_sponsor", schema=None) as batch_op:
        for column in _COLUMNS:
            if column not in existing:
                batch_op.add_column(
                    sa.Column(column, sa.Boolean(), nullable=True)
                )


def downgrade() -> None:
    """Drop the raw-sponsor flag columns when present."""
    existing = _raw_columns()
    with op.batch_alter_table("raw_sponsor", schema=None) as batch_op:
        for column in _COLUMNS:
            if column in existing:
                batch_op.drop_column(column)
