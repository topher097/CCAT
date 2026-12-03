"""The singleton settings row and its append-only history.

``settings`` holds one JSON document (the full application-config tree)
under the key ``'current'``.  Writes are guarded by ``row_version``: the
update only matches the version the editor saw, so two concurrent saves
cannot silently overwrite each other.  A successful save appends the
saved document to ``settings_history`` in the same transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select, update

from ccat.db.errors import DbStoreError
from ccat.db.models import Setting, SettingHistory, User

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.orm import Session

#: The singleton row's primary key.
SETTINGS_KEY = "current"


def _actor_id(session: Session, username: str | None) -> int | None:
    """Resolve one username to its user id; None for system/migration actors.

    Args:
        session: The sync session owning the write.
        username: Username snapshot being written, or None.

    Returns:
        The matching ``users.id``, or None when the snapshot is missing,
        not a user row, or a reserved system/migration identity.
    """
    if username is None or username in {"system", "migration"}:
        return None
    return session.scalar(select(User.id).where(User.username == username))


@dataclass(frozen=True)
class SettingsSnapshot:
    """One read of the settings row."""

    value: dict[str, Any]
    row_version: int
    updated_by: str


class StaleSettingsError(DbStoreError):
    """A save carried a ``row_version`` that is no longer current.

    Carries the stored tree and version so the caller can return them
    to the editor for a reload-and-reapply.
    """

    def __init__(
        self, value: dict[str, Any] | None, row_version: int | None
    ) -> None:
        """Initialize the error.

        Args:
            value: The stored settings tree, when a row exists.
            row_version: The stored row's version, when a row exists.
        """
        self.value = value
        self.row_version = row_version
        detail = (
            f" (row_version {row_version})"
            if row_version is not None
            else " (no settings row)"
        )
        super().__init__(
            f"settings were changed by another editor{detail};"
            " reload and reapply the change"
        )


class SettingsRepository:
    """Read and guarded-write the settings row over one sync session."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to a session.

        Args:
            session: An open sync session.
        """
        self.session = session

    def _row(self) -> Setting | None:
        """Return the stored singleton row, when present."""
        return self.session.get(Setting, SETTINGS_KEY)

    def get(self) -> dict[str, Any] | None:
        """Return the stored settings tree.

        Returns:
            The tree, or None when the row is missing.
        """
        row = self._row()
        return dict(row.value) if row is not None else None

    def get_version(self) -> int | None:
        """Return the stored ``row_version``.

        Returns:
            The version, or None when the row is missing.
        """
        row = self._row()
        return row.row_version if row is not None else None

    def get_snapshot(self) -> SettingsSnapshot | None:
        """Return the tree, version, and last editor in one read.

        Returns:
            The snapshot, or None when the row is missing.
        """
        row = self._row()
        if row is None:
            return None
        return SettingsSnapshot(
            dict(row.value), row.row_version, row.updated_by
        )

    def save(
        self, value: Mapping[str, Any], seen_version: int, updated_by: str
    ) -> int:
        """Guarded upsert plus one history row, in one transaction.

        Args:
            value: The complete settings tree to store.
            seen_version: The ``row_version`` the editor loaded.
            updated_by: Attribution identity of the save.

        Returns:
            The new ``row_version``.

        Raises:
            StaleSettingsError: When the stored version differs from
                ``seen_version``; no write happens then.
        """
        next_version = seen_version + 1
        actor_id = _actor_id(self.session, updated_by)
        result = self.session.execute(
            update(Setting)
            .where(
                Setting.key == SETTINGS_KEY,
                Setting.row_version == seen_version,
            )
            .values(
                value=dict(value),
                row_version=next_version,
                updated_by=updated_by,
                updated_by_id=actor_id,
                updated_at=func.now(),
            )
        )
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            current = self._row()
            stale_value = dict(current.value) if current is not None else None
            stale_version = current.row_version if current is not None else None
            self.session.rollback()
            raise StaleSettingsError(stale_value, stale_version)
        self.session.add(
            SettingHistory(
                value=dict(value),
                row_version=next_version,
                updated_by=updated_by,
                updated_by_id=actor_id,
            )
        )
        self.session.commit()
        return next_version


__all__ = [
    "SETTINGS_KEY",
    "SettingsRepository",
    "SettingsSnapshot",
    "StaleSettingsError",
]
