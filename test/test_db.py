"""Tests for the CCAT persistence layer (refactor Phase 2a).

Pins the schema contract (table set and the three persistent-final
column inventories, including the two deliberate renames), the
Python-only age derivation (plan §4.2), the Alembic migration
round-trip, SQLite connection PRAGMAs, and bootstrap seeding.
"""

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from conftest import load_test_cfg
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from ccat.config import Config, StorageSpec
from ccat.db.engine import (
    ALEMBIC_DIR,
    create_async_engine,
    create_sync_engine,
    run_migrations,
    sync_url_from,
)
from ccat.db.models import Base, User
from ccat.db.seed import seed_bootstrap
from ccat.db.uow import UnitOfWork
from ccat.domain import assign_angel_ids, compute_age_at_xmas

#: Every table the initial schema must create (plan §4.1 groups).
EXPECTED_TABLES = frozenset(
    {
        "seasons",
        "final_child",
        "final_family",
        "final_sponsor",
        "acquisition_runs",
        "raw_sponsor",
        "raw_family",
        "raw_child",
        "screening_runs",
        "duplicate_log",
        "duplication_audit",
        "duplication_state",
        "dob_conflict_log",
        "email_checks",
        "email_check_targets",
        "address_checks",
        "phone_checks",
        "phone_check_targets",
        "match_runs",
        "match_report_rows",
        "match_assignment_snapshots",
        "artifacts",
        "jobs",
        "job_events",
        "users",
        "sessions",
        "login_codes",
        "security_audit_events",
        "clarification_families",
        "clarification_drafts",
        "family_holds",
        "gift_tracking_family",
        "gift_tracking_child",
        "gift_tracking_calls",
        "sponsor_drafts",
        "sponsor_send_attempts",
        "settings",
        "settings_history",
    }
)

#: final_child column contract: the audit-store persistent schema
#: (§4.3) plus the row-version/attribution columns, with the legacy
#: ``potential_anomoly`` renamed to ``ai_screening_notes``.
FINAL_CHILD_COLUMNS = frozenset(
    {
        "season_id",
        "zite_record_id",
        "zite_created_at",
        "created",
        "family_id",
        "angel_id",
        "first_name",
        "primary_email",
        "dob",
        "age_reported",
        "gender",
        "special_needs",
        "need_1",
        "need_2",
        "desire_1",
        "desire_2",
        "shoe_size",
        "shoe_size_type",
        "pant_waist_size",
        "pant_inseam",
        "pant_size_letter",
        "pant_size_type",
        "jean_size",
        "shirt_size_letter",
        "shirt_size_type",
        "favorite_colors",
        "interests",
        "other_notes",
        "ai_screening_notes",
        "source",
        "age_at_xmas",
        "generated_info_sheet",
        "screened",
        "potential_duplicate",
        "assigned_sponsor_id",
        "assignment_source",
        "status",
        "ignore",
        "clarification_notes",
        "audited_at",
        "row_version",
        "created_by",
        "created_by_id",
        "last_updated_by",
        "last_updated_by_id",
        "created_at",
        "last_updated_at",
    }
)

#: final_family column contract (§4.3) — no unique on primary_email.
FINAL_FAMILY_COLUMNS = frozenset(
    {
        "season_id",
        "family_id",
        "zite_record_id",
        "zite_created_at",
        "created",
        "primary_email",
        "first_name",
        "last_name",
        "phone",
        "street_address",
        "apt_floor",
        "city",
        "zip_code",
        "state",
        "secondary_first_name",
        "secondary_last_name",
        "secondary_email",
        "secondary_phone",
        "gift_pickup_location",
        "source",
        "potential_duplicate",
        "accepts_disclaimer",
        "assigned_sponsor_id",
        "assigned_angel_ids",
        "num_angels_in_family",
        "status",
        "clarification_notes",
        "audited_at",
        "ignore",
        "row_version",
        "created_by",
        "created_by_id",
        "last_updated_by",
        "last_updated_by_id",
        "created_at",
        "last_updated_at",
    }
)

#: final_sponsor column contract (§4.3) with the legacy ``create``
#: renamed to ``created``.
FINAL_SPONSOR_COLUMNS = frozenset(
    {
        "season_id",
        "sponsor_id",
        "zite_record_id",
        "created",
        "email",
        "sponsor_type",
        "organization_name",
        "prior_assigned_angel_ids",
        "first_name",
        "last_name",
        "phone",
        "num_children",
        "age_preference",
        "gender_preference",
        "dropoff_location",
        "source",
        "potential_duplicate",
        "accepts_disclaimer",
        "pref_age_min",
        "pref_age_max",
        "assigned_angel_ids",
        "num_angels_assigned",
        "elevated_budget",
        "physical_packet",
        "packets_dispatched_at",
        "status",
        "clarification_notes",
        "audited_at",
        "ignore",
        "row_version",
        "created_by",
        "created_by_id",
        "last_updated_by",
        "last_updated_by_id",
        "created_at",
        "last_updated_at",
    }
)


#: family_holds column contract: one row per hold decision, history kept.
FAMILY_HOLDS_COLUMNS = frozenset(
    {
        "id",
        "season_id",
        "family_id",
        "note",
        "created_by",
        "created_by_id",
        "created_at",
        "released_at",
        "released_by",
        "released_by_id",
    }
)


def test_all_tables_present() -> None:
    """Every planned table exists, and nothing extra."""
    assert set(Base.metadata.tables) == EXPECTED_TABLES


@pytest.mark.parametrize(
    ("table", "expected_columns"),
    [
        ("final_child", FINAL_CHILD_COLUMNS),
        ("final_family", FINAL_FAMILY_COLUMNS),
        ("final_sponsor", FINAL_SPONSOR_COLUMNS),
        ("family_holds", FAMILY_HOLDS_COLUMNS),
    ],
)
def test_final_column_inventories(
    table: str, expected_columns: frozenset[str]
) -> None:
    """The final stores carry exactly the contract columns."""
    columns = {c.name for c in Base.metadata.tables[table].columns}
    assert columns == expected_columns


#: gift_tracking_family column contract: the season-scoped workflow row.
GIFT_TRACKING_FAMILY_COLUMNS = frozenset(
    {
        "season_id",
        "family_id",
        "id_confirmation",
        "pickup_date",
        "pickup_time",
        "row_version",
        "created_by",
        "created_by_id",
        "last_updated_by",
        "last_updated_by_id",
        "created_at",
        "last_updated_at",
    }
)

#: gift_tracking_child column contract: per-child drop-off/ready dates.
GIFT_TRACKING_CHILD_COLUMNS = frozenset(
    {
        "season_id",
        "zite_record_id",
        "family_id",
        "dropped_off_date",
        "dropped_off_time",
        "ready_date",
        "ready_time",
        "row_version",
        "created_by",
        "created_by_id",
        "last_updated_by",
        "last_updated_by_id",
        "created_at",
        "last_updated_at",
    }
)

#: gift_tracking_calls column contract: the append-only call log.
GIFT_TRACKING_CALLS_COLUMNS = frozenset(
    {
        "id",
        "season_id",
        "family_id",
        "contact",
        "called_date",
        "called_time",
        "created_by",
        "created_by_id",
        "created_at",
    }
)


def test_gift_tracking_column_inventories() -> None:
    """The gift-tracking tables carry exactly their contract columns."""
    for table, expected in (
        ("gift_tracking_family", GIFT_TRACKING_FAMILY_COLUMNS),
        ("gift_tracking_child", GIFT_TRACKING_CHILD_COLUMNS),
        ("gift_tracking_calls", GIFT_TRACKING_CALLS_COLUMNS),
    ):
        columns = {c.name for c in Base.metadata.tables[table].columns}
        assert columns == expected


def test_deliberate_renames_applied() -> None:
    """Legacy spellings exist only in the adapters, not the DB."""
    child = {c.name for c in Base.metadata.tables["final_child"].columns}
    sponsor = {c.name for c in Base.metadata.tables["final_sponsor"].columns}
    assert "ai_screening_notes" in child
    assert "potential_anomoly" not in child
    assert "created" in sponsor
    assert "create" not in sponsor


def test_composite_season_keys() -> None:
    """Final stores are keyed by (season_id, stable entity id)."""
    for table, entity_key in (
        ("final_child", "zite_record_id"),
        ("final_family", "family_id"),
        ("final_sponsor", "sponsor_id"),
    ):
        pk = [c.name for c in Base.metadata.tables[table].primary_key.columns]
        assert pk == ["season_id", entity_key]


@pytest.mark.parametrize(
    ("dob", "expected"),
    [
        ("2020-12-25", 6),  # birthday on Christmas counts
        ("2020-12-26", 5),  # day after: still the younger age on Xmas
        ("2024-02-29", 2),  # leap-day DOB ages normally
        ("2020-02-29", 6),  # leap-day DOB across several non-leap years
    ],
)
def test_compute_age_at_xmas_boundaries(dob: str, expected: int) -> None:
    """One Python function is the age authority — no Excel DATEDIF."""
    assert compute_age_at_xmas(dob, date(2026, 12, 25)) == expected


def test_unparsable_dob_is_none_not_guessed() -> None:
    """Unparsable DOB degrades to None, never a guessed age.

    The primitive raises; the assignment pipeline maps it to None
    (§4.2).
    """

    class _Screening:
        sibling_dob_max_gap_days = 274

    class _Cfg:
        @property
        def xmas(self) -> date:
            return date(2026, 12, 25)

        @property
        def screening(self) -> _Screening:
            return _Screening()

    with pytest.raises(ValueError):
        compute_age_at_xmas("not-a-date", date(2026, 12, 25))
    rows = assign_angel_ids(
        [
            {
                "zite_record_id": "bad-1",
                "dob": "not-a-date",
                "primary_email": None,
                "first_name": None,
            }
        ],
        _Cfg(),  # type: ignore[arg-type]
    )
    assert rows[0]["age_at_xmas"] is None


def _alembic_config(url: str) -> AlembicConfig:
    """Build the programmatic Alembic config used by run_migrations."""
    config = AlembicConfig()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    config.set_main_option("sqlalchemy.url", sync_url_from(url))
    return config


def _table_names(url: str) -> set[str]:
    """Inspect a sync sqlite URL for its table names."""
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_migration_round_trip(tmp_path: Path) -> None:
    """Migration round-trip on a fresh file.

    Upgrade creates all tables; downgrade drops them; upgrade again
    works on the same file.
    """
    url = f"sqlite:///{tmp_path / 'ccat.sqlite3'}"
    run_migrations(url)
    tables = _table_names(url)
    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables

    command.downgrade(_alembic_config(url), "base")
    tables = _table_names(url)
    assert EXPECTED_TABLES.isdisjoint(tables)
    assert tables == {"alembic_version"}

    run_migrations(url)
    assert EXPECTED_TABLES <= _table_names(url)


def test_run_migrations_accepts_async_url(tmp_path: Path) -> None:
    """The async config spelling derives the sync migration URL."""
    async_url = f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}"
    run_migrations(async_url)
    assert EXPECTED_TABLES <= _table_names(sync_url_from(async_url))


def test_migration_tolerates_an_already_migrated_column(
    tmp_path: Path,
) -> None:
    """A revision re-taken on a migrated database does not fail.

    The deployment runs one branch's migrations against a shared volume,
    so a database can already carry a column when the revision that adds
    it is taken again.
    """
    url = f"sqlite:///{tmp_path / 'ccat.sqlite3'}"
    run_migrations(url)
    # The database keeps the column while its version is stamped back to
    # the revision before it, the way a shared deployment volume ends up.
    command.stamp(_alembic_config(url), "20261122_0009")
    run_migrations(url)
    head = ScriptDirectory.from_config(_alembic_config(url)).get_current_head()
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(duplication_state)")
                )
            }
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar()
    finally:
        engine.dispose()
    assert "entry_key" in columns
    # The run reached the revision graph's head, whatever it is now.
    assert version == head


def test_async_engine_pragmas(tmp_path: Path) -> None:
    """Async runtime connections get the SQLite PRAGMAs (§4.4).

    WAL journaling, foreign-key enforcement, and the busy timeout.
    """

    async def check() -> tuple[Any, Any, Any]:
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}"
        )
        try:
            async with engine.connect() as connection:
                journal_mode = await connection.scalar(
                    text("PRAGMA journal_mode")
                )
                foreign_keys = await connection.scalar(
                    text("PRAGMA foreign_keys")
                )
                busy_timeout = await connection.scalar(
                    text("PRAGMA busy_timeout")
                )
            return journal_mode, foreign_keys, busy_timeout
        finally:
            await engine.dispose()

    journal_mode, foreign_keys, busy_timeout = asyncio.run(check())
    assert str(journal_mode).lower() == "wal"
    assert int(foreign_keys) == 1
    assert int(busy_timeout) == 15000


def test_seed_bootstrap_idempotent(tmp_path: Path) -> None:
    """Seeding twice leaves the same four bootstrap users (§5.2, §8)."""
    url = f"sqlite:///{tmp_path / 'ccat.sqlite3'}"
    run_migrations(url)
    engine = create_sync_engine(url)
    try:
        seed_bootstrap(engine)
        seed_bootstrap(engine)
        with Session(engine) as session:
            users = {
                user.username: user for user in session.scalars(select(User))
            }
    finally:
        engine.dispose()
    assert set(users) == {"cmendres", "lmboswell", "system", "migration"}
    assert users["cmendres"].roles == ["admin", "coordinator", "auditor"]
    assert users["cmendres"].dev_no_password is True
    assert users["lmboswell"].roles == ["coordinator", "auditor"]
    assert users["lmboswell"].dev_no_password is True
    assert users["system"].dev_no_password is False
    assert users["system"].roles == []
    assert users["migration"].active is True
    assert users["migration"].dev_no_password is False


def _db_cfg(tmp_path: Path) -> Config:
    """Build a test config whose storage points at a temp SQLite file."""
    return load_test_cfg(
        excel_file=str(tmp_path / "wb.xlsx"),
        log_file=str(tmp_path / "ccat.log"),
        match_report_csv=str(tmp_path / "report.csv"),
        storage=StorageSpec(
            mode="db",
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
        ),
    )


def _prepare(tmp_path: Path) -> Config:
    """Migrate the temp database and seed the bootstrap identities."""
    cfg = _db_cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
    engine = create_sync_engine(sync_url_from(cfg.storage.database_url))
    try:
        seed_bootstrap(engine)
    finally:
        engine.dispose()
    return cfg


def test_phone_log_replays_by_normalized_phone(tmp_path: Path) -> None:
    """One check per normalized phone; targets expand per record/field.

    Two spellings of the same number insert one check; only the first
    spelling's target row exists, exactly like ``append_email_log``.
    """

    async def main() -> None:
        cfg = _prepare(tmp_path)
        uow = UnitOfWork(create_async_engine(cfg.storage.database_url))
        try:
            async with uow.store(cfg, "screen") as repo:

                def phone_row(
                    record: str,
                    field: str,
                    phone: str,
                    **overrides: Any,
                ) -> dict[str, Any]:
                    row: dict[str, Any] = {
                        "source_sheet": "family_submissions",
                        "zite_record_id": record,
                        "field": field,
                        "phone": phone,
                        "status": "valid",
                        "validation_errors": "",
                        "line_type": "",
                        "caller_name": "",
                        "line_status": "",
                        "response_json": '{"valid": true}',
                        "checked_at": "2026-11-29T10:00:00+00:00",
                    }
                    row.update(overrides)
                    return row

                assert (
                    await repo.append_phone_log(
                        [
                            phone_row("rec_f1", "phone", "(906) 555-1234"),
                            phone_row(
                                "rec_f2", "secondary_phone", "+19065551234"
                            ),
                            phone_row("rec_s1", "phone", "(906) 555-9999"),
                        ],
                        "screen",
                    )
                    == 2
                )
                rows = await repo.phone_log_rows()
                assert len(rows) == 2
                assert rows[0]["phone"] == "(906) 555-1234"
                assert rows[1]["zite_record_id"] == "rec_s1"
                assert await repo.sheet_rows("phone_validation_log") == rows
                # No line data on either row: both fold to line_unknown.
                assert await repo.phone_statuses() == {
                    "+19065551234": "line_unknown",
                    "+19065559999": "line_unknown",
                }
                # The paid re-check's line status folds the verdicts:
                # an active line is green, a non-active line is red.
                assert (
                    await repo.replace_phone_log(
                        [
                            phone_row(
                                "rec_f1",
                                "phone",
                                "(906) 555-1234",
                                line_status="active",
                            ),
                            phone_row(
                                "rec_s1",
                                "phone",
                                "(906) 555-9999",
                                line_status="unavailable",
                            ),
                        ],
                        "screen",
                    )
                    == 2
                )
                assert await repo.phone_statuses() == {
                    "+19065551234": "valid",
                    "+19065559999": "line_inactive",
                }
        finally:
            await uow.engine.dispose()

    asyncio.run(main())
