"""add the gift-tracking tables.

Revision ID: 20261203_0019
Revises: 20261203_0018
Create Date: 2026-12-03

The gift-tracking page records the last mile of the drive in three
tables: ``gift_tracking_family`` (ID confirmation and the one
family-level pickup timestamp), ``gift_tracking_child`` (drop-off and
ready-for-dispersal timestamps per child), and ``gift_tracking_calls``
(the append-only contact-call log).  Dates are ISO text and times are
optional ``HH:MM`` text, so a manually entered timestamp may omit the
time of day.
"""

from collections.abc import Sequence
from typing import Any

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261203_0019"
down_revision: str | None = "20261203_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _attribution_columns(table: str) -> list[Any]:
    """Return the shared row-version/attribution columns.

    Args:
        table: The table name, used to keep constraint names unique.

    Returns:
        The column definitions used by both gift-tracking row tables.
    """
    return [
        sa.Column(
            "row_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("last_updated_by", sa.Text(), nullable=False),
        sa.Column("last_updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        sa.Column(
            "last_updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=f"fk_{table}_created_by_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["last_updated_by_id"],
            ["users.id"],
            name=f"fk_{table}_last_updated_by_id_users",
        ),
    ]


def upgrade() -> None:
    """Create the gift-tracking family, child, and call tables.

    The tables are created only when missing, matching the other
    idempotent revisions on this branch.
    """
    if "gift_tracking_family" in sa.inspect(op.get_bind()).get_table_names():
        return

    op.create_table(
        "gift_tracking_family",
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("family_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "id_confirmation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("pickup_date", sa.Text(), nullable=True),
        sa.Column("pickup_time", sa.Text(), nullable=True),
        *_attribution_columns("gift_tracking_family"),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["seasons.id"],
            name=op.f("fk_gift_tracking_family_season_id_seasons"),
        ),
        sa.PrimaryKeyConstraint(
            "season_id", "family_id", name=op.f("pk_gift_tracking_family")
        ),
    )

    op.create_table(
        "gift_tracking_child",
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("zite_record_id", sa.Text(), nullable=False),
        sa.Column("family_id", sa.BigInteger(), nullable=False),
        sa.Column("dropped_off_date", sa.Text(), nullable=True),
        sa.Column("dropped_off_time", sa.Text(), nullable=True),
        sa.Column("ready_date", sa.Text(), nullable=True),
        sa.Column("ready_time", sa.Text(), nullable=True),
        *_attribution_columns("gift_tracking_child"),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["seasons.id"],
            name=op.f("fk_gift_tracking_child_season_id_seasons"),
        ),
        sa.PrimaryKeyConstraint(
            "season_id", "zite_record_id", name=op.f("pk_gift_tracking_child")
        ),
    )
    with op.batch_alter_table("gift_tracking_child", schema=None) as batch_op:
        batch_op.create_index(
            "ix_gift_tracking_child_season_family",
            ["season_id", "family_id"],
            unique=False,
        )

    op.create_table(
        "gift_tracking_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("family_id", sa.BigInteger(), nullable=False),
        sa.Column("contact", sa.Text(), nullable=False),
        sa.Column("called_date", sa.Text(), nullable=False),
        sa.Column("called_time", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["seasons.id"],
            name=op.f("fk_gift_tracking_calls_season_id_seasons"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_gift_tracking_calls_created_by_id_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gift_tracking_calls")),
    )
    with op.batch_alter_table("gift_tracking_calls", schema=None) as batch_op:
        batch_op.create_index(
            "ix_gift_tracking_calls_season_family",
            ["season_id", "family_id"],
            unique=False,
        )


def downgrade() -> None:
    """Drop the gift-tracking tables."""
    op.drop_table("gift_tracking_calls")
    op.drop_table("gift_tracking_child")
    op.drop_table("gift_tracking_family")
