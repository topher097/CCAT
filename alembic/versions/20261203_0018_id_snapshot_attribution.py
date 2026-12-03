"""add durable user ids beside the username attribution snapshots.

Revision ID: 20261203_0018
Revises: 20261202_0017
Create Date: 2026-12-03

Every actor-attribution column stores the username as plain text.  A
username rename makes those historical strings stale, so each one gains
a nullable integer FK to ``users.id`` next to it: the text stays the
frozen snapshot at write time, the id is the durable identity.  System
and migration actors have no user row and keep a NULL id.

SQLite cannot add an FK column in place, so the columns are added
through ``batch_alter_table`` (table copy).  Existing rows are
backfilled once with a correlated subquery; a text value that is not a
username simply resolves to NULL.
"""

import logging
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
revision: str = "20261203_0018"
down_revision: str | None = "20261202_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, username snapshot column, new id column).
_ATTRIBUTIONS: tuple[tuple[str, str, str], ...] = (
    ("final_child", "created_by", "created_by_id"),
    ("final_child", "last_updated_by", "last_updated_by_id"),
    ("final_family", "created_by", "created_by_id"),
    ("final_family", "last_updated_by", "last_updated_by_id"),
    ("final_sponsor", "created_by", "created_by_id"),
    ("final_sponsor", "last_updated_by", "last_updated_by_id"),
    ("family_holds", "created_by", "created_by_id"),
    ("family_holds", "released_by", "released_by_id"),
    ("acquisition_runs", "actor", "actor_id"),
    ("screening_runs", "actor", "actor_id"),
    ("duplication_audit", "actor", "actor_id"),
    ("match_runs", "actor", "actor_id"),
    ("artifacts", "created_by", "created_by_id"),
    ("jobs", "requester", "requester_id"),
    ("clarification_families", "updated_by", "updated_by_id"),
    ("sponsor_drafts", "created_by", "created_by_id"),
    ("sponsor_send_attempts", "actor", "actor_id"),
    ("settings", "updated_by", "updated_by_id"),
    ("settings_history", "updated_by", "updated_by_id"),
)


def upgrade() -> None:
    """Add missing id columns and backfill every table from the snapshots.

    A shared deployment volume can already carry a column while its
    version is stamped back, so the add is skipped when the column
    exists; the backfill UPDATE is idempotent and always runs.
    """
    bind = op.get_bind()
    existing: dict[str, set[str]] = {}
    for table, text_column, id_column in _ATTRIBUTIONS:
        if table not in existing:
            existing[table] = {
                column["name"] for column in sa.inspect(bind).get_columns(table)
            }
        if id_column not in existing[table]:
            with op.batch_alter_table(table, schema=None) as batch_op:
                batch_op.add_column(
                    sa.Column(
                        id_column,
                        sa.Integer(),
                        sa.ForeignKey(
                            "users.id",
                            name=op.f(f"fk_{table}_{id_column}_users"),
                        ),
                        nullable=True,
                    )
                )
            existing[table].add(id_column)
        updated = bind.execute(
            sa.text(
                f'UPDATE "{table}" SET "{id_column}" ='
                f" (SELECT id FROM users WHERE users.username ="
                f' "{table}"."{text_column}")'
            )
        ).rowcount
        logger.info("%s.%s resolved on %d rows", table, id_column, updated)


def downgrade() -> None:
    """Drop the id columns, leaving the username snapshots intact."""
    for table, _text_column, id_column in reversed(_ATTRIBUTIONS):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column(id_column)
