"""Manual-match run state: the cheap poll endpoint (finding 2).

Each test builds its own migrated SQLite store under ``tmp_path`` and
exercises the route through the FastAPI test client, as the SPA does.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import load_test_cfg
from httpx import ASGITransport, AsyncClient

from ccat.api import create_app
from ccat.config import Config, StorageSpec
from ccat.db.engine import (
    async_session_factory,
    create_async_engine,
    run_migrations,
)
from ccat.db.models import Job
from ccat.db.repositories import ensure_season_row

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/seasons/2026/manual-match"


def _cfg(tmp_path: Path) -> Config:
    """Test config: temp DB/artifacts, dev auth."""
    return load_test_cfg(
        excel_file=str(tmp_path / "wb.xlsx"),
        log_file=str(tmp_path / "ccat.log"),
        match_report_csv=str(tmp_path / "report.csv"),
        storage=StorageSpec(
            mode="db",
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
            artifact_root=str(tmp_path / "artifacts"),
        ),
    )


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[Any]:
    """One migrated app instance (dev auth mode)."""
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
    from ccat.db.engine import create_sync_engine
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


class Client:
    """One authenticated test client."""

    def __init__(self, app: Any) -> None:
        """Wrap one AsyncClient.

        Args:
            app: The FastAPI app.
        """
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def login(self, username: str = "lmboswell") -> None:
        """Log in as a dev user.

        Args:
            username: The bootstrap identity to log in as.
        """
        response = await self.client.post(
            "/api/v1/auth/login", json={"username": username}
        )
        assert response.status_code == 204, response.text

    async def close(self) -> None:
        """Close the underlying client."""
        await self.client.aclose()


@pytest.fixture
async def client(app: Any) -> AsyncIterator[Client]:
    """Provide a coordinator (lmboswell) client."""
    wrapper = Client(app)
    await wrapper.login()
    yield wrapper
    await wrapper.close()


async def _start_match_job(app: Any, started_at: datetime | None = None) -> int:
    """Insert one match job and return its id.

    Args:
        app: The app whose database receives the row.
        started_at: The job's start time, or None.

    Returns:
        The new job's id.
    """
    cfg = app.state.cfg
    engine = create_async_engine(cfg.storage.database_url)
    factory = async_session_factory(engine)
    try:
        async with factory() as session:
            season = await ensure_season_row(session, cfg)
            job = Job(
                job_type="match",
                season_id=season.id,
                status="running",
                requester="test",
                started_at=started_at,
            )
            session.add(job)
            await session.commit()
            return int(job.id)
    finally:
        await engine.dispose()


async def test_run_state_idle(app: Any, client: Client) -> None:
    """An idle season reports no active run and null fields."""
    response = await client.client.get(f"{BASE}/run-state")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "active": False,
        "job_id": None,
        "status": None,
        "started_at": None,
    }


async def test_run_state_reflects_active_match_job(
    app: Any, client: Client
) -> None:
    """A running match job is reported with its id, status and start."""
    job_id = await _start_match_job(
        app, datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    )
    response = await client.client.get(f"{BASE}/run-state")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active"] is True
    assert body["job_id"] == job_id
    assert body["status"] == "running"
    assert body["started_at"] is not None
