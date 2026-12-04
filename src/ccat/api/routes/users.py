"""Admin user management routes (refactor §5.2, §8, D1)."""

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select, update

from ccat.api.auth import ROLES, AuthUser, record_event, require_csrf
from ccat.api.auth import require_roles
from ccat.api.dto import UserCreate, UserPatch, UserView
from ccat.api.errors import ApiError
from ccat.db.models import Base, User

if TYPE_CHECKING:
    from ccat.db.uow import UnitOfWork

router = APIRouter(
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(require_roles("admin"))],
)


def _normalize_email(email: str | None) -> str | None:
    """Normalize one email for storage (lowercase, stripped).

    Args:
        email: The raw email, or None.

    Returns:
        The normalized address, or None for blank/absent input.
    """
    if email is None:
        return None
    return email.strip().lower() or None


def _view(user: User) -> UserView:
    """Render one user row.

    Args:
        user: The user ORM row.

    Returns:
        The user view.
    """
    return UserView(
        id=user.id,
        username=user.username,
        email=user.email,
        last_login_at=(
            user.last_login_at.isoformat() if user.last_login_at else None
        ),
        active=user.active,
        roles=list(user.roles or []),
        dev_no_password=user.dev_no_password,
    )


async def _get_user(session: Any, user_id: int) -> User:
    """Load one user row or raise 404.

    Args:
        session: The async session.
        user_id: The user id.

    Returns:
        The user row.

    Raises:
        ApiError: 404 when absent.
    """
    row = await session.get(User, user_id)
    if row is None:
        raise ApiError(404, "user_not_found", f"user {user_id} not found")
    return row


@router.get("", response_model=list[UserView])
async def list_users(request: Request) -> list[UserView]:
    """List all staff accounts (admin only).

    Args:
        request: The current request.

    Returns:
        Every user.
    """
    uow: UnitOfWork = request.app.state.uow
    async with uow.session() as session:
        rows = (await session.scalars(select(User).order_by(User.id))).all()
        return [_view(row) for row in rows]


@router.post("", response_model=UserView, status_code=201)
async def create_user(
    body: UserCreate,
    request: Request,
    _admin: AuthUser = Depends(require_roles("admin")),
    _csrf: None = Depends(require_csrf),
) -> UserView:
    """Create one staff account (admin only; audited).

    Args:
        body: The account fields.
        request: The current request.
        _admin: Admin guard.
        _csrf: CSRF guard.

    Returns:
        The created account view.
    """
    uow: UnitOfWork = request.app.state.uow
    async with uow.session() as session:
        exists = await session.scalar(
            select(User).where(User.username == body.username)
        )
        if exists is not None:
            raise ApiError(
                409, "conflict", f"user {body.username!r} already exists"
            )
        email = _normalize_email(body.email)
        if email is not None and await session.scalar(
            select(User).where(User.email == email)
        ):
            raise ApiError(
                409, "conflict", f"email {email!r} is already in use"
            )
        if any(role not in ROLES for role in body.roles):
            raise ApiError(422, "invalid_input", "unknown role name")
        user = User(
            username=body.username,
            email=email,
            roles=list(body.roles),
            active=body.active,
            dev_no_password=False,
        )
        session.add(user)
        await session.flush()
        view = _view(user)
        new_username = user.username
    await record_event(
        uow.session_factory,
        "user_create",
        user_id=_admin.id,
        object_type="user",
        object_id=new_username,
        details={"roles": list(body.roles)},
    )
    return view


@router.patch("/{user_id}", response_model=UserView)
async def patch_user(
    user_id: int,
    body: UserPatch,
    request: Request,
    _admin: AuthUser = Depends(require_roles("admin")),
    _csrf: None = Depends(require_csrf),
) -> UserView:
    """Patch one account's username, active flag, roles, or dev flag (admin).

    Email is immutable; it is the OTP login identity.
    An admin cannot deactivate their own account (lockout guard).

    Args:
        user_id: The target user id.
        body: The patch (omitted fields unchanged).
        request: The current request.
        _admin: Admin guard.
        _csrf: CSRF guard.

    Returns:
        The updated account view.

    Raises:
        ApiError: 404 unknown user; 409 self-deactivation or name in use.
    """
    uow: UnitOfWork = request.app.state.uow
    async with uow.session() as session:
        user = await _get_user(session, user_id)
        old_username = user.username
        provided = body.model_fields_set
        if "username" in provided:
            username = (body.username or "").strip()
            if not username:
                raise ApiError(422, "invalid_input", "username cannot be blank")
            taken = await session.scalar(
                select(User).where(
                    User.username == username, User.id != user.id
                )
            )
            if taken is not None:
                raise ApiError(
                    409, "conflict", f"username {username!r} is already in use"
                )
            user.username = username
        if "roles" in provided and body.roles is not None:
            if any(role not in ROLES for role in body.roles):
                raise ApiError(422, "invalid_input", "unknown role name")
            user.roles = list(body.roles)
        if "active" in provided and body.active is not None:
            if not body.active and user.id == _admin.id:
                raise ApiError(
                    409, "conflict", "you cannot deactivate your own account"
                )
            user.active = body.active
        if "dev_no_password" in provided and body.dev_no_password is not None:
            user.dev_no_password = body.dev_no_password
        session.add(user)
        view = _view(user)
        target_username = user.username
        details: dict[str, Any] = {"fields": sorted(provided)}
        if "username" in provided and target_username != old_username:
            details["username"] = {"from": old_username, "to": target_username}
    await record_event(
        uow.session_factory,
        "user_update",
        user_id=_admin.id,
        object_type="user",
        object_id=target_username,
        details=details,
    )
    return view


@router.delete("/{user_id}", status_code=204)
async def delete_user(
    user_id: int,
    request: Request,
    _admin: AuthUser = Depends(require_roles("admin")),
    _csrf: None = Depends(require_csrf),
) -> None:
    """Delete one inactive staff account (admin only; audited).

    An admin cannot delete their own account (lockout guard), and an
    active account must be deactivated first. User references are
    plain FKs, so session rows are deleted and nullable actor
    snapshots are cleared before the row goes.

    Args:
        user_id: The target user id.
        request: The current request.
        _admin: Admin guard.
        _csrf: CSRF guard.

    Raises:
        ApiError: 404 unknown user; 409 active or self-deletion.
    """
    uow: UnitOfWork = request.app.state.uow
    async with uow.session() as session:
        user = await _get_user(session, user_id)
        if user.id == _admin.id:
            raise ApiError(
                409, "conflict", "you cannot delete your own account"
            )
        if user.active:
            raise ApiError(
                409, "conflict", "deactivate the account before deleting it"
            )
        username = user.username
        for table in Base.metadata.sorted_tables:
            for column in table.columns:
                if not any(
                    fk.column.table.name == "users"
                    for fk in column.foreign_keys
                ):
                    continue
                if column.nullable:
                    await session.execute(
                        update(table)
                        .where(column == user_id)
                        .values({column.name: None})
                    )
                else:
                    await session.execute(
                        delete(table).where(column == user_id)
                    )
        await session.delete(user)
    await record_event(
        uow.session_factory,
        "user_delete",
        user_id=_admin.id,
        object_type="user",
        object_id=username,
        details={"active": False},
    )


__all__ = ["router"]
