"""add email one-time-code login.

Revision ID: 20261130_0015
Revises: 20261129_0014
Create Date: 2026-11-30

``users.email`` becomes the OTP login identity and the Admin-page
allowlist (unique, nullable so existing accounts keep working);
``users.last_login_at`` records the latest successful sign-in.  The
new ``login_codes`` table holds one single-use emailed code per row:
the per-row pyotp secret lets verification recompute the 6-digit code,
and only its sha256 hash is stored at rest.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261130_0015"
down_revision: str | None = "20261129_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the user columns/index and create the login_codes table.

    Every step tolerates a database already carrying it: the deployment
    runs one branch's migrations against a shared volume.
    """
    inspector = sa.inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns("users")}
    with op.batch_alter_table("users", schema=None) as batch_op:
        if "email" not in existing:
            batch_op.add_column(sa.Column("email", sa.Text(), nullable=True))
        if "last_login_at" not in existing:
            batch_op.add_column(
                sa.Column(
                    "last_login_at", sa.DateTime(timezone=True), nullable=True
                )
            )
    indexes = {
        index["name"]
        for index in sa.inspect(op.get_bind()).get_indexes("users")
    }
    if "ix_users_email" not in indexes:
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.create_index("ix_users_email", ["email"], unique=True)
    if "login_codes" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "login_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("secret", sa.Text(), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_codes")),
    )
    with op.batch_alter_table("login_codes", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_login_codes_email"), ["email"], unique=False
        )


def downgrade() -> None:
    """Drop the login_codes table, the email index, and the user columns."""
    op.drop_table("login_codes")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index("ix_users_email")
        batch_op.drop_column("last_login_at")
        batch_op.drop_column("email")
