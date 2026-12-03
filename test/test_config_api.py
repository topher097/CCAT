"""Admin configuration API tests (``/api/v1/config``).

Database-backed per test: a fresh SQLite database is migrated with the
season config as its seed, so the ``settings`` row and the in-memory
configuration agree.  ``httpx`` AsyncClient over ASGITransport via the
:class:`Client` helper in :mod:`test_api`.

The run-settings tests at the bottom exercise the same settings row
through ``/api/v1/runs/*/settings``.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from test_api import Client

from ccat.api import create_app
from ccat.config import Config, load_config
from ccat.db.engine import create_sync_engine, run_migrations, sync_url_from
from ccat.db.seed import seed_bootstrap
from ccat.services.settings import read_settings

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "ccat_2026.json"


@dataclass
class DbSetup:
    """One migrated app and the settings database it reads."""

    app: Any
    cfg: Config
    url: str


def _config_tree(tmp_path: Path) -> dict[str, Any]:
    """Copy the real season config and redirect every path into tmp_path.

    Args:
        tmp_path: Per-test temporary directory.

    Returns:
        The editable raw configuration mapping.
    """
    data: dict[str, Any] = json.loads(CONFIG_PATH.read_text())
    data["storage"] = {
        "mode": "db",
        "database_url": f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
        "artifact_root": str(tmp_path / "artifacts"),
    }
    data["excel_file"] = str(tmp_path / "wb.xlsx")
    data["log_file"] = str(tmp_path / "ccat.log")
    data["match_report_csv"] = str(tmp_path / "report.csv")
    # The suite logs in with the dev accounts; the deployment config may
    # select another auth mode.
    data.setdefault("api", {})["auth_mode"] = "dev"
    return data


@pytest.fixture
async def db_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[DbSetup]:
    """One migrated app whose settings row was seeded from a test file.

    The seed file is only used by the migration; once it has been read,
    ``CCAT_CONFIG`` is unset so the app and its config routes run in
    database mode (``path`` is null in the GET envelope).

    Args:
        tmp_path: Per-test temporary directory.
        monkeypatch: Environment isolation.

    Yields:
        The app, its validated config, and its database URL.
    """
    data = _config_tree(tmp_path)
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(json.dumps(data, indent=2))
    url = data["storage"]["database_url"]
    monkeypatch.setenv("CCAT_CONFIG", str(seed_file))
    monkeypatch.setenv("CCAT_DATABASE_URL", url)
    monkeypatch.delenv("CCAT_SETTINGS_FROM", raising=False)
    run_migrations(url)
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    cfg = load_config()
    seed_bootstrap(create_sync_engine(sync_url_from(url)))
    application = create_app(cfg)
    try:
        yield DbSetup(application, cfg, url)
    finally:
        # End the aiosqlite worker thread with the test's event loop.
        await application.state.uow.engine.dispose()


async def test_get_returns_effective_tree_and_row_version(
    db_setup: DbSetup,
) -> None:
    """GET merges the row's values over the model defaults.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    try:
        response = await client.client.get("/api/v1/config")
    finally:
        await client.close()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] is None
    assert body["row_version"] == 1
    tree = body["config"]
    # the seed file's values win, returned verbatim
    assert tree["season"] == "2026"
    assert tree["xmas_date"] == "12/25/2026"
    assert tree["tables"]["sponsor"]["columns"]["email"] == {"type": "email"}
    # settings the seed omits are filled in from the defaults
    assert tree["api"]["port"] == 8650
    assert tree["storage"]["mode"] == "db"
    assert tree["worker"]["max_attempts"] == 3
    assert tree["report"]["timezone"] == "local"
    assert tree["email_check"]["workers"] == 4
    assert tree["screening"]["sibling_dob_max_gap_days"] == 274
    # the acquire-stage DOB check is gone; screening owns it
    assert "acquire" not in tree


async def test_get_path_tracks_settings_mode(
    db_setup: DbSetup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The envelope carries the seed path in file mode, null in db mode.

    Args:
        db_setup: The migrated, seeded app fixture.
        tmp_path: Per-test temporary directory.
        monkeypatch: Environment isolation.
    """
    file_mode_path = tmp_path / "file-mode.json"
    file_mode_path.write_text(json.dumps(_config_tree(tmp_path), indent=2))
    client = Client(db_setup.app)
    try:
        # database mode: the settings row is the source of truth
        response = await client.client.get("/api/v1/config")
        assert response.status_code == 200, response.text
        assert response.json()["path"] is None

        monkeypatch.setenv("CCAT_SETTINGS_FROM", "file")
        db_setup.app.state.config_path = str(file_mode_path)
        # file mode: the file is the source of truth again
        response = await client.client.get("/api/v1/config")
        assert response.status_code == 200, response.text
        assert response.json()["path"] == str(file_mode_path)
    finally:
        await client.close()


async def test_get_forbidden_for_non_admin(db_setup: DbSetup) -> None:
    """A coordinator/auditor account cannot read the config.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.get("/api/v1/config")
    finally:
        await client.close()
    assert response.status_code == 403, response.text


async def test_put_valid_tree_persists_and_swaps(db_setup: DbSetup) -> None:
    """A valid edit is guarded-saved and swapped into the app.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("cmendres")
    try:
        current = await client.client.get("/api/v1/config")
        loaded = current.json()
        edited = loaded["config"]
        edited["report"]["filename_prefix"] = "season_report"
        response = await client.client.put(
            "/api/v1/config",
            json={"config": edited, "row_version": loaded["row_version"]},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] is None
    assert body["row_version"] == 2
    assert body["config"] == edited
    assert db_setup.app.state.cfg.report.filename_prefix == "season_report"
    snapshot = read_settings(db_setup.url)
    assert snapshot is not None
    assert snapshot.row_version == 2
    assert snapshot.updated_by == "cmendres"
    assert snapshot.value["report"]["filename_prefix"] == "season_report"


async def test_put_stale_version_returns_stored_tree(
    db_setup: DbSetup,
) -> None:
    """A stale save is 409 with the current tree and version.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("cmendres")
    try:
        loaded = (await client.client.get("/api/v1/config")).json()
        first = json.loads(json.dumps(loaded["config"]))
        first["report"]["filename_prefix"] = "first"
        saved = await client.client.put(
            "/api/v1/config",
            json={"config": first, "row_version": loaded["row_version"]},
            headers=client.headers(),
        )
        assert saved.status_code == 200, saved.text
        second = json.loads(json.dumps(first))
        second["report"]["filename_prefix"] = "second"
        response = await client.client.put(
            "/api/v1/config",
            json={"config": second, "row_version": loaded["row_version"]},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail == {
        "code": "settings_stale",
        "message": "settings changed on the server since you loaded them",
        "config": first,
        "row_version": 2,
        "errors": [],
    }
    # the losing save never swaps the running config
    assert db_setup.app.state.cfg.report.filename_prefix == "first"
    snapshot = read_settings(db_setup.url)
    assert snapshot is not None
    assert snapshot.value["report"]["filename_prefix"] == "first"


async def test_put_invalid_tree_is_422_and_leaves_row(
    db_setup: DbSetup,
) -> None:
    """A contract violation is 422 and never touches the row.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    before = read_settings(db_setup.url)
    assert before is not None
    client = Client(db_setup.app)
    await client.login("cmendres")
    try:
        loaded = (await client.client.get("/api/v1/config")).json()
        invalid = loaded["config"]
        invalid["api"] = {"port": 99999}
        response = await client.client.put(
            "/api/v1/config",
            json={"config": invalid, "row_version": loaded["row_version"]},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_config"
    assert detail["errors"]
    assert all({"path", "message"} <= set(entry) for entry in detail["errors"])
    assert any(entry["path"] == "api.port" for entry in detail["errors"])
    after = read_settings(db_setup.url)
    assert after is not None
    assert after.row_version == before.row_version
    assert after.value == before.value


async def test_put_without_csrf_header_is_403(db_setup: DbSetup) -> None:
    """A real session without the CSRF header is refused.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("cmendres")
    try:
        loaded = (await client.client.get("/api/v1/config")).json()
        response = await client.client.put(
            "/api/v1/config",
            json={
                "config": loaded["config"],
                "row_version": loaded["row_version"],
            },
            headers={},
        )
    finally:
        await client.close()
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "csrf"


async def test_run_settings_get_is_seeded_for_coordinators(
    db_setup: DbSetup,
) -> None:
    """GET returns the effective flags, weights, and editable flag.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        match = await client.client.get("/api/v1/runs/match/settings")
        generate = await client.client.get("/api/v1/runs/generate/settings")
    finally:
        await client.close()
    assert match.status_code == 200, match.text
    body = match.json()
    assert body["command"] == "match"
    assert body["run"] == {"test": False, "skip_match": False}
    assert body["weights"] == {
        "location_weight": 1000,
        "age_weight": 100,
        "gender_weight": 1,
    }
    # Null in database mode (and thus omitted by exclude_none).
    assert body.get("config_path") is None
    assert body["editable"] is True
    assert "weights" not in generate.json()


async def test_run_settings_patch_persists_only_the_section(
    db_setup: DbSetup,
) -> None:
    """A coordinator's PATCH writes the flags to the settings row.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.patch(
            "/api/v1/runs/generate/settings",
            json={"test": True, "overwrite": True, "max_workers": 2},
            headers=client.headers(),
        )
        again = await client.client.get("/api/v1/runs/generate/settings")
    finally:
        await client.close()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["saved"] is True
    assert body["run"] == {
        "test": True,
        "overwrite": True,
        "max_workers": 2,
    }
    # A second GET reads the persisted row, not just the in-memory swap.
    assert again.json()["run"] == {
        "test": True,
        "overwrite": True,
        "max_workers": 2,
    }
    snapshot = read_settings(db_setup.url)
    assert snapshot is not None
    assert snapshot.row_version == 2
    assert snapshot.updated_by == "lmboswell"
    assert snapshot.value["generate"]["run"] == {
        "test": True,
        "overwrite": True,
        "max_workers": 2,
    }
    assert snapshot.value["matchmaking"]["run"] == {
        "test": False,
        "skip_match": False,
    }
    assert db_setup.app.state.cfg.generate.run.max_workers == 2


async def test_run_settings_patch_stale_version_returns_409(
    db_setup: DbSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save against an outdated row version is 409 with the stored tree.

    Args:
        db_setup: The migrated, seeded app fixture.
        monkeypatch: Simulates the concurrent save that bumped the row.
    """
    monkeypatch.setattr(
        "ccat.api.routes.config.read_settings_version", lambda _url: 0
    )
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.patch(
            "/api/v1/runs/match/settings",
            json={"test": True, "skip_match": False},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "settings_stale"
    assert detail["row_version"] == 1
    assert detail["errors"] == []
    assert detail["config"]["matchmaking"]["run"] == {
        "test": False,
        "skip_match": False,
    }
    snapshot = read_settings(db_setup.url)
    assert snapshot is not None
    assert snapshot.row_version == 1


async def test_screen_run_settings_get_returns_the_ai_flag(
    db_setup: DbSetup,
) -> None:
    """GET returns the global AI screening flag and the editable flag.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.get("/api/v1/runs/screen/settings")
    finally:
        await client.close()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"] == "screen"
    assert body["run"] == {"overwrite_new": False}
    assert body["editable"] is True


async def test_screen_run_settings_patch_writes_only_the_flag(
    db_setup: DbSetup,
) -> None:
    """A coordinator's PATCH writes the flag and keeps the rest of the section.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.patch(
            "/api/v1/runs/screen/settings",
            json={"overwrite_new": True},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["saved"] is True
    assert body["run"] == {"overwrite_new": True}
    snapshot = read_settings(db_setup.url)
    assert snapshot is not None
    assert snapshot.value["ai_screening"]["overwrite_new"] is True
    # The rest of the section survives the write.
    assert (
        snapshot.value["ai_screening"]["model"]
        == db_setup.cfg.ai_screening.model
    )
    assert (
        snapshot.value["ai_screening"]["system_prompt"]
        == db_setup.cfg.ai_screening.system_prompt
    )
    assert db_setup.app.state.cfg.ai_screening.overwrite_new is True


async def test_screen_run_settings_patch_rejects_extra_keys(
    db_setup: DbSetup,
) -> None:
    """A key outside the flag is 422 and the row stays untouched.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    before = read_settings(db_setup.url)
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.patch(
            "/api/v1/runs/screen/settings",
            json={"overwrite_new": True, "model": "other/model"},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_input"
    assert read_settings(db_setup.url) == before


async def test_run_settings_patch_rejects_extra_keys_and_bad_trees(
    db_setup: DbSetup,
) -> None:
    """A key outside the flags is 422, and so is an impossible tree.

    Args:
        db_setup: The migrated, seeded app fixture.
    """
    before = read_settings(db_setup.url)
    client = Client(db_setup.app)
    await client.login("lmboswell")
    try:
        extra = await client.client.patch(
            "/api/v1/runs/match/settings",
            json={"test": False, "location_weight": 5},
            headers=client.headers(),
        )
        impossible = await client.client.patch(
            "/api/v1/runs/match/settings",
            json={"test": True, "skip_match": True},
            headers=client.headers(),
        )
    finally:
        await client.close()
    assert extra.status_code == 422, extra.text
    assert extra.json()["detail"]["code"] == "invalid_input"
    assert impossible.status_code == 422, impossible.text
    assert impossible.json()["detail"]["code"] == "invalid_config"
    assert read_settings(db_setup.url) == before
