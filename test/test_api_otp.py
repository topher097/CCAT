"""Email one-time-code login tests (OTP login plan).

File-backed SQLite per test; the Gmail transport is faked at
``ccat.api.routes.auth._transport``, so the captured ``SendRequest``
carries the 6-digit code.  Every test builds its own app and database
(xdist-safe).
"""

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import load_test_cfg
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ccat.api import create_app
from ccat.api.auth import (
    LoginRateLimiter,
    hash_otp_code,
    otp_login_code,
)
from ccat.api.routes import auth as auth_routes
from ccat.config import Config, StorageSpec
from ccat.db.engine import create_sync_engine, run_migrations
from ccat.db.models import (
    LoginCode,
    SecurityAuditEvent,
    Session as SessionRow,
    User,
)
from ccat.db.seed import seed_bootstrap
from ccat.services.ports import SendOutcome, SendRequest

pytestmark = pytest.mark.asyncio

#: Where the allowlisted test accounts point.
TEST_EMAILS = {
    "cmendres": "cmendres@example.com",
    "lmboswell": "lmboswell@example.com",
}


class FakeTransport:
    """Capture sends instead of calling Gmail."""

    def __init__(self) -> None:
        """Start with no captured messages and a sent outcome."""
        self.sent: list[SendRequest] = []
        self.outcome = SendOutcome("sent", "fake-message-id", "")

    def send(self, request: SendRequest) -> SendOutcome:
        """Record one message and report the configured outcome.

        Args:
            request: The message to deliver.

        Returns:
            The configured outcome (sent unless a test changes it).
        """
        self.sent.append(request)
        return self.outcome


def _cfg(tmp_path: Path) -> Config:
    """Test config: temp DB, OTP auth mode."""
    base = load_test_cfg(
        excel_file=str(tmp_path / "wb.xlsx"),
        log_file=str(tmp_path / "ccat.log"),
        match_report_csv=str(tmp_path / "report.csv"),
        storage=StorageSpec(
            mode="db",
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'ccat.sqlite3'}",
            artifact_root=str(tmp_path / "artifacts"),
        ),
    )
    return base.model_copy(
        update={
            "api": base.api.model_copy(update={"auth_mode": "otp"}),
        }
    )


def _sync_engine(cfg: Config) -> Any:
    """Open a sync engine on the test database."""
    return create_sync_engine(
        cfg.storage.database_url.replace("sqlite+aiosqlite", "sqlite")
    )


def _seed_emails(cfg: Config) -> None:
    """Give the two bootstrap accounts their allowlist emails."""
    engine = _sync_engine(cfg)
    try:
        with OrmSession(engine) as session:
            for username, email in TEST_EMAILS.items():
                row = session.scalar(
                    select(User).where(User.username == username)
                )
                assert row is not None
                row.email = email
            session.commit()
    finally:
        engine.dispose()


@pytest.fixture
async def app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Any]:
    """One migrated, seeded OTP-mode app with a fake mail transport.

    Args:
        tmp_path: Per-test temporary directory.
        monkeypatch: Injects the fake transport.

    Yields:
        The FastAPI app; the fake transport is at ``app.state.mail``.
    """
    cfg = _cfg(tmp_path)
    run_migrations(cfg.storage.database_url)
    seed_bootstrap(_sync_engine(cfg))
    _seed_emails(cfg)
    mail = FakeTransport()
    monkeypatch.setattr(auth_routes, "_transport", lambda _cfg: mail)
    application = create_app(cfg)
    application.state.mail = mail
    # Fresh limiters per test: OTP tests must not depend on call order.
    application.state.login_limiter = LoginRateLimiter(
        limit=1000, window_seconds=60
    )
    application.state.otp_request_limiter = LoginRateLimiter(
        limit=1000, window_seconds=600
    )
    application.state.otp_verify_limiter = LoginRateLimiter(
        limit=1000, window_seconds=600
    )
    try:
        yield application
    finally:
        await application.state.uow.engine.dispose()


@pytest.fixture
async def client(app: Any) -> AsyncIterator[AsyncClient]:
    """One HTTP client bound to the OTP app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="https://test"
    ) as http:
        yield http


def _code_from(mail: FakeTransport) -> str:
    """Read the 6-digit code out of the last captured email."""
    match = re.search(r">(\d{6})<", mail.sent[-1].html_body)
    assert match is not None
    return match.group(1)


def _wrong(code: str) -> str:
    """Return a deterministic wrong code (never equal to the real one)."""
    return "111111" if code != "111111" else "222222"


def _rows(cfg: Config, model: Any) -> list[Any]:
    """Load every row of one model from the test database."""
    engine = _sync_engine(cfg)
    try:
        with OrmSession(engine) as session:
            return list(session.scalars(select(model)).all())
    finally:
        engine.dispose()


def _newest(cfg: Config, model: Any) -> Any:
    """Load the newest row of one model (by primary key)."""
    return max(_rows(cfg, model), key=lambda row: row.id)


def _user(cfg: Config, username: str) -> Any:
    """Load one user row by username."""
    return next(row for row in _rows(cfg, User) if row.username == username)


async def test_request_code_sends_code(app: Any, client: AsyncClient) -> None:
    """An allowlisted email gets one code email from the configured sender."""
    response = await client.post(
        "/api/v1/auth/request-code",
        json={"email": "CMendres@Example.com"},
    )
    assert response.status_code == 204, response.text
    mail: FakeTransport = app.state.mail
    assert len(mail.sent) == 1
    message = mail.sent[0]
    assert message.to == "cmendres@example.com"
    assert message.sender == app.state.cfg.api.otp_sender_email
    assert message.subject == "Your Copper Country Angel Tree sign-in code"
    assert re.fullmatch(r"\d{6}", _code_from(mail))


async def test_request_code_unknown_email_is_403(
    client: AsyncClient,
) -> None:
    """An email outside the allowlist is told who to contact."""
    response = await client.post(
        "/api/v1/auth/request-code", json={"email": "nobody@example.com"}
    )
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["code"] == "email_not_authorized"
    assert "coppercountryangeltree@gmail.com" in detail["message"]


async def test_verify_code_logs_in_and_records_login(
    app: Any, client: AsyncClient
) -> None:
    """The captured code issues a working session and stamps the login."""
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    code = _code_from(app.state.mail)
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": code},
    )
    assert response.status_code == 204, response.text
    cookie = response.headers["set-cookie"].lower()
    assert "ccat_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "lmboswell"
    user = _user(app.state.cfg, "lmboswell")
    assert user.last_login_at is not None
    assert _newest(app.state.cfg, LoginCode).consumed_at is not None


async def test_wrong_code_is_401_and_counts(
    app: Any, client: AsyncClient
) -> None:
    """A wrong code answers 401 and increments the row's attempts."""
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    code = _code_from(app.state.mail)
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": _wrong(code)},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_code"
    assert _newest(app.state.cfg, LoginCode).attempts == 1


async def test_expired_code_is_401(app: Any, client: AsyncClient) -> None:
    """An expired row answers 401 and is consumed."""
    cfg = app.state.cfg
    code, secret = otp_login_code()
    engine = _sync_engine(cfg)
    try:
        with OrmSession(engine) as session:
            session.add(
                LoginCode(
                    email="lmboswell@example.com",
                    secret=secret,
                    code_hash=hash_otp_code(code),
                    expires_at=datetime.now(UTC) - timedelta(minutes=1),
                    attempts=0,
                    created_at=datetime.now(UTC) - timedelta(minutes=11),
                )
            )
            session.commit()
    finally:
        engine.dispose()
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": code},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_code"
    assert _newest(cfg, LoginCode).consumed_at is not None


async def test_attempt_cap_is_429(app: Any, client: AsyncClient) -> None:
    """Wrong codes beyond the configured cap answer 429."""
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    code = _code_from(app.state.mail)
    cap = app.state.cfg.api.otp_max_attempts
    for _ in range(cap):
        wrong = await client.post(
            "/api/v1/auth/verify-code",
            json={"email": "lmboswell@example.com", "code": _wrong(code)},
        )
        assert wrong.status_code == 401
    capped = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": _wrong(code)},
    )
    assert capped.status_code == 429
    assert capped.json()["detail"]["code"] == "too_many_attempts"


def _session_ttl_hours(cfg: Config) -> float:
    """Return the newest session row's lifetime in hours."""
    rows = [
        row
        for row in _rows(cfg, SessionRow)
        if row.created_at is not None and row.expires_at is not None
    ]
    newest = max(rows, key=lambda row: row.created_at)
    return (newest.expires_at - newest.created_at).total_seconds() / 3600


async def _verify(app: Any, client: AsyncClient, *, remember: bool) -> None:
    """Request and verify one code with the remember flag."""
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={
            "email": "lmboswell@example.com",
            "code": _code_from(app.state.mail),
            "remember": remember,
        },
    )
    assert response.status_code == 204, response.text
    if remember:
        assert "max-age=" in response.headers["set-cookie"].lower()


async def test_remember_me_extends_session(
    app: Any, client: AsyncClient
) -> None:
    """remember=true issues a session lasting the configured 30 days."""
    await _verify(app, client, remember=True)
    cfg = app.state.cfg
    assert _session_ttl_hours(cfg) == pytest.approx(
        cfg.api.remember_days * 24, abs=0.1
    )


async def test_default_session_ttl(app: Any, client: AsyncClient) -> None:
    """remember=false keeps the configured session lifetime."""
    await _verify(app, client, remember=False)
    cfg = app.state.cfg
    assert _session_ttl_hours(cfg) == pytest.approx(
        cfg.api.session_ttl_hours, abs=0.1
    )


async def test_auth_mode(client: AsyncClient) -> None:
    """GET /auth/mode reports the configured mode."""
    response = await client.get("/api/v1/auth/mode")
    assert response.status_code == 200
    assert response.json() == {"auth_mode": "otp"}


async def test_admin_user_patch_roundtrip(app: Any) -> None:
    """Create normalizes email; PATCH renames but never touches email."""
    cfg = app.state.cfg
    dev_app = create_app(
        cfg.model_copy(
            update={
                "api": cfg.api.model_copy(update={"auth_mode": "dev"}),
            }
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=dev_app), base_url="http://test"
    ) as http:
        created = await http.post(
            "/api/v1/users",
            json={"username": "newuser", "email": " NewUser@Example.com "},
        )
        assert created.status_code == 201, created.text
        assert created.json()["email"] == "newuser@example.com"
        assert created.json()["last_login_at"] is None
        user_id = created.json()["id"]
        duplicate = await http.post(
            "/api/v1/users",
            json={
                "username": "otheruser",
                "email": "NEWUSER@example.com",
            },
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["code"] == "conflict"

        renamed = await http.patch(
            f"/api/v1/users/{user_id}", json={"username": "renamed"}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["username"] == "renamed"
        assert renamed.json()["email"] == "newuser@example.com"
        events = [
            event
            for event in _rows(cfg, SecurityAuditEvent)
            if event.action == "user_update"
        ]
        assert events[-1].object_id == "renamed"
        assert events[-1].details["username"] == {
            "from": "newuser",
            "to": "renamed",
        }

        unchanged = await http.patch(
            f"/api/v1/users/{user_id}", json={"username": "renamed"}
        )
        assert unchanged.status_code == 200, unchanged.text
        latest = [
            event
            for event in _rows(cfg, SecurityAuditEvent)
            if event.action == "user_update"
        ][-1]
        assert "username" not in (latest.details or {})

        second = await http.post(
            "/api/v1/users", json={"username": "seconduser"}
        )
        assert second.status_code == 201, second.text
        taken = await http.patch(
            f"/api/v1/users/{second.json()['id']}", json={"username": "renamed"}
        )
        assert taken.status_code == 409, taken.text
        assert taken.json()["detail"]["code"] == "conflict"

        immutable = await http.patch(
            f"/api/v1/users/{user_id}", json={"email": "x@example.com"}
        )
        assert immutable.status_code == 422, immutable.text
    await dev_app.state.uow.engine.dispose()


async def test_dev_login_still_works(app: Any) -> None:
    """The dev no-password route is unchanged in dev mode."""
    cfg = app.state.cfg
    dev_app = create_app(
        cfg.model_copy(
            update={
                "api": cfg.api.model_copy(update={"auth_mode": "dev"}),
            }
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=dev_app), base_url="http://test"
    ) as http:
        response = await http.post(
            "/api/v1/auth/login", json={"username": "lmboswell"}
        )
        assert response.status_code == 204
        me = await http.get("/api/v1/auth/me")
        assert me.json()["username"] == "lmboswell"
    await dev_app.state.uow.engine.dispose()


# ---------------------------------------------------------------------------
# Hardening: schema exposure, single active code, mail outcome, limits.
# ---------------------------------------------------------------------------


def _dev_app(app: Any) -> Any:
    """Build a dev-mode app sharing the test database."""
    cfg = app.state.cfg
    return create_app(
        cfg.model_copy(
            update={
                "api": cfg.api.model_copy(update={"auth_mode": "dev"}),
            }
        )
    )


async def test_docs_hidden_outside_dev(app: Any, client: AsyncClient) -> None:
    """The schema/docs URLs answer 404 in otp mode, 200 in dev mode."""
    for path in ("/api/v1/docs", "/api/v1/openapi.json"):
        assert (await client.get(path)).status_code == 404
    dev_app = _dev_app(app)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=dev_app), base_url="http://test"
        ) as http:
            for path in ("/api/v1/docs", "/api/v1/openapi.json"):
                assert (await http.get(path)).status_code == 200
    finally:
        await dev_app.state.uow.engine.dispose()


async def test_second_code_invalidates_first(
    app: Any, client: AsyncClient
) -> None:
    """Requesting a code retires the earlier unconsumed one."""
    first_request = await client.post(
        "/api/v1/auth/request-code",
        json={"email": "lmboswell@example.com"},
    )
    assert first_request.status_code == 204, first_request.text
    first = _code_from(app.state.mail)
    second_request = await client.post(
        "/api/v1/auth/request-code",
        json={"email": "lmboswell@example.com"},
    )
    assert second_request.status_code == 204, second_request.text
    second = _code_from(app.state.mail)
    stale = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": first},
    )
    assert stale.status_code == 401
    fresh = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": second},
    )
    assert fresh.status_code == 204, fresh.text


async def test_success_invalidates_other_codes(
    app: Any, client: AsyncClient
) -> None:
    """A successful sign-in consumes every outstanding row for the email."""
    cfg = app.state.cfg
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    code, secret = otp_login_code()
    engine = _sync_engine(cfg)
    try:
        with OrmSession(engine) as session:
            session.add(
                LoginCode(
                    email="lmboswell@example.com",
                    secret=secret,
                    code_hash=hash_otp_code(code),
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                    attempts=0,
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
    finally:
        engine.dispose()
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": code},
    )
    assert response.status_code == 204, response.text
    rows = sorted(_rows(cfg, LoginCode), key=lambda row: row.id)
    assert rows
    assert all(row.consumed_at is not None for row in rows)


async def test_rejected_send_is_503_and_code_unusable(
    app: Any, client: AsyncClient
) -> None:
    """A rejected mail outcome answers 503 and the code never works."""
    mail: FakeTransport = app.state.mail
    mail.outcome = SendOutcome("rejected", "", "provider said no")
    response = await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "mail_unavailable"
    assert "coppercountryangeltree@gmail.com" in detail["message"]
    assert "provider said no" not in response.text
    assert _newest(app.state.cfg, LoginCode).consumed_at is not None
    verify = await client.post(
        "/api/v1/auth/verify-code",
        json={
            "email": "lmboswell@example.com",
            "code": _code_from(mail),
        },
    )
    assert verify.status_code == 401


async def test_request_code_email_limit_is_429(
    app: Any, client: AsyncClient
) -> None:
    """Per-email request-code attempts are capped at five per ten minutes."""
    app.state.otp_request_limiter = LoginRateLimiter(
        limit=1, window_seconds=600
    )
    first = await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    assert first.status_code == 204, first.text
    second = await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    assert second.status_code == 429
    detail = second.json()["detail"]
    assert detail["code"] == "rate_limited"
    assert detail["message"] == (
        "too many attempts; wait a few minutes and retry"
    )


async def test_failed_verify_is_audited(app: Any, client: AsyncClient) -> None:
    """A wrong code writes a login_failed event with its reason."""
    cfg = app.state.cfg
    await client.post(
        "/api/v1/auth/request-code", json={"email": "lmboswell@example.com"}
    )
    response = await client.post(
        "/api/v1/auth/verify-code",
        json={
            "email": "lmboswell@example.com",
            "code": _wrong(_code_from(app.state.mail)),
        },
    )
    assert response.status_code == 401
    events = [
        event
        for event in _rows(cfg, SecurityAuditEvent)
        if event.action == "login_failed"
    ]
    assert events
    assert events[-1].object_id == "lmboswell@example.com"
    assert events[-1].object_type == "user"
    assert (events[-1].details or {})["reason"] == "invalid_code"


async def test_malformed_login_input_is_422(client: AsyncClient) -> None:
    """Bad email shape and non-6-digit codes are request validation errors."""
    bad_email = await client.post(
        "/api/v1/auth/request-code", json={"email": "not-an-email"}
    )
    assert bad_email.status_code == 422
    bad_code = await client.post(
        "/api/v1/auth/verify-code",
        json={"email": "lmboswell@example.com", "code": "12ab"},
    )
    assert bad_code.status_code == 422


async def test_padded_input_is_trimmed_not_rejected(
    client: AsyncClient, app: Any
) -> None:
    """Whitespace around the email/code is trimmed before validation."""
    response = await client.post(
        "/api/v1/auth/request-code",
        json={"email": "  Lmboswell@Example.com  "},
    )
    assert response.status_code == 204
    async with app.state.uow.session() as session:
        rows = (
            await session.scalars(
                select(LoginCode).order_by(LoginCode.id.desc()).limit(1)
            )
        ).all()
    assert rows[0].email == "lmboswell@example.com"


async def test_security_headers(client: AsyncClient) -> None:
    """Every API response carries the fixed security headers."""
    response = await client.get("/api/v1/auth/mode")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["cache-control"] == "no-store"


async def test_cookie_secure_override(app: Any, client: AsyncClient) -> None:
    """cookie_secure=False drops the Secure flag even in otp mode."""
    cfg = app.state.cfg
    plain_app = create_app(
        cfg.model_copy(
            update={
                "api": cfg.api.model_copy(update={"cookie_secure": False}),
            }
        )
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=plain_app), base_url="http://test"
        ) as http:
            await http.post(
                "/api/v1/auth/request-code",
                json={"email": "lmboswell@example.com"},
            )
            response = await http.post(
                "/api/v1/auth/verify-code",
                json={
                    "email": "lmboswell@example.com",
                    "code": _code_from(app.state.mail),
                },
            )
            assert response.status_code == 204, response.text
            assert "secure" not in response.headers["set-cookie"].lower()
    finally:
        await plain_app.state.uow.engine.dispose()
