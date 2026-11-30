"""add caller_name and line_status to phone_checks.

Revision ID: 20261129_0013
Revises: 20261129_0012
Create Date: 2026-11-29

The paid Lookup re-check now requests the caller-name and Line Status
packages alongside Line Type Intelligence; both verdicts get their own
column next to ``line_type`` (the full provider payload stays in
``response_json``).
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261129_0013"
down_revision: str | None = "20261129_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the two nullable package columns when missing.

    A database that was migrated by this revision and then re-stamped
    (the deployment runs one branch's migrations against a shared
    volume) must be able to take the revision again.
    """
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("phone_checks")
    }
    with op.batch_alter_table("phone_checks", schema=None) as batch_op:
        if "caller_name" not in existing:
            batch_op.add_column(sa.Column("caller_name", sa.Text()))
        if "line_status" not in existing:
            batch_op.add_column(sa.Column("line_status", sa.Text()))


def downgrade() -> None:
    """Drop the two package columns."""
    with op.batch_alter_table("phone_checks", schema=None) as batch_op:
        batch_op.drop_column("caller_name")
        batch_op.drop_column("line_status")
