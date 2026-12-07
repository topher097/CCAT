"""Tests for the DB-mode stats service (plan §9.6, D15).

File-backed SQLite in ``tmp_path``; stores seeded through ``migrate``
commits; the report itself renders via the reused legacy helpers (real
HTML/PDF rendering — no external service).
"""

import asyncio
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from cloudpathlib.local import LocalS3Client

from conftest import load_test_cfg
from test_db_pipeline import child_row, family_row, sponsor_row
from ccat import stats as stats_module
from ccat import storage
from ccat.config import Config, StorageSpec
from ccat.db.engine import create_async_engine, run_migrations
from ccat.db.uow import UnitOfWork
from ccat.services import db_stats
from ccat.stats import StatsError

# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------


def _cfg(tmp_path: Path, **updates: Any) -> Config:
    """Test config: temp DB/artifacts."""
    return load_test_cfg(
        excel_file=str(tmp_path / "wb.xlsx"),
        log_file=str(tmp_path / "ccat.log"),
        match_report_csv=str(tmp_path / "report.csv"),
        storage=StorageSpec(
            mode="db",
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
            artifact_root=str(tmp_path / "artifacts"),
        ),
        **updates,
    )


def _prepare(tmp_path: Path, **updates: Any) -> Config:
    """Migrate the temp database and return its config."""
    cfg = _cfg(tmp_path, **updates)
    run_migrations(cfg.storage.database_url)
    return cfg


def _stats_child(record_id: str, created: str, **overrides: Any) -> dict:
    """One final child with a usable created timestamp."""
    return child_row(
        record_id,
        created=created,
        gender=overrides.pop("gender", "Male"),
        **overrides,
    )


def _raw_child(
    record_id: str, created: str, **overrides: Any
) -> dict[str, Any]:
    """One verbatim raw-child row."""
    return {
        "zite_record_id": record_id,
        "zite_created_at": created,
        "created": created,
        "first_name": "Kiddo",
        "primary_email": f"{record_id}@example.com",
        "dob": "2018-05-10",
        "gender": "Male",
        "source": "web",
        **overrides,
    }


def _raw_family(
    record_id: str, created: str, **overrides: Any
) -> dict[str, Any]:
    """One verbatim raw-family row."""
    return {
        "zite_record_id": record_id,
        "zite_created_at": created,
        "created": created,
        "primary_email": f"{record_id}@example.com",
        "first_name": "Jane",
        "last_name": "Doe",
        "gift_pickup_location": "TSA (Hancock)",
        "source": "web",
        **overrides,
    }


def _raw_sponsor(
    record_id: str, created: str, **overrides: Any
) -> dict[str, Any]:
    """One verbatim raw-sponsor row."""
    return {
        "zite_record_id": record_id,
        "create": created,
        "email": f"{record_id}@example.com",
        "first_name": "Mary",
        "last_name": "Sponsor",
        "num_children": 2,
        "age_preference": "Any Age",
        "gender_preference": "Any Gender",
        "dropoff_location": "Hancock",
        "source": "web",
        **overrides,
    }


async def _seed(cfg: Config, *, raw: Any = None, **stores: Any) -> None:
    """Seed raw snapshot and/or final stores through migrate ownership."""
    uow = UnitOfWork(create_async_engine(cfg.storage.database_url))
    try:
        async with uow.store(cfg, "migration") as repo:
            if raw is not None:
                await repo.replace_raw_snapshot("migrate", raw, "migration")
            for key, entity in (
                ("children", "child"),
                ("families", "family"),
                ("sponsors", "sponsor"),
            ):
                rows = stores.get(key)
                if rows:
                    await repo.commit_finals(
                        "migrate", entity, rows, "migration"
                    )
    finally:
        await uow.engine.dispose()


def _run(cfg: Config, options: dict[str, Any] | None = None) -> Any:
    """Run the stats service synchronously."""
    return asyncio.run(
        db_stats.stats(
            cfg, "topher", options or {}, lambda *a, **k: None, lambda: None
        )
    )


# ---------------------------------------------------------------------------
# Modes.
# ---------------------------------------------------------------------------


def test_default_mode_uses_eligible_finals(tmp_path: Path) -> None:
    """Default mode: orphans/ignored excluded, assignments counted."""
    cfg = _prepare(tmp_path)
    children = [
        _stats_child("c1", "2026-02-01T09:00:00Z", assigned_sponsor_id=7),
        _stats_child(
            "c2",
            "2026-02-02T09:00:00Z",
            gender="Female",
            assigned_sponsor_id=7,
        ),
        child_row(
            "c3",
            created="2026-02-03T09:00:00Z",
            family_id=None,
            status="audited",
        ),  # orphan
        child_row(
            "c4",
            created="2026-02-04T09:00:00Z",
            status="audited",
            ignore=True,
        ),  # ignored
    ]
    families = [family_row(1, assigned_sponsor_id=7)]
    sponsors = [sponsor_row(7, num_children=3, assigned_angel_ids="1A,1B,1C")]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    result = _run(cfg, {})
    assert result.html_written and result.pdf_written
    plain = " ".join(Path(result.html_path).read_text().split())
    # Two eligible children, one assigned sponsor.
    assert "2 children, 1 families, 1 sponsors with assigned angels." in plain


def test_raw_mode_ephemeral_no_orphan_filter_zero_assignments(
    tmp_path: Path,
) -> None:
    """--raw: every prepared child counts, assignments stay zero."""
    cfg = _prepare(tmp_path)
    raw = {
        "child": [
            _raw_child("r1", "2026-02-01T09:00:00+00:00"),
            _raw_child(
                "orphan-1",
                "2026-02-02T09:00:00+00:00",
                primary_email="nowhere@example.com",
            ),
        ],
        "family": [_raw_family("f1", "2026-01-05T09:00:00+00:00")],
        "sponsor": [_raw_sponsor("s1", "2026-01-01T09:00:00+00:00")],
    }
    asyncio.run(_seed(cfg, raw=raw))
    result = _run(cfg, {"raw": True})
    plain = " ".join(Path(result.html_path).read_text().split())
    # No output ignore/orphan filtering: both prepared children count.
    assert "2 children" in plain
    # Prepared families carry no assigned sponsor.
    assert "0 sponsors with assigned angels." in plain


def test_raw_mode_reconciles_ids_against_finals(tmp_path: Path) -> None:
    """Raw mode is reconciled, not identity-independent (§9.6)."""
    cfg = _prepare(tmp_path)
    families = [
        family_row(
            1,
            assigned_sponsor_id=None,
            zite_record_id="raw-f1",
        )
    ]
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    asyncio.run(
        _seed(
            cfg,
            children=children,
            families=families,
            raw={
                "child": [
                    _raw_child(
                        "c1",
                        "2026-02-01T09:00:00+00:00",
                        primary_email="fam1@example.com",
                    )
                ],
                "family": [
                    _raw_family(
                        "raw-f1",
                        "2026-01-05T09:00:00+00:00",
                        primary_email="fam1@example.com",
                    )
                ],
                "sponsor": [],
            },
        )
    )
    enriched, _family, _sponsor, _locations = db_stats._load_enriched(
        cfg,
        {e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")},
        {
            "child": [_raw_child("c1", "2026-02-01T09:00:00+00:00")],
            "family": [_raw_family("raw-f1", "2026-01-05T09:00:00+00:00")],
            "sponsor": [],
        },
        raw=True,
    )
    # The raw child reconciled onto the stored stable identity c1 (same
    # zite_record_id), not a fresh provisional id.
    assert enriched["zite_record_id"].to_list() == ["c1"]


async def _rows(cfg: Config, entity: str) -> list[dict[str, Any]]:
    """Read one final store through a throwaway repository."""
    uow = UnitOfWork(create_async_engine(cfg.storage.database_url))
    try:
        async with uow.store(cfg, "system") as repo:
            return await repo.final_rows(entity)
    finally:
        await uow.engine.dispose()


def test_empty_child_population_raises(tmp_path: Path) -> None:
    """An empty eligible population fails with the legacy typed error."""
    cfg = _prepare(tmp_path)
    with pytest.raises(StatsError, match="final_child sheet"):
        _run(cfg, {})


# ---------------------------------------------------------------------------
# Calculations.
# ---------------------------------------------------------------------------


def test_daily_admissions_zero_filled(tmp_path: Path) -> None:
    """The horizon zero-fills every calendar day per location (§9.6)."""
    cfg = _prepare(tmp_path)
    children = [
        _stats_child("c1", "2026-02-01T09:00:00Z"),  # family 1 -> Hancock
        _stats_child(
            "c2",
            "2026-02-03T09:00:00Z",
            family_id=2,
            gender="Female",
        ),  # family 2 -> Calumet
    ]
    families = [
        family_row(1),
        family_row(2, gift_pickup_location="CCAM (Calumet)"),
    ]
    asyncio.run(_seed(cfg, children=children, families=families))
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, _locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    days, per_location = db_stats._daily_admissions(
        enriched, date(2026, 2, 4), "final_child"
    )
    assert days == [
        date(2026, 2, 1),
        date(2026, 2, 2),
        date(2026, 2, 3),
        date(2026, 2, 4),
    ]
    hancock = per_location["Hancock"]
    calumet = per_location["Calumet"]
    assert hancock == [1, 0, 0, 0]
    assert calumet == [0, 0, 1, 0]


def test_sponsor_daily_sums_num_children(tmp_path: Path) -> None:
    """Sponsor daily counts sum requested angels per normalized dropoff."""
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    sponsors = [
        sponsor_row(
            1,
            create="2026-02-01T10:00:00Z",
            num_children=3,
            dropoff_location="Hancock",
        ),
        sponsor_row(
            2,
            create="2026-02-01T11:00:00Z",
            num_children=2,
            dropoff_location="TSA (Hancock)",
        ),
        sponsor_row(
            3,
            create="2026-02-03T10:00:00Z",
            num_children=4,
            dropoff_location="CCAM (Calumet)",
        ),
        sponsor_row(
            4,
            create="2026-02-03T12:00:00Z",
            num_children=None,
            dropoff_location="",
        ),
        sponsor_row(
            5,
            create="2026-02-02T10:00:00Z",
            num_children=5,
            dropoff_location="Any Location",
        ),
        sponsor_row(
            6,
            create="2026-02-02T11:00:00Z",
            num_children=1,
            dropoff_location="Wapakoneta",
        ),
    ]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    payload = db_stats._stats_payload(
        enriched,
        family,
        sponsor,
        locations,
        date(2026, 2, 4),
        "final_child",
        "final",
    )
    sponsor_daily = payload["sponsor_daily"]
    assert sponsor_daily["days"] == [
        "2026-02-01",
        "2026-02-02",
        "2026-02-03",
        "2026-02-04",
    ]
    series = {
        entry["label"]: entry["counts"] for entry in sponsor_daily["series"]
    }
    # Fixed labels first (Walmart zero), then extras sorted.
    assert list(series) == [
        "Hancock",
        "Calumet",
        "Walmart",
        "Any Location",
        "Wapakoneta",
    ]
    assert series["Hancock"] == [5, 0, 0, 0]
    assert series["Calumet"] == [0, 0, 4, 0]
    assert series["Walmart"] == [0, 0, 0, 0]
    # "Any Location" counts the spelled-out value; blank stays zero.
    assert series["Any Location"] == [0, 5, 0, 0]
    assert series["Wapakoneta"] == [0, 1, 0, 0]


def test_sponsor_daily_without_created_is_empty(tmp_path: Path) -> None:
    """Sponsors without usable timestamps answer an empty chart, no error."""
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    sponsors = [sponsor_row(1, create=None, num_children=2)]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    payload = db_stats._stats_payload(
        enriched,
        family,
        sponsor,
        locations,
        date(2026, 2, 4),
        "final_child",
        "final",
    )
    assert payload["sponsor_daily"] == {"days": [], "series": []}


def test_utc_days_past_today_extend_horizon(tmp_path: Path) -> None:
    """A UTC day past the report's today lands on the chart, not a KeyError.

    Reproduces the prod 500 on GET /stats-data: a sponsor created late
    in the evening local time carries the next day's UTC date, which
    fell beyond the horizon built from ``today``.
    """
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-05T05:00:00Z")]
    families = [family_row(1)]
    sponsors = [
        sponsor_row(
            1,
            create="2026-02-05T05:00:00Z",
            num_children=3,
            dropoff_location="Hancock",
        ),
    ]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    payload = db_stats._stats_payload(
        enriched,
        family,
        sponsor,
        locations,
        date(2026, 2, 4),
        "final_child",
        "final",
    )
    # Sponsor chart starts at the earliest sponsor created date (Feb 5),
    # extended past today (Feb 4) because the UTC day is already tomorrow.
    assert payload["sponsor_daily"]["days"] == ["2026-02-05"]
    series = {
        entry["label"]: entry["counts"]
        for entry in payload["sponsor_daily"]["series"]
    }
    assert series["Hancock"] == [3]
    days, per_location = db_stats._daily_admissions(
        enriched, date(2026, 2, 4), "final_child"
    )
    assert days == [date(2026, 2, 5)]
    assert per_location["Hancock"] == [1]


def test_gender_and_age_breakdowns(tmp_path: Path) -> None:
    """Gender rows carry per-location counts; ages carry per-gender counts."""
    cfg = _prepare(tmp_path)
    children = [
        _stats_child("c1", "2026-02-01T09:00:00Z"),  # male, 8
        _stats_child(
            "c2",
            "2026-02-02T09:00:00Z",
            family_id=2,
            gender="Female",
            age_at_xmas=10,
        ),
        _stats_child(
            "c3",
            "2026-02-02T09:00:00Z",
            family_id=2,
            gender="Non-binary",
        ),  # 8
    ]
    families = [
        family_row(1),
        family_row(2, gift_pickup_location="CCAM (Calumet)"),
    ]
    asyncio.run(_seed(cfg, children=children, families=families))
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    payload = db_stats._stats_payload(
        enriched,
        family,
        sponsor,
        locations,
        date(2026, 2, 4),
        "final_child",
        "final",
    )
    genders = {entry["key"]: entry for entry in payload["genders"]}
    assert genders["male"]["count"] == 1
    assert genders["male"]["breakdown"] == {"Calumet": 0, "Hancock": 1}
    assert genders["female"]["breakdown"] == {"Calumet": 1, "Hancock": 0}
    assert genders["non-binary"]["breakdown"] == {
        "Calumet": 1,
        "Hancock": 0,
    }
    ages = {entry["age"]: entry for entry in payload["ages"]}
    assert ages[8]["count"] == 2
    assert ages[8]["breakdown"] == {
        "male": 1,
        "female": 0,
        "non-binary": 1,
        "unspecified": 0,
    }
    assert ages[10]["count"] == 1
    assert ages[10]["breakdown"] == {
        "male": 0,
        "female": 1,
        "non-binary": 0,
        "unspecified": 0,
    }


def test_requested_angels_vs_assigned_sponsors(tmp_path: Path) -> None:
    """Requested num_children and assigned sponsor counts stay distinct."""
    cfg = _prepare(tmp_path)
    children = [
        _stats_child("c1", "2026-02-01T09:00:00Z", assigned_sponsor_id=7),
        _stats_child(
            "c2",
            "2026-02-02T09:00:00Z",
            gender="Female",
            assigned_sponsor_id=7,
        ),
    ]
    families = [family_row(1, assigned_sponsor_id=7)]
    sponsors = [sponsor_row(7, num_children=5, assigned_angel_ids="1A,1B")]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    table = stats_module._location_table(
        enriched, family, sponsor, locations, ["male", "female"]
    )
    hancock = next(row for row in table if row["label"] == "Hancock")
    # "Sponsors" sums the requested num_children (5), "sponsored" counts
    # the assigned angels (2).
    assert hancock["sponsors"] == 5
    assert hancock["sponsored"] == 2


def test_split_family_counts_each_placed_child(tmp_path: Path) -> None:
    """A family split across sponsors counts its placed children, not one."""
    cfg = _prepare(tmp_path)
    children = [
        _stats_child(
            "c1",
            "2026-02-01T09:00:00Z",
            angel_id="1A",
            assigned_sponsor_id=7,
        ),
        _stats_child(
            "c2",
            "2026-02-02T09:00:00Z",
            angel_id="1B",
            assigned_sponsor_id=8,
        ),
    ]
    families = [
        family_row(1, assigned_sponsor_id=None, assigned_angel_ids="1A,1B")
    ]
    sponsors = [
        sponsor_row(7, num_children=1, assigned_angel_ids="1A"),
        sponsor_row(8, num_children=1, assigned_angel_ids="1B"),
    ]
    asyncio.run(
        _seed(cfg, children=children, families=families, sponsors=sponsors)
    )
    result = _run(cfg, {})
    plain = " ".join(Path(result.html_path).read_text().split())
    assert "2 children, 1 families, 2 sponsors with assigned angels." in plain

    finals = {
        e: asyncio.run(_rows(cfg, e)) for e in ("child", "family", "sponsor")
    }
    enriched, family, sponsor, locations = db_stats._load_enriched(
        cfg, finals, raw=False
    )
    table = stats_module._location_table(
        enriched, family, sponsor, locations, ["male", "female"]
    )
    hancock = next(row for row in table if row["label"] == "Hancock")
    assert hancock["sponsored"] == 2


# ---------------------------------------------------------------------------
# Timezone (D15).
# ---------------------------------------------------------------------------


def test_report_today_local_matches_date_today(tmp_path: Path) -> None:
    """``local`` keeps today's date.today() behavior."""
    cfg = _cfg(tmp_path)
    assert db_stats._report_today(cfg) == date.today()


def test_report_today_iana_zone(tmp_path: Path) -> None:
    """An IANA key dates the report in that zone."""
    cfg = _cfg(
        tmp_path,
        report=load_test_cfg().report.model_copy(
            update={"timezone": "America/Detroit"}
        ),
    )
    assert (
        db_stats._report_today(cfg)
        == datetime.now(ZoneInfo("America/Detroit")).date()
    )


def test_filename_and_generated_date_use_zone(tmp_path: Path) -> None:
    """The artifact stem embeds the zoned report day (D15)."""
    cfg = _prepare(
        tmp_path,
        report=load_test_cfg().report.model_copy(
            update={"timezone": "America/Detroit"}
        ),
    )
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    asyncio.run(_seed(cfg, children=children, families=families))
    result = _run(cfg, {})
    expected_stem = f"report_{db_stats._report_today(cfg).isoformat()}"
    assert result.html_path.endswith(f"{expected_stem}.html")


# ---------------------------------------------------------------------------
# Artifacts and partial state.
# ---------------------------------------------------------------------------


def test_artifacts_registered_complete(tmp_path: Path) -> None:
    """A complete run registers HTML and PDF artifacts (§9.6)."""
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    asyncio.run(_seed(cfg, children=children, families=families))
    _run(cfg, {})
    artifacts = asyncio.run(_artifacts(cfg))
    kinds = [artifact["kind"] for artifact in artifacts]
    assert kinds == ["stats_report", "stats_report"]
    metas = [artifact["meta"] for artifact in artifacts]
    assert metas == [
        {"complete": True, "mode": "final"},
        {"complete": True},
    ]
    assert (tmp_path / "artifacts" / "reports").is_dir()


def test_s3_mode_writes_report_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S3 mode uploads both reports under the reports/ prefix."""
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    asyncio.run(_seed(cfg, children=children, families=families))
    monkeypatch.setenv("CCAT_S3_BUCKET", "ccat2026")
    monkeypatch.setenv("CCAT_S3_PREFIX", "dev")
    monkeypatch.setattr(
        storage,
        "_client",
        LocalS3Client(local_storage_dir=tmp_path / "bucket"),
    )

    result = _run(cfg, {})

    stem = f"report_{db_stats._report_today(cfg).isoformat()}"
    artifacts = asyncio.run(_artifacts(cfg))
    assert [artifact["path"] for artifact in artifacts] == [
        f"reports/{stem}.html",
        f"reports/{stem}.pdf",
    ]
    root = storage.artifact_root()
    assert (root / f"reports/{stem}.html").is_file()
    assert (root / f"reports/{stem}.pdf").is_file()
    assert result.html_path == f"s3://ccat2026/dev/reports/{stem}.html"
    assert not (tmp_path / "artifacts").exists()


async def _artifacts(cfg: Config) -> list[dict[str, Any]]:
    """List artifact rows through a throwaway repository."""
    uow = UnitOfWork(create_async_engine(cfg.storage.database_url))
    try:
        async with uow.store(cfg, "system") as repo:
            return await repo.artifact_rows()
    finally:
        await uow.engine.dispose()


def test_pdf_failure_keeps_html_partial_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PDF failure keeps the HTML as an explicit partial artifact."""
    cfg = _prepare(tmp_path)
    children = [_stats_child("c1", "2026-02-01T09:00:00Z")]
    families = [family_row(1)]
    asyncio.run(_seed(cfg, children=children, families=families))

    def broken_pdf(html: str, pdf_path: Any) -> None:
        raise StatsError("boom")

    monkeypatch.setattr(stats_module, "_render_pdf", broken_pdf)
    result = _run(cfg, {})
    assert result.html_written is True
    assert result.pdf_written is False
    assert result.pdf_path is None
    assert Path(result.html_path).is_file()
    artifacts = asyncio.run(_artifacts(cfg))
    assert len(artifacts) == 1
    assert artifacts[0]["meta"] == {
        "complete": False,
        "mode": "final",
    }
