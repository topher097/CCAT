"""add the phone-validation tables.

Revision ID: 20261129_0012
Revises: 20261126_0011
Create Date: 2026-11-29

Twilio Lookup v2 results are cached in the database so a number is
never looked up twice in a season: ``phone_checks`` holds one result
per normalized phone (the replay entity, mirrored on
``email_checks``), and ``phone_check_targets`` expands each check to
the (record, field) pairs that carried the number, mirrored on
``email_check_targets``.

The unique (season_id, normalized_phone) constraint enforces the
replay; the targets carry no unique constraints because repeated
targets legitimately exist.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261129_0012"
down_revision: str | None = "20261126_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the phone-check and phone-check-target tables.

    The tables are created only when missing: a database that was
    migrated by this revision and then re-stamped (the deployment runs
    one branch's migrations against a shared volume) must be able to
    take the revision again.
    """
    if "phone_checks" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "phone_checks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("normalized_phone", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("validation_errors", sa.Text(), nullable=True),
        sa.Column("line_type", sa.Text(), nullable=True),
        sa.Column("response_json", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["seasons.id"],
            name=op.f("fk_phone_checks_season_id_seasons"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_phone_checks")),
        sa.UniqueConstraint(
            "season_id", "normalized_phone", name="uq_phone_checks_phone"
        ),
    )
    op.create_table(
        "phone_check_targets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("phone_check_id", sa.Integer(), nullable=False),
        sa.Column("source_sheet", sa.Text(), nullable=True),
        sa.Column("zite_record_id", sa.Text(), nullable=True),
        sa.Column("field", sa.Text(), nullable=True),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["phone_check_id"],
            ["phone_checks.id"],
            name=op.f("fk_phone_check_targets_phone_check_id_phone_checks"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_phone_check_targets")),
    )
    with op.batch_alter_table("phone_check_targets", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_phone_check_targets_phone_check_id"),
            ["phone_check_id"],
            unique=False,
        )


def downgrade() -> None:
    """Drop the phone-check-target and phone-check tables."""
    op.drop_table("phone_check_targets")
    op.drop_table("phone_checks")
