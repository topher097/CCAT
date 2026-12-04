"""Auth routes: dev login, OTP email login, logout, me.

The dev no-password path (D2) is unchanged.  Email one-time-code login
adds three unauthenticated routes: ``request-code`` (allowlisted email
receives a 6-digit code from the Gmail transport dispatch already uses),
``verify-code`` (single-use code, attempts capped, session issued with
the optional 30-day "remember me" lifetime), and ``mode`` (the SPA picks
the right login form).  No CSRF guard on either login step: there is no
session yet; the rate limiter protects them.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, field_validator, Field
from sqlalchemy import select, update

from ccat.api.auth import (
    CSRF_HEADER,
    SESSION_COOKIE,
    AuthUser,
    adapter_for,
    current_user,
    hash_otp_code,
    issue_session,
    otp_login_code,
    record_event,
    require_csrf,
    verify_otp_code,
)
from ccat.api.dto import MePatch, MeView
from ccat.api.errors import ApiError
from ccat.api.routes.dispatch import _transport
from ccat.db.models import LoginCode
from ccat.db.models import User
from ccat.db.models import Session as SessionRow
from ccat.mail import MailError
from ccat.services.ports import SendRequest

if TYPE_CHECKING:
    from ccat.api.dto import Theme
    from ccat.config import Config
    from ccat.db.uow import UnitOfWork

router = APIRouter(prefix="/auth", tags=["auth"])

#: The contact address an unauthorized email is told to write.
CONTACT_EMAIL = "coppercountryangeltree@gmail.com"

#: Subject of the sign-in code email.
CODE_SUBJECT = "Your Copper Country Angel Tree sign-in code"

#: Email shape accepted by the code request/verify bodies.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

#: Error message for a mail delivery attempt that did not succeed.
MAIL_FAILED_MESSAGE = (
    f"the sign-in email could not be sent; try again or contact {CONTACT_EMAIL}"
)


class LoginRequest(BaseModel):
    """Dev login body: username only (no-password accounts, D2)."""

    model_config = ConfigDict(extra="forbid")

    username: str


class RequestCodeRequest(BaseModel):
    """Request-code body: the allowlisted email."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, value: object) -> object:
        """Trim surrounding whitespace before pattern validation."""
        return value.strip() if isinstance(value, str) else value


class VerifyCodeRequest(BaseModel):
    """Verify-code body: email, the 6-digit code, and remember box."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    code: str = Field(pattern=r"^\d{6}$")
    remember: bool = False

    @field_validator("email", "code", mode="before")
    @classmethod
    def _strip_fields(cls, value: object) -> object:
        """Trim surrounding whitespace before pattern validation."""
        return value.strip() if isinstance(value, str) else value


class ModeView(BaseModel):
    """The configured auth mode, so the SPA renders the right form."""

    auth_mode: str


async def _client_ip(request: Request) -> str:
    """Return the client host for rate limiting.

    Args:
        request: The current request.

    Returns:
        The client host string.
    """
    return request.client.host if request.client else "unknown"


def _normalize_email(email: str) -> str:
    """Normalize one email for the allowlist lookup.

    Args:
        email: The raw address.

    Returns:
        The lowercased, stripped address.
    """
    return email.strip().lower()


def _cookie_secure(cfg: "Config") -> bool:
    """Whether the session cookie carries the Secure flag.

    Args:
        cfg: Pipeline configuration.

    Returns:
        The explicit ``api.cookie_secure`` override, else True whenever
        the auth mode is not ``dev``.
    """
    if cfg.api.cookie_secure is not None:
        return cfg.api.cookie_secure
    return cfg.api.auth_mode != "dev"


def _expired_at(expires_at: datetime | None, now: datetime) -> bool:
    """Whether a login code's expiry passed (naive = UTC, SQLite).

    Args:
        expires_at: The row's expiry.
        now: The current UTC instant.

    Returns:
        True when expired.
    """
    if expires_at is None:
        return False
    expires = expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return expires <= now


@router.post("/login", status_code=204)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
) -> Response:
    """Log in via the dev no-password adapter (204 + session cookie).

    No CSRF guard: there is no session yet (the rate limiter protects
    the endpoint); the session cookie issued here is authenticated on
    later mutations via :func:`require_csrf`.

    Args:
        body: The username.
        request: The current request.
        response: The response receiving the cookie.

    Returns:
        An empty 204 response.

    Raises:
        ApiError: 403 when auth mode is not ``dev`` (with guidance);
            401 for unknown/inactive/non-dev users; 429 over the rate
            limit.
    """
    cfg = request.app.state.cfg
    uow: UnitOfWork = request.app.state.uow
    if cfg.api.auth_mode != "dev":
        raise ApiError(
            403,
            "auth_mode",
            "passwordless login is enabled only for development;"
            " configure a production identity adapter (D2)",
        )
    limiter = request.app.state.login_limiter
    if not limiter.check(await _client_ip(request)):
        raise ApiError(429, "rate_limited", "too many login attempts")
    adapter = adapter_for(cfg)
    user_id: int | None = None
    username = body.username.strip()
    token: str | None = None
    async with uow.session() as session:
        user = await adapter.authenticate(session, username)
        if user is not None:
            user_id = user.id
            username = user.username
            token, _row = await issue_session(session, cfg, user)
    # Events write on their own connection only after the request
    # session committed (SQLite: one writer at a time).
    await record_event(
        uow.session_factory,
        "login" if token else "login_failed",
        user_id=user_id,
        object_type="user",
        object_id=username,
        details=None if token else {"reason": "unknown_or_inactive"},
    )
    if token is None:
        raise ApiError(401, "unauthenticated", "unknown or inactive user")
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(cfg),
        path="/",
    )
    response.status_code = 204
    return response


@router.get("/mode", response_model=ModeView)
async def mode(request: Request) -> ModeView:
    """Return the configured auth mode.

    Args:
        request: The current request.

    Returns:
        The mode the SPA should render a login form for.
    """
    return ModeView(auth_mode=request.app.state.cfg.api.auth_mode)


@router.post("/request-code", status_code=204)
async def request_code(body: RequestCodeRequest, request: Request) -> Response:
    """Email one 6-digit sign-in code to an allowlisted account.

    Args:
        body: The requested email.
        request: The current request.

    Returns:
        An empty 204 response.

    Raises:
        ApiError: 403 for an email outside the allowlist; 429 over the
            rate limit; 503 when the mail account is not usable.
    """
    cfg = request.app.state.cfg
    uow: UnitOfWork = request.app.state.uow
    limiter = request.app.state.login_limiter
    if not limiter.check(await _client_ip(request)):
        raise ApiError(429, "rate_limited", "too many login attempts")
    email = _normalize_email(body.email)
    if not request.app.state.otp_request_limiter.check(email):
        raise ApiError(
            429,
            "rate_limited",
            "too many attempts; wait a few minutes and retry",
        )
    code_row_id: int
    async with uow.session() as session:
        user = await adapter_for(cfg).authenticate(session, email)
        if user is None:
            raise ApiError(
                403,
                "email_not_authorized",
                f"{email} cannot sign in; contact {CONTACT_EMAIL}"
                " to request access",
            )
        code, secret = otp_login_code()
        now = datetime.now(UTC)
        # One active code per email: an older unconsumed code stops
        # working as soon as a new one is requested.
        await session.execute(
            update(LoginCode)
            .where(
                LoginCode.email == email,
                LoginCode.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        row = LoginCode(
            email=email,
            secret=secret,
            code_hash=hash_otp_code(code),
            expires_at=now + timedelta(minutes=cfg.api.otp_code_ttl_minutes),
            attempts=0,
            created_at=now,
        )
        session.add(row)
        await session.flush()
        code_row_id = row.id
    await record_event(
        uow.session_factory,
        "otp_requested",
        object_type="user",
        object_id=email,
    )
    mail = SendRequest(
        sender=cfg.api.otp_sender_email,
        sender_name=cfg.dispatch.sender_name,
        reply_to=cfg.dispatch.reply_to,
        to=email,
        bcc=(),
        subject=CODE_SUBJECT,
        html_body=(
            "<p>Your Copper Country Angel Tree sign-in code is:</p>"
            f'<p style="font-size:24px;font-weight:bold;'
            f'letter-spacing:4px">{code}</p>'
            f"<p>It expires in {cfg.api.otp_code_ttl_minutes} minutes."
            " If you did not request it, ignore this email.</p>"
        ),
        message_id=f"<{uuid.uuid4().hex}@ccat.local>",
        attachments=(),
    )
    try:
        outcome = _transport(cfg).send(mail)
    except MailError as error:
        raise ApiError(503, "mail_unavailable", str(error)) from error
    if outcome.state != "sent":
        # A code that never reached the recipient must not be usable.
        now = datetime.now(UTC)
        async with uow.session() as session:
            await session.execute(
                update(LoginCode)
                .where(LoginCode.id == code_row_id)
                .values(consumed_at=now)
            )
        raise ApiError(503, "mail_unavailable", MAIL_FAILED_MESSAGE)
    return Response(status_code=204)


@router.post("/verify-code", status_code=204)
async def verify_code(
    body: VerifyCodeRequest, request: Request, response: Response
) -> Response:
    """Verify one emailed code and issue a session.

    Args:
        body: The email, the code, and the "remember me" box.
        request: The current request.
        response: The response receiving the cookie.

    Returns:
        An empty 204 response.

    Raises:
        ApiError: 401 for an unknown, wrong, or expired code; 429 when
            the code's attempt cap or the rate limit is reached.
    """
    cfg = request.app.state.cfg
    uow: UnitOfWork = request.app.state.uow
    limiter = request.app.state.login_limiter
    if not limiter.check(await _client_ip(request)):
        raise ApiError(429, "rate_limited", "too many login attempts")
    email = _normalize_email(body.email)
    if not request.app.state.otp_verify_limiter.check(email):
        raise ApiError(
            429,
            "rate_limited",
            "too many attempts; wait a few minutes and retry",
        )
    token: str | None = None
    user_id: int | None = None
    username = email
    failure: str | None = None
    async with uow.session() as session:
        row = await session.scalar(
            select(LoginCode)
            .where(
                LoginCode.email == email,
                LoginCode.consumed_at.is_(None),
            )
            .order_by(LoginCode.id.desc())
            .limit(1)
        )
        now = datetime.now(UTC)
        if row is None:
            failure = "no_code"
        elif _expired_at(row.expires_at, now):
            row.consumed_at = now
            failure = "expired"
        elif row.attempts >= cfg.api.otp_max_attempts:
            row.consumed_at = now
            failure = "too_many_attempts"
        elif not verify_otp_code(row.secret, body.code.strip(), row.code_hash):
            row.attempts += 1
            failure = "invalid_code"
        else:
            user = await adapter_for(cfg).authenticate(session, email)
            if user is None:
                row.consumed_at = now
                failure = "unknown_user"
            else:
                row.consumed_at = now
                # A successful sign-in retires every other outstanding
                # code the email may have requested.
                await session.execute(
                    update(LoginCode)
                    .where(
                        LoginCode.email == email,
                        LoginCode.consumed_at.is_(None),
                        LoginCode.id != row.id,
                    )
                    .values(consumed_at=now)
                )
                token, _session_row = await issue_session(
                    session,
                    cfg,
                    user,
                    ttl_hours=(
                        cfg.api.remember_days * 24 if body.remember else None
                    ),
                )
                user.last_login_at = now
                user_id = user.id
                username = user.username
    # The audit event writes on its own connection after the request
    # session committed (SQLite: one writer at a time).
    if failure is not None:
        await record_event(
            uow.session_factory,
            "login_failed",
            object_type="user",
            object_id=email,
            details={"reason": failure},
        )
        if failure == "too_many_attempts":
            raise ApiError(
                429,
                "too_many_attempts",
                "too many wrong codes; request a new code",
            )
        raise ApiError(
            401, "invalid_code", "the sign-in code is invalid or expired"
        )
    await record_event(
        uow.session_factory,
        "login",
        user_id=user_id,
        object_type="user",
        object_id=username,
        details={"remember": body.remember},
    )
    assert token is not None  # every failure path raised above
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(cfg),
        path="/",
        max_age=cfg.api.remember_days * 86400 if body.remember else None,
    )
    response.status_code = 204
    return response


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    user: AuthUser = Depends(current_user),
    _csrf: None = Depends(require_csrf),
) -> Response:
    """Revoke the session and clear the cookie (204).

    Args:
        request: The current request.
        response: The response clearing the cookie.
        user: The authenticated identity.
        _csrf: CSRF guard.

    Returns:
        An empty 204 response.
    """
    uow: UnitOfWork = request.app.state.uow
    if user.session_id is not None:
        async with uow.session() as session:
            row = await session.get(SessionRow, user.session_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = datetime.now(UTC)
    await record_event(
        uow.session_factory,
        "logout",
        user_id=user.id,
        object_type="user",
        object_id=user.username,
    )
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request.app.state.cfg),
    )
    response.status_code = 204
    return response


@router.get("/me", response_model=MeView)
async def me(request: Request) -> MeView:
    """Return the session status: identity when signed in, else 200.

    The anonymous answer is ``authenticated=False`` rather than 401:
    the SPA probes this route on every cold load and on the login
    page, and those probes must not look like failed authorization.

    Args:
        request: The current request.

    Returns:
        The identity view (the CSRF token is same-origin-readable by
        design; the session cookie itself is HttpOnly), or the
        anonymous status.
    """
    try:
        user = await current_user(request)
    except ApiError:
        return MeView(authenticated=False)
    uow: UnitOfWork = request.app.state.uow
    theme: Theme | None = None
    async with uow.session() as session:
        row = await session.get(User, user.id)
        if row is not None:
            theme = cast("Theme | None", row.theme)
    return MeView(
        authenticated=True,
        username=user.username,
        roles=user.roles,
        csrf_token=user.csrf_token,
        theme=theme,
    )


@router.patch("/me", response_model=MeView)
async def patch_me(
    body: MePatch,
    request: Request,
    user: AuthUser = Depends(current_user),
    _csrf: None = Depends(require_csrf),
) -> MeView:
    """Update the current account's UI theme (self-service only).

    Args:
        body: The theme patch; ``None`` clears the stored choice back
            to the system default, an omitted field leaves it alone.
        request: The current request.
        user: The authenticated identity.
        _csrf: CSRF guard.

    Returns:
        The refreshed identity view.

    Raises:
        ApiError: 401 unauthenticated; 403 bad/missing CSRF header;
            404 when the account row is missing.
    """
    uow: UnitOfWork = request.app.state.uow
    async with uow.session() as session:
        row = await session.get(User, user.id)
        if row is None:
            raise ApiError(404, "not_found", "account not found")
        if "theme" in body.model_fields_set:
            row.theme = body.theme
        theme = cast("Theme | None", row.theme)
    return MeView(
        authenticated=True,
        username=user.username,
        roles=user.roles,
        csrf_token=user.csrf_token,
        theme=theme,
    )


__all__ = ["CSRF_HEADER", "router"]
