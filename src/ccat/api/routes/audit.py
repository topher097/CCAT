"""Audit entity routes: lists, detail, PATCH, ignore/unignore (§5.2, §9.3).

Lists intentionally INCLUDE ignored/orphan/raw-missing rows (plan §5.2)
and use the stored status.  PATCH requires ``If-Match: <row_version>``
(412 when missing — the documented choice over 428) and applies the
tri-state :class:`EntityPatch` through the shared DB audit save
(:mod:`ccat.services.db_audit`); a stale version returns 412 with the
FRESH server state and current version so the editor can rebase
(A/B scenario, plan §4.4).  Row values cross the DTO boundary under
their canonical names (``ai_screening_notes``, never
``potential_anomoly``).
"""

from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from ccat.api.auth import AuthUser, require_csrf
from ccat.api.auth import require_roles
from ccat.api.deps import season_repo
from ccat.api.dto import (
    EntityDetail,
    EntityListPage,
    EntityPatch,
    IgnoreRequest,
    NeighbourView,
    canonicalize,
    decanonicalize_patch,
)
from ccat.api.errors import ApiError
from ccat.db.repositories import SeasonStoreRepository
from ccat.db.errors import StaleRowVersionError
from ccat.audit.store import as_bool
from ccat.services import db_audit, db_duplications
from ccat.services.audit import SavePatch
from ccat.services.db_assignments import (
    STATE_UNASSIGNED,
    assignment_state,
    child_sponsor,
)
from ccat.services.db_audit import sponsor_fully_matched

if TYPE_CHECKING:
    from ccat.config import Config

router = APIRouter(prefix="/seasons/{season}", tags=["audit"])

#: URL segment -> entity name.
_SEGMENTS: dict[str, str] = {
    "sponsors": "sponsor",
    "families": "family",
    "children": "child",
}

#: Entity name -> the column holding its assigned id.
_KEY_COLUMN: dict[str, str] = {
    "child": "zite_record_id",
    "family": "family_id",
    "sponsor": "sponsor_id",
}


def _entity(segment: str) -> str:
    """Map a URL segment to the entity name.

    Args:
        segment: "sponsors"/"families"/"children".

    Returns:
        "sponsor"/"family"/"child".
    """
    try:
        return _SEGMENTS[segment]
    except KeyError:
        raise ApiError(
            404, "not_found", f"unknown entity {segment!r}"
        ) from None


def _sponsor_display_name(row: dict[str, Any]) -> str:
    """Name a sponsor row for links: the organization, else the person.

    Args:
        row: One final sponsor row.

    Returns:
        The display name (never empty).
    """
    organization = str(row.get("organization_name") or "").strip()
    if organization:
        return organization
    person = f"{str(row.get('first_name') or '').strip()} {str(row.get('last_name') or '').strip()}".strip()
    if person:
        return person
    return f"Sponsor {row.get('sponsor_id')}"


def _public_row(entity: str, row: dict[str, Any]) -> dict[str, Any]:
    """Render one final row for the wire (canonical names, no cache).

    Args:
        entity: The entity name.
        row: The stored row with ``_``-prefixed metadata.

    Returns:
        The wire dict.
    """
    public = {
        key: value for key, value in row.items() if not key.startswith("_")
    }
    return canonicalize(entity, public)


async def _detail_payload(
    repo: SeasonStoreRepository,
    cfg: "Config",
    entity: str,
    key: str,
    q: str = "",
    status: str | None = None,
) -> EntityDetail:
    """Build one entity's full detail (§5.2).

    Runs the shared preparation for the baseline and duplicate
    submissions (the store's own semantics, plan §9.3) and merges the
    child's DOB-conflict note into ``diagnostics``; families and
    sponsors carry their email/address validation status there.  The
    list's filters decide the neighbouring entries, so "next" and
    "previous" walk the table the user is looking at.

    Args:
        repo: The season-bound repository.
        cfg: Pipeline configuration.
        entity: The entity name.
        key: The entity key as text.
        q: The list's search query.
        status: The list's stored-status filter.

    Returns:
        The detail view.

    Raises:
        ApiError: 404 when the entity row is absent.
    """
    from ccat.audit.store import dob_conflict_notes
    from ccat.services.db_audit import _prepared_and_baseline

    spec_key = _KEY_COLUMN[entity]
    rows = await repo.final_rows(entity)
    existing = next(
        (row for row in rows if str(row.get(spec_key)) == str(key)), None
    )
    if existing is None:
        raise ApiError(404, "not_found", f"unknown {entity} {key!r}")
    prepared, baseline = await _prepared_and_baseline(
        repo, cfg, entity, key, existing
    )
    diagnostics: dict[str, Any] = {}
    if entity == "child":
        log_rows = await repo.dob_log_rows()
        note = dob_conflict_notes(log_rows, str(existing.get(spec_key)))
        if note:
            diagnostics["conflict_note"] = note
    elif entity in {"family", "sponsor"}:
        statuses = await db_audit.validation_statuses(repo, entity, [existing])
        entry = statuses.get(str(existing.get(spec_key)))
        if entry is not None:
            diagnostics["email_status"] = entry["email"]
            diagnostics["address_status"] = entry["address"]
            diagnostics["phone_status"] = entry["phone"]
            diagnostics["phone_secondary_status"] = entry["phone_secondary"]
    previous, next_row = db_audit.neighbours(entity, rows, key, q, status)
    public = _public_row(entity, existing)
    pending = (await db_duplications.pending_groups_by_row(repo))[entity]
    entry = pending.get(str(existing.get(spec_key)))
    public["duplicate_pending"] = entry is not None
    public["duplicate_group_id"] = entry["id"] if entry else None
    if entity == "child":
        counts = await repo.family_child_counts()
        family_id = existing.get("family_id")
        public["family_child_count"] = (
            counts.get(int(family_id), 0) if family_id is not None else 0
        )
    return EntityDetail(
        entity=entity,
        key=str(existing.get(spec_key)),
        row=public,
        baseline=canonicalize(entity, baseline),
        status=str(existing.get("status") or "new"),
        row_version=int(existing.get("_row_version") or 1),
        last_updated_by=existing.get("_last_updated_by"),
        last_updated_at=existing.get("_last_updated_at"),
        audited_at=existing.get("audited_at"),
        diagnostics=diagnostics,
        previous=(NeighbourView.model_validate(previous) if previous else None),
        next=NeighbourView.model_validate(next_row) if next_row else None,
    )


@router.get("/sponsors", response_model=EntityListPage)
async def list_sponsors(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str = "",
    status: str | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    duplicate_pending: bool | None = None,
) -> EntityListPage:
    """List sponsors — ignored/orphan/raw-missing rows included (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        page: 1-based page number.
        page_size: Page size (max 200).
        q: All-text search with fuzzy fallback.
        status: Stored-status filter.
        ignore: Ignore-flag filter.
        sponsored: Fully-matched filter.
        duplicate_pending: Unresolved-duplicate filter.

    Returns:
        One page of rows.
    """
    return await _list(
        "sponsor",
        repo,
        page,
        page_size,
        q,
        status,
        ignore=ignore,
        sponsored=sponsored,
        duplicate_pending=duplicate_pending,
    )


@router.get("/families", response_model=EntityListPage)
async def list_families(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str = "",
    status: str | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    duplicate_pending: bool | None = None,
) -> EntityListPage:
    """List families — ignored/orphan/raw-missing rows included (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        page: 1-based page number.
        page_size: Page size (max 200).
        q: All-text search with fuzzy fallback.
        status: Stored-status filter.
        ignore: Ignore-flag filter.
        sponsored: Any-sponsored-child filter.
        duplicate_pending: Unresolved-duplicate filter.

    Returns:
        One page of rows.
    """
    return await _list(
        "family",
        repo,
        page,
        page_size,
        q,
        status,
        ignore=ignore,
        sponsored=sponsored,
        duplicate_pending=duplicate_pending,
    )


@router.get("/children", response_model=EntityListPage)
async def list_children(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str = "",
    status: str | None = None,
    family_id: int | None = None,
    sponsor_id: int | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    duplicate_pending: bool | None = None,
) -> EntityListPage:
    """List children — ignored/orphan/raw-missing rows included (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        page: 1-based page number.
        page_size: Page size (max 200).
        q: All-text search with fuzzy fallback.
        status: Stored-status filter.
        family_id: Exact family filter; the search query only ever
            matches a family id as a substring.
        sponsor_id: Exact assigned-sponsor filter (children only).
        ignore: Ignore-flag filter.
        sponsored: Assigned-sponsor filter.
        duplicate_pending: Unresolved-duplicate filter.

    Returns:
        One page of rows.
    """
    return await _list(
        "child",
        repo,
        page,
        page_size,
        q,
        status,
        family_id,
        sponsor_id=sponsor_id,
        ignore=ignore,
        sponsored=sponsored,
        duplicate_pending=duplicate_pending,
    )


@router.get("/search", response_model=EntityListPage)
async def search_registry(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str = "",
    entity: Literal["any", "family", "child", "sponsor"] = "any",
    status: str | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    location: str = "any",
    family_size_min: int | None = None,
    family_size_max: int | None = None,
) -> EntityListPage:
    """Search all final_* stores at once — the registry page.

    Args:
        request: The current request (carries the config).
        repo: The season-bound repository.
        page: 1-based page number.
        page_size: Page size (max 200).
        q: All-text search with fuzzy fallback.
        entity: Scope the search to one entity kind; "any" searches all.
        status: Stored-status filter.
        ignore: Ignore-flag filter.
        sponsored: Children/families: has any sponsor; sponsors: fully
            matched.
        location: Canonical drop-off/pickup bucket ("hancock"/"calumet").
        family_size_min: Minimum live-children count (families, children).
        family_size_max: Maximum live-children count (families, children).

    Returns:
        One page of merged hits, each carrying ``entity``, ``key``,
        ``label`` and (where computed) ``family_size``.
    """
    cfg: Config = request.app.state.cfg
    hits, total = await db_audit.search_all(
        repo,
        cfg,
        q=q,
        entity=entity,
        status=status,
        ignore=ignore,
        sponsored=sponsored,
        location=location,
        family_size_min=family_size_min,
        family_size_max=family_size_max,
    )
    start = (page - 1) * page_size
    items: list[dict[str, Any]] = []
    for hit in hits[start : start + page_size]:
        kind = hit["entity"]
        item = _public_row(kind, hit["row"])
        item["entity"] = kind
        item["key"] = str(item.get(_KEY_COLUMN[kind]) or "")
        item["label"] = hit["label"]
        if hit["family_size"] is not None:
            item["family_size"] = hit["family_size"]
        items.append(item)
    return EntityListPage(
        items=items, total=total, page=page, page_size=page_size
    )


async def _list(
    entity: str,
    repo: SeasonStoreRepository,
    page: int,
    page_size: int,
    q: str,
    status: str | None,
    family_id: int | None = None,
    sponsor_id: int | None = None,
    ignore: bool | None = None,
    sponsored: bool | None = None,
    duplicate_pending: bool | None = None,
) -> EntityListPage:
    """Shared list implementation (sort → filter → paginate → canonicalize).

    Args:
        entity: The entity name.
        repo: The season-bound repository.
        page: Page number.
        page_size: Page size.
        q: Search query (all-text substring, fuzzy fallback).
        status: Stored-status filter.
        family_id: Exact family filter (children only).
        sponsor_id: Exact assigned-sponsor filter (children only).
        ignore: Filter on the ignore flag.
        sponsored: Children/families: has any sponsor; sponsors: fully
            matched.
        duplicate_pending: Filter on an unresolved duplicate group.

    Returns:
        The page DTO.
    """
    rows = await repo.final_rows(entity)
    rows = db_audit.ordered_rows(entity, rows, q, status)
    if family_id is not None:
        rows = [
            row
            for row in rows
            if str(row.get("family_id") or "") == str(family_id)
        ]
    if sponsor_id is not None:
        rows = [
            row
            for row in rows
            if str(row.get("assigned_sponsor_id") or "") == str(sponsor_id)
        ]
    if ignore is not None:
        rows = [row for row in rows if as_bool(row.get("ignore")) == ignore]
    key_column = _KEY_COLUMN[entity]
    pending = (await db_duplications.pending_groups_by_row(repo))[entity]
    if duplicate_pending is not None:
        rows = [
            row
            for row in rows
            if bool(pending.get(str(row.get(key_column)))) == duplicate_pending
        ]
    family_children: dict[Any, list[dict[str, Any]]] = {}
    if entity == "family":
        for child in await repo.final_rows("child"):
            if as_bool(child.get("ignore")):
                continue
            family_children.setdefault(child.get("family_id"), []).append(child)
    if sponsored is not None:
        if entity == "child":
            rows = [
                row
                for row in rows
                if (row.get("assigned_sponsor_id") is not None) == sponsored
            ]
        elif entity == "family":
            rows = [
                row
                for row in rows
                if (
                    assignment_state(
                        family_children.get(row.get("family_id"), [])
                    )
                    != STATE_UNASSIGNED
                )
                == sponsored
            ]
        else:
            rows = [
                row for row in rows if sponsor_fully_matched(row) == sponsored
            ]
    filtered = rows
    start = (page - 1) * page_size
    items = [
        _public_row(entity, row) for row in filtered[start : start + page_size]
    ]
    if entity == "family":
        counts = await repo.family_child_counts()
        for item in items:
            item["child_count"] = counts.get(int(item["family_id"]), 0)
            children = family_children.get(item["family_id"], [])
            item["assignment_state"] = assignment_state(children)
            item["sponsored_children"] = sum(
                1 for child in children if child_sponsor(child) is not None
            )
            item["total_children"] = len(children)
    elif entity == "child":
        counts = await repo.family_child_counts()
        raw_ids = {
            str(row.get("zite_record_id") or "")
            for row in await repo.raw_rows("child")
        }
        # The sponsor column on the family audit page names the child's
        # sponsor; the manual picker uses the same display rule.
        sponsor_names = {
            str(row.get("sponsor_id")): _sponsor_display_name(row)
            for row in await repo.final_rows("sponsor")
        }
        for item in items:
            item["raw_missing"] = (
                str(item.get("zite_record_id") or "") not in raw_ids
            )
            family_id = item.get("family_id")
            item["family_child_count"] = (
                counts.get(int(family_id), 0) if family_id is not None else 0
            )
            item["sponsored"] = item.get("assigned_sponsor_id") is not None
            item["assigned_sponsor_name"] = sponsor_names.get(
                str(item.get("assigned_sponsor_id"))
            )
    else:
        for item in items:
            item["fully_matched"] = sponsor_fully_matched(item)
            quota = item.get("num_children")
            item["remaining"] = (
                quota - (item.get("num_angels_assigned") or 0)
                if quota is not None
                else None
            )
    for item in items:
        entry = pending.get(str(item.get(key_column)))
        item["duplicate_pending"] = entry is not None
        item["duplicate_group_id"] = entry["id"] if entry else None
    if entity in {"family", "sponsor"}:
        statuses = await db_audit.validation_statuses(repo, entity, filtered)
        for item in items:
            entry = statuses.get(str(item.get(_KEY_COLUMN[entity])))
            if entry is not None:
                item["email_status"] = entry["email"]
                item["address_status"] = entry["address"]
                item["phone_status"] = entry["phone"]
                item["phone_secondary_status"] = entry["phone_secondary"]
    return EntityListPage(
        items=items,
        total=len(filtered),
        page=page,
        page_size=page_size,
    )


async def _entity_detail(
    entity: str,
    key: str,
    request: Request,
    repo: SeasonStoreRepository,
    q: str = "",
    status: str | None = None,
) -> EntityDetail:
    """Shared detail implementation.

    Args:
        entity: The entity name.
        key: The entity key as text.
        request: The current request.
        repo: The season-bound repository.
        q: The list's search query (for the neighbours).
        status: The list's stored-status filter (for the neighbours).

    Returns:
        The detail DTO.
    """
    cfg: Config = request.app.state.cfg
    return await _detail_payload(repo, cfg, entity, key, q, status)


def _detail_routes(segment: str, entity: str) -> None:
    """Register detail/PATCH/ignore/unignore for one entity segment.

    Args:
        segment: The URL segment ("sponsors"/"families"/"children").
        entity: The entity name.
    """

    @router.get(
        f"/{segment}/{{key}}",
        response_model=EntityDetail,
    )
    async def get_entity(
        key: str,
        request: Request,
        repo: SeasonStoreRepository = Depends(season_repo),
        q: str = "",
        status: str | None = None,
    ) -> EntityDetail:
        """One entity's full detail (baseline + submissions + version).

        Args:
            key: The entity key.
            request: The current request.
            repo: The season-bound repository.
            q: The list's search query (for the neighbours).
            status: The list's stored-status filter (for the neighbours).

        Returns:
            The detail DTO.
        """
        cfg: Config = request.app.state.cfg
        return await _detail_payload(repo, cfg, entity, key, q, status)

    @router.patch(
        f"/{segment}/{{key}}",
        response_model=EntityDetail,
        dependencies=[Depends(require_csrf)],
    )
    async def patch_entity(
        key: str,
        # The patch model is built at runtime, so the checker cannot
        # treat it as a class.
        body: EntityPatch,  # ty: ignore[invalid-type-form]
        request: Request,
        if_match: Annotated[str | None, Header(alias="If-Match")] = None,
        repo: SeasonStoreRepository = Depends(season_repo),
        user: AuthUser = Depends(require_roles("auditor")),
    ) -> Any:
        """Apply one tri-state save (auditor; If-Match required).

        Args:
            key: The entity key.
            body: The patch (omitted = unchanged, null = clear).
            request: The current request.
            if_match: The required row version.
            repo: The season-bound repository.
            user: The authenticated identity.

        Returns:
            The updated detail.

        Raises:
            ApiError: 412 missing/stale If-Match (stale carries the
                fresh row + current version); 409 domain refusals,
                including an audited row whose values are final; 403
                when a non-admin undoes an audit.
        """
        cfg: Config = request.app.state.cfg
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
        provided = {
            field: getattr(body, field) for field in body.model_fields_set
        }
        patch = SavePatch(**decanonicalize_patch(provided))
        if body.status == "audited":
            entry = (await db_duplications.pending_groups_by_row(repo))[
                entity
            ].get(str(key))
            if entry is not None:
                raise ApiError(
                    409,
                    "duplicate_pending",
                    "this row belongs to a duplicate group that is still"
                    " awaiting adjudication",
                    group_id=entry["id"],
                    group_key=entry["group_key"],
                )
        stored = await _stored_status(repo, entity, key)
        fields = {name for name in provided if name != "status"}
        if stored == "audited":
            if fields and body.status != "new":
                raise ApiError(
                    409,
                    "row_audited",
                    "this row is audited; its values are final",
                    entity=entity,
                    key=str(key),
                )
            if body.status == "new" and "admin" not in user.roles:
                raise ApiError(
                    403,
                    "admin_required",
                    "only an admin may undo an audit",
                )
        try:
            await db_audit.save_entity_db(
                repo,
                cfg,
                entity,
                key,
                patch,
                user.username,
                expected_version=expected,
            )
        except StaleRowVersionError as error:
            return await _stale_response(repo, entity, key, error)
        if entity == "sponsor" and "prior_assigned_angel_ids" in provided:
            # The claim on the audit page places its angel right away;
            # a contested claim queues a duplication group instead.
            await db_duplications.apply_sponsor_angel_claims(
                repo, user.username, int(key)
            )
        return await _entity_detail(entity, key, request, repo)

    @router.post(
        f"/{segment}/{{key}}/ignore",
        response_model=EntityDetail,
        dependencies=[Depends(require_csrf)],
    )
    async def ignore_entity(
        key: str,
        body: IgnoreRequest,
        request: Request,
        repo: SeasonStoreRepository = Depends(season_repo),
        user: AuthUser = Depends(require_roles("auditor")),
    ) -> Any:
        """Ignore one entity (destructive skeleton reset, §5.5).

        Args:
            key: The entity key.
            body: Confirmation + expected version.
            request: The current request.
            repo: The season-bound repository.
            user: The authenticated identity.

        Returns:
            The updated detail.
        """
        return await _control(entity, key, body, request, repo, user, True)

    @router.post(
        f"/{segment}/{{key}}/unignore",
        response_model=EntityDetail,
        dependencies=[Depends(require_csrf)],
    )
    async def unignore_entity(
        key: str,
        body: IgnoreRequest,
        request: Request,
        repo: SeasonStoreRepository = Depends(season_repo),
        user: AuthUser = Depends(require_roles("auditor")),
    ) -> Any:
        """Un-ignore one entity (baseline reseed, §5.5).

        Args:
            key: The entity key.
            body: Confirmation + expected version.
            request: The current request.
            repo: The season-bound repository.
            user: The authenticated identity.

        Returns:
            The updated detail.
        """
        return await _control(entity, key, body, request, repo, user, False)


for _segment, _entity_name in _SEGMENTS.items():
    _detail_routes(_segment, _entity_name)


async def _stored_status(
    repo: SeasonStoreRepository, entity: str, key: str
) -> str | None:
    """Read one row's currently stored status.

    Args:
        repo: The season-bound repository.
        entity: The entity name.
        key: The entity key as text.

    Returns:
        The stored status, or None when no row matches the key.
    """
    spec_key = _KEY_COLUMN[entity]
    rows = await repo.final_rows(entity)
    existing = next(
        (row for row in rows if str(row.get(spec_key)) == str(key)), None
    )
    if existing is None:
        return None
    return str(existing.get("status") or "new")


async def _control(
    entity: str,
    key: str,
    body: IgnoreRequest,
    request: Request,
    repo: SeasonStoreRepository,
    user: AuthUser,
    ignore: bool,
) -> Any:
    """Shared ignore/unignore implementation (auditor; confirmed).

    Args:
        entity: The entity name.
        key: The entity key.
        body: Confirmation + expected version.
        request: The current request.
        repo: The season-bound repository.
        user: The authenticated identity.
        ignore: True to ignore, False to unignore.

    Returns:
        The updated detail.

    Raises:
        ApiError: 422 without confirmation; 412 stale version; 409 when
            the row is audited (undo the audit first).
    """
    cfg: Config = request.app.state.cfg
    if not body.confirm:
        raise ApiError(
            422,
            "invalid_input",
            f"ignoring {entity} {key!r} requires confirm=True",
        )
    if await _stored_status(repo, entity, key) == "audited":
        raise ApiError(
            409,
            "row_audited",
            "this row is audited; undo the audit before ignoring it",
            entity=entity,
            key=str(key),
        )
    kwargs = {
        "confirm": body.confirm,
        "expected_version": body.expected_version,
    }
    try:
        if ignore:
            await db_audit.ignore_entity_db(
                repo, cfg, entity, key, user.username, **kwargs
            )
        else:
            await db_audit.unignore_entity_db(
                repo, cfg, entity, key, user.username, **kwargs
            )
    except StaleRowVersionError as error:
        return await _stale_response(repo, entity, key, error)
    return await _entity_detail(entity, key, request, repo)


async def _stale_response(
    repo: SeasonStoreRepository,
    entity: str,
    key: str,
    error: StaleRowVersionError,
) -> JSONResponse:
    """Build the 412 body with the FRESH server state (§4.4).

    Re-reads the row after the rolled-back commit so the stale editor
    sees the winner's values, version, and attribution.

    Args:
        repo: The season-bound repository (usable after rollback).
        entity: The entity name.
        key: The entity key.
        error: The raised stale-version error.

    Returns:
        The 412 JSON response.
    """
    spec_key = _KEY_COLUMN[entity]
    rows = await repo.final_rows(entity)
    existing = next(
        (row for row in rows if str(row.get(spec_key)) == str(key)), None
    )
    fresh = _public_row(entity, existing) if existing else None
    return JSONResponse(
        status_code=412,
        content={
            "detail": {
                "code": "stale_version",
                "message": str(error),
                "entity": entity,
                "key": str(key),
                "current_version": error.current_version,
                "row": fresh,
                "last_updated_by": (
                    existing.get("_last_updated_by") if existing else None
                ),
                "last_updated_at": (
                    existing.get("_last_updated_at") if existing else None
                ),
            }
        },
    )


__all__ = ["router"]
