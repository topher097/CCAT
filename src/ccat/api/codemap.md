# src/ccat/api/

## Responsibility

FastAPI application: app factory, auth adapters (dev passwordless, OIDC stub, OTP), sessions/CSRF, RBAC (roles + feature matrix), request dependencies, DTOs/canonicalization, and centralized error mapping.

## Design

- **App factory** (`__init__.py`): `create_app(cfg, config_path)` wires middleware (`_redact_and_log` audit logging + `X-Request-Id`, `_security_headers`, `GZipMiddleware`), mounts every router under `API_PREFIX` (`/api/v1`), and serves the built SPA via `_mount_frontend` (`_ImmutableFiles`). Lifespan seeds bootstrap users (best-effort) and disposes the engine; no startup reconciliation.
- **Auth** (`auth.py`): `AuthAdapter` protocol with `DevPasswordlessAdapter`, `OidcAdapter` (stub), `OtpAdapter`, selected by `adapter_for(cfg)`; `AuthUser` is the resolved principal. Sessions are server-side rows keyed by `hash_token`; OTP codes by `hash_otp_code`; `LoginRateLimiter` instances on `app.state`. In `dev` mode an unauthenticated request falls back to `DEV_AUTO_LOGIN_USERNAME`; other modes 401.
- **RBAC** (`auth.py`): `ROLES` (read_only/auditor/coordinator/admin) and `FEATURE_ROLES` (feature label → granting roles) are the single source; `role_permissions()` exposes the matrix, `require_roles(*roles)` builds a 403-on-mismatch dependency (tags `_required_roles` for the role-matrix test), `require_csrf` guards mutating requests against the session token. Router-level `current_user` in `create_app` runs before route deps.
- **Dependencies** (`deps.py`): `get_cfg`, `get_uow`, `season_repo`, `session_factory_dep` — request-scoped config, UnitOfWork, repositories.
- **DTO layer** (`dto.py`): `StrictModel` (responses tolerate extra; request models set `extra="forbid"`); `canonicalize`/`decanonicalize_patch` translate canonical API names ↔ legacy store names (`LEGACY_COLUMN_RENAMES`); `EntityPatch` generated at runtime from `SavePatch`.
- **Error mapping** (`errors.py`): `ApiError(status, code, message, **context)`; `register_error_handlers` maps typed domain errors via `_domain_status` (412 stale, 409 conflict/audited, 404 unknown, 422 invalid), provider → 502, storage → 503, unexpected → generic 500.

## Flow

Request → middleware (logging, security headers, gzip) → router-level `current_user` → `require_roles`/`require_csrf` → dependency providers → route handler (in `routes/`) → service call → `ApiError`/domain error → error handler → JSON `{"detail": {code, message, ...context}}`. Static/SPA fallback last.

## Integration

Consumes `ccat.services`, `ccat.db` (UoW/repos, seed), `ccat.jobs`, `ccat.storage`. Routers in `routes/` attach here; `scripts/export_openapi.py` exports the contract for `frontend/src/api/schema.d.ts`. SPA served by the same app.
