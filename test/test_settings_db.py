"""Settings-in-database: revision, repository, service, and config modes."""

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ccat.config import (
    ConfigError,
    effective_config,
    load_config,
    save_config,
)
from ccat.db.engine import (
    ALEMBIC_DIR,
    create_sync_engine,
    run_migrations,
    sync_url_from,
)
from ccat.db.models import Setting, SettingHistory, User
from ccat.db.settings import SettingsRepository, StaleSettingsError
from ccat.services.settings import read_settings, read_settings_version

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "ccat_2026.json"


@pytest.fixture
def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Migrate a fresh SQLite database and select it for settings reads."""
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    monkeypatch.delenv("CCAT_SETTINGS_FROM", raising=False)
    url = f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}"
    monkeypatch.setenv("CCAT_DATABASE_URL", url)
    run_migrations(url)
    return url


def _engine(url: str) -> Engine:
    return create_sync_engine(sync_url_from(url))


def _table_names(path: Path) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    finally:
        connection.close()


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(data))
    return path


def test_migration_creates_and_seeds_settings(db_url: str) -> None:
    """A fresh database carries one seeded current row and no history."""
    path = Path(db_url.split("///", 1)[1])
    assert {"settings", "settings_history"} <= _table_names(path)
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            row = session.get(Setting, "current")
            assert row is not None
            assert row.row_version == 1
            assert row.updated_by == "migration"
            assert row.value["season"] == "2026"
            assert session.scalars(select(SettingHistory)).all() == []
    finally:
        engine.dispose()


def test_downgrade_drops_both_tables(db_url: str) -> None:
    """The revision's downgrade removes the settings tables."""
    path = Path(db_url.split("///", 1)[1])
    config = AlembicConfig()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    config.set_main_option("sqlalchemy.url", sync_url_from(db_url))
    command.downgrade(config, "20261201_0016")
    assert {"settings", "settings_history"}.isdisjoint(_table_names(path))


def test_repository_save_bumps_and_appends_history(db_url: str) -> None:
    """A successful save bumps the version and appends one history row."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            tree["report"]["filename_prefix"] = "edited"
            assert repo.save(tree, 1, "cmendres") == 2
        with Session(engine) as session:
            repo = SettingsRepository(session)
            assert repo.get_version() == 2
            tree = repo.get()
            assert tree is not None
            assert tree["report"]["filename_prefix"] == "edited"
            history = session.scalars(select(SettingHistory)).all()
            assert len(history) == 1
            assert history[0].row_version == 2
            assert history[0].updated_by == "cmendres"
    finally:
        engine.dispose()


def test_repository_stale_save_reports_current_tree(db_url: str) -> None:
    """A stale guarded save writes nothing and carries the stored tree."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            tree["report"]["filename_prefix"] = "first"
            repo.save(tree, 1, "a")
        with Session(engine) as session:
            repo = SettingsRepository(session)
            with pytest.raises(StaleSettingsError) as failure:
                repo.save({"season": "1999"}, 1, "b")
        assert failure.value.row_version == 2
        assert failure.value.value is not None
        assert failure.value.value["report"]["filename_prefix"] == "first"
        with Session(engine) as session:
            assert SettingsRepository(session).get_version() == 2
            history = session.scalars(select(SettingHistory)).all()
            assert len(history) == 1
    finally:
        engine.dispose()


def test_load_config_reads_the_row(db_url: str) -> None:
    """A path-less load uses the database row, not the file."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            tree["season"] = "2027"
            repo.save(tree, 1, "cmendres")
    finally:
        engine.dispose()
    assert load_config().season == "2027"
    assert load_config(CONFIG_PATH).season == "2026"


def test_load_config_force_db_with_ccat_config_set(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CCAT_SETTINGS_FROM=db`` selects the row even with a file named."""
    monkeypatch.setenv("CCAT_CONFIG", str(CONFIG_PATH))
    monkeypatch.setenv("CCAT_SETTINGS_FROM", "db")
    assert load_config().season == "2026"


def test_dsn_selects_db_row_when_ccat_config_is_set(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DSN wins even though the image and compose also set CCAT_CONFIG."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            tree["season"] = "2027"
            repo.save(tree, 1, "cmendres")
    finally:
        engine.dispose()
    monkeypatch.setenv("CCAT_CONFIG", str(CONFIG_PATH))
    monkeypatch.delenv("CCAT_SETTINGS_FROM", raising=False)
    assert load_config().season == "2027"
    tree, _ = effective_config(None, load_config(CONFIG_PATH))
    assert tree["season"] == "2027"


def test_settings_from_file_forces_seed_mode_despite_dsn(
    db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CCAT_SETTINGS_FROM=file`` opts out of the database row."""
    data = json.loads(CONFIG_PATH.read_text())
    data["season"] = "2028"
    path = _write(tmp_path, data)
    monkeypatch.setenv("CCAT_CONFIG", str(path))
    monkeypatch.setenv("CCAT_SETTINGS_FROM", "file")
    assert load_config().season == "2028"
    fallback = load_config(CONFIG_PATH)
    tree, dropped = effective_config(None, fallback)
    assert dropped == []
    assert tree["season"] == "2028"
    with pytest.raises(ConfigError, match="no database is configured"):
        save_config(None, data, seen_version=1, updated_by="a")


def test_save_without_dsn_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path-less save with no DSN has no destination."""
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    monkeypatch.delenv("CCAT_SETTINGS_FROM", raising=False)
    monkeypatch.setenv("CCAT_CONFIG", str(CONFIG_PATH))
    data = json.loads(CONFIG_PATH.read_text())
    with pytest.raises(ConfigError, match="no database is configured"):
        save_config(None, data, seen_version=1, updated_by="a")


def test_effective_config_without_dsn_uses_seed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a DSN, path-less reads stay on the seed JSON file."""
    data = json.loads(CONFIG_PATH.read_text())
    data["season"] = "2028"
    path = _write(tmp_path, data)
    fallback = load_config(CONFIG_PATH)
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    monkeypatch.delenv("CCAT_SETTINGS_FROM", raising=False)
    monkeypatch.setenv("CCAT_CONFIG", str(path))
    tree, dropped = effective_config(None, fallback)
    assert dropped == []
    assert tree["season"] == "2028"


def test_load_config_missing_row_falls_back_to_seed(
    db_url: str,
) -> None:
    """Deleting the row cannot brick boot: the seed file is used."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            row = session.get(Setting, "current")
            assert row is not None
            session.delete(row)
            session.commit()
    finally:
        engine.dispose()
    assert read_settings(db_url) is None
    assert load_config().season == "2026"


def test_load_config_empty_row_falls_back_to_seed(db_url: str) -> None:
    """An empty stored tree also falls back instead of failing boot."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            row = session.get(Setting, "current")
            assert row is not None
            row.value = {}
            session.commit()
    finally:
        engine.dispose()
    assert load_config().season == "2026"


def test_explicit_path_keeps_file_mode(db_url: str, tmp_path: Path) -> None:
    """An explicit path still reads and writes the JSON file only."""
    data = json.loads(CONFIG_PATH.read_text())
    data["report"]["filename_prefix"] = "file-edit"
    path = _write(tmp_path, data)
    assert load_config(path).report.filename_prefix == "file-edit"
    save_config(path, data)
    assert json.loads(path.read_text())["report"]["filename_prefix"] == (
        "file-edit"
    )
    assert read_settings_version(db_url) == 1


def test_save_config_uses_the_guarded_row(db_url: str) -> None:
    """A path-less save upserts the row, appends history, returns Config."""
    tree, dropped = effective_config(None, load_config())
    assert dropped == []
    tree["report"]["filename_prefix"] = "edited"
    saved = save_config(None, tree, seen_version=1, updated_by="cmendres")
    assert saved.report.filename_prefix == "edited"
    snapshot = read_settings(db_url)
    assert snapshot is not None
    assert snapshot.row_version == 2
    assert snapshot.updated_by == "cmendres"
    assert snapshot.value["report"]["filename_prefix"] == "edited"


def test_save_config_stale_raises_and_keeps_stored_tree(db_url: str) -> None:
    """A stale save raises the typed error and writes nothing."""
    tree, _ = effective_config(None, load_config())
    tree["report"]["filename_prefix"] = "first"
    save_config(None, tree, seen_version=1, updated_by="a")
    tree["report"]["filename_prefix"] = "second"
    with pytest.raises(StaleSettingsError) as failure:
        save_config(None, tree, seen_version=1, updated_by="b")
    assert failure.value.row_version == 2
    assert failure.value.value is not None
    assert failure.value.value["report"]["filename_prefix"] == "first"
    snapshot = read_settings(db_url)
    assert snapshot is not None
    assert snapshot.row_version == 2
    assert snapshot.value["report"]["filename_prefix"] == "first"
    assert read_settings_version(db_url) == 2


def test_save_config_invalid_leaves_row_untouched(db_url: str) -> None:
    """Contract violations fail before any database write."""
    data = json.loads(CONFIG_PATH.read_text())
    data["api"] = {"port": 99999}
    with pytest.raises(ConfigError) as failure:
        save_config(None, data, seen_version=1, updated_by="a")
    assert failure.value.errors[0]["path"] == "api.port"
    assert read_settings_version(db_url) == 1


def test_effective_config_reads_row_and_drops_unknown_keys(
    db_url: str,
) -> None:
    """The merged tree comes from the row; unknown keys are reported."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            tree["surprise"] = True
            repo.save(tree, 1, "cmendres")
    finally:
        engine.dispose()
    merged, dropped = effective_config(None, load_config(CONFIG_PATH))
    assert dropped == ["surprise"]
    assert "surprise" not in merged
    assert merged["api"]["port"] == 8650


def test_env_overrides_apply_to_db_load_and_save(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The environment still wins in database mode."""
    monkeypatch.setenv("CCAT_DISPATCH_ENABLED", "false")
    assert load_config().dispatch.enabled is False
    tree, _ = effective_config(None, load_config())
    tree["dispatch"]["enabled"] = True
    saved = save_config(None, tree, seen_version=1, updated_by="a")
    assert saved.dispatch.enabled is False
    snapshot = read_settings(db_url)
    assert snapshot is not None
    assert snapshot.value["dispatch"]["enabled"] is True


def test_save_stamps_updated_by_id(db_url: str) -> None:
    """Save writes the editor id on the row and history; system stays NULL."""
    engine = _engine(db_url)
    try:
        with Session(engine) as session:
            session.add(User(username="cmendres", roles=["admin"]))
            session.commit()
            user_id = session.scalar(
                select(User.id).where(User.username == "cmendres")
            )
            repo = SettingsRepository(session)
            tree = repo.get()
            assert tree is not None
            repo.save(tree, 1, "cmendres")
            repo.save(tree, 2, "system")
        with Session(engine) as session:
            setting = session.get(Setting, "current")
            history = list(
                session.scalars(
                    select(SettingHistory).order_by(SettingHistory.id)
                )
            )
            assert setting is not None
            assert setting.updated_by == "system"
            assert setting.updated_by_id is None
            assert [(row.updated_by, row.updated_by_id) for row in history] == [
                ("cmendres", user_id),
                ("system", None),
            ]
    finally:
        engine.dispose()
