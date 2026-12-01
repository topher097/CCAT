"""One-off SQLite -> Postgres conversion for CCAT (cutover tool).

Creates a consistent snapshot of the source SQLite database through the
SQLite online-backup API (safe against concurrent writers), builds the
Postgres schema by running the real Alembic chain, copies every row
table-by-table in foreign-key order through the typed SQLAlchemy models,
resyncs identity sequences, and verifies row counts per table.  It exits
non-zero on ANY mismatch — a partially-verified migration is a failed
migration.

Safety properties:
  * the source file is never opened for writing (snapshot copy is taken);
  * the target must be EMPTY (no pre-existing tables) — refused otherwise;
  * the source must pass ``PRAGMA integrity_check`` AND
    ``PRAGMA foreign_key_check`` before any row is copied;
  * per-table row counts must match source exactly or the run fails.

Run with the application STOPPED (api + worker): the snapshot protects
against corruption, not against rows written after it — those would be
lost.  Post-cutover writes go to Postgres.

Usage:
    python scripts/convert_sqlite_to_postgres.py \
        --sqlite /path/to/ccat.sqlite3 \
        --postgres postgresql://ccat:pw@host:5432/ccat
"""

import argparse
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sqlalchemy import Insert, Table, insert, select, text

from ccat.db.engine import create_sync_engine, run_migrations
from ccat.db.models import Base

#: Rows per INSERT batch (bounded memory on large tables).
_CHUNK = 1000


def _snapshot(source_path: Path, dest: Path) -> Path:
    """Create a consistent copy of the source via the backup API.

    Args:
        source_path: Path to the live SQLite database file.
        dest: Where to write the snapshot (must not be the source).

    Returns:
        Path to the snapshot file (never the original).
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    try:
        snapshot = sqlite3.connect(dest)
        try:
            try:
                source.backup(snapshot)
            except sqlite3.OperationalError as exc:
                # A backup-API output keeps the WAL journal-mode byte but
                # ships no -wal file; on read-only media (or a read-only
                # mount) opening it wants -shm creation and fails. The
                # file is a closed, complete copy — safe to open
                # immutable, which skips wal/shm entirely.
                if "readonly" not in str(exc) and "unable to open" not in str(
                    exc
                ):
                    raise
                source.close()
                source = sqlite3.connect(
                    f"file:{source_path}?mode=ro&immutable=1", uri=True
                )
                source.backup(snapshot)
        finally:
            snapshot.close()
    finally:
        source.close()
    return dest


def _check_source(snapshot_path: Path) -> None:
    """Fail loudly if the snapshot is corrupt or has FK violations.

    Args:
        snapshot_path: Path to the snapshot file to check.
    """
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise SystemExit(f"source integrity_check failed: {integrity!r}")
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise SystemExit(
                "source foreign_key_check failed — resolve these rows "
                f"before converting: {violations!r}"
            )
        version = conn.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        print(f"source alembic_version: {version[0] if version else 'NONE'}")
    finally:
        conn.close()


def _refuse_dirty_target(pg_url: str, allow_populated: bool) -> None:
    """Refuse to run unless the Postgres database is empty.

    Args:
        pg_url: Sync Postgres SQLAlchemy URL.
        allow_populated: When True, accept a target that has the
            migrated schema but zero data rows everywhere except
            ``alembic_version`` (the deploy-created, still-empty
            database case).
    """
    engine = create_sync_engine(pg_url)
    with engine.connect() as conn:
        tables = (
            conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public'"
                )
            )
            .scalars()
            .all()
        )
        if not tables:
            engine.dispose()
            return
        if not allow_populated:
            engine.dispose()
            raise SystemExit(
                f"target already has tables ({tables[:5]}...); refusing to "
                "convert into a non-empty database"
            )
        data_rows: dict[str, int] = {}
        for name in tables:
            if name == "alembic_version":
                continue
            data_rows[name] = conn.execute(
                text(f'SELECT count(*) FROM "{name}"')
            ).scalar_one()
        version = (
            conn.execute(text("SELECT version_num FROM alembic_version"))
            .scalars()
            .all()
        )
    engine.dispose()
    populated = {n: c for n, c in data_rows.items() if c}
    if populated:
        raise SystemExit(
            "target has data rows; refusing to overwrite "
            f"({dict(list(populated.items())[:5])}...)"
        )
    if not version:
        raise SystemExit("target has tables but no alembic_version row")
    print(
        "target: schema-only database at alembic revision "
        f"{version[0]} — proceeding (--allow-populated)"
    )


def _chunked(table: Table, rows: list[dict[str, Any]]) -> Iterator[Insert]:
    """Yield chunked INSERT statements for one table.

    Args:
        table: The SQLAlchemy table (typed columns).
        rows: Row mappings straight from the source select.

    Yields:
        INSERT statements of at most ``_CHUNK`` rows.
    """
    for start in range(0, len(rows), _CHUNK):
        yield insert(table).values(rows[start : start + _CHUNK])


def _resync_sequences(pg_url: str) -> list[str]:
    """Resync every identity sequence to max(pk) after explicit-ID inserts.

    Args:
        pg_url: Sync Postgres SQLAlchemy URL.

    Returns:
        Human-readable list of the setvals performed.
    """
    engine = create_sync_engine(pg_url)
    done: list[str] = []
    for table in Base.metadata.sorted_tables:
        pk_columns = [column for column in table.primary_key.columns]
        if len(pk_columns) != 1 or not str(pk_columns[0].type).startswith(
            "INTEGER"
        ):
            continue
        name, column = table.name, pk_columns[0].name
        with engine.connect() as conn:
            # SQLAlchemy renders an Integer PK as SERIAL on Postgres:
            # sequence-backed (column_default = nextval(...)), NOT an
            # identity column — detect via the default, or the resync
            # is skipped and the next insert collides.
            exists = conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=:t "
                    "AND column_name=:c AND column_default LIKE 'nextval%'"
                ),
                {"t": name, "c": column},
            ).scalar()
            if not exists:
                continue
            conn.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('\"{name}\"', "
                    f"'{column}'), COALESCE((SELECT max({column}) FROM "
                    f'"{name}"), 0) + 1, false)'
                )
            )
            done.append(f"{name}.{column}")
    engine.dispose()
    return done


def main() -> None:
    """Run the conversion: snapshot -> verify -> migrate -> copy -> verify."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, required=True)
    parser.add_argument("--postgres", required=True)
    parser.add_argument(
        "--keep-snapshot",
        action="store_true",
        help="keep the snapshot file instead of deleting it",
    )
    parser.add_argument(
        "--allow-populated",
        action="store_true",
        help=(
            "accept a target that already has the migrated schema, as "
            "long as every table is empty (the Dokploy deploy created "
            "the schema before the data load)"
        ),
    )
    args = parser.parse_args()

    pg_url = args.postgres
    if "://" not in pg_url or not pg_url.startswith("postgresql"):
        raise SystemExit("--postgres must be a postgresql:// URL")
    if (
        "psycopg" not in pg_url.split("@")[0]
        and "+" not in pg_url.split("://", 1)[0]
    ):
        pg_url = pg_url.replace("postgresql://", "postgresql+psycopg://", 1)

    source_path = args.sqlite.resolve()
    if not source_path.is_file():
        raise SystemExit(f"no such file: {source_path}")

    print(f"snapshot: {source_path}")
    with tempfile.TemporaryDirectory() as tmp:
        if args.keep_snapshot:
            snapshot = source_path.parent / "ccat.pg-convert-snapshot.sqlite3"
        else:
            snapshot = Path(tmp) / "convert-snapshot.sqlite3"
        _snapshot(source_path, snapshot)
        _check_source(snapshot)
        _refuse_dirty_target(pg_url, args.allow_populated)

        if not args.allow_populated:
            print("target: running alembic to head")
            run_migrations(pg_url)

        source_engine = create_sync_engine(f"sqlite:///{snapshot}")
        target_engine = create_sync_engine(pg_url)
        failures: list[str] = []
        report: list[tuple[str, int, int]] = []
        try:
            with source_engine.connect() as src, target_engine.begin() as dst:
                for table in Base.metadata.sorted_tables:
                    rows = [
                        dict(row._mapping) for row in src.execute(select(table))
                    ]
                    for statement in _chunked(table, rows):
                        dst.execute(statement)
                    report.append((table.name, len(rows), -1))
                # Verify in the same transaction: counts must match.
                for index, (name, count, _old) in enumerate(report):
                    actual = dst.execute(
                        text(f'SELECT count(*) FROM "{name}"')
                    ).scalar_one()
                    report[index] = (name, count, actual)
                    if actual != count:
                        failures.append(
                            f"{name}: source={count} target={actual}"
                        )
        finally:
            source_engine.dispose()
            target_engine.dispose()

        print(f"{'table':40} {'source':>8} {'target':>8}")
        for name, count, actual in report:
            print(f"{name:40} {count:8} {actual:8}")
        if failures:
            raise SystemExit(
                "COUNT MISMATCH — migration FAILED:\n  " + "\n  ".join(failures)
            )

        sequences = _resync_sequences(pg_url)
        print(f"sequences resynced: {len(sequences)}")
        for entry in sequences:
            print(f"  {entry}")
        print("conversion complete and verified")

        if args.keep_snapshot:
            print(f"snapshot kept at: {snapshot}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
