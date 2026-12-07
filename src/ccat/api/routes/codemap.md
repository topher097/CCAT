# src/ccat/api/routes/

## Responsibility

HTTP route modules — one per feature area, each an `APIRouter` mounted by `create_app`. Thin: auth/RBAC check, DTO decode, delegate to `ccat.services`, map domain errors, shape views from `dto.py`.

## Design

- **Modules**: `auth` (login/OTP/logout/me), `users` (admin account CRUD), `roles` (admin-only role→feature permissions overview; `/roles/permissions`), `config` (admin settings file), `dbconsole` (admin read-only-ish SQL), `ai` (admin AI helpers), `health` (`/healthz` liveness, `/readyz` DB+migration+artifact-root checks, `/environment` lane name for the SPA dev banner), `seasons` (`/seasons`, `/seasons/current`, overview), `audit` (list/detail/patch/ignore, duplicate views), `duplications`, `diagnostics`, `jobs` (+SSE), `runs` (run settings), `manual_match` (pool, assignments, holds, release), `dispatch` (packet work list, drafts, send), `clarify` (drafts/replies, never sends), `gift_tracking`, `artifacts` (metadata list + contained download; S3 redirect or local `FileResponse`, PII kinds audited).
- **Prefixes**: seasonal routes under `/seasons/{season}` (audit, diagnostics, dispatch, gift_tracking, clarify subset, manual_match, artifacts, runs); singletons `/auth`, `/users`, `/roles`, `/config`, `/jobs`, `/health`, `/duplications`, `/manual_match`, `/dbconsole`, `/ai`, `/seasons`, `/clarify`.
- **Shared conventions**: `_view`/`_public_row`/`_detail_dto` (serialization), `_error` (domain→API mapping), `_may_edit`/`_may_send` (permission checks on `AuthUser`), `_stale_response` (409/412 on `STALE_VERSION`). Mutating routes pair a role guard with `require_csrf`; reads are open to any authenticated user unless noted.
- **RBAC pattern**: `require_roles("auditor"|"coordinator"|"admin")` on the router or handler; `roles.py` renders `auth.FEATURE_ROLES` via `role_permissions()` as `RolePermissionsView`. Keep matrix entries in step with the guards they name (role-matrix test walks `_required_roles`).

## Flow

HTTP → router handler → deps (`get_uow`, `season_repo`, `session_factory_dep`, `current_user`) → service function (e.g. `db_dispatch.send`, `db_duplications.list_groups`, `db_audit.search_all`, `db_manual_match.assign`) → dict result → Pydantic view → JSON. Domain errors surface through the registered handlers in `ccat.api.errors`.

## Integration

Depends on `ccat.api` (deps, dto, errors, auth RBAC helpers) and `ccat.services.*`. Consumed by the frontend SPA; types generated into `frontend/src/api/schema.d.ts` from the exported OpenAPI contract.
