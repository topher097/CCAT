# Agent Development Guide

A file for [guiding coding agents](https://agents.md/).

## Commands

- **Dokploy MCP**: project config in `opencode.json` exposes the Dokploy API
  (`@dokploy/mcp`, `deploy` preset) as the `tools.dokploy.*` tool namespace.
  It reads `DOKPLOY_CCAT_API_KEY` from `.envrc.private`, so launch agents from
  a direnv-enabled shell (`direnv allow` once). Deployment context:
  `docs/environments-plan.md`.
- **Formatting (Python)**: `pre-commit run ruff-format --all-files`
- **Linting (Python)**: `pre-commit run ruff --all-files` (the hook runs
  `ruff check --fix`)
- **Type Checking (Python)**: `pre-commit run ty --all-files`
- **Why pre-commit, not the raw tools**: the hooks pin the tool versions
  (ruff v0.11.0) and carry their fix flags, so local runs match what the
  commit hook does; `--all-files` covers the whole repo instead of only
  the staged files.
- **Local virtualenv (Python)**: `just ready-py`
- **Environment Loading (system)**: `direnv allow`
- **Full test suite (Python)**: `pytest` (pre-commit runs it on every commit),
  or `just test`
- **Test parallelism**: the suite runs on pytest-xdist, one worker process per
  CPU, configured once via `addopts = "-n auto"` in `pyproject.toml`. Every
  pytest invocation gets it — `pytest`, `just test`, pre-commit and agents.
  Override the worker count per run (`pytest -n 4`); use `pytest -n0` to
  force the serial runner when chasing a hang.
- **Frontend install/build/test**: `cd frontend && npm install && npm run build && npx vitest run`,
  or `just test-fe` (vitest comes from the devbox `nodejs_24` package and
  `frontend/node_modules`)
  - npm 11 gates dependency install scripts: the devbox init hook writes
    `frontend/.npmrc` (generated, gitignored) with the approved packages.
    Add a new dependency's postinstall script to that list in `devbox.json`.
  - The hook also installs `jsdom@28.1.0` over the locked 26.1.0 (jsdom 26
    pulls the deprecated `whatwg-encoding`). `--no-save --package-lock=false`
    keeps `frontend/package.json` and the lockfile untouched; `just test-fe`
    uses the same command.
- **Run the stack**: `just run dev` (live reload, <https://localhost:8443>)
  or `just run img` (build the image, boot it against a scratch Postgres,
  smoke-test `/readyz` and the SPA)
- **Frontend API client**: `cd frontend && npm run gen:api` (regenerates
  `src/api/schema.d.ts` from `frontend/openapi.json`; refresh
  `frontend/openapi.json` with `.venv/bin/python scripts/export_openapi.py`
  after changing API DTOs)

## Directory Structure

- Python core code: `src/`
  - `src/ccat/domain/` — shared pure primitives (age, IDs, DOB, duplicates)
  - `src/ccat/services/` — use-case orchestration shared by CLI and API
    (`db_pipeline.py`, `db_audit.py`, `db_generate.py`, `db_stats.py`,
    `db_clarify.py`, `results.py`, `ports.py`)
  - `src/ccat/db/` — SQLAlchemy models, repositories, unit of work, engine,
    importer/exporter, CLI helpers
  - `src/ccat/api/` — FastAPI app, routes, DTOs, auth/RBAC, error mapping
  - `src/ccat/jobs/` — durable job registry, worker, handlers
  - `src/ccat/engines/` — ZeroBounce/Nominatim adapters (no `scripts/` paths)
- Schema migrations: `alembic/` (run them with `ccat db-upgrade`)
- Vue SPA: `frontend/` (generated API types in `frontend/src/api/schema.d.ts`)
- Deployment: `Dockerfile`, `docker-compose.yml` (+ `docker-compose.local.yml`
  for local work), `Caddyfile.dev`, `docs/`
- Shared data directory: `../IO/`

## Ground rules

- One active store. After cutover the API and worker use SQLite only; the
  workbook is an import/export format (`ccat db-import`,
  `ccat workbook-export`).
- Do not edit a live database by hand — add an Alembic revision.
- Entity writes are optimistic: every persistent row carries `row_version`,
  and updates go through repository ownership rules.
- Keep the domain modules pure of HTTP/ORM concerns; services orchestrate,
  repositories persist, algorithms compute.

## Environments

- New shells should utilize the automatic initialization via `.envrc` and direnv. Use the `Environment Loading` command above.
- Use `uv` for local virtual environment management for python, use the local virtual environment for python development.

## Code Style

- Python

   - Use the `ruff` formatter and linter, respecting all rules present in the `ruff.toml` config file.
   - Use the `ty` type checker to ensure type safety.
   - Use CamelCase for classes and snake_case for functions and variables.
   - Use explicit error handling with try-except blocks.
   - Fully annotate functions' and methods' input and output signatures.
   - Use google docstring formatting for all functions and methods.

- Tests

   - Use the `pytest` framework and place tests within the `test` directory.
   - Classes suffixed with `Test`
   - Methods and functiouns prefixed with `test_`
   - Tests run in parallel across xdist workers, so each one must stand
     alone: no ordering assumptions, no shared files or state between
     tests, and every file a test writes goes under `tmp_path`.

## Workflow

- **Pre-commit skip**: run pre-commit hooks only when the commit touches files
  the hooks cover (Python, config). Pure non-code commits (docs, generated
  codemaps) skip pre-commit to save time. Always run it before pushing or
  opening a PR.
- **Codemap updates**: before every commit, update `codemap.md` (root) and the
  touched folder's `codemap.md` when the changes affect architecture,
  directories, module responsibilities or data flow. Skip for trivial diffs
  that change none of these.
- **Lane review (subagents)**: run the `ponytail-review` skill on every
  subagent lane's work before reconciling. Re-delegate found fixes to the
  same lane session — never a fresh lane.
- **Final review (sessions)**: run the `caveman-review` skill on the finished
  overall implementation before declaring done.
- **Subagent code edits**: every subagent touching code uses the `ponytail`
  skill; name it in the delegation prompt.
- **Implementation plans**: plans live in `docs/` as markdown, short kebab-case
  name reflecting content, written to track step progress and structured with
  subagent lanes in mind (one section per lane, its scope and validation
  owner). After writing, overview the plan with the `verification-planning`
  skill and apply its updates before delegating work.

## Repository Map

A full codemap is available at `codemap.md` in the project root.

Before working on any task, read `codemap.md` to understand:
- Project architecture and entry points
- Directory responsibilities and design patterns
- Data flow and integration points between modules

For deep work on a specific folder, also read that folder's `codemap.md`.
