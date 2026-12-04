"""Gift-tracking service: derived table rows, detail, save, and counts.

The gift-tracking page joins live ``final_*`` data with the season's
``gift_tracking_*`` rows. Family contact and child details are read from
the final stores; drop-off, ready, pickup, ID confirmation, and the
append-only call log come from the tracking tables. A missing tracking
row is read as its defaults (nothing recorded yet), so the page works
before the first save.

Validation lives here, at the service boundary: dates are ISO
``YYYY-MM-DD``, times are ``HH:MM`` or null, and a time never exists
without its date. The repository owns the optimistic write.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from ccat.audit.store import as_bool
from ccat.domain import normalize_phone
from ccat.match import canonical_location
from ccat.services import db_audit

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ccat.config import Config
    from ccat.db.repositories import SeasonStoreRepository

#: Family fields the gift-tracking save may change.
_FAMILY_FIELDS = frozenset({"id_confirmation", "pickup_date", "pickup_time"})

#: Child fields the gift-tracking save may change (plus its key).
_CHILD_FIELDS = frozenset(
    {
        "zite_record_id",
        "dropped_off_date",
        "dropped_off_time",
        "ready_date",
        "ready_time",
    }
)

#: Call fields the gift-tracking save accepts.
_CALL_FIELDS = frozenset({"contact", "date", "time"})

#: Call contacts.
_CONTACTS = frozenset({"primary", "secondary"})


class GiftTrackingError(ValueError):
    """A gift-tracking request is invalid."""


class GiftTrackingNotFound(GiftTrackingError):  # noqa: N818 - spec name
    """The requested family is not in the season's final families."""


class _State(NamedTuple):
    """Loaded rows shared by the list, detail, and overview paths."""

    families: list[dict[str, Any]]
    children: list[dict[str, Any]]
    sponsors: list[dict[str, Any]]
    counts: dict[int, int]
    email_statuses: dict[str, str]
    phone_statuses: dict[str, str]
    tracking_families: dict[int, dict[str, Any]]
    tracking_children: dict[str, dict[str, Any]]
    calls: dict[int, list[dict[str, Any]]]


def _non_ignored(row: dict[str, Any]) -> bool:
    """Report whether a final child is live.

    Args:
        row: One final child row.

    Returns:
        False when ``ignore`` is set or the stored status is ``ignored``.
    """
    return (
        not as_bool(row.get("ignore"))
        and str(row.get("status") or "") != "ignored"
    )


def _join_name(*parts: Any) -> str | None:
    """Join the non-empty name parts with single spaces.

    Args:
        *parts: Name parts (first name, last name, ...).

    Returns:
        The joined name, or None when every part is empty.
    """
    name = " ".join(str(part).strip() for part in parts if part)
    return name or None


def _email_status(email: Any, statuses: dict[str, str]) -> str | None:
    """Look up one email's validation status.

    Args:
        email: The address as stored on the final row.
        statuses: ``normalized email -> status``.

    Returns:
        The status, or None when absent or never checked.
    """
    normalized = str(email).strip().lower() if email else ""
    return statuses.get(normalized) if normalized else None


def _phone_status(phone: Any, statuses: dict[str, str]) -> str | None:
    """Look up one phone number's validation status.

    Args:
        phone: The number as stored on the final row.
        statuses: ``normalized phone -> status``.

    Returns:
        The status, or None when absent or never checked.
    """
    if phone is None or not str(phone).strip():
        return None
    return statuses.get(normalize_phone(str(phone)))


def _children_by_family(
    children: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    """Group the live children under their family id.

    Args:
        children: Every final child row.

    Returns:
        ``family_id -> live children``; orphan children are dropped.
    """
    grouped: dict[int, list[dict[str, Any]]] = {}
    for child in children:
        family_id = child.get("family_id")
        if family_id is None or not _non_ignored(child):
            continue
        grouped.setdefault(int(family_id), []).append(child)
    return grouped


def _family_row(
    state: _State,
    family: dict[str, Any],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build one enriched gift-tracking table row.

    Args:
        state: The loaded season rows.
        family: The final family row.
        children: The family's live children.

    Returns:
        The table row with tracking defaults filled in.
    """
    family_id = int(family.get("family_id") or 0)
    tracking = state.tracking_families.get(family_id, {})
    sponsor_ids = sorted(
        {
            int(child["assigned_sponsor_id"])
            for child in children
            if child.get("assigned_sponsor_id") is not None
        }
    )
    angel_status: dict[str, bool] = {}
    for child in children:
        angel_id = child.get("angel_id")
        if not angel_id:
            continue
        child_tracking = (
            state.tracking_children.get(str(child.get("zite_record_id"))) or {}
        )
        angel_status[str(angel_id)] = bool(
            child_tracking.get("dropped_off_date")
        )
    assigned_angel_ids = sorted(angel_status)
    assigned_angels = [
        {"angel_id": angel_id, "dropped_off": dropped}
        for angel_id, dropped in sorted(angel_status.items())
    ]
    return {
        "family_id": family_id,
        "primary_first_name": family.get("first_name"),
        "primary_last_name": family.get("last_name"),
        "primary_email": family.get("primary_email"),
        "primary_phone": family.get("phone"),
        "secondary_name": _join_name(
            family.get("secondary_first_name"),
            family.get("secondary_last_name"),
        ),
        "secondary_email": family.get("secondary_email"),
        "secondary_phone": family.get("secondary_phone"),
        "pickup_location": family.get("gift_pickup_location"),
        "sponsor_ids": sponsor_ids,
        "assigned_angel_ids": assigned_angel_ids,
        "assigned_angels": assigned_angels,
        "num_children": state.counts.get(family_id, len(children)),
        "calls": state.calls.get(family_id, []),
        "pickup_date": tracking.get("pickup_date"),
        "pickup_time": tracking.get("pickup_time"),
        "id_confirmation": bool(tracking.get("id_confirmation", False)),
        "email_status": _email_status(
            family.get("primary_email"), state.email_statuses
        ),
        "secondary_email_status": _email_status(
            family.get("secondary_email"), state.email_statuses
        ),
        "phone_status": _phone_status(
            family.get("phone"), state.phone_statuses
        ),
        "phone_secondary_status": _phone_status(
            family.get("secondary_phone"), state.phone_statuses
        ),
        "row_version": int(tracking.get("row_version") or 0),
        "last_updated_by": tracking.get("last_updated_by"),
        "last_updated_at": tracking.get("last_updated_at"),
        "status": family.get("status"),
        "ignore": as_bool(family.get("ignore")),
    }


def _haystack(row: dict[str, Any]) -> str:
    """Flatten one row's displayed values into search text.

    Args:
        row: One enriched table row.

    Returns:
        The space-joined searchable text, including the call log.
    """
    values: list[Any] = [
        row["family_id"],
        row["primary_first_name"],
        row["primary_last_name"],
        row["primary_email"],
        row["primary_phone"],
        row["secondary_name"],
        row["secondary_email"],
        row["secondary_phone"],
        row["pickup_location"],
        *row["sponsor_ids"],
        *row["assigned_angel_ids"],
        row["pickup_date"],
        row["pickup_time"],
    ]
    for call in row["calls"]:
        values.extend((call.get("contact"), call.get("date"), call.get("time")))
    if row["id_confirmation"]:
        values.append("id confirmed")
    return " ".join(str(value) for value in values if value is not None)


def _text(value: Any) -> str:
    """Normalize one value for case-insensitive text sorting.

    Args:
        value: The displayed value, possibly None.

    Returns:
        The stripped lowercase text (empty for null).
    """
    return str(value or "").strip().lower()


def _latest_call(calls: list[dict[str, Any]]) -> tuple[str, str]:
    """Return the newest call log entry as a sortable pair.

    Args:
        calls: The family's call log.

    Returns:
        ``(date, time or "")`` for the latest call, or ``("", "")``.
    """
    return max(
        (
            (str(call.get("date") or ""), str(call.get("time") or ""))
            for call in calls
        ),
        default=("", ""),
    )


#: Sort keys accepted by :func:`list_rows`, keyed by column name.
_SORT_KEYS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "family_id": lambda row: int(row["family_id"]),
    "primary_first_name": lambda row: _text(row["primary_first_name"]),
    "primary_last_name": lambda row: _text(row["primary_last_name"]),
    "primary_email": lambda row: _text(row["primary_email"]),
    "primary_phone": lambda row: _text(row["primary_phone"]),
    "secondary_name": lambda row: _text(row["secondary_name"]),
    "secondary_email": lambda row: _text(row["secondary_email"]),
    "secondary_phone": lambda row: _text(row["secondary_phone"]),
    "pickup_location": lambda row: _text(row["pickup_location"]),
    "sponsor_ids": lambda row: tuple(row["sponsor_ids"]),
    "assigned_angel_ids": lambda row: tuple(row["assigned_angel_ids"]),
    "num_children": lambda row: int(row["num_children"]),
    "dates_called": lambda row: _latest_call(row["calls"]),
    "date_pickup": lambda row: (
        row["pickup_date"] or "",
        row["pickup_time"] or "",
    ),
    "id_confirmation": lambda row: bool(row["id_confirmation"]),
}


def _all_have(
    children: list[dict[str, Any]],
    state: _State,
    field: str,
) -> bool:
    """Report whether every live child has one tracking date set.

    Args:
        children: The family's live children.
        state: The loaded season rows.
        field: ``dropped_off_date`` or ``ready_date``.

    Returns:
        True when there is at least one child and all have the date.
    """
    return bool(children) and all(
        (
            state.tracking_children.get(str(child.get("zite_record_id"))) or {}
        ).get(field)
        for child in children
    )


def _matches(
    row: dict[str, Any],
    children: list[dict[str, Any]],
    state: _State,
    *,
    status: str | None,
    ignore: bool | None,
    sponsored: bool | None,
    drop_off: str | None,
    ready: str | None,
    pickup: str | None,
) -> bool:
    """Apply the list's filters to one enriched row.

    Args:
        row: The enriched table row.
        children: The family's live children.
        state: The loaded season rows.
        status: Stored-status equality filter.
        ignore: Ignore-flag filter.
        sponsored: Has-any-sponsor filter.
        drop_off: ``done`` / ``pending`` / ``any``.
        ready: ``done`` / ``pending`` / ``any``.
        pickup: ``done`` / ``pending`` / ``any``.

    Returns:
        True when the row passes every active filter.
    """
    if status is not None and row["status"] != status:
        return False
    if ignore is not None and row["ignore"] != ignore:
        return False
    if sponsored is not None and bool(row["sponsor_ids"]) != sponsored:
        return False
    if drop_off not in (None, "any"):
        dropped = _all_have(children, state, "dropped_off_date")
        if drop_off == "done" and not dropped:
            return False
        if drop_off == "pending" and (not children or dropped):
            return False
    if ready not in (None, "any"):
        checked = _all_have(children, state, "ready_date")
        if ready == "done" and not checked:
            return False
        if ready == "pending" and (not children or checked):
            return False
    if pickup not in (None, "any"):
        picked = row["pickup_date"] is not None
        if pickup == "done" and not picked:
            return False
        if pickup == "pending" and picked:
            return False
    return True


async def _load(repo: SeasonStoreRepository) -> _State:
    """Load every row the gift-tracking reads join.

    Args:
        repo: The season-bound repository.

    Returns:
        The final rows, validation statuses, and tracking rows.
    """
    (
        tracking_families,
        tracking_children,
        calls,
    ) = await repo.gift_tracking_rows()
    return _State(
        families=await repo.final_rows("family"),
        children=await repo.final_rows("child"),
        sponsors=await repo.final_rows("sponsor"),
        counts=await repo.family_child_counts(),
        email_statuses=await repo.email_statuses(),
        phone_statuses=await repo.phone_statuses(),
        tracking_families=tracking_families,
        tracking_children=tracking_children,
        calls=calls,
    )


async def list_rows(
    repo: SeasonStoreRepository,
    cfg: Config,
    *,
    q: str = "",
    status: str | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    drop_off: str | None = None,
    ready: str | None = None,
    pickup: str | None = None,
    location: str = "any",
    sort: str = "family_id",
    order: str = "asc",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """List the gift-tracking families with search, filters, sort, and paging.

    Args:
        repo: The season-bound repository.
        cfg: Pipeline configuration (the pickup-location buckets).
        q: All-text search query with fuzzy fallback.
        status: Stored-status equality filter.
        ignore: Ignore-flag filter.
        sponsored: Has-any-sponsor filter.
        drop_off: ``done`` / ``pending`` (``any`` disables).
        ready: ``done`` / ``pending`` (``any`` disables).
        pickup: ``done`` / ``pending`` (``any`` disables).
        location: Canonical pickup-location bucket (``hancock`` /
            ``calumet``); ``any`` disables.
        sort: Column name from ``_SORT_KEYS``.
        order: ``asc`` or ``desc``.
        page: 1-based page number.
        page_size: Rows per page, clamped to 1..200.

    Returns:
        The sorted page of enriched rows and the total row count.

    Raises:
        GiftTrackingError: On an unknown sort column or order.
    """
    state = await _load(repo)
    grouped = _children_by_family(state.children)
    rows = [
        _family_row(
            state,
            family,
            grouped.get(int(family.get("family_id") or 0), []),
        )
        for family in state.families
    ]
    wanted_location = (location or "any").strip().lower()
    filtered = [
        row
        for row in rows
        if _matches(
            row,
            grouped.get(row["family_id"], []),
            state,
            status=status,
            ignore=ignore,
            sponsored=sponsored,
            drop_off=drop_off,
            ready=ready,
            pickup=pickup,
        )
        and (
            wanted_location == "any"
            or canonical_location(row["pickup_location"], cfg.location_groups)
            == wanted_location
        )
        and db_audit.matches_query({"text": _haystack(row)}, q)
    ]
    key = _SORT_KEYS.get(sort)
    if key is None:
        raise GiftTrackingError(f"unknown sort {sort!r}")
    direction = (order or "asc").strip().lower()
    if direction not in {"asc", "desc"}:
        raise GiftTrackingError("order must be 'asc' or 'desc'")
    filtered.sort(
        key=lambda row: (key(row), row["family_id"]),
        reverse=direction == "desc",
    )
    total = len(filtered)
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    start = (page - 1) * page_size
    return filtered[start : start + page_size], total


async def detail(repo: SeasonStoreRepository, family_id: int) -> dict[str, Any]:
    """Return one family's table row and live children.

    Args:
        repo: The season-bound repository.
        family_id: The family's key.

    Returns:
        ``{"family": row, "children": [...]}``.

    Raises:
        GiftTrackingNotFound: When the family is not a final family.
    """
    state = await _load(repo)
    family = next(
        (
            row
            for row in state.families
            if int(row.get("family_id") or 0) == int(family_id)
        ),
        None,
    )
    if family is None:
        raise GiftTrackingNotFound(f"unknown family {family_id!r}")
    grouped = _children_by_family(state.children)
    children = sorted(
        grouped.get(int(family_id), []),
        key=lambda child: (
            str(child.get("angel_id") or ""),
            str(child.get("zite_record_id") or ""),
        ),
    )
    sponsors = {
        int(sponsor["sponsor_id"]): sponsor
        for sponsor in state.sponsors
        if sponsor.get("sponsor_id") is not None
    }
    return {
        "family": _family_row(state, family, children),
        "children": [_child_row(child, state, sponsors) for child in children],
    }


def _child_row(
    child: dict[str, Any],
    state: _State,
    sponsors: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Build one child row for the detail popup.

    Args:
        child: The final child row.
        state: The loaded season rows.
        sponsors: ``sponsor_id -> final sponsor``.

    Returns:
        The child's details plus its tracking dates and version.
    """
    zite_record_id = str(child.get("zite_record_id") or "")
    tracking = state.tracking_children.get(zite_record_id, {})
    sponsor_id = child.get("assigned_sponsor_id")
    sponsor = sponsors.get(int(sponsor_id)) if sponsor_id is not None else None
    sponsor_name: str | None = None
    if sponsor_id is not None:
        if sponsor is not None:
            sponsor_name = (
                sponsor.get("organization_name")
                or _join_name(
                    sponsor.get("first_name"), sponsor.get("last_name")
                )
                or f"Sponsor {int(sponsor_id)}"
            )
        else:
            sponsor_name = f"Sponsor {int(sponsor_id)}"
    return {
        "zite_record_id": zite_record_id,
        "first_name": child.get("first_name"),
        "dob": child.get("dob"),
        "age_at_xmas": child.get("age_at_xmas"),
        "angel_id": child.get("angel_id"),
        "assigned_sponsor_id": sponsor_id,
        "assigned_sponsor_name": sponsor_name,
        "dropped_off_date": tracking.get("dropped_off_date"),
        "dropped_off_time": tracking.get("dropped_off_time"),
        "ready_date": tracking.get("ready_date"),
        "ready_time": tracking.get("ready_time"),
        "row_version": int(tracking.get("row_version") or 0),
    }


def _validate_date(value: Any, field: str) -> None:
    """Reject a date that is not ISO ``YYYY-MM-DD``.

    Args:
        value: The submitted date, or None to clear it.
        field: Field name for the error message.

    Raises:
        GiftTrackingError: When the value is not an ISO date.
    """
    if value is None:
        return
    if not isinstance(value, str):
        raise GiftTrackingError(f"{field} must be an ISO date")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as error:
        raise GiftTrackingError(f"{field} must be an ISO date") from error
    if parsed.strftime("%Y-%m-%d") != value:
        raise GiftTrackingError(f"{field} must be an ISO date")


def _validate_time(value: Any, field: str) -> None:
    """Reject a time that is not ``HH:MM``.

    Args:
        value: The submitted time, or None to clear it.
        field: Field name for the error message.

    Raises:
        GiftTrackingError: When the value is not an ``HH:MM`` time.
    """
    if value is None:
        return
    if not isinstance(value, str):
        raise GiftTrackingError(f"{field} must be an HH:MM time")
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError as error:
        raise GiftTrackingError(f"{field} must be an HH:MM time") from error
    if parsed.strftime("%H:%M") != value:
        raise GiftTrackingError(f"{field} must be an HH:MM time")


def _validate_when(date: Any, time: Any, label: str) -> None:
    """Validate one optional date/time pair.

    Args:
        date: The submitted date, or None.
        time: The submitted time, or None.
        label: Field prefix for the error message.

    Raises:
        GiftTrackingError: On a bad date, a bad time, or a time whose
            date is absent.
    """
    _validate_date(date, f"{label}_date")
    _validate_time(time, f"{label}_time")
    if time is not None and date is None:
        raise GiftTrackingError(f"{label}_time requires {label}_date")


async def save(
    repo: SeasonStoreRepository,
    actor: str,
    family_id: int,
    *,
    family_changes: Mapping[str, Any],
    child_changes: list[dict[str, Any]],
    new_calls: list[dict[str, Any]],
    expected_version: int,
) -> dict[str, Any]:
    """Validate and persist one family's gift-tracking edits.

    Args:
        repo: The season-bound repository.
        actor: Requesting user identity.
        family_id: The family's key.
        family_changes: Family columns to change (omitted = unchanged).
        child_changes: Per-child changes, each with ``zite_record_id``.
        new_calls: Append-only call entries.
        expected_version: The caller's family row version (0 creates).

    Returns:
        The fresh detail payload.

    Raises:
        GiftTrackingNotFound: When the family is not a final family.
        GiftTrackingError: On unknown keys/columns, an ignored child,
            bad dates/times, or a bad contact.
        StaleRowVersionError: When the expected version no longer
            matches (raised by the repository).
    """
    unknown_family = sorted(set(family_changes) - _FAMILY_FIELDS)
    if unknown_family:
        raise GiftTrackingError(f"unknown family fields: {unknown_family}")
    if expected_version < 0:
        raise GiftTrackingError("expected_version must be >= 0")
    family = next(
        (
            row
            for row in await repo.final_rows("family")
            if int(row.get("family_id") or 0) == int(family_id)
        ),
        None,
    )
    if family is None:
        raise GiftTrackingNotFound(f"unknown family {family_id!r}")
    children = [
        child
        for child in await repo.final_rows("child")
        if child.get("family_id") is not None
        and int(child["family_id"]) == int(family_id)
        and _non_ignored(child)
    ]
    child_keys = {str(child.get("zite_record_id") or "") for child in children}
    tracking_families, tracking_children, _ = await repo.gift_tracking_rows()
    current_family = tracking_families.get(int(family_id), {})

    changes = dict(family_changes)
    if "id_confirmation" in changes:
        if changes["id_confirmation"] is None:
            changes["id_confirmation"] = False
        elif not isinstance(changes["id_confirmation"], bool):
            raise GiftTrackingError("id_confirmation must be a boolean")
    pickup_date = (
        changes["pickup_date"]
        if "pickup_date" in changes
        else current_family.get("pickup_date")
    )
    pickup_time = (
        changes["pickup_time"]
        if "pickup_time" in changes
        else current_family.get("pickup_time")
    )
    _validate_when(pickup_date, pickup_time, "pickup")

    for change in child_changes:
        unknown_child = sorted(set(change) - _CHILD_FIELDS)
        if unknown_child:
            raise GiftTrackingError(f"unknown child fields: {unknown_child}")
        key = str(change.get("zite_record_id") or "")
        if key not in child_keys:
            raise GiftTrackingError(
                f"child {key!r} is not a live child of family {family_id!r}"
            )
        current_child = tracking_children.get(key, {})
        for prefix in ("dropped_off", "ready"):
            date = (
                change[f"{prefix}_date"]
                if f"{prefix}_date" in change
                else current_child.get(f"{prefix}_date")
            )
            time = (
                change[f"{prefix}_time"]
                if f"{prefix}_time" in change
                else current_child.get(f"{prefix}_time")
            )
            _validate_when(date, time, prefix)

    for call in new_calls:
        unknown_call = sorted(set(call) - _CALL_FIELDS)
        if unknown_call:
            raise GiftTrackingError(f"unknown call fields: {unknown_call}")
        if call.get("contact") not in _CONTACTS:
            raise GiftTrackingError(
                "call contact must be 'primary' or 'secondary'"
            )
        _validate_date(call.get("date"), "call date")
        _validate_time(call.get("time"), "call time")
        if call.get("date") is None:
            raise GiftTrackingError("call date is required")

    await repo.save_gift_tracking(
        int(family_id),
        changes,
        child_changes,
        new_calls,
        actor,
        expected_version,
    )
    return await detail(repo, family_id)


async def overview(repo: SeasonStoreRepository) -> dict[str, int]:
    """Count the gift-tracking workflow states for the overview cards.

    Args:
        repo: The season-bound repository.

    Returns:
        The child and family totals for each workflow state.
    """
    state = await _load(repo)
    families = [
        family for family in state.families if not as_bool(family.get("ignore"))
    ]
    family_ids = {int(family.get("family_id") or 0) for family in families}
    children = [
        child
        for child in state.children
        if _non_ignored(child)
        and child.get("family_id") is not None
        and int(child["family_id"]) in family_ids
    ]
    pickup = {
        family_id: tracking.get("pickup_date")
        for family_id, tracking in state.tracking_families.items()
    }

    def tracking(child: dict[str, Any]) -> dict[str, Any]:
        return state.tracking_children.get(
            str(child.get("zite_record_id") or ""), {}
        )

    return {
        "children_total": len(children),
        "children_dropped_off": sum(
            1 for child in children if tracking(child).get("dropped_off_date")
        ),
        "children_ready": sum(
            1 for child in children if tracking(child).get("ready_date")
        ),
        "children_picked_up": sum(
            1
            for child in children
            if child.get("family_id") is not None
            and pickup.get(int(child["family_id"])) is not None
        ),
        "families_total": len(families),
        "families_picked_up": sum(
            1
            for family in families
            if pickup.get(int(family.get("family_id") or 0)) is not None
        ),
    }
