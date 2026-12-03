"""store application settings in the database.

Revision ID: 20261202_0017
Revises: 20261201_0016
Create Date: 2026-12-02

``settings`` holds the complete validated configuration tree as one
JSON document under the key ``'current'``; ``settings_history`` keeps
one row per successful save.  The upgrade seeds the singleton from the
JSON file named by ``CCAT_CONFIG`` (or the bundled season config) when
the table is empty, so an empty table cannot brick boot.

PostgreSQL gets JSONB; SQLite (dev and tests) gets plain JSON.
"""

import json
import logging
import os
from collections.abc import Sequence
from pathlib import Path

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
revision: str = "20261202_0017"
down_revision: str | None = "20261201_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

#: Deployment root (CCAT_ROOT in the image, the checkout otherwise).
_ROOT = Path(
    os.environ.get("CCAT_ROOT") or Path(__file__).resolve().parents[2]
).resolve()


def _seed_data() -> dict[str, object] | None:
    """Read the seed configuration file without validating it.

    Returns:
        The parsed JSON object, or None when the file is missing or is
        not a JSON object (the upgrade then leaves the table empty and
        the config loader's file fallback applies).
    """
    path = Path(
        os.environ.get("CCAT_CONFIG") or _ROOT / "config" / "ccat_2026.json"
    )
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        logger.warning("settings seed file unreadable: %s", path)
        return None
    if not isinstance(data, dict):
        logger.warning("settings seed file does not hold an object: %s", path)
        return None
    return data


def upgrade() -> None:
    """Create both settings tables and seed the singleton when empty."""
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "settings" not in tables:
        op.create_table(
            "settings",
            sa.Column("key", sa.Text(), nullable=False),
            sa.Column("value", _JSON, nullable=False),
            sa.Column(
                "row_version",
                sa.Integer(),
                server_default=sa.text("1"),
                nullable=False,
            ),
            sa.Column("updated_by", sa.Text(), nullable=False),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("key", name=op.f("pk_settings")),
        )
    if "settings_history" not in tables:
        op.create_table(
            "settings_history",
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                autoincrement=True,
                nullable=False,
            ),
            sa.Column("value", _JSON, nullable=False),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("updated_by", sa.Text(), nullable=False),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_settings_history")),
        )
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT count(*) FROM settings")).scalar():
        return
    data = _seed_data()
    if data is None:
        return
    settings = sa.table(
        "settings",
        sa.column("key", sa.Text),
        sa.column("value", _JSON),
        sa.column("row_version", sa.Integer),
        sa.column("updated_by", sa.Text),
    )
    bind.execute(
        settings.insert().values(
            key="current",
            value=data,
            row_version=1,
            updated_by="migration",
        )
    )


def downgrade() -> None:
    """Drop both settings tables."""
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "settings_history" in tables:
        op.drop_table("settings_history")
    if "settings" in tables:
        op.drop_table("settings")
