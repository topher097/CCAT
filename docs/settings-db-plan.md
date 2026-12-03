# Settings stored in the database — implementation plan

Status tracking file. Update checkboxes as work lands.

## Requirement (from user)

Store the complete application configuration (`config/ccat_2026.json`)
in the database instead of the standalone JSON file. The JSON file is
demoted to a seed/import format, the same way the workbook was demoted
at cutover. PostgreSQL snapshots written to S3 then cover settings,
data, users and jobs in one restore.

## Decisions

- **Postgres, not MongoDB or another NoSQL.** The settings are one
  small document whose schema is already enforced by the pydantic
  ``Config`` contract (`src/ccat/config.py`, ``extra="forbid"`` +
  validators). A second database adds a driver, a migration story and a
  second backup target for zero benefit at n=1. Postgres JSONB holds
  the same document with transactions.
- **Singleton row, not key-per-section.** The settings UI reads and
  validates the whole tree anyway (`effective_config` merges the full
  tree). One row = one read, one write, no merge code.
- **JSONB, not 60 columns.** Per-column DDL duplicates the pydantic
  contract in SQL; a key/value EAV table makes type checking
  impossible. Validation stays in ``Config`` — the loader is literally
  ``Config(**row["value"])``.
- **Optimistic writes via ``row_version``**, matching the repo
  convention (every persistent entity carries it). Concurrent admin
  saves: first wins, second gets 409 and must reload-and-reapply.
- **Propagation:** same-process swap in the save handler (API is
  instant); worker and any extra replica use a version-stamped poll on
  their existing reload cadence. ``pg_notify``/``LISTEN`` is a
  Postgres-only fast path, added only if poll latency ever matters.
- **SQLite compatibility:** dev and tests run SQLite; the plain
  SQLAlchemy ``JSON`` column type maps to JSONB on Postgres and plain
  JSON on SQLite, so no dialect branching in the app code.

## Design

### Table (Alembic revision `0017`)

```sql
CREATE TABLE settings (
    key          TEXT PRIMARY KEY,          -- 'current'
    value        JSONB NOT NULL,            -- the full Config tree
    row_version  INTEGER NOT NULL DEFAULT 1,
    updated_by   TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE settings_history (
    id           BIGSERIAL PRIMARY KEY,
    value        JSONB NOT NULL,
    row_version  INTEGER NOT NULL,
    updated_by   TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

The revision's `upgrade()` **seeds** `settings` with the value of the
config file named by ``CCAT_CONFIG`` (or the bundled default) when the
table is empty. An empty settings row must not be able to brick boot —
the migration seeds, not just creates. `downgrade()` drops both tables.

### Config loader (`src/ccat/config.py`)

- `load_config(path)` keeps its signature and all ~40 call sites. It
  gains a DB mode: with no explicit path argument, DB mode is the
  default whenever ``CCAT_DATABASE_URL`` is set (``CCAT_SETTINGS_FROM=file``
  is the explicit opt-out for one-shot seed runs); it loads the
  `current` row through a short-lived sync engine built from
  ``CCAT_DATABASE_URL``, validates with ``Config(**value)``, and applies
  `_apply_env_overrides` exactly as today. The file path remains the
  fallback for CLI commands run before a database exists
  (`--config JSON` always wins for one-shot runs), and for the first
  boot before the migration seeds the row.
- `save_config` becomes "validate + upsert": one transaction that
  (a) updates the `current` row
  (`... WHERE key='current' AND row_version = :seen`; zero rows
  updated → stale-write error → HTTP 409), (b) bumps `row_version`,
  (c) appends a `settings_history` row. The atomic temp-file rename
  goes away with the file.
- `effective_config` keeps its contract (merged tree + dropped keys)
  but reads the row instead of the file; the settings UI API shape is
  unchanged.

### Settings repository (`src/ccat/db/`)

Small repository on the existing UoW pattern: `get()`,
`get_version()`, `save(value, seen_version, updated_by)`. The API
layer never touches the table directly (services orchestrate,
repositories persist).

### API settings route (`src/ccat/api/routes/config.py`)

- GET: read the row, return the same merged tree as today (plus
  `row_version`, which the SPA passes back on save).
- PUT: validate, then the guarded upsert; on success swap
  `request.app.state.cfg = saved_cfg` (instant same-process
  propagation) and return the new tree. On stale `row_version`:
  409 with the current tree so the editor can reload-and-reapply.
- Error mapping for ``ConfigError`` already exists and is unchanged.

### Worker propagation (`src/ccat/jobs/worker.py`)

`_reload_config` reads `get_version()` instead of the file's mtime and
re-reads/rebuilds the full ``Config`` only when the version changed.
Reload always goes through ``_apply_env_overrides`` so a settings save
can never swap the running worker's DSN or re-enable dispatch in a dev
lane. A job that straddles a reload may use old settings for its
duration — same as the file-based behavior; documented, not fixed.

### Bootstrap and seeding

- Boot order: ``CCAT_DATABASE_URL`` (already mandatory in containers)
  → open engine → run migrations → read `settings` row → build
  ``Config``. ``CCAT_CONFIG`` remains the seed source on first boot
  and is optional afterwards.
- `docker-compose` / image entry point unchanged except that the
  config volume's JSON becomes read-only (seed only).

### Backup tie-in

Settings now ride the regular PostgreSQL snapshots. The S3 backup job
(`pg_dump` or pgBackRest) is a deployment concern — cron or sidecar in
`docker-compose` — and is out of scope for app code here; one restore
covers data + settings + users + jobs.

## Rollout order

1. [x] Alembic `0017`: create + seed tables.
2. [x] Settings repository + service.
3. [x] `config.py`: DB mode in `load_config` / guarded upsert in
       `save_config` / row-based `effective_config`.
4. [x] API route: GET/PUT rework, 409 path, `app.state.cfg` swap.
5. [x] Worker: version-stamped reload.
6. [x] CLI: `--config` JSON override preserved (explicit-path file
       mode unchanged — verified by the importer round-trip tests);
       workbook-era commands unaffected.
7. [x] Tests: `test_config.py` needed no repoint (explicit-path file
       mode unchanged); `test_settings_db.py` added; API/jobs tests
       repointed in the API lane.
8. [x] Frontend: settings page sends `row_version` back, handles 409
       with reload-and-reapply.
9. [ ] Docs: `docs/cutover.md` / `docs/environments-plan.md` note the
       JSON file is now seed-only.

## Explicitly skipped

- Mongo/NoSQL and S3-as-settings-store — rejected (see Decisions).
- ``pg_notify``/``LISTEN`` fast path — design noted above, implemented
  only if poll latency is ever a problem.
- Section-level permissions or partial saves — no requirement.

## Risks

- **Empty/lost settings row bricks boot** — mitigated by seeding inside
  the migration and by `load_config` falling back to the bundled
  default when the row is missing.
- **`CCAT_DATABASE_URL` becomes the single required env var** — any
  deployment that relied on editing `ccat_docker.json` for the DSN
  must set it before the cutover deploy.
- **Stale in-memory `cfg` in a multi-replica deployment** — acceptable
  at current scale (one API + one worker, version-stamped poll); the
  listener fast path is the upgrade if replicas appear.
