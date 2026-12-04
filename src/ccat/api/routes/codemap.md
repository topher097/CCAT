# src/ccat/api/routes/

## Responsibility

HTTP route modules — one per feature area, each an `APIRouter` mounted by `create_app`. Thin: auth check, DTO decode, delegate to `ccat.services`, map domain errors to `ApiError`, shape views from `dto.py`.

## Design

- Per-module routers; seasonal routes prefix `/seasons/{season}` (audit, diagnostics, dispatch, gift_tracking, clarify-by-season); singletons: `/auth`, `/users`, `/config`, `/jobs`, `/runs`, `/health`, `/artifacts`, `/duplications`, `/manual_match`, `/dbconsole`, `/ai`, `/seasons`, `/clarify`.
- Module-function prefixes define intent: `_view`/`_public_row`/`_detail_dto` (serialization), `_error` (domain→API mapping), `_may_edit`/`_may_send` (permission checks against `AuthUser`), `_stale_response` (409 on `STALE_VERSION`).
- Notable: `dbconsole` guards arbitrary SQL read-only-ish (identifier quoting, statement keyword checks); `health` exposes `/healthz`, `/readyz` (alembic head, artifact root writability); `runs` exposes the run tree/settings; `diagnostics` surfaces duplicates/DOB/email/address issues.

## Flow

HTTP → router handler → deps (`get_uow`, `session_factory_dep`) → service function (e.g., `db_dispatch.send`, `db_duplications.list_groups`, `db_audit.search_all`) → dict result → Pydantic view → JSON. Domain errors raised by services caught per-handler and re-raised as `ApiError` with stable code strings.

## Integration

Depends on `ccat.api` (deps, dto, errors, auth) and `ccat.services.*`. Consumed by the frontend SPA (`frontend/src/api/*.ts` mirrors these endpoints; types generated into `frontend/src/api/schema.d.ts` from the exported OpenAPI contract).
