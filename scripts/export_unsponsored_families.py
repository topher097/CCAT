"""Export families whose children are all unsponsored to CSV.

Reads the production store through the SQLAlchemy models and writes one
CSV row per family that has at least one child and zero sponsored
children. ``final_child.assigned_sponsor_id IS NULL`` is the canonical
sponsorship grain (see ``db/models.py``); family/sponsor-level columns
are derived mirrors. Ignored families and ignored children are excluded.

Defaults to the latest season; pass ``--season`` to override.

Connection (default = production Postgres in Dokploy, over Tailscale):
  * ``DOKPLOY_CCAT_PG_PASSWORD`` — prod database password (required
    unless ``--db-url`` is given). Lives in ``.envrc.private``.
  * ``DOKPLOY_CCAT_PG_URL`` — full URL override; otherwise the URL is
    built from ``ccat:<password>@<host>:<port>/<db>``.
  * ``DOKPLOY_CCAT_PG_HOST`` — default ``100.100.126.35`` (the VPS's
    Tailscale IP). The prod Postgres container publishes no public
    port; a ``ccat-pg-tunnel`` socat relay on the VPS binds Postgres
    to the Tailscale interface only (already running with
    ``--restart unless-stopped``; recreate with:
        docker run -d --name ccat-pg-tunnel --restart unless-stopped \
          --network dokploy-network -p 100.100.126.35:5432:5432 \
          alpine/socat tcp-listen:5432,fork,reuseaddr \
          tcp:postgres-copy-redundant-program-xyuznl:5432
    ). No SSH involved; WireGuard encrypts the path.
  * ``DOKPLOY_CCAT_PG_PORT`` — default 5432.

Usage:
    python scripts/export_unsponsored_families.py \
        [--season 3] [--out unsponsored_families.csv] [--db-url ...]
"""

import csv
import os
import sys
from typing import Any

import fire
from sqlalchemy import func, select

from ccat.db.engine import create_sync_engine
from ccat.db.models import FinalChild, FinalFamily, Season

#: CSV columns, in order.
FIELDS = [
    "family_id",
    "first_name",
    "last_name",
    "phone",
    "primary_email",
    "secondary_first_name",
    "secondary_last_name",
    "secondary_phone",
    "secondary_email",
    "street_address",
    "apt_floor",
    "city",
    "state",
    "zip_code",
    "gift_pickup_location",
    "num_children",
]


def _normalize_url(db_url: str) -> str:
    """Add the psycopg driver prefix when the caller omitted it."""
    if "psycopg" in db_url.split("@")[0] or "+" in db_url.split("://", 1)[0]:
        return db_url
    return db_url.replace("postgresql://", "postgresql+psycopg://", 1)


def _default_db_url() -> str:
    """Build the production Dokploy Postgres URL from env vars.

    Args:
        (reads DOKPLOY_CCAT_PG_PASSWORD / _URL / _HOST / _PORT)

    Returns:
        A postgresql:// URL; exits if the password is missing.
    """
    url = os.environ.get("DOKPLOY_CCAT_PG_URL")
    if url:
        return _normalize_url(url)
    password = os.environ.get("DOKPLOY_CCAT_PG_PASSWORD")
    if not password:
        raise SystemExit(
            "set DOKPLOY_CCAT_PG_PASSWORD (in .envrc.private) or pass --db-url"
        )
    host = os.environ.get("DOKPLOY_CCAT_PG_HOST", "100.100.126.35")
    port = os.environ.get("DOKPLOY_CCAT_PG_PORT", "5432")
    return f"postgresql+psycopg://ccat:{password}@{host}:{port}/ccat"


def _latest_season(conn: Any) -> int:
    """Return max(seasons.id); exit if the store has no seasons."""
    season = conn.execute(select(func.max(Season.id))).scalar()
    if season is None:
        raise SystemExit("no seasons in database")
    return season


def export(
    db_url: str | None = None,
    season: int | None = None,
    out: str = "unsponsored_families.csv",
) -> None:
    """Write one CSV row per fully-unsponsored family.

    Args:
        db_url: Postgres (or SQLite) URL; defaults to production Dokploy
            Postgres via DOKPLOY_CCAT_PG_PASSWORD (see module docstring).
        season: Season id; defaults to the latest season.
        out: Output CSV path.
    """
    engine = create_sync_engine(
        _normalize_url(db_url) if db_url else _default_db_url()
    )
    try:
        with engine.connect() as conn:
            season_id = season if season is not None else _latest_season(conn)

            # Per-family child counts: total and sponsored (non-null
            # assigned_sponsor_id). All-unsponsored means sponsored == 0.
            counts = (
                select(
                    FinalChild.season_id.label("season_id"),
                    FinalChild.family_id.label("family_id"),
                    func.count().label("total"),
                    func.count(FinalChild.assigned_sponsor_id).label(
                        "sponsored"
                    ),
                )
                .where(
                    FinalChild.season_id == season_id,
                    FinalChild.family_id.is_not(None),
                    FinalChild.ignore.isnot(True),
                )
                .group_by(FinalChild.season_id, FinalChild.family_id)
                .subquery()
            )

            query = (
                select(
                    *[getattr(FinalFamily, f) for f in FIELDS[:-1]],
                    counts.c.total.label("num_children"),
                )
                .join(
                    counts,
                    (counts.c.family_id == FinalFamily.family_id)
                    & (counts.c.season_id == FinalFamily.season_id),
                )
                .where(
                    counts.c.sponsored == 0,
                    counts.c.total > 0,
                    FinalFamily.ignore.isnot(True),
                )
                .order_by(FinalFamily.family_id)
            )

            rows = conn.execute(query).all()
    finally:
        engine.dispose()

    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(FIELDS)
        writer.writerows(rows)

    print(f"season {season_id}: {len(rows)} families -> {out}")


def main() -> None:
    """Fire CLI entry point."""
    try:
        fire.Fire(export)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
