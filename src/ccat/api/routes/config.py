"""Admin configuration editing routes (admin only).

The pipeline configuration lives in the ``settings`` row.  This router
hands the settings UI the effective tree (the row's values over the
model's defaults), validates an edited copy against the configuration
contract, guarded-saves it against the ``row_version`` the editor
loaded, and swaps the running configuration so a change takes effect
without a restart.

Reading and writing the row is deliberately separate from the
in-memory configuration: the row is the artifact operators edit, and
the in-memory copy is what the request handlers use.  The swap is what
connects the two.
"""

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request

from ccat.api.auth import AuthUser, record_event, require_csrf
from ccat.api.auth import require_roles
from ccat.api.dto import ConfigSaveRequest
from ccat.api.errors import ApiError
from ccat.config import (
    ConfigError,
    effective_config,
    save_config,
    settings_from_db,
)
from ccat.db.engine import create_async_engine
from ccat.db.settings import SETTINGS_KEY, StaleSettingsError
from ccat.db.uow import UnitOfWork
from ccat.services.settings import read_settings_version

if TYPE_CHECKING:
    from ccat.config import Config

logger = logging.getLogger("ccat.api")

router = APIRouter(
    prefix="/config",
    tags=["config"],
    dependencies=[Depends(require_roles("admin"))],
)


async def _reload_database(
    request: Request, previous: "Config", current: "Config"
) -> None:
    """Point the app at the configured database after a URL change.

    Every other setting is read from ``app.state.cfg`` per request, so
    only the database needs its engine rebuilt.

    Args:
        request: The current request.
        previous: The configuration in force before the save.
        current: The configuration in force after the save.
    """
    if current.storage.database_url == previous.storage.database_url:
        return
    old_uow = request.app.state.uow
    request.app.state.uow = UnitOfWork(
        create_async_engine(current.storage.database_url)
    )
    await old_uow.engine.dispose()
    logger.info("configuration changed the database URL; engine swapped")


def _settings_version(request: Request) -> int:
    """Return the current settings ``row_version``.

    Args:
        request: The current request.

    Returns:
        The stored version, or 0 when no row is readable yet.
    """
    version = read_settings_version(request.app.state.cfg.storage.database_url)
    return version if version is not None else 0


@router.get("")
async def get_config(request: Request) -> dict[str, Any]:
    """Return the configuration tree the settings UI edits.

    The tree is the row's own values over the model's defaults, so
    every known setting appears — including the ones the row leaves
    implicit — and any setting added later appears without a frontend
    change.

    Args:
        request: The current request.

    Returns:
        ``{"path": ..., "config": {...}, "row_version": ...}`` with the
        merged tree and the version the editor must send back on save.
        The path is the seed file in file mode, and ``None`` in
        database mode where the settings row is the source of truth.
    """
    tree, dropped = effective_config(None, request.app.state.cfg)
    if dropped:
        logger.warning(
            "settings row holds keys the contract does not know; they"
            " are not editable: %s",
            ", ".join(dropped),
        )
    db_mode = settings_from_db()
    return {
        "path": None if db_mode else request.app.state.config_path,
        "config": tree,
        "row_version": _settings_version(request),
    }


@router.put("")
async def put_config(
    body: ConfigSaveRequest,
    request: Request,
    _admin: AuthUser = Depends(require_roles("admin")),
    _csrf: None = Depends(require_csrf),
) -> dict[str, Any]:
    """Validate, guarded-save, and reload the configuration row.

    A rejected configuration leaves the row untouched: the contract is
    checked before anything is written.

    Args:
        body: The complete configuration mapping and the version it
            was loaded at.
        request: The current request.
        _admin: Admin guard (also the save's attribution).
        _csrf: CSRF guard.

    Returns:
        ``{"path": ..., "config": {...}, "row_version": ...}`` with the
        saved tree.

    Raises:
        ApiError: 422 when the configuration violates the contract;
            409 when another save already bumped the row; 500 when the
            row cannot be written.
    """
    try:
        cfg = save_config(
            None,
            body.config,
            seen_version=body.row_version,
            updated_by=_admin.username,
        )
    except StaleSettingsError as error:
        tree, _ = effective_config(None, request.app.state.cfg)
        raise ApiError(
            409,
            "settings_stale",
            "settings changed on the server since you loaded them",
            config=tree,
            row_version=error.row_version or 0,
            errors=[],
        ) from error
    except ConfigError as error:
        if error.errors:
            raise ApiError(
                422, "invalid_config", str(error), errors=error.errors
            ) from error
        logger.error("settings row not writable: %s", error)
        raise ApiError(
            500,
            "config_write_failed",
            "the configuration could not be written",
        ) from error
    previous = request.app.state.cfg
    request.app.state.cfg = cfg
    await record_event(
        request.app.state.uow.session_factory,
        "config_update",
        user_id=_admin.id,
        object_type="config",
        object_id=SETTINGS_KEY,
        details={"sections": sorted(body.config)},
    )
    await _reload_database(request, previous, cfg)
    tree, _ = effective_config(None, cfg)
    version = _settings_version(request)
    logger.info(
        "configuration saved to the settings row (row_version %s)", version
    )
    return {
        "path": None if settings_from_db() else request.app.state.config_path,
        "config": tree,
        "row_version": version,
    }


__all__ = ["router"]
