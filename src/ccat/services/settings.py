"""Settings service: read and guarded-write the database settings row.

The config loader and the API/worker call these functions instead of
touching the table.  Every call uses a short-lived sync engine derived
from an async or sync SQLAlchemy URL, so a settings read never opens a
long-lived pool.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ccat.db.engine import create_sync_engine, sync_url_from
from ccat.db.settings import SettingsRepository

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ccat.db.settings import SettingsSnapshot

logger = logging.getLogger(__name__)


def read_settings(url: str) -> SettingsSnapshot | None:
    """Read the stored settings tree and version.

    Args:
        url: Async or sync SQLAlchemy URL of the database.

    Returns:
        The snapshot, or None when the row or table is missing or the
        database cannot be read.
    """
    engine = create_sync_engine(sync_url_from(url))
    try:
        with Session(engine) as session:
            return SettingsRepository(session).get_snapshot()
    except SQLAlchemyError:
        logger.warning(
            "settings row unreadable; falling back to the seed file",
            exc_info=True,
        )
        return None
    finally:
        engine.dispose()


def read_settings_version(url: str) -> int | None:
    """Read the stored settings ``row_version`` only.

    Args:
        url: Async or sync SQLAlchemy URL of the database.

    Returns:
        The version, or None when the row or table is missing or the
        database cannot be read.
    """
    engine = create_sync_engine(sync_url_from(url))
    try:
        with Session(engine) as session:
            return SettingsRepository(session).get_version()
    except SQLAlchemyError:
        logger.warning(
            "settings version unreadable; keeping the running config",
            exc_info=True,
        )
        return None
    finally:
        engine.dispose()


def write_settings(
    url: str,
    value: Mapping[str, Any],
    seen_version: int,
    updated_by: str,
) -> int:
    """Guarded-save the settings tree and append its history row.

    Args:
        url: Async or sync SQLAlchemy URL of the database.
        value: The complete settings tree to store.
        seen_version: The ``row_version`` the editor loaded.
        updated_by: Attribution identity of the save.

    Returns:
        The new ``row_version``.

    Raises:
        StaleSettingsError: When another save already bumped the row.
    """
    engine = create_sync_engine(sync_url_from(url))
    try:
        with Session(engine) as session:
            return SettingsRepository(session).save(
                value, seen_version, updated_by
            )
    finally:
        engine.dispose()


__all__ = ["read_settings", "read_settings_version", "write_settings"]
