"""Tests for config loading and validation (§3)."""

import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from ccat.config import (
    ApiSpec,
    ColumnSpec,
    Config,
    ConfigError,
    ReportSpec,
    StorageSpec,
    WorkerSpec,
    effective_config,
    load_config,
    load_config_data,
    save_config,
)

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "ccat_2026.json"


def test_load_real_config() -> None:
    """The checked-in season config loads and validates."""
    config = load_config(CONFIG_PATH)
    assert config.season == "2026"
    assert config.xmas.isoformat() == "2026-12-25"
    assert set(config.tables) >= {"sponsor", "family", "child"}
    assert config.matchmaking.location_weight > config.matchmaking.age_weight
    assert config.screening.sibling_dob_max_gap_days == 274


def test_screening_spec_gap_days_must_be_positive() -> None:
    """A non-positive sibling dob gap threshold is rejected (§3)."""
    from ccat.config import ScreeningSpec

    with pytest.raises(ValueError, match="must be positive"):
        ScreeningSpec(sibling_dob_max_gap_days=0)


def test_contact_placeholder_configured() -> None:
    """The season config carries the placeholder settings (§13.2)."""
    from ccat.config import InfoSheetSpec

    config = load_config(CONFIG_PATH)
    assert config.info_sheet.contact_placeholder_length == 30
    assert config.info_sheet.contact_placeholder_affiliations == (
        "Organization",
        "Walmart",
    )
    plain = InfoSheetSpec(
        template_file="t.ott", output_dir="o", mappings={"a.b": "c"}
    )
    assert plain.contact_placeholder_length == 30
    assert plain.contact_placeholder_affiliations == ()
    with pytest.raises(ValueError, match="contact_placeholder_length"):
        InfoSheetSpec(
            template_file="t.ott",
            output_dir="o",
            contact_placeholder_length=0,
            mappings={"a.b": "c"},
        )
    with pytest.raises(ValueError, match="contact_placeholder_affiliations"):
        InfoSheetSpec(
            template_file="t.ott",
            output_dir="o",
            contact_placeholder_affiliations=["Organization", ""],
            mappings={"a.b": "c"},
        )


def test_enum_values_resolved_from_vocabularies() -> None:
    """Enum columns resolve their vocabulary by name."""
    config = load_config(CONFIG_PATH)
    assert config.enum_values("child", "gender") == [
        "Male",
        "Female",
        "Non-binary",
    ]
    assert "Michigan" in config.enum_values("family", "state")
    assert "Any Age" in config.enum_values("sponsor", "age_preference")


def test_system_prompt_is_verbatim_with_placeholder() -> None:
    """The Appendix B prompt is stored verbatim with the placeholder."""
    config = load_config(CONFIG_PATH)
    assert "Copper Country Angel Tree" in config.ai_screening.system_prompt
    assert "{{xmas_date}}" in config.ai_screening.system_prompt


def _write(tmp_path: Path, data: dict) -> Path:
    """Dump a config dict to a temp JSON file."""
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(data))
    return path


def test_unknown_key_fails(tmp_path: Path) -> None:
    """Unknown top-level keys fail fast."""
    good = json.loads(CONFIG_PATH.read_text())
    good["surprise"] = True
    with pytest.raises(ConfigError, match="surprise"):
        load_config(_write(tmp_path, good))


def test_missing_required_key_fails(tmp_path: Path) -> None:
    """Missing required keys fail fast."""
    good = json.loads(CONFIG_PATH.read_text())
    del good["matchmaking"]
    with pytest.raises(ConfigError, match="matchmaking"):
        load_config(_write(tmp_path, good))


def test_bad_column_type_fails(tmp_path: Path) -> None:
    """Unknown column types are rejected."""
    good = json.loads(CONFIG_PATH.read_text())
    next(iter(good["tables"]["sponsor"]["columns"].values()))["type"] = "blob"
    with pytest.raises(ConfigError, match="column type"):
        load_config(_write(tmp_path, good))


def test_enum_without_values_fails(tmp_path: Path) -> None:
    """Enum columns must declare values."""
    good = json.loads(CONFIG_PATH.read_text())
    columns = good["tables"]["sponsor"]["columns"]
    columns["extra_flag"] = {"type": "enum"}
    with pytest.raises(ConfigError, match="requires values"):
        load_config(_write(tmp_path, good))


def test_unknown_vocabulary_reference_fails(tmp_path: Path) -> None:
    """Enum columns referencing an unknown vocabulary fail fast."""
    good = json.loads(CONFIG_PATH.read_text())
    good["tables"]["sponsor"]["columns"]["sponsor_type"]["values"] = "nope"
    with pytest.raises(ConfigError, match="unknown vocabulary"):
        load_config(_write(tmp_path, good))


def test_bad_xmas_date_fails(tmp_path: Path) -> None:
    """xmas_date must be MM/DD/YYYY."""
    good = json.loads(CONFIG_PATH.read_text())
    good["xmas_date"] = "2026-12-25"
    with pytest.raises(ConfigError, match="xmas_date"):
        load_config(_write(tmp_path, good))


def test_missing_table_section_fails(tmp_path: Path) -> None:
    """All three table sections are required."""
    good = json.loads(CONFIG_PATH.read_text())
    del good["tables"]["child"]
    with pytest.raises(ConfigError, match="child"):
        load_config(_write(tmp_path, good))


def test_config_direct_construction() -> None:
    """Config constructs directly with all required fields."""
    good = json.loads(CONFIG_PATH.read_text())
    config = Config(**good)
    assert config.clarify.output_dir == "output/clarify_emails"


def test_has_default_semantics() -> None:
    """An explicit null default still marks the column nullable."""
    with_default = ColumnSpec(type="string", default=None)
    without_default = ColumnSpec(type="string")
    assert with_default.has_default is True
    assert without_default.has_default is False


def test_storage_api_worker_defaults_on_real_config() -> None:
    """The refactor sections load with defaults on the real config."""
    config = load_config(CONFIG_PATH)
    assert config.storage.mode == "db"
    assert config.storage.database_url == (
        "sqlite+aiosqlite:///./output/ccat.sqlite3"
    )
    assert config.api.host == "127.0.0.1"
    assert config.api.port == 8650
    # The shipped config selects OTP login; dev runs override it.
    assert config.api.auth_mode == "otp"
    assert config.api.session_secret_env == "CCAT_SESSION_SECRET"
    assert config.api.session_ttl_hours == 12
    assert config.api.dev_users == ("cmendres", "lmboswell")
    assert config.worker.poll_interval_seconds == 2.0
    assert config.worker.heartbeat_seconds == 30.0
    assert config.worker.lease_seconds == 120.0
    assert config.worker.max_attempts == 3
    assert config.worker.progress_throttle_seconds == 1.0
    assert config.report.timezone == "local"


def test_storage_mode_vocabulary() -> None:
    """Only the two storage modes are accepted; the default is the store."""
    assert StorageSpec().mode == "db"
    assert StorageSpec(mode="workbook").mode == "workbook"
    assert StorageSpec(mode="db").mode == "db"
    with pytest.raises(ValueError, match="mode"):
        StorageSpec.model_validate({"mode": "excel"})


@pytest.mark.parametrize(
    ("spec", "field", "bad"),
    [
        (ApiSpec, "port", 0),
        (ApiSpec, "port", 70000),
        (ApiSpec, "session_ttl_hours", 0),
        (WorkerSpec, "poll_interval_seconds", 0),
        (WorkerSpec, "heartbeat_seconds", -1),
        (WorkerSpec, "lease_seconds", 0),
        (WorkerSpec, "max_attempts", 0),
        (WorkerSpec, "progress_throttle_seconds", -0.5),
    ],
)
def test_api_worker_invalid_values_rejected(
    spec: type[BaseModel], field: str, bad: object
) -> None:
    """Out-of-range API/worker settings fail fast."""
    with pytest.raises(ValueError, match=field):
        spec.model_validate({field: bad})


def test_report_timezone_validation() -> None:
    """report.timezone is 'local' or a valid IANA key."""
    assert ReportSpec().timezone == "local"
    assert ReportSpec(timezone="America/Detroit").timezone == (
        "America/Detroit"
    )
    with pytest.raises(ValueError, match="timezone"):
        ReportSpec(timezone="Mars/Olympus_Mons")


def test_report_timezone_invalid_fails_config_load(tmp_path: Path) -> None:
    """A bad timezone in the config JSON surfaces as ConfigError."""
    good = json.loads(CONFIG_PATH.read_text())
    good["report"]["timezone"] = "Mars/Olympus_Mons"
    with pytest.raises(ConfigError, match="timezone"):
        load_config(_write(tmp_path, good))


def test_save_config_writes_and_returns_validated(tmp_path: Path) -> None:
    """save_config validates the mapping and writes it back verbatim."""
    data = json.loads(CONFIG_PATH.read_text())
    data["report"]["filename_prefix"] = "edited"
    path = tmp_path / "cfg.json"
    config = save_config(path, data)
    assert isinstance(config, Config)
    assert config.report.filename_prefix == "edited"
    assert json.loads(path.read_text()) == data
    assert load_config(path).report.filename_prefix == "edited"


def test_env_database_url_wins_on_save_and_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CCAT_DATABASE_URL overrides storage.database_url everywhere.

    Regression: a Settings-tab save rebuilt the running config from the
    JSON file without the env override, swapping a Postgres deployment
    back onto the file's (ephemeral) SQLite DSN.
    """
    monkeypatch.setenv(
        "CCAT_DATABASE_URL", "postgresql+asyncpg://ccat:x@pg:5432/ccat"
    )
    data = json.loads((ROOT / "config" / "ccat_docker.json").read_text())
    # The deployed file carries no DSN; give this copy one to prove the
    # file's value survives a save while the env value wins the object.
    file_url = "sqlite+aiosqlite:////data/ccat.sqlite3"
    data["storage"]["database_url"] = file_url
    path = tmp_path / "cfg.json"
    # File keeps its own DSN verbatim; the returned config carries the env DSN.
    assert save_config(path, data).storage.database_url == (
        "postgresql+asyncpg://ccat:x@pg:5432/ccat"
    )
    assert json.loads(path.read_text())["storage"]["database_url"] == file_url
    assert load_config(path).storage.database_url == (
        "postgresql+asyncpg://ccat:x@pg:5432/ccat"
    )


def test_save_config_invalid_leaves_file_untouched(tmp_path: Path) -> None:
    """A rejected mapping raises ConfigError with paths; file unchanged."""
    data = json.loads(CONFIG_PATH.read_text())
    data["api"] = {"port": 99999}
    path = _write(tmp_path, json.loads(CONFIG_PATH.read_text()))
    before = path.read_bytes()
    with pytest.raises(ConfigError) as excinfo:
        save_config(path, data)
    assert excinfo.value.errors
    assert excinfo.value.errors[0]["path"] == "api.port"
    assert path.read_bytes() == before


def test_load_config_data_returns_raw_mapping(tmp_path: Path) -> None:
    """load_config_data reads a tree the contract would reject."""
    data = json.loads(CONFIG_PATH.read_text())
    data["api"] = {"port": 99999}
    data["surprise"] = True
    path = _write(tmp_path, data)
    assert load_config_data(path) == data


def test_settings_tree_omits_the_deprecated_workbook_path(
    tmp_path: Path,
) -> None:
    """The settings tree does not offer the deprecated excel_file key."""
    data = json.loads(CONFIG_PATH.read_text())
    data.pop("excel_file", None)
    path = _write(tmp_path, data)
    tree, dropped = effective_config(path, load_config(CONFIG_PATH))
    assert "excel_file" not in tree
    assert dropped == []


def test_legacy_workbook_command_refuses_without_a_workbook_path(
    tmp_path: Path,
) -> None:
    """The workbook commands need the deprecated excel_file path."""
    from ccat.__init__ import _acquire_cmd

    data = json.loads(CONFIG_PATH.read_text())
    data.pop("excel_file", None)
    path = _write(tmp_path, data)
    with pytest.raises(SystemExit, match="excel_file"):
        _acquire_cmd(str(path))


def test_match_run_spec_rejects_test_and_skip_match() -> None:
    """The matcher's flag combination the runtime ignores is rejected."""
    from ccat.config import MatchRunSpec

    plain = MatchRunSpec()
    assert plain.test is False
    assert plain.skip_match is False
    with pytest.raises(ValueError, match="cannot both be set"):
        MatchRunSpec(test=True, skip_match=True)


def test_run_sections_merge_from_defaults_and_save(tmp_path: Path) -> None:
    """Run sections appear from the defaults and materialize on save."""
    data = json.loads(CONFIG_PATH.read_text())
    data.pop("generate", None)
    data["matchmaking"].pop("run", None)
    path = _write(tmp_path, data)
    tree, dropped = effective_config(path, load_config(CONFIG_PATH))
    assert tree["matchmaking"]["run"] == {
        "test": False,
        "skip_match": False,
    }
    assert tree["generate"]["run"] == {
        "test": False,
        "overwrite": False,
        "max_workers": 4,
    }
    assert dropped == []
    tree["matchmaking"]["run"] = {"test": True, "skip_match": False}
    tree["generate"]["run"]["max_workers"] = 2
    config = save_config(path, tree)
    on_disk = json.loads(path.read_text())
    assert on_disk["matchmaking"]["run"] == {
        "test": True,
        "skip_match": False,
    }
    assert on_disk["generate"]["run"]["max_workers"] == 2
    assert config.matchmaking.run.test is True
    assert config.generate.run.max_workers == 2


def test_config_without_generate_section_keeps_working(
    tmp_path: Path,
) -> None:
    """An older file with no generate section validates on defaults."""
    data = json.loads(CONFIG_PATH.read_text())
    data.pop("generate", None)
    config = load_config(_write(tmp_path, data))
    assert config.generate.run.overwrite is False
    assert config.generate.run.max_workers == 4


def test_info_sheet_conversion_timeout_default_and_validation() -> None:
    """conversion_timeout_seconds defaults to the legacy 300s and is > 0."""
    from ccat.config import InfoSheetSpec

    plain = InfoSheetSpec(
        template_file="t.ott", output_dir="o", mappings={"a.b": "c"}
    )
    assert plain.conversion_timeout_seconds == 300.0
    config = load_config(CONFIG_PATH)
    assert config.info_sheet.conversion_timeout_seconds == 300.0
    with pytest.raises(ValueError, match="conversion_timeout_seconds"):
        InfoSheetSpec(
            template_file="t.ott",
            output_dir="o",
            mappings={"a.b": "c"},
            conversion_timeout_seconds=0,
        )


def _deployed_config_copy(tmp_path: Path) -> Path:
    """Write the deployed config shape: no DSN in storage.

    Args:
        tmp_path: Per-test temporary directory.

    Returns:
        Path of the written config file.
    """
    data = json.loads((ROOT / "config" / "ccat_docker.json").read_text())
    data["storage"].pop("database_url", None)
    return _write(tmp_path, data)


def _container_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point a containerized config at tmp_path and clear the DSN override.

    Args:
        tmp_path: Per-test temporary directory.
        monkeypatch: Pytest monkeypatch fixture.

    Returns:
        Path of the written config file.
    """
    path = _deployed_config_copy(tmp_path)
    monkeypatch.setenv("CCAT_CONFIG", str(path))
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    return path


def test_container_config_requires_a_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A containerized load without a DSN refuses the SQLite default.

    The deployed config file carries no ``storage.database_url``; the
    environment is the only source.  Falling back to the default would
    write a throwaway SQLite database inside the container.
    """
    path = _container_config(tmp_path, monkeypatch)
    with pytest.raises(ConfigError, match="no database URL"):
        load_config(path)


def test_container_config_accepts_the_environment_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same load succeeds once ``CCAT_DATABASE_URL`` is set."""
    path = _container_config(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "CCAT_DATABASE_URL", "postgresql+asyncpg://ccat:x@db:5432/ccat"
    )
    config = load_config(path)
    assert config.storage.database_url == (
        "postgresql+asyncpg://ccat:x@db:5432/ccat"
    )


def test_local_config_keeps_the_sqlite_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``CCAT_CONFIG`` a missing DSN still resolves to SQLite."""
    path = _deployed_config_copy(tmp_path)
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    config = load_config(path)
    assert config.storage.database_url.startswith("sqlite+aiosqlite:")


def test_dispatch_enabled_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CCAT_DISPATCH_ENABLED`` wins over the config file.

    A dev lane must be able to switch sending off without carrying a
    second config file (environments-plan.md §8).
    """
    data = json.loads(CONFIG_PATH.read_text())
    data.setdefault("dispatch", {})["enabled"] = True
    path = _write(tmp_path, data)
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    monkeypatch.setenv("CCAT_DISPATCH_ENABLED", "false")
    assert load_config(path).dispatch.enabled is False
    monkeypatch.setenv("CCAT_DISPATCH_ENABLED", "1")
    assert load_config(path).dispatch.enabled is True
    # The compose file always defines the variable; an empty value must
    # not disable dispatch (the prod regression this guards against).
    monkeypatch.setenv("CCAT_DISPATCH_ENABLED", "")
    assert load_config(path).dispatch.enabled is True
    monkeypatch.delenv("CCAT_DISPATCH_ENABLED")
    assert load_config(path).dispatch.enabled is True


def test_environment_lane_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CCAT_ENVIRONMENT`` overrides ``api.environment``.

    The SPA warns on a non-production lane; the name must come from the
    environment so one image serves every lane.
    """
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    monkeypatch.delenv("CCAT_ENVIRONMENT", raising=False)
    assert load_config(CONFIG_PATH).api.environment == "production"
    monkeypatch.setenv("CCAT_ENVIRONMENT", "development")
    assert load_config(CONFIG_PATH).api.environment == "development"
