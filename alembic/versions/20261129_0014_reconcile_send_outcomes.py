"""reconcile the four sends the app never reported.

Revision ID: 20261129_0014
Revises: 20261129_0013
Create Date: 2026-11-29

On 2026-11-26 the dev API restarted mid-send (uvicorn --reload) after
Gmail had already accepted the packets for sponsors 79, 80, 83 and 88:
the attempts stayed "sending" forever, because the stale-attempt sweep
was not wired into any route.  The coordinator confirmed in Gmail that
all four messages went out and stamped the sponsors dispatched by hand
(the manual_dispatch audit rows), leaving the "Sending…" indicators and
the open attempts behind.

upgrade() closes each attempt as sent, timestamps it with the sponsor's
dispatch stamp (the same instant the page shows as dispatched), and
writes the sponsor_packet_send audit event the original close would
have written, marked reconciled.  downgrade() restores the "sending"
rows and removes the reconciliation audit events.
"""

from collections.abc import Sequence
from datetime import datetime
import json

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261129_0014"
down_revision: str | None = "20261129_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The sponsors whose sends the coordinator verified in Gmail.
RECONCILED_SPONSORS = (79, 80, 83, 88)


def _naive(stamp: str) -> str:
    """Format an ISO stamp the way SQLAlchemy stores DATETIME on SQLite.

    Args:
        stamp: The stored ISO 8601 instant (UTC, with offset).

    Returns:
        The naive ``YYYY-MM-DD HH:MM:SS.ffffff`` text.
    """
    moment = datetime.fromisoformat(stamp).replace(tzinfo=None)
    return moment.strftime("%Y-%m-%d %H:%M:%S.%f")


def upgrade() -> None:
    """Close the verified attempts as sent at their dispatch instant."""
    connection = op.get_bind()
    ids = ",".join(str(int(item)) for item in RECONCILED_SPONSORS)
    rows = (
        connection.execute(
            sa.text(
                "SELECT a.id, a.season_id, a.sponsor_id, a.message_id,"
                " a.subject, a.to_email, a.bcc_emails, a.attachments,"
                " a.actor, a.user_id, s.packets_dispatched_at,"
                " sn.name AS season_name"
                " FROM sponsor_send_attempts a"
                " JOIN final_sponsor s ON s.season_id = a.season_id"
                "  AND s.sponsor_id = a.sponsor_id"
                " JOIN seasons sn ON sn.id = a.season_id"
                f" WHERE a.state = 'sending' AND a.sponsor_id IN ({ids})"
                "  AND s.packets_dispatched_at IS NOT NULL"
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        already = connection.execute(
            sa.text(
                "SELECT 1 FROM security_audit_events"
                " WHERE action = 'sponsor_packet_send'"
                " AND json_extract(details, '$.message_id') = :message_id"
            ),
            {"message_id": row["message_id"]},
        ).first()
        if already is None:
            details = {
                "actor": row["actor"],
                "state": "sent",
                "reconciled": True,
                "message_id": row["message_id"],
                "subject": row["subject"],
                "to": row["to_email"],
                "bcc": json.loads(row["bcc_emails"] or "[]"),
                "attachments": [
                    {
                        "role": item.get("role"),
                        "filename": item.get("filename"),
                        "sha256": item.get("sha256"),
                    }
                    for item in json.loads(row["attachments"] or "[]")
                ],
            }
            connection.execute(
                sa.text(
                    "INSERT INTO security_audit_events"
                    " (ts, user_id, action, object_type, object_id, season,"
                    "  details)"
                    " VALUES (:ts, :user_id, 'sponsor_packet_send',"
                    "  'sponsor', :object_id, :season, :details)"
                ),
                {
                    "ts": _naive(row["packets_dispatched_at"]),
                    "user_id": row["user_id"],
                    "object_id": str(row["sponsor_id"]),
                    "season": row["season_name"],
                    "details": json.dumps(details),
                },
            )
        connection.execute(
            sa.text(
                "UPDATE sponsor_send_attempts SET state = 'sent',"
                " finished_at = :finished_at, error = NULL WHERE id = :id"
            ),
            {
                "finished_at": _naive(row["packets_dispatched_at"]),
                "id": row["id"],
            },
        )


def downgrade() -> None:
    """Restore the open attempts and drop the reconciliation events."""
    connection = op.get_bind()
    ids = ",".join(str(int(item)) for item in RECONCILED_SPONSORS)
    connection.execute(
        sa.text(
            "UPDATE sponsor_send_attempts SET state = 'sending',"
            " finished_at = NULL, error = NULL"
            f" WHERE state = 'sent' AND sponsor_id IN ({ids})"
            "  AND provider_message_id IS NULL"
        )
    )
    connection.execute(
        sa.text(
            "DELETE FROM security_audit_events"
            " WHERE action = 'sponsor_packet_send'"
            " AND json_extract(details, '$.reconciled') = 1"
        )
    )
