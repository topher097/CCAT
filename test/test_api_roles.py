"""Role-permission overview API tests (``/api/v1/roles/permissions``)."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from test_api import _cfg, _logged_in

from ccat.api import create_app
from ccat.api.auth import FEATURE_ROLES, ROLES
from ccat.db.engine import create_sync_engine, run_migrations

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


async def test_admin_reads_role_permission_overview(app: Any) -> None:
    """The admin overview lists every role and its granted features."""
    client = await _logged_in(app, "cmendres")
    try:
        response = await client.client.get("/api/v1/roles/permissions")
    finally:
        await client.close()
    assert response.status_code == 200
    entries = {entry["role"]: entry["features"] for entry in response.json()}
    assert list(entries) == list(ROLES)
    assert "Send sponsor packet emails" in entries["admin"]
    assert "Send sponsor packet emails" not in entries["coordinator"]
    assert "View registry, seasons, and artifacts" in entries["read_only"]


async def test_role_permission_overview_is_admin_only(app: Any) -> None:
    """A non-admin (even a coordinator) gets 403."""
    client = await _logged_in(app, "lmboswell")
    try:
        response = await client.client.get("/api/v1/roles/permissions")
    finally:
        await client.close()
    assert response.status_code == 403


async def test_overview_reflects_a_role_scope_change(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding a feature to the map updates the response with no other edit."""
    monkeypatch.setitem(FEATURE_ROLES, "Audit the test matrix", ("read_only",))
    client = await _logged_in(app, "cmendres")
    try:
        response = await client.client.get("/api/v1/roles/permissions")
    finally:
        await client.close()
    entries = {entry["role"]: entry["features"] for entry in response.json()}
    assert "Audit the test matrix" in entries["read_only"]
    assert "Audit the test matrix" not in entries["auditor"]


async def test_feature_map_matches_route_guards(app: Any) -> None:
    """The feature map covers route scopes exactly, in both directions.

    A route whose ``require_roles()`` scope has no map entry (new or
    re-scoped feature) fails, and a map entry no route requires (stale
    label) fails too.
    """
    route_sets = _required_role_sets(app)
    map_sets = {frozenset(roles) for roles in FEATURE_ROLES.values()}
    assert route_sets == map_sets


def _required_role_sets(app: Any) -> set[frozenset[str]]:
    """Collect every distinct ``require_roles()`` scope in the app.

    Args:
        app: The FastAPI app to inspect.

    Returns:
        One frozenset of roles per distinct guard scope.
    """

    def walk(dep: Any, found: set[frozenset[str]]) -> None:
        """Depth-first walk one FastAPI dependency tree.

        Args:
            dep: The dependant node.
            found: Accumulator for guard scopes.
        """
        roles = getattr(dep.call, "_required_roles", None)
        if roles:
            found.add(frozenset(roles))
        for child in dep.dependencies:
            walk(child, found)

    found: set[frozenset[str]] = set()
    for route in _iter_routes(app.routes):
        walk(route.dependant, found)
    return found


def _iter_routes(routes: list[Any]) -> Iterator[Any]:
    """Yield every API route, descending into lazily included routers.

    Args:
        routes: A router's route list (FastAPI may wrap included routers).

    Yields:
        Each ``APIRoute`` with a dependant tree.
    """
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _iter_routes(inner.routes)
        elif getattr(route, "dependant", None) is not None:
            yield route
