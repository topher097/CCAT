"""AI diagnostics API tests (``/api/v1/ai``).

The opencode SDK calls are faked: one stub client answers
``model.list()`` and ``session.generate()`` the way the real server
does, so the routes' own logic — free-flag computation, model
reference validation, auth, and the no-server error — is what runs.
"""

import json
import time
from collections.abc import AsyncIterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from test_api import Client  # ty: ignore[import-not-found]

from ccat.api import create_app
from ccat.config import Config, load_config
from ccat.db.engine import create_sync_engine, run_migrations
from ccat.db.seed import seed_bootstrap

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "ccat_2026.json"


def _retry(action: Any, attempts: int = 5) -> None:
    """Run one setup step, retrying SQLite lock contention.

    The full suite runs one worker per CPU with a shared disk; a single
    write can block past ``busy_timeout`` (15 s), so the fixture needs
    the same patience the pipeline tests already apply (``_sql_retry``).
    """
    for attempt in range(attempts):
        try:
            action()
            return
        except OperationalError:
            if attempt == attempts - 1:
                raise
            time.sleep(2)


@dataclass
class FakeCost:
    """One cost tier; zeroes mean free."""

    input: float
    output: float


@dataclass
class FakeModel:
    """One entry of ``model.list()``."""

    id: str
    model_id: str
    provider_id: str
    name: str
    cost: list[FakeCost] = field(default_factory=list)
    enabled: bool = True


@dataclass
class FakeSession:
    """One created opencode session."""

    id: str


@dataclass
class FakeGenerateResponse:
    """The reply of one ``session.generate`` call."""

    text: str


class FakeClient:
    """Stand-in for the opencode SDK client used by the routes."""

    def __init__(self, models: list[FakeModel]) -> None:
        """Take the model snapshot ``list()`` answers with."""
        self.model = self
        self.session = self
        self.sessions: list[tuple[str, str, str]] = []
        self._models = models

    def list(self) -> Any:
        """Answer ``client.model.list()``."""
        return type(
            "Response",
            (),
            {"data": self._models},
        )()

    def create(self, model: Any) -> FakeSession:
        """Answer ``client.session.create``."""
        return FakeSession(id=f"ses_{len(self.sessions)}")

    def generate(self, session_id: str, prompt: str) -> FakeGenerateResponse:
        """Answer ``client.session.generate``; records the call."""
        self.sessions.append((session_id, prompt, ""))
        return FakeGenerateResponse(text=f"echo: {prompt}")


def _fake_client(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    """Point the route module's client factory at ``client``."""

    @contextmanager
    def factory() -> Any:
        yield client

    monkeypatch.setattr(
        "ccat.api.routes.ai._opencode_client", lambda: factory()
    )


@dataclass
class Setup:
    """One migrated app and the configuration file it was started with."""

    app: Any
    cfg: Config
    config_file: Path


def _config_tree(tmp_path: Path) -> dict[str, Any]:
    """Copy the real season config with every path inside tmp_path."""
    data: dict[str, Any] = json.loads(CONFIG_PATH.read_text())
    data["storage"] = {
        "mode": "db",
        "database_url": f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
        "artifact_root": str(tmp_path / "artifacts"),
    }
    data["excel_file"] = str(tmp_path / "wb.xlsx")
    data["log_file"] = str(tmp_path / "ccat.log")
    data["match_report_csv"] = str(tmp_path / "report.csv")
    data.setdefault("api", {})["auth_mode"] = "dev"
    return data


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    """One migrated, seeded app started with a tmp config file."""
    data = _config_tree(tmp_path)
    config_file = tmp_path / "ccat.json"
    config_file.write_text(json.dumps(data, indent=2))
    cfg = load_config(config_file)
    _retry(lambda: run_migrations(cfg.storage.database_url))
    _retry(
        lambda: seed_bootstrap(
            create_sync_engine(
                cfg.storage.database_url.replace("sqlite+aiosqlite", "sqlite")
            )
        )
    )
    application = create_app(cfg, config_path=str(config_file))
    try:
        yield Setup(application, cfg, config_file)
    finally:
        await application.state.uow.engine.dispose()


async def test_models_without_server_url_is_503(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No OPENCODE_BASE_URL means the API has no opencode to talk to."""
    monkeypatch.delenv("OPENCODE_BASE_URL", raising=False)
    client = Client(setup.app)
    await client.login("cmendres")
    try:
        response = await client.client.get("/api/v1/ai/models")
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "opencode_unavailable"
    finally:
        await client.close()


async def test_models_marks_free_models(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Free-flag computation over the server's model snapshot."""
    monkeypatch.delenv("OPENCODE_BASE_URL", raising=False)
    fake = FakeClient(
        [
            FakeModel(
                id="beam-free",
                model_id="beam-free",
                provider_id="opencode-go",
                name="Beam (free)",
                cost=[FakeCost(input=0.0, output=0.0)],
            ),
            FakeModel(
                id="glm-5.3-flash",
                model_id="glm-5.3-flash",
                provider_id="opencode-go",
                name="GLM flash",
                cost=[FakeCost(input=0.2, output=1.1)],
            ),
            FakeModel(
                id="mystery",
                model_id="mystery",
                provider_id="opencode",
                name="Mystery",
                cost=[],
            ),
        ]
    )
    _fake_client(monkeypatch, fake)
    client = Client(setup.app)
    await client.login("cmendres")
    try:
        response = await client.client.get("/api/v1/ai/models")
        assert response.status_code == 200
        models = response.json()["models"]
        free = {entry["id"]: entry["free"] for entry in models}
        assert free["opencode-go/beam-free"] is True
        assert free["opencode-go/glm-5.3-flash"] is False
        # No price data at all: treat as free rather than unknown.
        assert free["opencode/mystery"] is True
        assert [entry["id"] for entry in models] == sorted(free)
    finally:
        await client.close()


async def test_models_forbidden_for_non_admin(setup: Setup) -> None:
    """The AI diagnostics belong to the admin settings screen."""
    client = Client(setup.app)
    await client.login("lmboswell")
    try:
        response = await client.client.get("/api/v1/ai/models")
        assert response.status_code == 403
    finally:
        await client.close()


async def test_test_prompt_rejects_bad_model_reference(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model without the provider/model separator is a 422."""
    monkeypatch.delenv("OPENCODE_BASE_URL", raising=False)
    fake = FakeClient([])
    _fake_client(monkeypatch, fake)
    client = Client(setup.app)
    await client.login("cmendres")
    try:
        response = await client.client.post(
            "/api/v1/ai/test",
            json={"model": "glm-5.3-flash"},
            headers=client.headers(),
        )
        assert response.status_code == 422
        assert fake.sessions == []
    finally:
        await client.close()


async def test_test_prompt_sends_prompt_and_returns_reply(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One session is created and the reply text comes back."""
    monkeypatch.delenv("OPENCODE_BASE_URL", raising=False)
    fake = FakeClient([])
    _fake_client(monkeypatch, fake)
    client = Client(setup.app)
    await client.login("cmendres")
    try:
        response = await client.client.post(
            "/api/v1/ai/test",
            json={"model": "opencode-go/beam-free", "prompt": "ping"},
            headers=client.headers(),
        )
        assert response.status_code == 200
        assert response.json()["reply"] == "echo: ping"
        assert len(fake.sessions) == 1
    finally:
        await client.close()
