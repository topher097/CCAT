"""Static deployment-packaging checks (docs/environments-plan.md).

No Docker daemon required: these assertions catch the packaging mistakes
that would only surface on a deploy host — secrets in the wrong layer,
a service the two compose files disagree about, a bypassed SPA fallback,
or a non-root image.  One compose file drives deployed lanes and local
work (plus docker-compose.local.yml); these tests keep them honest.
"""

import asyncio
import json
import logging
import re
from pathlib import Path

import pytest
from sqlalchemy import text as sql_text

from ccat.api import _warn_local_artifacts
from ccat.config import ConfigError, load_config
from ccat.db.engine import create_async_engine
from ccat.db.uow import UnitOfWork

ROOT = Path(__file__).resolve().parent.parent

DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
COMPOSE_LOCAL = (ROOT / "docker-compose.local.yml").read_text(encoding="utf-8")
CADDY_DEV = (ROOT / "Caddyfile.dev").read_text(encoding="utf-8")
ENVRC = (ROOT / ".envrc").read_text(encoding="utf-8")
DOCKERIGNORE = (ROOT / ".dockerignore").read_text(encoding="utf-8")
ENTRYPOINT = (ROOT / "scripts" / "docker_entrypoint.sh").read_text(
    encoding="utf-8"
)
JUSTFILE = (ROOT / "justfile").read_text(encoding="utf-8")
VERIFY_IMAGE = (ROOT / "scripts" / "verify_image.sh").read_text(
    encoding="utf-8"
)
DEPLOYMENT = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
CUTOVER = (ROOT / "docs" / "cutover.md").read_text(encoding="utf-8")


def _service_block(name: str, text: str = COMPOSE) -> str:
    """Return the compose text of one service (anchors/indent aware).

    Args:
        name: Compose service key.
        text: The compose file to search.

    Returns:
        The service body, indented two spaces under ``services:``.
    """
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|^\S)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match, f"service {name} missing from the compose file"
    return match.group(0)


def test_dockerfile_is_multistage_with_conditional_frontend() -> None:
    """Frontend, builder and runtime stages exist; SPA build is optional."""
    assert "AS frontend" in DOCKERFILE
    assert "AS python-builder" in DOCKERFILE
    assert "AS runtime" in DOCKERFILE
    assert "[ -f package.json ]" in DOCKERFILE
    assert "npm ci" in DOCKERFILE
    assert "npm install" in DOCKERFILE
    assert "uv sync --frozen --no-dev" in DOCKERFILE
    assert "uv build --wheel" in DOCKERFILE


def test_dockerfile_runtime_dependencies_and_nonroot() -> None:
    """LibreOffice, fonts, headless libs and a fixed non-root uid."""
    assert "libreoffice-writer" in DOCKERFILE
    assert "fonts-liberation" in DOCKERFILE
    assert "fonts-dejavu-core" in DOCKERFILE
    assert "libgl1" in DOCKERFILE
    assert "curl" in DOCKERFILE
    assert "useradd --uid 10001" in DOCKERFILE
    assert "USER 10001:10001" in DOCKERFILE
    # The wheel is installed outside the checkout and the alembic/SPA roots
    # are linked where the installed package derives its ROOT.
    assert "ln -sfn /app/alembic" in DOCKERFILE
    assert "ln -sfn /app/frontend/dist" in DOCKERFILE
    assert "ccat.whl" in DOCKERFILE


def test_dockerfile_keeps_healthcheck_out_of_the_image() -> None:
    """The image stays generic; compose owns the API healthcheck."""
    assert "HEALTHCHECK" not in DOCKERFILE


def test_compose_is_the_single_application_definition() -> None:
    """One base file plus one local override; the Dokploy file is gone."""
    assert not (ROOT / "docker-compose.dokploy.yml").exists()
    assert not (ROOT / "Caddyfile").exists()
    assert "profiles:" not in COMPOSE
    # Only the local override defines locally-shaped services.
    for name in ("postgres", "web", "caddy-dev"):
        assert not re.search(
            rf"^  {re.escape(name)}:\n", COMPOSE, re.MULTILINE
        ), name
        _service_block(name, COMPOSE_LOCAL)


def test_compose_deployed_services_are_blue_green_ready() -> None:
    """Two identical API colours, one worker, one-shot migrations."""
    # Both colours are YAML aliases of one shared service definition.
    assert re.search(r"^  api: \*api-base$", COMPOSE, re.MULTILINE)
    assert re.search(r"^  api-b: \*api-base$", COMPOSE, re.MULTILINE)
    anchor = re.search(
        r"^x-api-base: &api-base\n(.*?)(?=^\S)",
        COMPOSE,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert anchor, "x-api-base anchor missing"
    assert "target: runtime" in anchor.group(1)
    # No reload on deployed lanes; the local override owns it.
    assert "--reload" not in anchor.group(1)
    assert "--reload" in _service_block("api", COMPOSE_LOCAL)
    worker = _service_block("worker")
    assert '"ccat", "worker", "--config"' in worker
    assert "--reload" not in worker
    assert "stop_grace_period: 150s" in worker
    assert "uvicorn --workers" not in COMPOSE
    db_upgrade = _service_block("db-upgrade")
    assert '"ccat", "db-upgrade", "--config"' in db_upgrade
    assert 'restart: "no"' in db_upgrade
    for name in ("worker",):
        block = _service_block(name)
        assert "condition: service_completed_successfully" in block, name
    # The API colours inherit the migration gate from the shared anchor.
    assert "condition: service_completed_successfully" in anchor.group(1)


def test_compose_volumes_and_ingress_split() -> None:
    """Base volumes are app state; ports and local services stay local."""
    for volume in (
        "ccat-logs:",
        "ccat-config:",
        "opencode-data:",
    ):
        assert re.search(rf"^  {re.escape(volume)}$", COMPOSE, re.MULTILINE)
    for volume in ("ccat-pg-data:", "caddy-data:", "caddy-config:"):
        assert re.search(
            rf"^  {re.escape(volume)}$", COMPOSE_LOCAL, re.MULTILINE
        )
    # No host ports in the base: only the proxy binds, and only locally.
    assert "ports:" not in COMPOSE
    caddy_dev = _service_block("caddy-dev", COMPOSE_LOCAL)
    assert '"8443:8443"' in caddy_dev
    for name in ("api", "worker", "db-upgrade", "postgres", "web"):
        assert "ports:" not in _service_block(name, COMPOSE_LOCAL), name
    assert "max-size" in COMPOSE and "max-file" in COMPOSE


def test_compose_config_seed_is_env_driven() -> None:
    """Seed mounts come from CCAT_SEED_DIR/CCAT_GOOGLE_*, not file paths."""
    assert "${CCAT_SEED_DIR:-./config}/ccat_docker.json" in COMPOSE
    assert "${CCAT_GOOGLE_CLIENT_FILE:-" in COMPOSE
    assert "${CCAT_GMAIL_TOKEN_FILE:-" in COMPOSE
    assert "./src:/app/src" in COMPOSE_LOCAL
    assert "./data:/app/data" in COMPOSE_LOCAL
    assert "./output:/app/output" in COMPOSE_LOCAL


def test_compose_local_postgres_matches_the_deployed_engine() -> None:
    """Postgres 18, same data-dir path, healthcheck-gated migrations."""
    postgres = _service_block("postgres", COMPOSE_LOCAL)
    assert "postgres:18" in postgres
    assert "ccat-pg-data:/var/lib/postgresql/18/docker" in postgres
    assert "pg_isready" in postgres
    assert "postgres:" in _service_block("db-upgrade", COMPOSE_LOCAL)
    assert "condition: service_healthy" in _service_block(
        "db-upgrade", COMPOSE_LOCAL
    )


def test_compose_opencode_server_is_pinned_not_built() -> None:
    """Deploys never rebuild the LLM server from a remote context."""
    block = _service_block("opencode")
    assert "github.com/roborew/opencode-server" not in block
    assert "image: ccat-opencode:${OPENCODE_VERSION:-2.4.1}" in block
    assert "opencode-data:/var/lib/opencode-data" in block
    assert "/run/opencode-auth.json" not in block
    assert "OPENCODE_API_KEY: ${OPENCODE_API_KEY:-}" in block
    assert "OPENCODE_BASE_URL: ${OPENCODE_BASE_URL:-http://opencode:4097}" in (
        COMPOSE
    )
    assert "OPENCODE_SERVER_PASSWORD: ${OPENCODE_SERVER_PASSWORD:-}" in COMPOSE
    assert "opencode:" in _service_block("worker")
    assert "condition: service_healthy" in _service_block("worker")
    assert "build-opencode" in JUSTFILE


def test_compose_has_no_hardcoded_secrets() -> None:
    """Every secret-shaped env value is compose interpolation."""
    for variable in (
        "ZITE_API_KEY",
        "ZEROBOUNCE_API_KEY",
        "OPENCODE_SERVER_PASSWORD",
    ):
        for match in re.finditer(rf"{variable}\s*:\s*(\S+)", COMPOSE):
            assert match.group(1).startswith("${"), (variable, match.group(0))
    for text in (DOCKERFILE, CADDY_DEV):
        assert "ZITE_API_KEY" not in text
        assert "ZEROBOUNCE_API_KEY" not in text
    # Variables nobody reads must not be shipped (they are a lie in the
    # runbook): the session secret is a config field nobody reads and the
    # OIDC adapter is not implemented.
    for dead in ("CCAT_SESSION_SECRET", "OIDC_", "CCAT_RUN_MIGRATIONS"):
        assert dead not in COMPOSE
    # Interpolated values are not secrets; anything left over must be empty.
    literal = re.sub(r"\$\{[^}]*\}", "", COMPOSE)
    assert not re.search(r"password[ \t]*[:=][ \t]*\S", literal, re.IGNORECASE)


def test_caddydev_same_origin_vite_and_api() -> None:
    """Local ingress: /api proxied to the API, everything else to Vite."""
    assert "/api/*" in CADDY_DEV
    assert "reverse_proxy api:8650" in CADDY_DEV
    assert "reverse_proxy web:5173" in CADDY_DEV
    assert "api-dev" not in CADDY_DEV
    assert "tls internal" in CADDY_DEV


def test_envrc_holds_public_settings_and_points_at_private_secrets() -> None:
    """Direnv carries the local settings; secrets stay in .envrc.private."""
    for variable in (
        "CCAT_DEV_TAILSCALE_HOSTS",
        "CCAT_IMAGE_TAG",
        "OPENCODE_BASE_URL",
    ):
        assert re.search(rf"^export {variable}=", ENVRC, re.MULTILINE), variable
    assert "source_env .envrc.private" in ENVRC
    # No secret value in the committed file: the secret names may be named
    # in a pointer comment, but never assigned.
    for secret in (
        "CCAT_SESSION_SECRET",
        "ZITE_API_KEY",
        "ZEROBOUNCE_API_KEY",
        "OPENCODE_SERVER_PASSWORD",
    ):
        assert not re.search(rf"^export {secret}=", ENVRC, re.MULTILINE), secret


def test_dockerignore_excludes_state_and_secrets() -> None:
    """Context excludes VCS, envs, node_modules, output and secrets."""
    entries = set(DOCKERIGNORE.split())
    for entry in (
        ".git",
        ".venv",
        "node_modules",
        "output",
        "temp",
        "frontend/dist",
        ".env",
    ):
        assert entry in entries, entry


def test_entrypoint_waits_runs_optional_migration_and_execs() -> None:
    """Entrypoint is POSIX sh, waits for the DB dir, then execs the command."""
    assert ENTRYPOINT.startswith("#!/bin/sh")
    assert "set -eu" in ENTRYPOINT
    assert "CCAT_RUN_MIGRATIONS" in ENTRYPOINT
    assert "ccat db-upgrade" in ENTRYPOINT
    assert 'exec "$@"' in ENTRYPOINT
    assert "sleep 1" in ENTRYPOINT


def test_entrypoint_applies_the_newer_config_seed() -> None:
    """The seed is applied when it is newer than the live config file."""
    assert "CONFIG_SEED" in ENTRYPOINT
    assert "-nt" in ENTRYPOINT
    assert 'cp "$CONFIG_SEED" "$CONFIG"' in ENTRYPOINT


def test_docker_config_carries_no_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deployed config holds paths only; the env owns the DSN."""
    raw = json.loads(
        (ROOT / "config" / "ccat_docker.json").read_text(encoding="utf-8")
    )
    assert "database_url" not in raw["storage"]
    assert "session_secret_env" not in raw["api"]
    monkeypatch.delenv("CCAT_CONFIG", raising=False)
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    cfg = load_config(str(ROOT / "config" / "ccat_docker.json"))
    assert cfg.storage.mode == "db"
    assert cfg.storage.artifact_root.startswith("/artifacts")
    assert cfg.log_file.startswith("/logs/")
    assert cfg.info_sheet.template_file.startswith("/app/data/")
    assert cfg.api.host == "0.0.0.0"
    assert cfg.api.port == 8650


def test_containerized_config_without_a_dsn_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A containerized load must not fall back to the SQLite default."""
    monkeypatch.setenv("CCAT_CONFIG", str(tmp_path / "any.json"))
    monkeypatch.delenv("CCAT_DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="no database URL"):
        load_config(str(ROOT / "config" / "ccat_docker.json"))


def test_image_smoke_test_exists() -> None:
    """`just run img` boots the built image and curls /readyz."""
    assert "run img" in JUSTFILE
    assert "docker build --target runtime" in VERIFY_IMAGE
    assert "/api/v1/readyz" in VERIFY_IMAGE
    assert "ccat db-upgrade" in VERIFY_IMAGE
    assert "set -euo pipefail" in VERIFY_IMAGE


def test_docs_contain_operational_runbooks() -> None:
    """Operator docs cover backup/restore, rollback, TLS and the checklist."""
    for heading in (
        "Backup and restore",
        "Upgrade and rollback",
        "Security checklist",
        "LibreOffice dependency",
    ):
        assert heading in DEPLOYMENT, heading
    assert "Never copy a live SQLite file" in DEPLOYMENT
    assert "sqlite3.connect" in DEPLOYMENT
    assert "Let's Encrypt" in DEPLOYMENT
    for heading in (
        "Freeze writers",
        "Back up the sources of truth",
        "Rollback",
        "reverse",
        "workbook-export",
    ):
        assert heading in CUTOVER, heading
    assert "Post-cutover verification checklist" in CUTOVER
    assert "Rehearsal result" in CUTOVER


@pytest.mark.parametrize(
    ("s3_bucket", "rows", "warns"),
    [(None, 1, True), (None, 0, False), ("bucket", 1, False)],
)
def test_startup_warns_when_local_mode_has_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    s3_bucket: str | None,
    rows: int,
    warns: bool,
) -> None:
    """Local mode plus registered artifacts logs one deploy-loss warning."""
    if s3_bucket is None:
        monkeypatch.delenv("CCAT_S3_BUCKET", raising=False)
    else:
        monkeypatch.setenv("CCAT_S3_BUCKET", s3_bucket)
    uow = UnitOfWork(
        create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    )

    async def _check() -> None:
        async with uow.session_factory() as session:
            await session.execute(
                sql_text("CREATE TABLE artifacts (id INTEGER)")
            )
            if rows:
                await session.execute(
                    sql_text("INSERT INTO artifacts (id) VALUES (1)")
                )
            await session.commit()
        try:
            await _warn_local_artifacts(uow)
        finally:
            await uow.engine.dispose()

    with caplog.at_level(logging.WARNING, logger="ccat.api"):
        asyncio.run(_check())
    assert ("lost on redeploy" in caplog.text) is warns
