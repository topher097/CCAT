# CCAT — Repository Codemap

Christmas angel-sponsorship registry: acquire data, screen it, match children to sponsors, audit the registry, clarify ambiguities, generate sponsor sheets, and dispatch packets — one season at a time. Python core (`src/ccat/`), SQLite store via SQLAlchemy + Alembic, FastAPI backend, Vue 3 SPA (`frontend/`).

## Root Assets

| File | Role |
|------|------|
| `pyproject.toml` | Python package, deps, pytest-xdist config (`addopts = "-n auto"`) |
| `ruff.toml` / `alembic.ini` | Lint config; Alembic settings |
| `justfile` | Task runner (`just run dev`, `just test`, `just test-fe`, `just ready-py`) |
| `devbox.json` | Dev environment (nodejs_24, npm init hooks) |
| `Dockerfile`, `docker-compose.yml`, `docker-compose.local.yml`, `Caddyfile.dev` | Deployment; see `docs/environments-plan.md` |
| `frontend/openapi.json` | Committed API contract (regenerate via `scripts/export_openapi.py`) |
| `opencode.json` | Agent tooling config (Dokploy MCP) |

## Architecture

- **Layering**: `domain/` (pure primitives) → `db/` (models, repos, UoW) → `services/` (use cases) → `api/` (FastAPI routes) + `jobs/` (durable worker) → `frontend/` (SPA). Engines (`engines/`) are external-service adapters behind ports.
- **Single active store**: SQLite (Postgres-capable). Workbook is import/export only (`ccat db-import`, `ccat workbook-export`). Entity rows carry `row_version` for optimistic concurrency.
- **Artifact storage**: `ccat.storage` seam — S3 (`CCAT_S3_*`) or local `artifact_root`; API serves artifacts via presigned GET or local redirect.
- **Schema changes**: Alembic revisions only — never hand-edit a live database.

## Repository Directory Map

| Directory | Responsibility | Link |
|-----------|----------------|------|
| `src/` | Python package root (`ccat`) | [View Map](src/codemap.md) |
| `src/ccat/` | Top-level modules: CLI dispatch, config, storage seam, screening, stats, acquire ETL, Drive/zite | [View Map](src/ccat/codemap.md) |
| `src/ccat/domain/` | Pure primitives: cleaning, phone/age, sorting | [View Map](src/ccat/domain/codemap.md) |
| `src/ccat/db/` | ORM models, repositories, UoW, engine, workbook import/export | [View Map](src/ccat/db/codemap.md) |
| `src/ccat/services/` | Use-case orchestration shared by CLI + API | [View Map](src/ccat/services/codemap.md) |
| `src/ccat/jobs/` | Durable job registry, worker, handlers | [View Map](src/ccat/jobs/codemap.md) |
| `src/ccat/audit/` | Audit status engine + legacy migration | [View Map](src/ccat/audit/codemap.md) |
| `src/ccat/clarify/` | Clarification extraction, email generation, status | [View Map](src/ccat/clarify/codemap.md) |
| `src/ccat/engines/` | ZeroBounce / Nominatim / Twilio adapters | [View Map](src/ccat/engines/codemap.md) |
| `src/ccat/api/` | FastAPI app, auth adapters, DTOs, error mapping | [View Map](src/ccat/api/codemap.md) |
| `src/ccat/api/routes/` | HTTP route modules per feature area | [View Map](src/ccat/api/routes/codemap.md) |
| `alembic/` | Migration environment (sync engine) | [View Map](alembic/codemap.md) |
| `alembic/versions/` | Linear revision chain, head `20261204_0021` | [View Map](alembic/versions/codemap.md) |
| `scripts/` | Standalone utilities and one-off tools | [View Map](scripts/codemap.md) |
| `frontend/` | Vue 3 SPA served by the API | [View Map](frontend/codemap.md) |
| `frontend/src/` | SPA source layout | [View Map](frontend/src/codemap.md) |
| `frontend/src/api/` | Typed API client + generated schema | [View Map](frontend/src/api/codemap.md) |
| `frontend/src/router/` | Route table | [View Map](frontend/src/router/codemap.md) |
| `frontend/src/stores/` | Pinia stores | [View Map](frontend/src/stores/codemap.md) |
| `frontend/src/composables/` | Shared composition functions | [View Map](frontend/src/composables/codemap.md) |
| `frontend/src/utils/` | Pure helpers | [View Map](frontend/src/utils/codemap.md) |
| `frontend/src/settings/` | Settings tree definitions | [View Map](frontend/src/settings/codemap.md) |
| `frontend/src/components/` | Shared Vue components | [View Map](frontend/src/components/codemap.md) |
| `frontend/src/components/settings/` | Settings renderer components | [View Map](frontend/src/components/settings/codemap.md) |
| `frontend/src/views/` | Route pages | [View Map](frontend/src/views/codemap.md) |
| `frontend/src/views/settings/` | Settings shell pages | [View Map](frontend/src/views/settings/codemap.md) |

## Key Workflows

- **Season pipeline**: acquire → screen → match (`services/db_pipeline.py`, jobs handlers).
- **Registry audit**: row status + duplications + manual match (`services/db_audit.py`, `db_duplications.py`, `db_manual_match.py`).
- **Dispatch**: sponsor packets → email/manifests → mail (`services/db_dispatch.py`, `routes/dispatch.py`).
- **Generation**: sponsor sheets/PDFs with atomic writes (`services/db_generate.py`).
- **Clarify**: ambiguous rows → emails → status (`clarify/`, `services/db_clarify.py`).
- **API contract**: DTOs (`api/dto.py`) → `export_openapi.py` → `frontend/openapi.json` → `npm run gen:api`.
