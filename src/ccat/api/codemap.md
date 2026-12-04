# src/ccat/api/

## Responsibility

FastAPI application: app factory, auth adapters (passwordless dev, OIDC, OTP), request dependencies, DTOs/canonicalization, and centralized error mapping.

## Design

- **App factory** (`__init__.py`): `create_app(cfg)` wires middleware (`_redact_and_log` audit logging, `_security_headers`), mounts routers from `routes/`, and serves the built SPA via `_mount_frontend` (`_ImmutableFiles`).
- **Auth adapter pattern** (`auth.py`): `AuthAdapter` protocol with three implementations — `DevPasswordlessAdapter`, `OidcAdapter`, `OtpAdapter` — selected by `adapter_for(cfg)`; `AuthUser` is the resolved principal; sessions stored hashed (`hash_token`, `hash_otp_code`) with expiry checks.
- **Dependencies** (`deps.py`): FastAPI providers `get_cfg`, `get_uow`, `season_repo`, `session_factory_dep` — request-scoped wiring of config, UnitOfWork, and repositories.
- **DTO layer** (`dto.py`): `StrictModel` (Pydantic, forbids extra) plus per-entity view/create/patch models; `canonicalize`/`decanonicalize_patch` translate between API field names and domain canonical names.
- **Error mapping** (`errors.py`): `ApiError` base; `register_error_handlers` converts domain exceptions to HTTP via `_domain_status` (service code constants → status/body), so routes raise domain errors and stay thin.

## Flow

Request → middleware (logging/security) → dependency providers → route handler (in `routes/`) → service call → `ApiError`/domain error → error handler → JSON body `{code, message, context}`. Static/SPA fallback at the end of the routing table.

## Integration

Consumes `ccat.services`, `ccat.db` (UoW/repos), `ccat.jobs` (job service). Routers in `routes/` attach to this package. Frontend SPA is served by the same app; OpenAPI contract exported via `scripts/export_openapi.py`.
