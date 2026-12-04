"""Live stats-data API tests (§9.6).

File-backed SQLite per test (tmp_path); rows seeded through the
``migrate`` commits; the JSON payload is compared against the same
helpers the rendered report uses.
"""

from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from test_api import (
    Client,
    _cfg,
    _logged_in,
    _seed,
    child_row,
    family_row,
    raw_child,
    raw_family,
    raw_sponsor,
    sponsor_row,
)

from ccat.api import create_app
from ccat.db.engine import (
    create_async_engine,
    create_sync_engine,
    run_migrations,
)
from ccat.db.uow import UnitOfWork

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[Any]:
    """One migrated, bootstrap-seeded app instance (dev auth mode).

    Args:
        tmp_path: Per-test temporary directory.

    Yields:
        The FastAPI app.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
    from ccat.db.seed import seed_bootstrap

    seed_bootstrap(
        create_sync_engine(
            cfg.storage.database_url.replace("sqlite+aiosqlite", "sqlite")
        )
    )
    application = create_app(cfg)
    try:
        yield application
    finally:
        await application.state.uow.engine.dispose()


@pytest.fixture
async def auditor(app: Any) -> AsyncIterator[Client]:
    """Provide a client logged in as lmboswell (coordinator + auditor).

    Args:
        app: The seeded app.

    Yields:
        The authenticated test client.
    """
    client = await _logged_in(app)
    yield client
    await client.close()


async def _seed_app(app: Any, **stores: Any) -> None:
    """Seed final stores through the migrate owner.

    Args:
        app: The FastAPI app owning the database.
        stores: ``children``/``families``/``sponsors`` row lists.
    """
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    try:
        async with UnitOfWork(engine).store(cfg, "migration") as repo:
            await _seed(repo, **stores)
    finally:
        await engine.dispose()


async def test_stats_data_matches_report(app: Any, auditor: Client) -> None:
    """The payload carries the report's daily, gender, age and table data."""
    await _seed_app(
        app,
        children=[
            child_row(
                "c1",
                status="audited",
                created="2026-02-01T09:00:00Z",
                gender="Male",
                age_at_xmas=8,
                assigned_sponsor_id=7,
            ),
            child_row(
                "c2",
                status="audited",
                family_id=2,
                created="2026-02-03T09:00:00Z",
                gender="Female",
                age_at_xmas=10,
                assigned_sponsor_id=7,
            ),
            child_row(
                "c3",
                status="audited",
                created="2026-02-03T09:00:00Z",
                gender="Male",
                age_at_xmas=8,
            ),
        ],
        families=[
            family_row(
                1, status="audited", gift_pickup_location="TSA (Hancock)"
            ),
            family_row(
                2, status="audited", gift_pickup_location="CCAM (Calumet)"
            ),
        ],
        sponsors=[
            sponsor_row(
                7,
                status="audited",
                num_children=2,
                dropoff_location="Hancock",
            ),
            sponsor_row(
                8,
                status="audited",
                num_children=3,
                dropoff_location="Calumet",
            ),
        ],
    )
    response = await auditor.client.get("/api/v1/seasons/2026/stats-data")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["available"] is True
    assert data["reason"] is None
    assert data["season"] == "2026"
    assert data["mode"] == "final"
    assert data["generated"] == date.today().isoformat()
    assert data["children"] == 3
    assert data["families"] == 2
    assert data["sponsors"] == 1
    assert data["genders"] == [
        {
            "label": "Males",
            "key": "male",
            "count": 2,
            "breakdown": {"Calumet": 0, "Hancock": 2},
        },
        {
            "label": "Females",
            "key": "female",
            "count": 1,
            "breakdown": {"Calumet": 1, "Hancock": 0},
        },
    ]
    assert data["ages"] == [
        {
            "age": 8,
            "count": 2,
            "breakdown": {
                "male": 2,
                "female": 0,
                "non-binary": 0,
                "unspecified": 0,
            },
        },
        {
            "age": 10,
            "count": 1,
            "breakdown": {
                "male": 0,
                "female": 1,
                "non-binary": 0,
                "unspecified": 0,
            },
        },
    ]
    sponsor_daily = data["sponsor_daily"]
    assert sponsor_daily["days"][0] == "2026-01-01"
    assert sponsor_daily["days"][-1] == data["generated"]
    sponsor_series = {
        entry["label"]: dict(
            zip(sponsor_daily["days"], entry["counts"], strict=True)
        )
        for entry in sponsor_daily["series"]
    }
    assert list(sponsor_series) == [
        "Hancock",
        "Calumet",
        "Walmart",
        "Any Location",
    ]
    assert sponsor_series["Hancock"]["2026-01-01"] == 2
    assert sponsor_series["Calumet"]["2026-01-01"] == 3
    assert sponsor_series["Walmart"]["2026-01-01"] == 0
    assert sponsor_series["Any Location"]["2026-01-01"] == 0
    days = data["daily"]["days"]
    assert days[0] == "2026-02-01"
    assert days[-1] == data["generated"]
    series = {
        entry["label"]: dict(zip(days, entry["counts"], strict=True))
        for entry in data["daily"]["series"]
    }
    assert series["Hancock"]["2026-02-01"] == 1
    assert series["Hancock"]["2026-02-02"] == 0
    assert series["Hancock"]["2026-02-03"] == 1
    assert series["Calumet"]["2026-02-03"] == 1
    rows = {row["label"]: row for row in data["table"]}
    assert data["table"][-1]["label"] == "All locations"
    assert rows["Hancock"] == {
        "label": "Hancock",
        "genders": {"male": 2, "female": 0},
        "children": 2,
        "families": 1,
        "sponsors": 2,
        "sponsored": 1,
    }
    assert rows["Calumet"] == {
        "label": "Calumet",
        "genders": {"male": 0, "female": 1},
        "children": 1,
        "families": 1,
        "sponsors": 3,
        "sponsored": 1,
    }
    assert rows["All locations"] == {
        "label": "All locations",
        "genders": {"male": 2, "female": 1},
        "children": 3,
        "families": 2,
        "sponsors": 5,
        "sponsored": 2,
    }


async def test_stats_data_population_filters(app: Any, auditor: Client) -> None:
    """Valid keeps non-ignored, audit keeps audited, all keeps everything."""
    await _seed_app(
        app,
        children=[
            child_row(
                "c1",
                status="audited",
                created="2026-02-01T09:00:00Z",
                age_at_xmas=8,
            ),
            child_row("c2", created="2026-02-02T09:00:00Z", age_at_xmas=8),
            child_row(
                "c3",
                ignore=True,
                created="2026-02-02T09:00:00Z",
                age_at_xmas=8,
            ),
        ],
        families=[family_row(1, status="audited")],
        sponsors=[],
    )
    for population, expected in (("valid", 2), ("audit", 1), ("all", 3)):
        response = await auditor.client.get(
            f"/api/v1/seasons/2026/stats-data?population={population}"
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["children"] == expected, (population, data)
        assert data["ages"] == [
            {
                "age": 8,
                "count": expected,
                "breakdown": {
                    "male": expected,
                    "female": 0,
                    "non-binary": 0,
                    "unspecified": 0,
                },
            }
        ]
        assert data["table"][-1]["children"] == expected

    # The default population is "valid"; unknown values fail validation.
    response = await auditor.client.get("/api/v1/seasons/2026/stats-data")
    assert response.json()["children"] == 2
    response = await auditor.client.get(
        "/api/v1/seasons/2026/stats-data?population=nope"
    )
    assert response.status_code == 422


async def test_stats_data_raw_mode(app: Any, auditor: Client) -> None:
    """``raw=1`` prepares ephemerally: no assignments, desired angels kept."""
    await _seed_app(
        app,
        raw={
            "child": [raw_child("r1")],
            "family": [raw_family("fam@example.com")],
            "sponsor": [raw_sponsor("s1")],
        },
    )
    response = await auditor.client.get("/api/v1/seasons/2026/stats-data?raw=1")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["available"] is True
    assert data["mode"] == "raw"
    assert data["children"] == 1
    assert data["sponsors"] == 0
    totals = data["table"][-1]
    assert totals["label"] == "All locations"
    assert totals["sponsors"] == 2
    assert totals["sponsored"] == 0


async def test_stats_data_unavailable_is_200(app: Any, auditor: Client) -> None:
    """Empty sources answer 200 with ``available=False`` and the reason."""
    response = await auditor.client.get("/api/v1/seasons/2026/stats-data")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["available"] is False
    assert "final_child sheet" in data["reason"]
    assert data["season"] == "2026"
    assert data["mode"] == "final"
    assert data["generated"] == date.today().isoformat()
    assert data["children"] == 0
    assert data["families"] == 0
    assert data["sponsors"] == 0
    assert data["daily"] == {"days": [], "series": []}
    assert data["sponsor_daily"] == {"days": [], "series": []}
    assert data["genders"] == []
    assert data["ages"] == []
    assert data["table"] == []


async def test_stats_data_anonymous_401(app: Any) -> None:
    """Anonymous requests are refused outside dev auth mode."""
    cfg = app.state.cfg
    application = create_app(
        cfg.model_copy(
            update={
                "api": cfg.api.model_copy(update={"auth_mode": "oidc"}),
            }
        )
    )
    client = Client(application)
    try:
        response = await client.client.get("/api/v1/seasons/2026/stats-data")
        assert response.status_code == 401, response.text
    finally:
        await client.close()
        await application.state.uow.engine.dispose()
