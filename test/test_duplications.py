"""Tests for the duplication-audit service (the Duplications section).

File-backed SQLite in ``tmp_path``.  The duplicate groups are seeded
the way a screening run leaves them (one ``duplicate_log`` row per
group member), so the tests exercise the service against realistic
repository rows.
"""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import load_test_cfg

from ccat.audit import AuditError, RowAuditedError
from ccat.audit.store import ENTITY_SPECS
from ccat.config import Config, StorageSpec
from ccat.db.engine import create_async_engine, run_migrations
from ccat.db.errors import StaleRowVersionError
from ccat.db.uow import UnitOfWork
from ccat.services import db_audit, db_duplications, db_pipeline
from ccat.services.audit import SavePatch

# ---------------------------------------------------------------------------
# Fixtures and helpers.
# ---------------------------------------------------------------------------


def _cfg(tmp_path: Path) -> Config:
    """Test config: temp DB and artifacts."""
    base = load_test_cfg(
        excel_file=str(tmp_path / "wb.xlsx"),
        log_file=str(tmp_path / "ccat.log"),
        match_report_csv=str(tmp_path / "report.csv"),
    )
    return base.model_copy(
        update={
            "storage": StorageSpec(
                mode="db",
                database_url=f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
                artifact_root=str(tmp_path / "artifacts"),
            )
        }
    )


def _columns(entity: str) -> tuple[str, ...]:
    """Return the entity's legacy dict column vocabulary."""
    return tuple(ENTITY_SPECS[entity]["columns"])


def child_row(record_id: str, **overrides: Any) -> dict[str, Any]:
    """One full final-child row under legacy dict names."""
    base: dict[str, Any] = {column: None for column in _columns("child")}
    base.update(
        zite_record_id=record_id,
        family_id=1,
        angel_id=None,
        first_name="Kiddo",
        primary_email="fam@example.com",
        dob="2018-05-10",
        age_at_xmas=8,
        gender="Male",
        source="web",
        status="new",
        ignore=False,
        screened=True,
        potential_duplicate=True,
        generated_info_sheet=False,
    )
    base.update(overrides)
    return base


def family_row(family_id: int, **overrides: Any) -> dict[str, Any]:
    """One full final-family row under legacy dict names."""
    base: dict[str, Any] = {column: None for column in _columns("family")}
    base.update(
        family_id=family_id,
        zite_record_id=f"rec_f{family_id}",
        primary_email=f"fam{family_id}@example.com",
        first_name="Jane",
        last_name="Doe",
        city="Hancock",
        source="web",
        status="new",
        ignore=False,
        potential_duplicate=True,
        num_angels_in_family=1,
    )
    base.update(overrides)
    return base


def sponsor_row(sponsor_id: int, **overrides: Any) -> dict[str, Any]:
    """One full final-sponsor row under legacy dict names."""
    base: dict[str, Any] = {column: None for column in _columns("sponsor")}
    base.update(
        sponsor_id=sponsor_id,
        zite_record_id=f"rec_s{sponsor_id}",
        create="2026-01-01T10:00:00Z",
        email=f"sponsor{sponsor_id}@example.com",
        sponsor_type="Individual",
        first_name="Mary",
        last_name="Sponsor",
        num_children=1,
        age_preference="Any Age",
        source="web",
        status="new",
        ignore=False,
        potential_duplicate=True,
    )
    base.update(overrides)
    return base


def _raw_child(
    record_id: str, created: str, **overrides: Any
) -> dict[str, Any]:
    """One verbatim raw-child row."""
    base = {
        "zite_record_id": record_id,
        "zite_created_at": created,
        "created": created,
        "first_name": "Kiddo",
        "primary_email": "fam@example.com",
        "dob": "2018-05-10",
        "gender": "Male",
        "source": "web",
    }
    base.update(overrides)
    return base


def _raw_family(record_id: str, created: str) -> dict[str, Any]:
    """One verbatim raw-family row."""
    return {
        "zite_record_id": record_id,
        "zite_created_at": created,
        "created": created,
        "primary_email": "fam@example.com",
        "first_name": "Jane",
        "last_name": "Doe",
        "city": "Hancock",
        "source": "web",
    }


def _raw_sponsor(record_id: str) -> dict[str, Any]:
    """One verbatim raw-sponsor row."""
    return {
        "zite_record_id": record_id,
        "create": "2026-01-01T10:00:00Z",
        "email": "sponsor1@example.com",
        "sponsor_type": "Individual",
        "first_name": "Mary",
        "last_name": "Sponsor",
        "num_children": 1,
        "age_preference": "Any Age",
        "source": "web",
    }


def _log_row(
    sheet: str,
    group_key: str,
    record_id: str,
    created: str,
    survivor: bool,
    record: dict[str, Any],
) -> dict[str, Any]:
    """One duplicate-log row, as a screening run leaves it."""
    return {
        "sheet": sheet,
        "group_key": group_key,
        "zite_record_id": record_id,
        "created": created,
        "survivor": survivor,
        "conflict_columns": "dob",
        "conflict_details": "dob: survivor '2018-05-10' vs ['2018-06-10']",
        "record": json.dumps(record, default=str, sort_keys=True),
    }


async def _seed(repo: Any) -> None:
    """Seed the raw snapshot, the final stores, and the duplicate log."""
    await repo.replace_raw_snapshot(
        "migrate",
        {
            "sponsor": [_raw_sponsor("rec_s1")],
            "family": [
                _raw_family("rec_f1", "2026-01-05T10:00:00Z"),
                _raw_family("rec_f2", "2026-01-06T10:00:00Z"),
            ],
            "child": [
                _raw_child(
                    "c1",
                    "2026-02-01T09:00:00+00:00",
                    interests="dinosaurs",
                ),
                _raw_child("c1b", "2026-02-02T09:00:00+00:00"),
            ],
        },
        "migration",
    )
    await repo.commit_finals(
        "migrate",
        "child",
        [
            child_row("c1", angel_id=None),
            child_row("c1b", angel_id="1A"),
        ],
        "migration",
    )
    await repo.commit_finals("migrate", "family", [family_row(1)], "migration")
    await repo.commit_finals(
        "migrate", "sponsor", [sponsor_row(1)], "migration"
    )
    await repo.replace_screen_diagnostics(
        [
            _log_row(
                "child_submissions",
                "fam@example.com|Kiddo",
                "c1",
                "2026-02-01T09:00:00+00:00",
                False,
                _raw_child("c1", "2026-02-01T09:00:00+00:00"),
            ),
            _log_row(
                "child_submissions",
                "fam@example.com|Kiddo",
                "c1b",
                "2026-02-02T09:00:00+00:00",
                True,
                _raw_child("c1b", "2026-02-02T09:00:00+00:00"),
            ),
            _log_row(
                "family_submissions",
                "fam@example.com",
                "rec_f1",
                "2026-01-05T10:00:00Z",
                True,
                _raw_family("rec_f1", "2026-01-05T10:00:00Z"),
            ),
            _log_row(
                "family_submissions",
                "fam@example.com",
                "rec_f2",
                "2026-01-06T10:00:00Z",
                False,
                _raw_family("rec_f2", "2026-01-06T10:00:00Z"),
            ),
        ],
        [],
        "screen",
    )


def _run(coro: Any) -> Any:
    """Run one coroutine on a fresh event loop."""
    return asyncio.run(coro)


def _store(cfg: Config) -> Any:
    """Return a unit of work for the test database."""
    return UnitOfWork(create_async_engine(cfg.storage.database_url))


async def _group(repo: Any, entity: str) -> dict[str, Any]:
    """Return one entity's duplicate group summary."""
    groups = await db_duplications.list_groups(repo)
    return next(item for item in groups if item["entity"] == entity)


async def _rows(repo: Any, entity: str) -> dict[Any, dict[str, Any]]:
    """Return one entity's final rows, keyed by its key column."""
    key = ENTITY_SPECS[entity]["key"]
    return {row[key]: row for row in await repo.final_rows(entity)}


class _FakeOpencode:
    """Fake opencode client answering every child the literal null."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Record the fake session resource."""
        self.session = SimpleNamespace(
            create=lambda model: SimpleNamespace(id="ses_test"),
            generate=self._generate,
        )

    def _generate(self, session_id: str, prompt: str) -> SimpleNamespace:
        """Answer with a literal null (no corrections)."""
        assert re.search(r'"zite_record_id": "([^"]+)"', prompt) is not None
        return SimpleNamespace(text="null")

    def __enter__(self) -> "_FakeOpencode":
        """Return self as the context manager target."""
        return self

    def __exit__(self, *args: Any) -> None:
        """Swallow exceptions like the real client does."""
        return None


def _use_fake_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install the offline AI fake (and the fake opencode v2)."""
    import ccat.screening as screening
    import opencode

    class _Version:
        stdout = "2.0.0"
        stderr = ""

    monkeypatch.setattr(
        screening.subprocess, "run", lambda *args, **kwargs: _Version()
    )
    monkeypatch.setattr(opencode, "Opencode", _FakeOpencode)


# ---------------------------------------------------------------------------
# Tests.
# ---------------------------------------------------------------------------


def test_list_groups_reports_detected_duplicates(tmp_path: Path) -> None:
    """Every detected group is listed with its member and decision count."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
            assert [group["entity"] for group in groups] == ["child", "family"]
            child_group = groups[0]
            assert child_group["member_count"] == 2
            assert child_group["decided_count"] == 0
            assert child_group["survivor_count"] == 2
            assert child_group["released_count"] == 0
            assert child_group["status"] == "pending"
            assert child_group["group_key"] == "fam@example.com|Kiddo"
            assert child_group["survivor_record_id"] == "c1b"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_detail_shows_raw_and_screened_results(tmp_path: Path) -> None:
    """One group's members carry their raw record and screened row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                detail = await db_duplications.group_detail(
                    repo, groups[0]["id"]
                )
            assert detail is not None
            assert detail["status"] == "pending"
            assert [
                member["zite_record_id"] for member in detail["members"]
            ] == [
                "c1",
                "c1b",
            ]
            first = detail["members"][0]
            assert first["raw"]["zite_record_id"] == "c1"
            assert first["screened"]["angel_id"] is None
            assert first["screened"]["family_id"] == 1
            assert first["decision"] is None
            assert first["state"] == "surviving"
            assert first["row_key"] == "c1"
            assert first["row_status"] == "new"
            assert detail["members"][1]["screened"]["angel_id"] == "1A"
            assert detail["survivor_count"] == 2
            assert detail["children"] == []
        finally:
            await uow.engine.dispose()

    _run(main())


def test_pending_duplicate_children_share_one_angel_letter(
    tmp_path: Path,
) -> None:
    """A pending duplicate group is one angel: one letter, one count."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                changed = await db_duplications.sync_pending_angel_letters(
                    repo, "screen"
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
            assert changed == 1
            assert children["c1"]["angel_id"] == "1A"
            assert children["c1b"]["angel_id"] == "1A"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_not_duplicate_child_gets_its_own_angel_letter(
    tmp_path: Path,
) -> None:
    """Resolving a member as unique gives it a letter of its own."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                trail = await repo.duplication_audit_rows()
            assert detail["status"] == "resolved"
            assert children["c1"]["angel_id"] == "1B"
            assert children["c1"]["potential_duplicate"] is False
            assert children["c1b"]["angel_id"] == "1A"
            assert trail == [
                {
                    "id": trail[0]["id"],
                    "sheet": "child_submissions",
                    "group_key": "fam@example.com|Kiddo",
                    "zite_record_id": "c1",
                    "decision": "not_duplicate",
                    "assigned_id": "1B",
                    "actor": "auditor",
                    "created_at": trail[0]["created_at"],
                }
            ]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_ignore_decision_ignores_the_member(tmp_path: Path) -> None:
    """The ignore decision behaves like the audit tool's ignore action."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                trail = await repo.duplication_audit_rows()
            assert children["c1"]["ignore"] is True
            assert children["c1"]["status"] == "ignored"
            assert trail[0]["decision"] == "ignore"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_not_duplicate_family_gets_its_own_family_id(tmp_path: Path) -> None:
    """A released family submission becomes its own family row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "family"
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                families = {
                    row["family_id"]: row
                    for row in await repo.final_rows("family")
                }
                trail = await repo.duplication_audit_rows()
            assert set(families) == {1, 2}
            assert families[2]["zite_record_id"] == "rec_f1"
            assert families[2]["potential_duplicate"] is False
            assert trail[0]["assigned_id"] == "2"
            assert detail["members"][0]["decision"] == "not_duplicate"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_not_duplicate_sponsor_keeps_its_own_sponsor_id(
    tmp_path: Path,
) -> None:
    """A sponsor submission already owns a unique id; only the flag goes."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        )
                    ],
                    [],
                    "screen",
                )
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "sponsor"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_s1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                sponsors = {
                    row["sponsor_id"]: row
                    for row in await repo.final_rows("sponsor")
                }
                trail = await repo.duplication_audit_rows()
            assert sponsors[1]["potential_duplicate"] is False
            assert trail[0]["assigned_id"] == "1"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_repeating_a_decision_changes_nothing(tmp_path: Path) -> None:
    """A retry after a lost response neither re-letters nor re-trails."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                for _ in range(2):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        group["id"],
                        "c1",
                        db_duplications.DECISION_NOT_DUPLICATE,
                        "auditor",
                        confirm=True,
                    )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                trail = await repo.duplication_audit_rows()
            assert children["c1"]["angel_id"] == "1B"
            assert children["c1b"]["angel_id"] == "1A"
            assert len(trail) == 1
        finally:
            await uow.engine.dispose()

    _run(main())


def test_decision_requires_confirmation(tmp_path: Path) -> None:
    """An unconfirmed decision is refused."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                with pytest.raises(Exception, match="confirm=True"):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        groups[0]["id"],
                        "c1",
                        db_duplications.DECISION_IGNORE,
                        "auditor",
                        confirm=False,
                    )
        finally:
            await uow.engine.dispose()

    _run(main())


def test_screen_run_leaves_one_letter_for_a_pending_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real screening run leaves the pending duplicate on one letter."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
    _use_fake_ai(monkeypatch)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await repo.replace_raw_snapshot(
                    "migrate",
                    {
                        "sponsor": [_raw_sponsor("rec_s1")],
                        "family": [
                            _raw_family("rec_f1", "2026-01-05T10:00:00Z")
                        ],
                        "child": [
                            _raw_child("c1", "2026-02-01T09:00:00+00:00"),
                            _raw_child("c1b", "2026-02-02T09:00:00+00:00"),
                        ],
                    },
                    "migration",
                )
            await db_pipeline.screen(
                cfg,
                "topher",
                {
                    "skip_email_check": True,
                    "skip_address_check": True,
                    "skip_phone_check": True,
                },
                lambda *args, **kwargs: None,
                lambda: None,
            )
            async with uow.store(cfg, "topher") as repo:
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                duplicates = await repo.duplicate_log_rows()
            assert {row["zite_record_id"] for row in duplicates} == {
                "c1",
                "c1b",
            }
            assert children["c1"]["angel_id"] is not None
            assert children["c1"]["angel_id"] == children["c1b"]["angel_id"]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_one_of_two_released_sponsors_then_audit(tmp_path: Path) -> None:
    """The reported flow: both members released, one un-checked, then audited.

    The clear makes its member the surviving entry again, so the group
    audits onto that member's row instead of refusing with "no
    submission is left to survive".
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [
                        sponsor_row(1, pref_age_min=0, pref_age_max=18),
                        sponsor_row(2, pref_age_min=0, pref_age_max=18),
                    ],
                    "migration",
                )
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        ),
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s2",
                            "2026-01-02T10:00:00Z",
                            False,
                            _raw_sponsor("rec_s2"),
                        ),
                    ],
                    [],
                    "screen",
                )
                group = await _group(repo, "sponsor")
                for record_id in ("rec_s1", "rec_s2"):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        group["id"],
                        record_id,
                        db_duplications.DECISION_NOT_DUPLICATE,
                        "auditor",
                        confirm=True,
                    )
                # The auditor un-checks the second member: the standing
                # release is cleared, the member is undecided again.
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_s2",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                sponsors = await _rows(repo, "sponsor")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "resolved"
            states_by_member = {
                member["zite_record_id"]: member["state"]
                for member in detail["members"]
            }
            assert states_by_member == {
                "rec_s1": "released",
                "rec_s2": "surviving",
            }
            assert sponsors[2]["status"] == "audited"
            assert sponsors[1]["status"] == "new"
            assert states[0]["entry_key"] == "2"
            assert states[0]["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_refuses_a_group_with_no_surviving_entry(
    tmp_path: Path,
) -> None:
    """A group whose every member is decided has no surviving entry."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                for record_id in ("c1", "c1b"):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        group["id"],
                        record_id,
                        db_duplications.DECISION_NOT_DUPLICATE,
                        "auditor",
                        confirm=True,
                    )
                with pytest.raises(Exception, match="no surviving entry"):
                    await db_duplications.mark_audited(
                        repo, cfg, group["id"], "auditor"
                    )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert children["c1"]["status"] == "new"
            assert children["c1b"]["status"] == "new"
            assert states == []
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_updates_the_group_state_in_the_list(
    tmp_path: Path,
) -> None:
    """The group list reports the resolved and audited states."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                child_group = await _group(repo, "child")
                assert child_group["status"] == "resolved"
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                child_group = await _group(repo, "child")
                counts = await db_duplications.status_counts(repo)
            assert child_group["status"] == "resolved"
            assert counts["resolved"] == 1
            assert counts["audited"] == 0
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_finalizes_the_undecided_surviving_entry(
    tmp_path: Path,
) -> None:
    """One discarded member plus one untouched member audits the latter."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "resolved"
            assert detail["members"][0]["state"] == "discarded"
            assert detail["members"][1]["state"] == "surviving"
            assert children["c1b"]["status"] == "audited"
            assert children["c1b"]["audited_at"] is not None
            assert children["c1"]["ignore"] is True
            assert children["c1"]["status"] == "ignored"
            assert states[0]["audited_by"] == "auditor"
            assert states[0]["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_carries_values_when_one_submission_is_undecided(
    tmp_path: Path,
) -> None:
    """A pending group carries values onto its survivor and records audited."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus"},
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "audited"
            assert children["c1b"]["first_name"] == "Marcus"
            assert children["c1b"]["status"] == "audited"
            assert children["c1"]["status"] == "new"
            assert states[0]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_refuses_values_onto_an_audited_target(
    tmp_path: Path,
) -> None:
    """A pending group still refuses values onto an already audited entry."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1b":
                        row["status"] = "audited"
                await repo.commit_finals(
                    "migrate", "child", children, "migration"
                )
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                with pytest.raises(RowAuditedError):
                    await db_duplications.mark_audited(
                        repo,
                        cfg,
                        group["id"],
                        "auditor",
                        values={"first_name": "Marcus"},
                    )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert children["c1b"]["first_name"] == "Kiddo"
            assert children["c1b"]["status"] == "audited"
            assert states == []
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_finalizes_a_resolved_group_without_values(
    tmp_path: Path,
) -> None:
    """Without values the surviving row is audited exactly as it stands."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
            assert children["c1b"]["first_name"] == "Kiddo"
            assert children["c1b"]["dob"] == "2018-05-10"
            assert children["c1b"]["status"] == "audited"
            assert children["c1"]["status"] == "new"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_still_carries_values_for_a_single_member_group(
    tmp_path: Path,
) -> None:
    """A lone submission's fold is its own data, so values still apply."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        )
                    ],
                    [],
                    "screen",
                )
                group = await _group(repo, "sponsor")
                detail = await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus"},
                )
                sponsors = await _rows(repo, "sponsor")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "audited"
            assert sponsors[1]["first_name"] == "Marcus"
            assert sponsors[1]["status"] == "audited"
            assert states[0]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_requires_exactly_one_surviving_entry(
    tmp_path: Path,
) -> None:
    """Two undecided members and no undecided member are both refused."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                with pytest.raises(
                    Exception, match="more than one surviving entry"
                ):
                    await db_duplications.mark_audited(
                        repo, cfg, group["id"], "auditor"
                    )
                for record_id in ("c1", "c1b"):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        group["id"],
                        record_id,
                        db_duplications.DECISION_IGNORE,
                        "auditor",
                        confirm=True,
                    )
                with pytest.raises(Exception, match="no surviving entry"):
                    await db_duplications.mark_audited(
                        repo, cfg, group["id"], "auditor"
                    )
        finally:
            await uow.engine.dispose()

    _run(main())


def test_group_status_resolves_only_with_one_undecided_member(
    tmp_path: Path,
) -> None:
    """A group is pending until exactly one submission is undecided."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                assert group["status"] == "pending"
                assert group["survivor_count"] == 2
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                group = await _group(repo, "child")
            assert group["status"] == "resolved"
            assert group["survivor_count"] == 1
        finally:
            await uow.engine.dispose()

    _run(main())


def test_discarding_the_flagged_survivor_promotes_the_other_member(
    tmp_path: Path,
) -> None:
    """The flagged survivor is only a hint; the undecided member survives."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                assert group["survivor_record_id"] == "c1b"
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1b",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
            assert detail["members"][0]["state"] == "surviving"
            assert detail["members"][1]["state"] == "discarded"
            assert children["c1"]["status"] == "audited"
            assert children["c1b"]["status"] == "ignored"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_refuses_values_on_a_resolved_re_audit(
    tmp_path: Path,
) -> None:
    """A recorded-resolved group refuses carried values on every audit."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                with pytest.raises(
                    AuditError, match="one undecided submission left"
                ):
                    await db_duplications.mark_audited(
                        repo,
                        cfg,
                        group["id"],
                        "auditor",
                        values={"first_name": "Marcus"},
                    )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert children["c1b"]["first_name"] == "Kiddo"
            assert children["c1b"]["status"] == "audited"
            assert states[0]["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_audited_surviving_entry_reaches_the_family_rollup(
    tmp_path: Path,
) -> None:
    """The surviving entry's letter reaches the family's angel count."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
                families = await _rows(repo, "family")
            assert children["c1b"]["angel_id"] == "1A"
            # The family's angel list names its PLACED children (D2).  No
            # child here carries a sponsor, so the list is empty and the
            # family's angel count carries its size.
            assert families[1]["assigned_angel_ids"] is None
            assert families[1]["num_angels_in_family"] == 1
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_refuses_a_stale_expected_version(
    tmp_path: Path,
) -> None:
    """A concurrent edit of the surviving row is never overwritten."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                with pytest.raises(StaleRowVersionError):
                    await db_duplications.mark_audited(
                        repo,
                        cfg,
                        group["id"],
                        "auditor",
                        expected_version=999,
                    )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
                after = await _group(repo, "child")
            assert children["c1b"]["first_name"] == "Kiddo"
            assert children["c1b"]["status"] == "new"
            # The state row is written last, so a failed audit leaves the
            # group resolved rather than audited.
            assert states == []
            assert after["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_audited_surviving_entry_is_reaffirmed_but_values_are_final(
    tmp_path: Path,
) -> None:
    """No values re-affirms an audited entry; a value change is refused.

    The audited child here is matched to a sponsor, so its audited
    values are final (task 18); an unsponsored audited child still
    accepts carried values (see the test after next).
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1b":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                sponsors = await repo.final_rows("sponsor")
                for row in sponsors:
                    if row["sponsor_id"] == 1:
                        row["packets_dispatched_at"] = (
                            "2026-11-01T09:00:00+00:00"
                        )
                await repo.commit_finals(
                    "migrate", "sponsor", sponsors, "migration"
                )
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                # Legacy groups recorded "audited"; their carried values
                # still reach the row-level dispatch lock.
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="c1b",
                    status="audited",
                )
                with pytest.raises(RowAuditedError):
                    await db_duplications.mark_audited(
                        repo,
                        cfg,
                        group["id"],
                        "auditor",
                        values={"first_name": "Other"},
                    )
                children = await _rows(repo, "child")
            assert detail["status"] == "resolved"
            assert children["c1b"]["first_name"] == "Kiddo"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_new_submission_never_overwrites_audited_sponsored_child(
    tmp_path: Path,
) -> None:
    """An audited child matched to a sponsor anchors its duplicate group.

    The Current column shows the audited final row's values (never the
    newest-wins fold), the group's entry stays on that row, carried
    value changes are refused, and the newer submission keeps its own
    unaudited row.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1b":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                sponsors = await repo.final_rows("sponsor")
                for row in sponsors:
                    if row["sponsor_id"] == 1:
                        row["packets_dispatched_at"] = (
                            "2026-11-01T09:00:00+00:00"
                        )
                await repo.commit_finals(
                    "migrate", "sponsor", sponsors, "migration"
                )
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                # A newer duplicate submission arrives: latest-wins makes
                # it the flagged survivor in a fresh screening run.
                rows = await repo.duplicate_log_rows()
                rows.append(
                    _log_row(
                        "child_submissions",
                        "fam@example.com|Kiddo",
                        "c1c",
                        "2026-02-03T09:00:00+00:00",
                        True,
                        _raw_child(
                            "c1c",
                            "2026-02-03T09:00:00+00:00",
                            first_name="Maxine",
                            interests="legos",
                        ),
                    )
                )
                await repo.replace_screen_diagnostics(rows, [], "screen")
                finals = await repo.final_rows("child")
                await repo.commit_finals(
                    "migrate",
                    "child",
                    [
                        *finals,
                        child_row(
                            "c1c", first_name="Maxine", interests="legos"
                        ),
                    ],
                    "migration",
                )

                detail = await db_duplications.group_detail(repo, group["id"])
                assert detail is not None
                assert detail["current_locked"] is True
                assert detail["current_row_key"] == "c1b"
                assert detail["current"]["first_name"] == "Kiddo"
                assert "interests" not in detail["current"] or (
                    detail["current"]["interests"] is None
                )

                # The auditor discards the newer submission as a
                # duplicate first; a carried value change on the audited
                # row is then refused...
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1c",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                # Legacy groups recorded "audited"; the carried value
                # still meets the row-level dispatch lock.
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="c1b",
                    status="audited",
                )
                with pytest.raises(RowAuditedError):
                    await db_duplications.mark_audited(
                        repo,
                        cfg,
                        group["id"],
                        "auditor",
                        values={"first_name": "Override"},
                    )
                # ...and a value-free re-affirmation keeps the entry on
                # the audited row.
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["current_locked"] is True
            assert detail["current_row_key"] == "c1b"
            assert children["c1b"]["first_name"] == "Kiddo"
            assert children["c1b"]["status"] == "audited"
            assert children["c1c"]["first_name"] == "Maxine"
            assert children["c1c"]["status"] == "ignored"
            assert states and states[0]["entry_key"] == "c1b"
            assert states[0]["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_audited_unsponsored_child_still_accepts_the_merge(
    tmp_path: Path,
) -> None:
    """The exception: a legacy audited entry may still absorb values.

    A group recorded ``audited`` keeps the merge flow until its next
    audit; a recorded ``resolved`` group refuses carried values.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                # Legacy groups recorded "audited"; their next audit may
                # still carry values.
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="c1b",
                    status="audited",
                )
                detail = await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus"},
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["current_locked"] is False
            assert detail["status"] == "audited"
            assert children["c1b"]["first_name"] == "Marcus"
            assert children["c1b"]["status"] == "audited"
            assert states[0]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_unaudit_reopens_an_audited_group(tmp_path: Path) -> None:
    """Admin undo: the entry row returns to new and the group to resolved.

    The decisions stay recorded, the pre-audit Current column returns,
    and the group can be resolved again.  A dispatched entry undoes the
    same way (see the next test).
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
                assert children["c1b"]["status"] == "audited"

                # While recorded resolved, the Current column shows the
                # surviving row's stored values.
                resolved_detail = await db_duplications.group_detail(
                    repo, group["id"]
                )
                assert resolved_detail is not None
                assert resolved_detail["status"] == "resolved"
                assert resolved_detail["current"]["first_name"] == "Kiddo"
                assert resolved_detail["current_row_key"] == "c1b"

                detail = await db_duplications.unaudit(
                    repo, cfg, group["id"], "admin"
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
                trail = await repo.duplication_audit_rows()

            # The entry row is un-audited and the group is resolvable
            # again; the member decision is still recorded.
            assert children["c1b"]["status"] == "new"
            assert states == []
            assert detail["status"] == "resolved"
            assert detail["current"]["first_name"] == "Kiddo"
            assert [row["decision"] for row in trail] == ["ignore"]

            # Idempotent: undoing again changes nothing.
            detail = await db_duplications.unaudit(
                repo, cfg, group["id"], "admin"
            )
            assert detail["status"] == "resolved"

            # Re-resolving works after the undo.
            detail = await db_duplications.mark_audited(
                repo, cfg, group["id"], "auditor"
            )
            assert detail["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_unaudit_reopens_a_dispatched_entry(tmp_path: Path) -> None:
    """A dispatched packet does not freeze undo: the group reopens cleanly."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1b":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                sponsors = await repo.final_rows("sponsor")
                for row in sponsors:
                    if row["sponsor_id"] == 1:
                        row["packets_dispatched_at"] = (
                            "2026-11-01T09:00:00+00:00"
                        )
                await repo.commit_finals(
                    "migrate", "sponsor", sponsors, "migration"
                )
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus"},
                )
                children = await _rows(repo, "child")
                assert children["c1b"]["status"] == "audited"
                detail = await db_duplications.unaudit(
                    repo, cfg, group["id"], "admin"
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "resolved"
            assert children["c1b"]["status"] == "new"
            assert children["c1b"]["first_name"] == "Marcus"
            assert states == []
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_on_an_audited_group_reopens_it(tmp_path: Path) -> None:
    """Deselecting a stored decision on an audited group un-audits it."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "admin",
                    confirm=True,
                )
                children = await _rows(repo, "child")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "pending"
            assert states == []
            assert children["c1b"]["status"] == "new"
            assert children["c1"]["ignore"] in (False, None, 0)
        finally:
            await uow.engine.dispose()

    _run(main())


def test_ignored_member_loses_the_shared_letter(tmp_path: Path) -> None:
    """Only the surviving entry keeps the group's angel letter."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                # The pending group shares one letter across members.
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                children = await _rows(repo, "child")
                assert children["c1"]["angel_id"] == "1A"
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                children = await _rows(repo, "child")
            assert children["c1"]["angel_id"] is None
            assert children["c1"]["status"] == "ignored"
            assert children["c1b"]["angel_id"] == "1A"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_released_member_row_returns_to_new(tmp_path: Path) -> None:
    """A released member becomes its own unaudited row, even if audited."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                next(row for row in children if row["zite_record_id"] == "c1")[
                    "status"
                ] = "audited"
                await repo.commit_finals("audit", "child", children, "auditor")
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                released = await _rows(repo, "child")
                assert released["c1"]["status"] == "audited"
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
            assert children["c1"]["status"] == "new"
            assert children["c1"]["angel_id"] == "1B"
            assert children["c1b"]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_discarded_member_row_is_left_ignored_and_untouched(
    tmp_path: Path,
) -> None:
    """The group audit never resurrects a destroyed row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                ignored = await _rows(repo, "child")
                assert ignored["c1"]["interests"] is None
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = await _rows(repo, "child")
            assert children["c1"]["status"] == "ignored"
            assert children["c1"]["ignore"] is True
            assert children["c1"]["interests"] is None
            assert children["c1"]["dob"] is None
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_is_idempotent(tmp_path: Path) -> None:
    """Auditing the same group twice reconciles without a second state row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                for _ in range(2):
                    detail = await db_duplications.mark_audited(
                        repo, cfg, group["id"], "auditor"
                    )
                states = await repo.duplication_state_rows()
            assert detail["status"] == "resolved"
            assert len(states) == 1
            assert states[0]["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_two_member_family_group_audits_its_shared_row_once(
    tmp_path: Path,
) -> None:
    """A shared family row is saved once, even when a member is released."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                assert group["member_count"] == 2
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                families = await _rows(repo, "family")
                assert set(families) == {1, 2}
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                # Legacy groups recorded "audited"; their next audit may
                # still save the shared row once.
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="1",
                    status="audited",
                )
                detail = await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus"},
                )
                families = await _rows(repo, "family")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "audited"
            assert families[1]["first_name"] == "Marcus"
            assert families[1]["status"] == "audited"
            assert families[1]["zite_record_id"] == "rec_f1"
            assert families[2]["status"] == "new"
            assert states[0]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_split_family_children_move_to_the_chosen_family(
    tmp_path: Path,
) -> None:
    """Each child ends in one family with a letter of that family."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = await repo.final_rows("child")
                for row in children:
                    row["status"] = "audited"
                await repo.commit_finals("audit", "child", children, "auditor")
                detail = await db_duplications.assign_group_children(
                    repo, group["id"], "auditor", {"c1": 2, "c1b": 1}
                )
                children = await _rows(repo, "child")
                families = await _rows(repo, "family")
            assert children["c1"]["family_id"] == 2
            assert children["c1"]["angel_id"].startswith("2")
            assert children["c1b"]["family_id"] == 1
            assert children["c1b"]["angel_id"] == "1A"
            # Neither family has a placed child, so neither lists angels.
            assert families[1]["assigned_angel_ids"] is None
            assert families[2]["assigned_angel_ids"] is None
            assert families[1]["num_angels_in_family"] == 1
            assert families[2]["num_angels_in_family"] == 1
            assert {child["family_id"] for child in detail["children"]} == {
                1,
                2,
            }
        finally:
            await uow.engine.dispose()

    _run(main())


def test_placed_family_lists_its_placed_children_after_a_decision(
    tmp_path: Path,
) -> None:
    """A family's angel list follows the children that carry a sponsor."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1b":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                families = await _rows(repo, "family")
                sponsors = await _rows(repo, "sponsor")
            # The placed child still names the family and the sponsor.
            assert families[1]["assigned_sponsor_id"] == 1
            assert families[1]["assigned_angel_ids"] == "1A"
            assert sponsors[1]["assigned_angel_ids"] == "1A"
            assert sponsors[1]["num_angels_assigned"] == 1
        finally:
            await uow.engine.dispose()

    _run(main())


def test_list_groups_reports_survivor_and_released_counts(
    tmp_path: Path,
) -> None:
    """The list distinguishes undecided candidates from released members."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                child_group = await _group(repo, "child")
                family_group = await _group(repo, "family")
            assert child_group["survivor_count"] == 1
            assert child_group["released_count"] == 1
            assert child_group["decided_count"] == 1
            assert family_group["survivor_count"] == 2
            assert family_group["released_count"] == 0
        finally:
            await uow.engine.dispose()

    _run(main())


def test_discarding_a_family_member_keeps_the_shared_row(
    tmp_path: Path,
) -> None:
    """A discarded registration never destroys the shared family row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f2",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                families = await _rows(repo, "family")
            assert families[1]["first_name"] == "Jane"
            assert families[1]["last_name"] == "Doe"
            assert families[1]["city"] == "Hancock"
            assert families[1]["primary_email"] == "fam1@example.com"
            assert families[1]["status"] == "new"
            assert families[1]["ignore"] is False
            assert {
                member["zite_record_id"]: member["state"]
                for member in detail["members"]
            } == {"rec_f1": "surviving", "rec_f2": "discarded"}
            assert detail["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_family_current_values_still_save_after_a_discard(
    tmp_path: Path,
) -> None:
    """The surviving family row stays editable after a registration is lost."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f2",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                families = await _rows(repo, "family")
                await db_audit.save_entity_db(
                    repo,
                    cfg,
                    "family",
                    1,
                    SavePatch(city="Springfield"),
                    "auditor",
                    expected_version=families[1]["_row_version"],
                )
                families = await _rows(repo, "family")
            assert families[1]["city"] == "Springfield"
            assert families[1]["ignore"] is False
        finally:
            await uow.engine.dispose()

    _run(main())


def test_discarding_a_child_leaves_the_other_member_untouched(
    tmp_path: Path,
) -> None:
    """A child group's members own their rows; a discard touches only one."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                before = (await _rows(repo, "child"))["c1b"]
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                children = await _rows(repo, "child")
            assert children["c1"]["ignore"] is True
            assert children["c1b"] == before
        finally:
            await uow.engine.dispose()

    _run(main())


def test_discarding_a_sponsor_leaves_the_other_member_untouched(
    tmp_path: Path,
) -> None:
    """A sponsor group's members own their rows; a discard touches only one."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [
                        sponsor_row(1, pref_age_min=0, pref_age_max=18),
                        sponsor_row(2, pref_age_min=0, pref_age_max=18),
                    ],
                    "migration",
                )
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        ),
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s2",
                            "2026-01-02T10:00:00Z",
                            False,
                            _raw_sponsor("rec_s2"),
                        ),
                    ],
                    [],
                    "screen",
                )
                group = await _group(repo, "sponsor")
                before = (await _rows(repo, "sponsor"))[2]
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_s1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                sponsors = await _rows(repo, "sponsor")
            assert sponsors[1]["ignore"] is True
            assert sponsors[2] == before
        finally:
            await uow.engine.dispose()

    _run(main())


def test_family_children_are_attributed_by_submission_time(
    tmp_path: Path,
) -> None:
    """A child belongs to the entry submitted right after it."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                children.extend(
                    [
                        child_row(
                            "c_between",
                            created="2026-01-05T12:00:00+00:00",
                        ),
                        child_row("c_after", created="2026-01-07T09:00:00Z"),
                        child_row("c_before", created="2026-01-04T09:00:00Z"),
                    ]
                )
                await repo.commit_finals(
                    "migrate", "child", children, "migration"
                )
                group = await _group(repo, "family")
                detail = await db_duplications.group_detail(repo, group["id"])
            assert detail is not None
            by_entry = {
                member["zite_record_id"]: [
                    child["zite_record_id"] for child in member["children"]
                ]
                for member in detail["members"]
            }
            # A child is submitted just before its entry: it belongs to
            # the first member at or after its stamp.
            assert "c_before" in by_entry["rec_f1"]
            assert "c_between" in by_entry["rec_f2"]
            assert "c_after" in by_entry["rec_f2"]
            assert len(detail["children"]) == 5
        finally:
            await uow.engine.dispose()

    _run(main())


def test_family_audit_after_a_discard_carries_the_values(
    tmp_path: Path,
) -> None:
    """The surviving entry still audits with its reviewed values."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f2",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                # Legacy groups recorded "audited"; their next audit may
                # still carry values.
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="1",
                    status="audited",
                )
                detail = await db_duplications.mark_audited(
                    repo,
                    cfg,
                    group["id"],
                    "auditor",
                    values={"first_name": "Marcus", "city": "Springfield"},
                )
                families = await _rows(repo, "family")
                states = await repo.duplication_state_rows()
            assert detail["status"] == "audited"
            assert families[1]["first_name"] == "Marcus"
            assert families[1]["city"] == "Springfield"
            assert families[1]["status"] == "audited"
            assert states[0]["status"] == "audited"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_mark_audited_clears_the_survivor_duplicate_flag(
    tmp_path: Path,
) -> None:
    """A finalized group's rows stop being pending duplicates (match pool)."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                before = await db_duplications.pending_groups_by_row(repo)
                # A resolved group (even derived, with no recorded state)
                # no longer blocks its surviving member.
                assert "c1b" not in before["child"]
                await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                pending = await db_duplications.pending_groups_by_row(repo)
            assert children["c1b"]["status"] == "audited"
            assert children["c1b"]["potential_duplicate"] is False
            assert "c1b" not in pending["child"]
            assert "c1" not in pending["child"]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_resolved_groups_do_not_release_a_pending_member(
    tmp_path: Path,
) -> None:
    """A child in an open group stays blocked despite a resolved group."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                children = [
                    child_row(record_id, angel_id="1A")
                    for record_id in ("c1", "c2", "c3", "c4", "c5")
                ]
                await repo.commit_finals(
                    "migrate", "child", children, "migration"
                )
                await repo.commit_finals(
                    "migrate", "family", [family_row(1)], "migration"
                )
                await repo.commit_finals(
                    "migrate", "sponsor", [sponsor_row(1)], "migration"
                )
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "child_submissions",
                            "email:fam@example.com",
                            record_id,
                            f"2026-02-0{position}T09:00:00+00:00",
                            False,
                            _raw_child(record_id, "2026-02-01T09:00:00+00:00"),
                        )
                        for position, record_id in enumerate(
                            ("c1", "c3", "c5"), start=1
                        )
                    ]
                    + [
                        _log_row(
                            "child_submissions",
                            "assigned_angel_id:1A",
                            record_id,
                            f"2026-02-0{position}T10:00:00+00:00",
                            False,
                            _raw_child(record_id, "2026-02-01T09:00:00+00:00"),
                        )
                        for position, record_id in enumerate(
                            ("c2", "c4", "c5"), start=1
                        )
                    ],
                    [],
                    "screen",
                )
                # The email group is finalized; the angel group stays open.
                await repo.record_duplication_state(
                    "child_submissions",
                    "email:fam@example.com",
                    "auditor",
                    status="resolved",
                )
                pending = await db_duplications.pending_groups_by_row(repo)
                resolved = await db_duplications.resolved_duplicate_record_ids(
                    repo
                )
                stored = await repo.final_rows("child")
                cleared = await db_duplications.clear_resolved_flags(
                    repo, {"child": stored}
                )
            by_id = {row["zite_record_id"]: row for row in stored}
            assert set(pending["child"]) == {"c2", "c4", "c5"}
            assert resolved["child"] == {"c1", "c3"}
            assert cleared == 2
            assert by_id["c1"]["potential_duplicate"] is False
            assert by_id["c3"]["potential_duplicate"] is False
            assert by_id["c2"]["potential_duplicate"] is True
            assert by_id["c4"]["potential_duplicate"] is True
            assert by_id["c5"]["potential_duplicate"] is True
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_decision_undoes_a_release(tmp_path: Path) -> None:
    """Clearing a released member restores it to the undecided queue."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
                trail = await repo.duplication_audit_rows()
            # both members are undecided again: the group is pending
            assert detail["status"] == "pending"
            assert children["c1"]["potential_duplicate"] is True
            # the released letter is undone: the pending group shares one
            assert children["c1"]["angel_id"] == children["c1b"]["angel_id"]
            assert [row["decision"] for row in trail] == [
                "not_duplicate",
                "clear",
            ]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_of_a_released_child_matched_to_a_sponsor_keeps_its_letter(
    tmp_path: Path,
) -> None:
    """A released child later sponsor-matched keeps its letter on clear."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                children = await _rows(repo, "child")
                trail = await repo.duplication_audit_rows()
            assert detail["status"] == "pending"
            # The matched row's letter is its own: the re-flow must not
            # claim it.
            assert children["c1"]["angel_id"] == "1B"
            assert children["c1"]["potential_duplicate"] is True
            assert children["c1b"]["angel_id"] == "1A"
            assert [row["decision"] for row in trail] == [
                "not_duplicate",
                "clear",
            ]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_removes_the_groups_audited_state(tmp_path: Path) -> None:
    """A clear of a released, matched child un-audits the group."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                await repo.record_duplication_state(
                    group["sheet"],
                    group["group_key"],
                    "auditor",
                    entry_key="c2",
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                states = await repo.duplication_state_rows()
                children = await _rows(repo, "child")
            # The clear runs after the un-audit: the state row goes and
            # the matched row keeps its own letter.
            assert states == []
            assert children["c1"]["angel_id"] == "1B"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_of_a_released_child_audited_on_its_row_keeps_its_letter(
    tmp_path: Path,
) -> None:
    """A released child later audited keeps its letter on clear."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                await db_duplications.sync_pending_angel_letters(repo, "screen")
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1":
                        row["status"] = "audited"
                await repo.commit_finals("audit", "child", children, "auditor")
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                children = await _rows(repo, "child")
                trail = await repo.duplication_audit_rows()
            assert detail["status"] == "pending"
            # The audited row's letter is its own: the re-flow must not
            # claim it.
            assert children["c1"]["angel_id"] == "1B"
            assert children["c1"]["status"] == "audited"
            assert children["c1"]["potential_duplicate"] is True
            assert [row["decision"] for row in trail] == [
                "not_duplicate",
                "clear",
            ]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_decision_undoes_an_ignore(tmp_path: Path) -> None:
    """Clearing a discarded member un-ignores its row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                children = {
                    row["zite_record_id"]: row
                    for row in await repo.final_rows("child")
                }
            assert children["c1"]["ignore"] is False
            assert children["c1"]["status"] == "new"
            assert children["c1"]["potential_duplicate"] is True
        finally:
            await uow.engine.dispose()

    _run(main())


def test_release_unignores_an_ignored_row_first(tmp_path: Path) -> None:
    """Not-duplicate on a discarded member un-ignores its row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "child")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                children = await _rows(repo, "child")
                trail = await repo.duplication_audit_rows()
                # The sponsor group: same ignore -> release round trip.
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [
                        sponsor_row(1, pref_age_min=0, pref_age_max=18),
                        sponsor_row(2, pref_age_min=0, pref_age_max=18),
                    ],
                    "migration",
                )
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        ),
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s2",
                            "2026-01-02T10:00:00Z",
                            False,
                            _raw_sponsor("rec_s2"),
                        ),
                    ],
                    [],
                    "screen",
                )
                group = await _group(repo, "sponsor")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_s1",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_s1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                sponsors = await _rows(repo, "sponsor")
                trail = await repo.duplication_audit_rows()
            assert children["c1"]["ignore"] is False
            assert children["c1"]["angel_id"] is not None
            assert children["c1"]["potential_duplicate"] is False
            assert trail[-1]["zite_record_id"] == "rec_s1"
            assert trail[-1]["decision"] == "not_duplicate"
            assert sponsors[1]["ignore"] is False
            assert sponsors[1]["potential_duplicate"] is False
        finally:
            await uow.engine.dispose()

    _run(main())


def test_detail_reports_a_cleared_member_as_undecided(
    tmp_path: Path,
) -> None:
    """After a clear, the detail payload carries no standing decision.

    The duplication page's checkboxes bind to this field, so the wire
    must report a cleared member as undecided for every entity.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                child = await _group(repo, "child")
                for decision in (
                    db_duplications.DECISION_NOT_DUPLICATE,
                    db_duplications.DECISION_CLEAR,
                ):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        child["id"],
                        "c1",
                        decision,
                        "auditor",
                        confirm=True,
                    )
                detail = await db_duplications.group_detail(repo, child["id"])
                assert detail is not None
                member = next(
                    item
                    for item in detail["members"]
                    if item["zite_record_id"] == "c1"
                )
                child_decision = member["decision"]
                # The sponsor group: same release -> clear round trip.
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [
                        sponsor_row(1, pref_age_min=0, pref_age_max=18),
                        sponsor_row(2, pref_age_min=0, pref_age_max=18),
                    ],
                    "migration",
                )
                await repo.replace_screen_diagnostics(
                    [
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s1",
                            "2026-01-01T10:00:00Z",
                            True,
                            _raw_sponsor("rec_s1"),
                        ),
                        _log_row(
                            "sponsor_submissions",
                            "sponsor1@example.com",
                            "rec_s2",
                            "2026-01-02T10:00:00Z",
                            False,
                            _raw_sponsor("rec_s2"),
                        ),
                    ],
                    [],
                    "screen",
                )
                sponsor = await _group(repo, "sponsor")
                for decision in (
                    db_duplications.DECISION_NOT_DUPLICATE,
                    db_duplications.DECISION_CLEAR,
                ):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        sponsor["id"],
                        "rec_s1",
                        decision,
                        "auditor",
                        confirm=True,
                    )
                detail = await db_duplications.group_detail(repo, sponsor["id"])
                assert detail is not None
                member = next(
                    item
                    for item in detail["members"]
                    if item["zite_record_id"] == "rec_s1"
                )
                sponsor_decision = member["decision"]
            assert child_decision is None
            assert sponsor_decision is None
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_decision_without_standing_is_a_no_op(tmp_path: Path) -> None:
    """Clearing an undecided member changes nothing and adds no trail."""

    async def main() -> None:
        cfg = _cfg(tmp_path)
        run_migrations(cfg.storage.database_url)
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                groups = await db_duplications.list_groups(repo)
                group = next(
                    item for item in groups if item["entity"] == "child"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "c1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                trail = await repo.duplication_audit_rows()
            assert trail == []
        finally:
            await uow.engine.dispose()

    _run(main())


def test_manual_duplicate_creates_a_pending_group(tmp_path: Path) -> None:
    """Marking two sponsors manually queues a pending, idempotent group."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [
                        sponsor_row(1),
                        sponsor_row(2),
                    ],
                    "migration",
                )
                wanted = await db_duplications.mark_manual_duplicate(
                    repo, "sponsor", "1", "2", "auditor"
                )
                # idempotent: re-marking the same pair returns the group
                again = await db_duplications.mark_manual_duplicate(
                    repo, "sponsor", "2", "1", "auditor"
                )
                groups = await db_duplications.list_groups(repo)
                pending = await db_duplications.pending_groups_by_row(repo)
            assert again == wanted
            manual = [g for g in groups if g["group_key"].startswith("manual:")]
            assert len(manual) == 1
            assert manual[0]["status"] == "pending"
            assert manual[0]["entity"] == "sponsor"
            assert sorted(pending["sponsor"]) == ["1", "2"]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_manual_duplicate_refuses_pending_members(tmp_path: Path) -> None:
    """A row already in a pending group cannot join another."""

    async def main() -> None:
        cfg = _cfg(tmp_path)
        run_migrations(cfg.storage.database_url)
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                with pytest.raises(AuditError):
                    await db_duplications.mark_manual_duplicate(
                        repo, "child", "c1", "c1b", "auditor"
                    )
        finally:
            await uow.engine.dispose()

    _run(main())


def test_clear_tombstones_the_family_row_a_release_created(
    tmp_path: Path,
) -> None:
    """Clearing a released family member ignores its created row."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                families = await _rows(repo, "family")
                trail = await repo.duplication_audit_rows()
            assert detail["status"] == "pending"
            assert set(families) == {1, 2}
            assert families[2]["ignore"] is True
            # The tombstone is never the group's shared row again.
            member = next(
                item
                for item in detail["members"]
                if item["zite_record_id"] == "rec_f1"
            )
            assert member["row_key"] == "1"
            assert member["decision"] is None
            assert [row["decision"] for row in trail] == [
                "not_duplicate",
                "clear",
            ]
        finally:
            await uow.engine.dispose()

    _run(main())


def test_children_on_a_tombstoned_family_block_the_family_audit(
    tmp_path: Path,
) -> None:
    """A child left on a dropped family must be reassigned before auditing."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                group = await _group(repo, "family")
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_NOT_DUPLICATE,
                    "auditor",
                    confirm=True,
                )
                await db_duplications.assign_group_children(
                    repo, group["id"], "auditor", {"c1": 2}
                )
                detail = await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f1",
                    db_duplications.DECISION_CLEAR,
                    "auditor",
                    confirm=True,
                )
                placed = next(
                    child
                    for child in detail["children"]
                    if child["zite_record_id"] == "c1"
                )
                await db_duplications.decide(
                    repo,
                    cfg,
                    group["id"],
                    "rec_f2",
                    db_duplications.DECISION_IGNORE,
                    "auditor",
                    confirm=True,
                )
                with pytest.raises(AuditError, match="assign them"):
                    await db_duplications.mark_audited(
                        repo, cfg, group["id"], "auditor"
                    )
                await db_duplications.assign_group_children(
                    repo, group["id"], "auditor", {"c1": 1}
                )
                detail = await db_duplications.mark_audited(
                    repo, cfg, group["id"], "auditor"
                )
            # The cleared release leaves the child on the ignored family.
            assert placed["family_id"] == 2
            assert detail["status"] == "resolved"
        finally:
            await uow.engine.dispose()

    _run(main())


def test_ignore_refuses_a_sponsor_matched_child(tmp_path: Path) -> None:
    """A child already matched to a sponsor cannot be discarded."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await _seed(repo)
                children = await repo.final_rows("child")
                for row in children:
                    if row["zite_record_id"] == "c1":
                        row["assigned_sponsor_id"] = 1
                        row["assignment_source"] = "manual"
                await repo.commit_finals(
                    "manual_match", "child", children, "coordinator"
                )
                group = await _group(repo, "child")
                with pytest.raises(AuditError, match="matched to sponsor 1"):
                    await db_duplications.decide(
                        repo,
                        cfg,
                        group["id"],
                        "c1",
                        db_duplications.DECISION_IGNORE,
                        "auditor",
                        confirm=True,
                    )
                rows = await _rows(repo, "child")
                trail = await repo.duplication_audit_rows()
            assert rows["c1"]["ignore"] is False
            assert trail == []
        finally:
            await uow.engine.dispose()

    _run(main())


# ---------------------------------------------------------------------------
# Manual marking.
# ---------------------------------------------------------------------------


def test_manual_mark_flags_the_pair(tmp_path: Path) -> None:
    """A manually marked sponsor pair joins the queue and is flagged."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)

    async def main() -> None:
        uow = _store(cfg)
        try:
            async with uow.store(cfg, "migration") as repo:
                await repo.commit_finals(
                    "migrate",
                    "sponsor",
                    [sponsor_row(1), sponsor_row(2)],
                    "migration",
                )
                group_id = await db_duplications.mark_manual_duplicate(
                    repo, "sponsor", "1", "2", "topher"
                )
            async with uow.store(cfg, "test") as repo:
                rows = await _rows(repo, "sponsor")
                groups = await db_duplications.list_groups(repo)
                pending = await db_duplications.pending_groups_by_row(repo)
            assert rows[1]["potential_duplicate"] is True
            assert rows[2]["potential_duplicate"] is True
            assert [group["id"] for group in groups] == [group_id]
            assert groups[0]["entity"] == "sponsor"
            assert groups[0]["status"] == "pending"
            assert set(pending["sponsor"]) == {"1", "2"}
        finally:
            await uow.engine.dispose()

    _run(main())
