"""Diagnostic routes (refactor §5.2).

Duplicate/DOB snapshots and the match report are serialised as stored;
email/address/phone rows hide the full provider ``response_json`` unless
``include_payload=true`` AND the caller holds auditor/admin (plan §5.2
provider-payload restriction).
"""

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from ccat.api.auth import AuthUser, current_user
from ccat.api.deps import season_repo
from ccat.api.errors import ApiError
from ccat.db.repositories import SeasonStoreRepository

router = APIRouter(prefix="/seasons/{season}/diagnostics", tags=["diagnostics"])


def _strip_payload(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove ``response_json`` from provider rows.

    Args:
        rows: The log rows.

    Returns:
        Rows without the payload key.
    """
    return [
        {key: value for key, value in row.items() if key != "response_json"}
        for row in rows
    ]


@router.get("/duplicates")
async def duplicates(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    _user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Read the current duplicate-log snapshot.

    Args:
        request: The current request.
        repo: The season-bound repository.
        _user: Authenticated identity.

    Returns:
        The duplicate-log rows.
    """
    return await repo.duplicate_log_rows()


@router.get("/dob")
async def dob(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    _user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Read the current sibling-DOB-conflict snapshot.

    Args:
        request: The current request.
        repo: The season-bound repository.
        _user: Authenticated identity.

    Returns:
        The dob_conflict_log rows.
    """
    return await repo.dob_log_rows()


@router.get("/emails")
async def emails(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    include_payload: bool = Query(False),
    user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Email-validation log; payloads role-gated (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        include_payload: Include the full ZeroBounce response JSON.
        user: Authenticated identity (payload gate).

    Returns:
        The email-validation rows.
    """
    rows = await repo.email_log_rows()
    if include_payload:
        if not set(user.roles) & {"auditor", "admin"}:
            raise ApiError(
                403, "forbidden", "payload access requires auditor or admin"
            )
        return rows
    return _strip_payload(rows)


@router.get("/addresses")
async def addresses(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    include_payload: bool = Query(False),
    user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Address-validation log; payloads role-gated (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        include_payload: Include the full Nominatim response JSON.
        user: Authenticated identity (payload gate).

    Returns:
        The address-validation rows.
    """
    rows = await repo.address_log_rows()
    if include_payload:
        if not set(user.roles) & {"auditor", "admin"}:
            raise ApiError(
                403, "forbidden", "payload access requires auditor or admin"
            )
        return rows
    return _strip_payload(rows)


@router.get("/phones")
async def phones(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    include_payload: bool = Query(False),
    user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Phone-validation log; payloads role-gated (§5.2).

    Args:
        request: The current request.
        repo: The season-bound repository.
        include_payload: Include the full Twilio response JSON.
        user: Authenticated identity (payload gate).

    Returns:
        The phone-validation rows.
    """
    rows = await repo.phone_log_rows()
    if include_payload:
        if not set(user.roles) & {"auditor", "admin"}:
            raise ApiError(
                403, "forbidden", "payload access requires auditor or admin"
            )
        return rows
    return _strip_payload(rows)


@router.get("/checks/{entity}/{key}")
async def entity_checks(
    request: Request,
    entity: str,
    key: str,
    repo: SeasonStoreRepository = Depends(season_repo),
    include_payload: bool = Query(False),
    user: AuthUser = Depends(current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Serve the check rows behind one row's validation badges.

    The row's CURRENT values decide the selection — email checks by
    normalized address, the family's address check by exact query, and
    phone checks by normalized number — matching how
    :func:`ccat.services.db_audit.validation_statuses` computes the
    badge statuses.  Payloads are role-gated like the other
    diagnostics reads (plan §5.2).

    Args:
        request: The current request.
        entity: "family" or "sponsor".
        key: The entity key (family_id / sponsor_id) as text.
        repo: The season-bound repository.
        include_payload: Include the full provider response JSON.
        user: Authenticated identity (payload gate).

    Returns:
        ``{"email": [...], "address": [...], "phone": [...]}`` check
        rows; sections may be empty (unchecked values).

    Raises:
        ApiError: 404 on an unknown entity/key; 403 when payloads are
            requested without auditor/admin.
    """
    from ccat.domain import normalize_phone

    if entity not in {"family", "sponsor"}:
        raise ApiError(404, "not_found", f"unknown entity {entity!r}")
    spec_key = "family_id" if entity == "family" else "sponsor_id"
    rows = await repo.final_rows(entity)
    row = next(
        (
            candidate
            for candidate in rows
            if str(candidate.get(spec_key)) == str(key)
        ),
        None,
    )
    if row is None:
        raise ApiError(404, "not_found", f"unknown {entity} {key!r}")

    wanted_emails = {
        str(row.get(field) or "").strip().lower()
        for field in (
            ("primary_email", "secondary_email")
            if entity == "family"
            else ("email",)
        )
        if row.get(field)
    }
    email_rows = [
        entry
        for entry in await repo.email_log_rows()
        if str(entry.get("email") or "").strip().lower() in wanted_emails
    ]
    wanted_phones = {
        normalize_phone(str(row.get(field)))
        for field in (
            ("phone", "secondary_phone") if entity == "family" else ("phone",)
        )
        if row.get(field)
    }
    phone_rows = [
        entry
        for entry in await repo.phone_log_rows()
        if normalize_phone(str(entry.get("phone") or "")) in wanted_phones
    ]
    address_rows: list[dict[str, Any]] = []
    if entity == "family":
        from ccat.engines.nominatim_address_check import build_query

        query = build_query(
            row.get("street_address"),
            row.get("apt_floor"),
            row.get("city"),
            row.get("state"),
            row.get("zip_code"),
        )
        address_rows = [
            entry
            for entry in await repo.address_log_rows()
            if str(entry.get("query") or "") == str(query or "")
        ]

    privileged = bool(set(user.roles) & {"auditor", "admin"})
    if include_payload and not privileged:
        raise ApiError(
            403, "forbidden", "payload access requires auditor or admin"
        )
    sections: dict[str, list[dict[str, Any]]] = {
        "email": email_rows,
        "address": address_rows,
        "phone": phone_rows,
    }
    if not include_payload:
        return {name: _strip_payload(items) for name, items in sections.items()}
    return sections


@router.get("/match-report")
async def match_report(
    request: Request,
    repo: SeasonStoreRepository = Depends(season_repo),
    _user: AuthUser = Depends(current_user),
) -> list[dict[str, Any]]:
    """Read the latest match-report rows; 404 when no run exists.

    A legitimately absent report is never fabricated as empty (§10).

    Args:
        request: The current request.
        repo: The season-bound repository.
        _user: Authenticated identity.

    Returns:
        The report rows.

    Raises:
        ApiError: 404 when no match run exists.
    """
    rows = await repo.match_report_rows()
    if rows is None:
        raise ApiError(404, "not_found", "no match run exists for this season")
    return rows


__all__ = ["router"]
