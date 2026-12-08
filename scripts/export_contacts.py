"""Export family and sponsor contact emails and phones to Excel.

Reads the production store through the SQLAlchemy models and writes one
workbook with eight sheets: for families and sponsors, one sheet each
for valid emails, valid phones, invalid emails, and invalid phones.
Each sheet holds one row per matching non-null contact value: the owner
id and the owning names (empty when null), then the value.  Validity is
sourced from the season's validation tables: an email is valid when
``email_checks.status`` is ``valid`` for its normalized address (any
other ZeroBounce status counts as invalid); a phone is valid when
``phone_checks.status`` is ``valid`` and the line was not reported
``inactive`` (numbering-invalid or confirmed-inactive lines are
invalid; no line data keeps it valid).  Syntactically bad values are
invalid regardless, and a value with no provider check row falls back
to the syntax rule (emails must match ``EMAIL_RE``; phones must hold a
10-digit US number, same rule as ``ccat.domain.clean_value``).  Ignored
owners are excluded.  Each sheet also carries a ``status`` column with
the raw provider verdict (e.g. ``abuse`` for a ZeroBounce status, the
Twilio line state ``active`` / ``inactive`` / ``unknown`` for phones,
``unchecked`` when no check row exists).  A ``matched_status`` column
holds each owner's match coverage: ``full`` / ``partial`` /
``unmatched`` (families per plan D11 over their non-ignored children,
with ``split`` folded into ``partial``; sponsors by assigned angels vs
requested ``num_children``).  Sponsor sheets also carry the owner's
``affiliation`` (``sponsor_type``) and ``organization_name`` (empty
when not an organization).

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
    python scripts/export_contacts.py
    python scripts/export_contacts.py --season 3 --out contacts.xlsx
"""

import os
import re
import sys
from typing import Any

import fire
from openpyxl import Workbook
from sqlalchemy import func, select

from ccat.db.engine import create_sync_engine
from ccat.db.models import (
    EmailCheck,
    FinalChild,
    FinalFamily,
    FinalSponsor,
    PhoneCheck,
    Season,
)
from ccat.domain import EMAIL_RE, normalize_phone

#: ``(value field, first-name field, last-name field, contact kind)``
#: per family contact, in output order.
_FAMILY_CONTACTS = (
    ("phone", "first_name", "last_name", "phone"),
    (
        "secondary_phone",
        "secondary_first_name",
        "secondary_last_name",
        "phone",
    ),
    ("primary_email", "first_name", "last_name", "email"),
    (
        "secondary_email",
        "secondary_first_name",
        "secondary_last_name",
        "email",
    ),
)

#: ``(value field, first-name field, last-name field, contact kind)``
#: per sponsor contact, in output order.
_SPONSOR_CONTACTS = (
    ("phone", "first_name", "last_name", "phone"),
    ("email", "first_name", "last_name", "email"),
)

_FAMILY_HEADER = ("family_id", "first_name", "last_name")

_SPONSOR_HEADER = (
    "sponsor_id",
    "first_name",
    "last_name",
    "affiliation",
    "organization_name",
)

#: Sheet name suffixes, in tab order.
_SHEET_KINDS = (
    ("Valid Phones", "phone", True),
    ("Valid Emails", "email", True),
    ("Invalid Phones", "phone", False),
    ("Invalid Emails", "email", False),
)

#: Provider statuses that count as valid, per contact kind.
_VALID_STATUSES = {"email": {"valid"}, "phone": {"active", "unknown"}}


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


def _email(value: str) -> str | None:
    """Return the normalized email when it matches ``EMAIL_RE``.

    Args:
        value: Raw stored email.

    Returns:
        The stripped, lowercased email, or None when invalid.
    """
    cleaned = value.strip().lower()
    return cleaned if EMAIL_RE.fullmatch(cleaned) else None


def _phone(value: str) -> str | None:
    """Return the phone as stored when it is a 10-digit US number.

    Args:
        value: Raw stored phone.

    Returns:
        The value unchanged, or None when the phone rule fails.
    """
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return value if len(digits) == 10 else None


def _email_verdicts(conn: Any, season_id: int) -> dict[str, str]:
    """Read ZeroBounce email statuses for a season.

    Args:
        conn: Open SQLAlchemy connection.
        season_id: Season to read.

    Returns:
        ``normalized email -> status`` (e.g. ``valid``, ``invalid``).
    """
    return {
        str(email): str(status)
        for email, status in conn.execute(
            select(EmailCheck.normalized_email, EmailCheck.status).where(
                EmailCheck.season_id == season_id
            )
        )
        if email and status
    }


def _phone_verdicts(conn: Any, season_id: int) -> dict[str, str]:
    """Read Twilio phone verdicts for a season.

    The status column shows the live line state when the numbering-plan
    check passed (``active`` / ``inactive`` / ``unknown`` when no Line
    Status data exists) and the raw verdict otherwise (e.g.
    ``invalid``).

    Args:
        conn: Open SQLAlchemy connection.
        season_id: Season to read.

    Returns:
        ``normalized phone ->`` status text.
    """
    verdicts: dict[str, str] = {}
    for phone, status, line_status in conn.execute(
        select(
            PhoneCheck.normalized_phone,
            PhoneCheck.status,
            PhoneCheck.line_status,
        ).where(PhoneCheck.season_id == season_id)
    ):
        if not phone or not status:
            continue
        if str(status).strip().lower() != "valid":
            verdicts[str(phone)] = str(status).strip().lower()
            continue
        line = str(line_status or "").strip().lower()
        verdicts[str(phone)] = line or "unknown"
    return verdicts


def _match_status(
    conn: Any, season_id: int
) -> tuple[dict[int, str], dict[int, str]]:
    """Classify each family's and sponsor's match coverage.

    Families follow plan D11 ``assignment_state`` over their non-ignored
    children (all assigned to one sponsor = ``full``, none =
    ``unmatched``, otherwise ``partial`` — the D11 ``split`` state folds
    into ``partial``).  Sponsors compare their assigned angel count
    (from the children) against the requested ``num_children``:
    ``full`` at or above the request, ``partial`` below it,
    ``unmatched`` at zero.

    Args:
        conn: Open SQLAlchemy connection.
        season_id: Season to read.

    Returns:
        ``(family_id -> status, sponsor_id -> status)`` with values
        ``full`` / ``partial`` / ``unmatched``.
    """
    children = conn.execute(
        select(FinalChild.family_id, FinalChild.assigned_sponsor_id).where(
            FinalChild.season_id == season_id,
            FinalChild.ignore.isnot(True),
            FinalChild.family_id.isnot(None),
        )
    ).all()
    family_kids: dict[int, list[int | None]] = {}
    sponsor_assigned: dict[int, int] = {}
    for family_id, sponsor_id in children:
        family_kids.setdefault(family_id, []).append(sponsor_id)
        if sponsor_id is not None:
            sponsor_assigned[sponsor_id] = (
                sponsor_assigned.get(sponsor_id, 0) + 1
            )

    family_status: dict[int, str] = {}
    for family_id, sponsors in family_kids.items():
        assigned = [s for s in sponsors if s is not None]
        if not assigned:
            state = "unmatched"
        elif len(assigned) == len(sponsors) and len(set(assigned)) == 1:
            state = "full"
        else:
            state = "partial"
        family_status[family_id] = state

    sponsor_status: dict[int, str] = {}
    for sponsor_id, num_children in conn.execute(
        select(FinalSponsor.sponsor_id, FinalSponsor.num_children).where(
            FinalSponsor.season_id == season_id,
            FinalSponsor.ignore.isnot(True),
        )
    ):
        assigned = sponsor_assigned.get(sponsor_id, 0)
        if assigned == 0:
            state = "unmatched"
        elif num_children and assigned < num_children:
            state = "partial"
        else:
            state = "full"
        sponsor_status[sponsor_id] = state
    return family_status, sponsor_status


def _contact_rows(
    conn: Any,
    model: Any,
    id_attr: str,
    specs: tuple[tuple[str, str, str, str], ...],
    season_id: int,
    email_status: dict[str, str],
    phone_status: dict[str, str],
    matched: dict[int, str],
    extra: tuple[str, ...] = (),
) -> dict[tuple[str, bool], list[list[Any]]]:
    """Collect valid/invalid contact rows for one owner model.

    Args:
        conn: Open SQLAlchemy connection.
        model: ``FinalFamily`` or ``FinalSponsor``.
        id_attr: Name of the owner-id column on ``model``.
        specs: ``(value field, first-name field, last-name field,
            contact kind)`` per contact, in output order.
        season_id: Season to export.
        email_status: ZeroBounce statuses from ``_email_verdicts``.
        phone_status: Folded Twilio verdicts from ``_phone_verdicts``.
        matched: ``full`` / ``partial`` / ``unmatched`` per owner id
            from ``_match_status``.
        extra: Extra owner columns read verbatim after the names
            (e.g. sponsor affiliation and organization name).

    Returns:
        Per ``(kind, valid)`` key, output rows: owner id, names, the
        extra columns, the contact value, the provider status
        (``unchecked`` when no check row exists), and the match status.
    """
    id_column = getattr(model, id_attr)
    columns: list[Any] = [id_column]
    for value, first, last, _ in specs:
        columns += [
            getattr(model, value),
            getattr(model, first),
            getattr(model, last),
        ]
    columns += [getattr(model, name) for name in extra]

    rows = conn.execute(
        select(*columns)
        .where(model.season_id == season_id, model.ignore.isnot(True))
        .order_by(id_column)
    ).all()

    grouped: dict[tuple[str, bool], list[list[Any]]] = {}
    for row in rows:
        for i, (_, _, _, kind) in enumerate(specs):
            value, first, last = row[1 + 3 * i : 4 + 3 * i]
            if value is None:
                continue
            clean = _email(value) if kind == "email" else _phone(value)
            if kind == "email":
                # No provider row: syntax rule is the fallback.
                status = email_status.get(value.strip().lower())
                out_value = clean if clean is not None else value
            else:
                status = phone_status.get(normalize_phone(value))
                out_value = value
            valid = clean is not None and (
                status is None or status in _VALID_STATUSES[kind]
            )
            grouped.setdefault((kind, valid), []).append(
                [
                    row[0],
                    first or "",
                    last or "",
                    *(v or "" for v in row[1 + 3 * len(specs) :]),
                    out_value,
                    status or "unchecked",
                    matched.get(row[0], "unmatched"),
                ]
            )
    return grouped


def export(
    season: int | None = None,
    out: str = "contacts.xlsx",
    db_url: str | None = None,
) -> None:
    """Write the eight-sheet family/sponsor contact workbook.

    Args:
        season: Season id; defaults to the latest season.
        out: Output workbook path.
        db_url: Postgres (or SQLite) URL; defaults to production Dokploy
            Postgres via DOKPLOY_CCAT_PG_PASSWORD (see module docstring).
    """
    engine = create_sync_engine(
        _normalize_url(db_url) if db_url else _default_db_url()
    )
    try:
        with engine.connect() as conn:
            season_id = season if season is not None else _latest_season(conn)
            email_status = _email_verdicts(conn, season_id)
            phone_status = _phone_verdicts(conn, season_id)
            family_matched, sponsor_matched = _match_status(conn, season_id)
            family_rows = _contact_rows(
                conn,
                FinalFamily,
                "family_id",
                _FAMILY_CONTACTS,
                season_id,
                email_status,
                phone_status,
                family_matched,
            )
            sponsor_rows = _contact_rows(
                conn,
                FinalSponsor,
                "sponsor_id",
                _SPONSOR_CONTACTS,
                season_id,
                email_status,
                phone_status,
                sponsor_matched,
                ("sponsor_type", "organization_name"),
            )
    finally:
        engine.dispose()

    workbook = Workbook()
    workbook.remove(workbook.active)
    n_rows = 0
    for prefix, grouped, header in (
        ("Families", family_rows, _FAMILY_HEADER),
        ("Sponsors", sponsor_rows, _SPONSOR_HEADER),
    ):
        for suffix, kind, valid in _SHEET_KINDS:
            sheet = workbook.create_sheet(f"{prefix} {suffix}")
            sheet.append((*header, kind, "status", "matched_status"))
            rows = grouped.get((kind, valid), [])
            for row in rows:
                sheet.append(row)
            n_rows += len(rows)
    workbook.save(out)

    print(f"season {season_id}: {n_rows} contact rows -> {out}")


def main() -> None:
    """Fire CLI entry point."""
    try:
        fire.Fire(export)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
