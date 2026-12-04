"""Gift-tracking routes (§5): list, detail, partial save at ``If-Match``.

Reads are open to every authenticated role; the save is
``coordinator``/``admin`` + CSRF and requires ``If-Match: <row_version>``
(412 carries the current version so the editor can rebase).  Service
errors are mapped here because the gift-tracking service lives outside
the shared error-handler registrations.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request

from ccat.api.auth import AuthUser, current_user, require_csrf, require_roles
from ccat.api.deps import season_repo
from ccat.api.dto import (
    GiftTrackingDetail,
    GiftTrackingListPage,
    GiftTrackingPatch,
)
from ccat.api.errors import ApiError
from ccat.db.errors import StaleRowVersionError
from ccat.db.repositories import SeasonStoreRepository
from ccat.services import gift_tracking
from ccat.services.gift_tracking import GiftTrackingError, GiftTrackingNotFound

router = APIRouter(prefix="/seasons/{season}", tags=["gift-tracking"])


async def _detail(
    repo: SeasonStoreRepository, family_id: int
) -> GiftTrackingDetail:
    """Read one family's fresh detail, mapping an unknown family to 404.

    Args:
        repo: The season-bound repository.
        family_id: The family key.

    Returns:
        The detail DTO.

    Raises:
        ApiError: 404 when the family has no tracking row.
    """
    try:
        payload = await gift_tracking.detail(repo, family_id)
    except GiftTrackingNotFound as error:
        raise ApiError(404, "not_found", str(error)) from error
    return GiftTrackingDetail.model_validate(payload)


@router.get("/gift-tracking", response_model=GiftTrackingListPage)
async def list_gift_tracking(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    _user: AuthUser = Depends(current_user),
    q: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: str | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    drop_off: str | None = None,
    ready: str | None = None,
    pickup: str | None = None,
    location: str = "any",
    sort: str = "family_id",
    order: str = "asc",
) -> GiftTrackingListPage:
    """List gift-tracking rows (any authenticated user).

    Args:
        request: The current request.
        repo: The season-bound repository.
        _user: Authenticated identity.
        q: Search with fuzzy fallback.
        page: 1-based page number.
        page_size: Page size (max 200).
        status: Stored-status filter.
        ignore: Ignore-flag filter.
        sponsored: Sponsorship filter.
        drop_off: Dropped-off-state filter.
        ready: Ready-state filter.
        pickup: Pickup-state filter.
        location: Canonical pickup-location bucket (``any`` disables).
        sort: Column to sort by.
        order: ``asc`` or ``desc``.

    Returns:
        One page of rows.

    Raises:
        ApiError: 422 on an unknown sort column or order.
    """
    cfg = request.app.state.cfg
    try:
        rows, total = await gift_tracking.list_rows(
            repo,
            cfg,
            q=q,
            status=status,
            ignore=ignore,
            sponsored=sponsored,
            drop_off=drop_off,
            ready=ready,
            pickup=pickup,
            location=location,
            sort=sort,
            order=order,
            page=page,
            page_size=page_size,
        )
    except GiftTrackingError as error:
        raise ApiError(422, "invalid_input", str(error)) from error
    return GiftTrackingListPage(
        items=rows, total=total, page=page, page_size=page_size
    )


@router.get("/gift-tracking/{family_id}", response_model=GiftTrackingDetail)
async def gift_tracking_detail(
    family_id: int,
    repo: SeasonStoreRepository = Depends(season_repo),
    _user: AuthUser = Depends(current_user),
) -> GiftTrackingDetail:
    """One family's tracking row plus its children (any role).

    Args:
        family_id: The family key.
        repo: The season-bound repository.
        _user: Authenticated identity.

    Returns:
        The detail DTO.
    """
    return await _detail(repo, family_id)


@router.patch(
    "/gift-tracking/{family_id}",
    response_model=GiftTrackingDetail,
    dependencies=[Depends(require_csrf)],
)
async def patch_gift_tracking(
    family_id: int,
    body: GiftTrackingPatch,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    repo: SeasonStoreRepository = Depends(season_repo),
    user: AuthUser = Depends(require_roles("coordinator", "admin")),
) -> GiftTrackingDetail:
    """Partial save at an explicit version (coordinator/admin; If-Match).

    Args:
        family_id: The family key.
        body: The patch (omitted = unchanged, null = clear).
        if_match: The required row version (0 creates the row).
        repo: The season-bound repository.
        user: The authenticated identity (save attribution).

    Returns:
        The fresh detail after the save.

    Raises:
        ApiError: 412 missing/stale If-Match (stale carries the current
            version); 422 invalid input; 404 unknown family.
    """
    if not if_match:
        raise ApiError(
            412,
            "stale_version",
            "If-Match row_version header is required for saves",
        )
    try:
        expected = int(if_match)
    except ValueError:
        raise ApiError(
            422, "invalid_input", "If-Match must be an int"
        ) from None
    family_changes = {
        field: getattr(body, field)
        for field in body.model_fields_set
        if field in {"id_confirmation", "pickup_date", "pickup_time"}
    }
    try:
        payload = await gift_tracking.save(
            repo,
            user.username,
            family_id,
            family_changes=family_changes,
            child_changes=[
                child.model_dump(exclude_unset=True)
                for child in body.children or []
            ],
            new_calls=[call.model_dump() for call in body.new_calls or []],
            expected_version=expected,
        )
    except StaleRowVersionError as error:
        raise ApiError(
            412,
            "stale_version",
            str(error),
            current_version=error.current_version,
        ) from error
    except GiftTrackingNotFound as error:
        raise ApiError(404, "not_found", str(error)) from error
    except GiftTrackingError as error:
        raise ApiError(422, "invalid_input", str(error)) from error
    return GiftTrackingDetail.model_validate(payload)


__all__ = ["router"]
