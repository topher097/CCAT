"""Gift-tracking API tests: list/detail/save, call log, RBAC, overview.

The page is readable by every authenticated role and writable by
``coordinator``/``admin`` only.  The fixtures reuse the seeded app and
helpers from ``test_api``.
"""

from collections.abc import AsyncIterator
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
    sponsor_row,
)

from ccat.api import create_app
from ccat.db.engine import (
    create_async_engine,
    create_sync_engine,
    run_migrations,
)
from ccat.db.seed import seed_bootstrap
from ccat.db.uow import UnitOfWork

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/seasons/2026/gift-tracking"


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[Any]:
    """One migrated, seeded app instance (dev auth mode).

    Args:
        tmp_path: Per-test temporary directory.

    Yields:
        The FastAPI app.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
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


async def _seed_tracked(app: Any) -> None:
    """Seed one family with two matched children and a sponsor."""
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    try:
        async with UnitOfWork(engine).store(cfg, "migration") as repo:
            await _seed(
                repo,
                children=[
                    child_row(
                        "c1",
                        angel_id="A1",
                        assigned_sponsor_id=1,
                        age_at_xmas=8,
                    ),
                    child_row(
                        "c2",
                        first_name="Lee",
                        angel_id="A2",
                        assigned_sponsor_id=1,
                        age_at_xmas=6,
                    ),
                ],
                families=[family_row(1)],
                sponsors=[sponsor_row(1)],
            )
    finally:
        await engine.dispose()


async def _make_user(app: Any, username: str, roles: list[str]) -> Client:
    """Create one account through the admin API and log it in."""
    admin = await _logged_in(app, "cmendres")
    response = await admin.client.post(
        "/api/v1/users",
        json={"username": username, "roles": roles},
        headers=admin.headers(),
    )
    assert response.status_code == 201, response.text
    await admin.close()
    return await _logged_in(app, username)


def _headers(client: Client, version: int | None = None) -> dict[str, str]:
    """Build the CSRF headers plus an optional If-Match."""
    headers = client.headers()
    if version is not None:
        headers["If-Match"] = str(version)
    return headers


def _child_version(body: dict[str, Any], zite_record_id: str) -> int:
    """Return one child's row version from a detail payload."""
    return next(
        child["row_version"]
        for child in body["children"]
        if child["zite_record_id"] == zite_record_id
    )


async def _seed_filter_pair(app: Any) -> None:
    """Seed two families: one sponsored and picked up, one neither."""
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    try:
        async with UnitOfWork(engine).store(cfg, "migration") as repo:
            await _seed(
                repo,
                children=[
                    child_row("c1", angel_id="A1", assigned_sponsor_id=1),
                    child_row("c2", first_name="Lee", family_id=2),
                ],
                families=[
                    family_row(1, gift_pickup_location="Hancock"),
                    family_row(
                        2,
                        last_name="Zephyr",
                        gift_pickup_location="Calumet",
                    ),
                ],
                sponsors=[sponsor_row(1)],
            )
    finally:
        await engine.dispose()


async def test_list_and_detail_are_readable_by_every_role(app: Any) -> None:
    """read_only and auditor can read the list and one family."""
    await _seed_tracked(app)
    viewer = await _make_user(app, "gift_viewer", ["read_only"])
    auditor = await _make_user(app, "gift_auditor", ["auditor"])
    try:
        listing = await viewer.client.get(BASE)
        assert listing.status_code == 200, listing.text
        payload = listing.json()
        assert payload["total"] == 1
        row = payload["items"][0]
        assert row["family_id"] == 1
        assert row["num_children"] == 2
        assert row["sponsor_ids"] == [1]
        assert row["assigned_angel_ids"] == ["A1", "A2"]
        assert row["row_version"] == 0

        detail = await auditor.client.get(f"{BASE}/1")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["family"]["family_id"] == 1
        assert len(body["children"]) == 2
        child = body["children"][0]
        assert child["zite_record_id"] in {"c1", "c2"}
        assert child["assigned_sponsor_name"] == "Mary Sponsor"
        assert child["age_at_xmas"] is not None
    finally:
        await viewer.close()
        await auditor.close()


async def test_only_coordinator_and_admin_can_save(app: Any) -> None:
    """read_only and auditor get 403; coordinator saves."""
    await _seed_tracked(app)
    viewer = await _make_user(app, "gift_ro", ["read_only"])
    auditor = await _make_user(app, "gift_au", ["auditor"])
    coordinator = await _logged_in(app, "lmboswell")
    try:
        for client in (viewer, auditor):
            response = await client.client.patch(
                f"{BASE}/1",
                json={"id_confirmation": True},
                headers=_headers(client, 0),
            )
            assert response.status_code == 403, response.text

        response = await coordinator.client.patch(
            f"{BASE}/1",
            json={"id_confirmation": True},
            headers=_headers(coordinator, 0),
        )
        assert response.status_code == 200, response.text
        assert response.json()["family"]["id_confirmation"] is True
        assert response.json()["family"]["row_version"] == 1
    finally:
        await viewer.close()
        await auditor.close()
        await coordinator.close()


async def test_save_children_calls_and_stale_version(app: Any) -> None:
    """A full save writes child timestamps and appends calls atomically."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "id_confirmation": True,
                "pickup_date": "2026-12-18",
                "pickup_time": "14:30",
                "children": [
                    {
                        "zite_record_id": "c1",
                        "dropped_off_date": "2026-12-10",
                        "dropped_off_time": None,
                        "ready_date": "2026-12-12",
                        "ready_time": "09:00",
                    }
                ],
                "new_calls": [
                    {
                        "contact": "primary",
                        "date": "2026-12-05",
                        "time": "18:15",
                    }
                ],
            },
            headers=_headers(admin, 0),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["family"]["pickup_date"] == "2026-12-18"
        assert body["family"]["pickup_time"] == "14:30"
        assert body["family"]["id_confirmation"] is True
        assert body["family"]["row_version"] == 1
        assert len(body["family"]["calls"]) == 1
        assert body["family"]["calls"][0]["contact"] == "primary"
        first = next(
            child
            for child in body["children"]
            if child["zite_record_id"] == "c1"
        )
        assert first["dropped_off_date"] == "2026-12-10"
        assert first["ready_date"] == "2026-12-12"

        # Append a second call, and update the first child's ready time.
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "new_calls": [
                    {
                        "contact": "secondary",
                        "date": "2026-12-06",
                        "time": None,
                    }
                ]
            },
            headers=_headers(admin, 1),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["family"]["calls"]) == 2
        assert body["family"]["row_version"] == 2

        # A stale save is refused and does not mutate the row.
        response = await admin.client.patch(
            f"{BASE}/1",
            json={"id_confirmation": False},
            headers=_headers(admin, 1),
        )
        assert response.status_code == 412, response.text
        detail = await admin.client.get(f"{BASE}/1")
        assert detail.json()["family"]["id_confirmation"] is True

        # A missing If-Match is refused too.
        response = await admin.client.patch(
            f"{BASE}/1",
            json={"id_confirmation": False},
            headers=admin.headers(),
        )
        assert response.status_code == 412, response.text
    finally:
        await admin.close()


async def test_validation_errors(app: Any) -> None:
    """Bad dates, time without date, and foreign children are 422."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        cases = [
            {"pickup_date": "12/18/2026"},
            {"pickup_time": "10:00"},
            {"new_calls": [{"contact": "primary", "date": "nope"}]},
            {
                "new_calls": [
                    {
                        "contact": "primary",
                        "date": "2026-12-01",
                        "time": "25:00",
                    }
                ]
            },
            {"children": [{"zite_record_id": "not-a-child"}]},
        ]
        for payload in cases:
            response = await admin.client.patch(
                f"{BASE}/1", json=payload, headers=_headers(admin, 0)
            )
            assert response.status_code == 422, (payload, response.text)
    finally:
        await admin.close()


async def test_overview_counts(app: Any) -> None:
    """The overview carries the three-state gift-tracking counters."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "pickup_date": "2026-12-18",
                "children": [
                    {
                        "zite_record_id": "c1",
                        "dropped_off_date": "2026-12-10",
                        "ready_date": "2026-12-12",
                    }
                ],
            },
            headers=_headers(admin, 0),
        )
        assert response.status_code == 200, response.text

        overview = await admin.client.get("/api/v1/seasons/2026/overview")
        assert overview.status_code == 200, overview.text
        counts = overview.json()["gift_tracking"]
        assert counts["children_total"] == 2
        assert counts["children_dropped_off"] == 1
        assert counts["children_ready"] == 1
        assert counts["children_picked_up"] == 2
        assert counts["families_total"] == 1
        assert counts["families_picked_up"] == 1
    finally:
        await admin.close()


async def test_overview_children_exclude_ignored_families(app: Any) -> None:
    """Children of an ignored family are outside the overview population."""
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    try:
        async with UnitOfWork(engine).store(cfg, "migration") as repo:
            await _seed(
                repo,
                children=[child_row("c1"), child_row("c2", family_id=2)],
                families=[family_row(1), family_row(2, ignore=True)],
            )
    finally:
        await engine.dispose()
    admin = await _logged_in(app, "cmendres")
    try:
        overview = await admin.client.get("/api/v1/seasons/2026/overview")
        assert overview.status_code == 200, overview.text
        counts = overview.json()["gift_tracking"]
        assert counts["children_total"] == 1
        assert counts["families_total"] == 1
    finally:
        await admin.close()


async def test_detail_unknown_family_is_404(app: Any) -> None:
    """A family outside the final families is 404."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.get(f"{BASE}/999")
        assert response.status_code == 404, response.text
    finally:
        await admin.close()


async def test_save_without_csrf_is_403(app: Any) -> None:
    """A valid save without the CSRF header is refused."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        headers = admin.headers(csrf=False)
        headers["If-Match"] = "0"
        response = await admin.client.patch(
            f"{BASE}/1",
            json={"id_confirmation": True},
            headers=headers,
        )
        assert response.status_code == 403, response.text
    finally:
        await admin.close()


async def test_list_filters(app: Any) -> None:
    """Pickup, drop-off, sponsorship, and fuzzy search select the right ids."""
    await _seed_filter_pair(app)
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "pickup_date": "2026-12-18",
                "children": [
                    {
                        "zite_record_id": "c1",
                        "dropped_off_date": "2026-12-10",
                    }
                ],
            },
            headers=_headers(admin, 0),
        )
        assert response.status_code == 200, response.text
        cases: list[tuple[dict[str, str], list[int]]] = [
            ({"pickup": "done"}, [1]),
            ({"pickup": "pending"}, [2]),
            ({"drop_off": "done"}, [1]),
            ({"drop_off": "pending"}, [2]),
            ({"sponsored": "yes"}, [1]),
            ({"sponsored": "no"}, [2]),
            ({"location": "hancock"}, [1]),
            ({"location": "calumet"}, [2]),
            ({"location": "Hancock"}, [1]),
            ({"location": "any"}, [1, 2]),
            ({"q": "zephir"}, [2]),
        ]
        for params, expected in cases:
            listing = await admin.client.get(
                BASE, params={**params, "order": "asc"}
            )
            assert listing.status_code == 200, (params, listing.text)
            ids = [row["family_id"] for row in listing.json()["items"]]
            assert ids == expected, params
    finally:
        await admin.close()


async def test_ignored_child_cannot_be_saved(app: Any) -> None:
    """An ignored child is not a live child for saves."""
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    try:
        async with UnitOfWork(engine).store(cfg, "migration") as repo:
            await _seed(
                repo,
                children=[child_row("c1"), child_row("c2", ignore=True)],
                families=[family_row(1)],
            )
    finally:
        await engine.dispose()
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "children": [
                    {"zite_record_id": "c2", "ready_date": "2026-12-12"}
                ]
            },
            headers=_headers(admin, 0),
        )
        assert response.status_code == 422, response.text
    finally:
        await admin.close()


async def test_unchanged_child_keeps_row_version(app: Any) -> None:
    """Re-saving identical child values does not bump the child version."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    payload = {
        "children": [
            {
                "zite_record_id": "c1",
                "dropped_off_date": "2026-12-10",
                "ready_date": "2026-12-12",
            }
        ]
    }
    try:
        response = await admin.client.patch(
            f"{BASE}/1", json=payload, headers=_headers(admin, 0)
        )
        assert response.status_code == 200, response.text
        before = await admin.client.get(f"{BASE}/1")
        version = _child_version(before.json(), "c1")
        assert version == 1

        response = await admin.client.patch(
            f"{BASE}/1", json=payload, headers=_headers(admin, 1)
        )
        assert response.status_code == 200, response.text
        assert response.json()["family"]["row_version"] == 2
        after = await admin.client.get(f"{BASE}/1")
        assert _child_version(after.json(), "c1") == version
    finally:
        await admin.close()


async def test_list_sorting(app: Any) -> None:
    """Sorts by column in both directions; bad sort/order is 422."""
    await _seed_filter_pair(app)
    admin = await _logged_in(app, "cmendres")
    try:
        cases: list[tuple[dict[str, str], list[int]]] = [
            ({"sort": "family_id", "order": "desc"}, [2, 1]),
            ({"sort": "family_id", "order": "asc"}, [1, 2]),
            ({"sort": "primary_last_name", "order": "asc"}, [1, 2]),
            ({"sort": "primary_last_name", "order": "desc"}, [2, 1]),
        ]
        for params, expected in cases:
            listing = await admin.client.get(BASE, params=params)
            assert listing.status_code == 200, (params, listing.text)
            ids = [row["family_id"] for row in listing.json()["items"]]
            assert ids == expected, params
        for params in ({"sort": "invalid"}, {"order": "sideways"}):
            listing = await admin.client.get(BASE, params=params)
            assert listing.status_code == 422, (params, listing.text)
    finally:
        await admin.close()


async def test_assigned_angel_drop_off_status(app: Any) -> None:
    """Each assigned angel carries its own drop-off state."""
    await _seed_tracked(app)
    admin = await _logged_in(app, "cmendres")
    try:
        response = await admin.client.patch(
            f"{BASE}/1",
            json={
                "children": [
                    {"zite_record_id": "c1", "dropped_off_date": "2026-12-10"}
                ]
            },
            headers=_headers(admin, 0),
        )
        assert response.status_code == 200, response.text
        listing = await admin.client.get(BASE)
        assert listing.status_code == 200, listing.text
        angels = listing.json()["items"][0]["assigned_angels"]
        assert angels == [
            {"angel_id": "A1", "dropped_off": True},
            {"angel_id": "A2", "dropped_off": False},
        ]
    finally:
        await admin.close()
