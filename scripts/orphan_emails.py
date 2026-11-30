"""Report emails for orphaned children.

Orphans are ``final_child`` rows with a null ``family_id`` (the active
SQLite store); each child's contact address is its ``primary_email``.
Prints a table of orphaned children per email with each child's
submission timestamp and email validity, then a comma-separated unique
email list.

With ``--verify-emails``, runs the house ZeroBounce engine on orphan
emails with no stored check yet and persists the results to
``email_checks`` (same shape as the pipeline's replay log).
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import fire

from ccat.engines.zerobounce_email_check import (
    OutOfCreditsError,
    validate_email,
)

DEFAULT_DB_FILE = Path("output/ccat.sqlite3")


def load_email_checks(connection: sqlite3.Connection) -> dict[str, str]:
    """Load ZeroBounce statuses keyed by normalized email.

    Args:
        connection: Open read-only connection.

    Returns:
        Map of normalized email to ``status (sub_status)`` label.

    Raises:
        sqlite3.Error: If the ``email_checks`` table is unusable.
    """
    return {
        email.lower(): status.lower() + (f" ({sub.lower()})" if sub else "")
        for email, status, sub in connection.execute(
            "SELECT normalized_email, status, sub_status FROM email_checks"
        )
        if status
    }


def orphan_rows(db_file: Path) -> list[tuple[str, str, str, str, str]]:
    """Collect orphaned children keyed by their primary email.

    Args:
        db_file: Path to the CCAT SQLite database.

    Returns:
        One tuple per orphan: (email, first_name, zite_record_id,
        created timestamp, email validity), in stored order.

    Raises:
        FileNotFoundError: If ``db_file`` does not exist.
        sqlite3.Error: If the database or ``final_child`` table is unusable.
    """
    if not db_file.exists():
        raise FileNotFoundError(f"SQLite database not found: {db_file}")

    connection = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT primary_email, first_name, zite_record_id, created"
            " FROM final_child"
            " WHERE family_id IS NULL AND primary_email IS NOT NULL"
        ).fetchall()
        email_checks = load_email_checks(connection)
    finally:
        connection.close()

    return [
        (
            email.strip(),
            first_name or "",
            record_id,
            created or "",
            email_checks.get(email.strip().lower(), "unchecked"),
        )
        for email, first_name, record_id, created in rows
        if email.strip()
    ]


def verify_unchecked(db_file: Path) -> None:
    """Verify orphan emails that have no stored check yet.

    Calls the house ZeroBounce engine once per unique email and
    persists each result to ``email_checks`` per season, mirroring the
    repository's replay-log insert (``append_email_log`` shape).
    Results the engine could not obtain (API failure, no credits key,
    greylist-pending) are left unchecked for a later run.

    Args:
        db_file: Path to the CCAT SQLite database.

    Raises:
        FileNotFoundError: If ``db_file`` does not exist.
        OutOfCreditsError: The ZeroBounce account has no credits left.
        sqlite3.Error: If the database write fails.
    """
    if not db_file.exists():
        raise FileNotFoundError(f"SQLite database not found: {db_file}")

    connection = sqlite3.connect(db_file)
    try:
        checked = {
            (season, email.lower())
            for season, email in connection.execute(
                "SELECT season_id, normalized_email FROM email_checks"
            )
        }
        todo = {
            (season, email.strip().lower())
            for season, email in connection.execute(
                "SELECT DISTINCT season_id, primary_email FROM final_child"
                " WHERE family_id IS NULL AND primary_email IS NOT NULL"
            )
            if email.strip() and (season, email.strip().lower()) not in checked
        }
        if not todo:
            print("No unchecked orphan emails.")
            return

        # One API call per unique normalized email, reused across seasons.
        results: dict[str, dict[str, str | bool] | None] = {}
        for email in sorted({normalized for _, normalized in todo}):
            results[email] = validate_email(email)
            if results[email] is None:
                print(f"Skipping {email}: no result.")

        for season, normalized in todo:
            result = results.get(normalized)
            if not result:
                continue
            cursor = connection.execute(
                "INSERT OR IGNORE INTO email_checks"
                " (season_id, normalized_email, status, sub_status,"
                "  did_you_mean, response_json, checked_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    season,
                    normalized,
                    str(result["status"]),
                    str(result["sub_status"]) if result["sub_status"] else None,
                    str(result["did_you_mean"])
                    if result["did_you_mean"]
                    else None,
                    str(result["raw_response"]),
                    str(result["processed_at"]),
                ),
            )
            if cursor.rowcount:
                connection.execute(
                    "INSERT INTO email_check_targets"
                    " (email_check_id, source_sheet, zite_record_id, field, email)"
                    " SELECT id, 'final_child', NULL, 'primary_email', ?"
                    " FROM email_checks"
                    " WHERE season_id = ? AND normalized_email = ?",
                    (normalized, season, normalized),
                )
        connection.commit()
    finally:
        connection.close()


def format_timestamp(created: str) -> str:
    """Format an ISO timestamp as ``YYYY-MM-DD HH:MM:SS``."""
    return created[:19].replace("T", " ")


def build_table(rows: list[tuple[str, str, str, str, str]]) -> str:
    """Render the per-email orphan table.

    Args:
        rows: Orphan tuples from :func:`orphan_rows`.

    Returns:
        A fixed-width table: email, orphan count, child, created time,
        email validity.
    """
    # Order-stable email grouping, matching the email list order.
    grouped: dict[str, list[tuple[str, str, str, str]]] = {}
    for email, first_name, record_id, created, valid in rows:
        grouped.setdefault(email, []).append(
            (first_name, record_id, created, valid)
        )

    table_rows = [
        (
            email,
            str(len(children)),
            f"{name} ({record_id[:8]})",
            format_timestamp(created),
            valid,
        )
        for email, children in grouped.items()
        for name, record_id, created, valid in children
    ]

    headers = ("email", "orphaned_children", "child", "created", "email_valid")
    widths = [
        max(len(h), *(len(r[i]) for r in table_rows))
        for i, h in enumerate(headers)
    ]
    lines = [
        "  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=False))
    ]
    lines.append("  ".join("-" * w for w in widths))
    lines.extend(
        "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=False))
        for row in table_rows
    )
    return "\n".join(lines)


def main(db_file: Path = DEFAULT_DB_FILE, verify_emails: bool = False) -> int:
    """Run the script; optionally verify unchecked orphan emails first.

    Args:
        db_file: Path to the CCAT SQLite database.
        verify_emails: Run the ZeroBounce engine on orphan emails with
            no stored check yet before reporting.

    Returns:
        Process exit code: 0 on success, 1 on failure, 2 out of credits.
    """
    try:
        if verify_emails:
            verify_unchecked(db_file)
        rows = orphan_rows(db_file)
    except OutOfCreditsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    emails: list[str] = []
    seen: set[str] = set()
    for email, *_ in rows:
        if email not in seen:
            seen.add(email)
            emails.append(email)

    if rows:
        print(build_table(rows))
        print()
    print(",".join(emails))
    return 0


if __name__ == "__main__":
    fire.Fire(main)
