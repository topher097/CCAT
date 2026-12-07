# src/ccat/

Scope: package root modules. Subpackages `domain/`, `services/`, `db/`,
`api/`, `jobs/`, `engines/`, `audit/` and `clarify/` have their own codemaps.

## Responsibility

- `__init__.py` — `ccat` CLI front door. Fire command table, config loading,
  logging setup, typed-error→`SystemExit` translation.
- `config.py` — pydantic configuration contract plus loader/saver. The live
  source is the `settings` DB row (`'current'`); the JSON file is the seed and
  the fallback. Owns the `StorageSpec.artifact_root` setting.
- `storage.py` — the single artifact-storage seam. Local paths in local mode,
  `s3://` objects in S3 mode (`CCAT_S3_BUCKET` set), same API either way.
  Every generated file the web backend stores or serves goes through it; no
  other module imports boto3 or cloudpathlib.
- `screening.py` — module 2 (pre-audit screening): cleans raw rows in memory,
  seeds/reconciles persistent finals, refreshes duplicate/DOB diagnostics,
  runs resumable ZeroBounce + Nominatim checks, and AI-screens unscreened
  children through opencode.
- `stats.py` — module 6 (statistics report): daily admissions chart,
  per-pickup-location table and gender/age distributions rendered to dated
  HTML + PDF; `--raw` uses ephemeral prepared rows.
- `acquire.py` — module 1 (data acquisition): pull Zite tables, apply the
  config allow-list/renames/system-column mapping, write `raw_*` verbatim.
- `zite.py` — adapter over the Zite Database REST API; returns polars frames.
- `gdrive.py` — standalone Google Drive upload/download utility (OAuth token
  cache); no in-package callers.
- Other root modules: `io.py` (atomic workbook I/O, sheet-ownership matrix,
  logging), `preparation.py` (pure cleaning/duplicate/linkage/DOB work),
  `match.py` (module 4), `child_info_generate.py` (module 5),
  `sponsor_packets.py` (module 5b), `clarify/` (module 7), `audit/`
  (persistent final store + v1 migration), `consolidate.py` (v2 conversion),
  `mail.py` (Gmail dispatch transport).

## Design

**CLI (`__init__.py`)**
- `_dispatch(name, runner, config, needs_workbook, **kwargs)`: load config →
  `setup_logging` → import `ccat.<module>` → call with `cfg`. Legacy workbook
  commands refuse to run without `excel_file`; DB-era commands skip that gate.
  `serve`/`worker` delegate to `ccat.api` / `ccat.jobs`.
- `_typed_errors()` centrally collects the typed pipeline exceptions
  (`ConfigError`, `ScreeningError`, `StatsError`, `StorageError`, …); new
  modules must register theirs there.

**Config (`config.py`)**
- `Config` (`extra="forbid"`) composes per-module specs; validators enforce
  vocab references, positive counts, py3o mappings, timezones and
  `MM/DD/YYYY` dates.
- `load_config(path)`: an explicit path reads that JSON; otherwise the
  settings row when `settings_from_db()` (`CCAT_DATABASE_URL` set,
  `CCAT_SETTINGS_FROM` not `file`), else the seed (`CCAT_CONFIG`, default
  `config/ccat_2026.json`). An empty row falls back to the seed.
- `effective_config` overlays a source onto model defaults and reports
  dropped keys; `save_config` validates, then atomically writes the JSON or
  guarded-upserts the settings row (`StaleSettingsError` on stale version).
- `_apply_env_overrides`: `CCAT_DATABASE_URL`, `CCAT_DISPATCH_ENABLED`
  (empty = no override), `CCAT_ENVIRONMENT`; a containerized config without
  a DSN → `ConfigError`. `StorageSpec` carries `database_url` +
  `artifact_root` (and deprecated `mode`).

**Artifact storage (`storage.py`)**
- S3 mode iff `CCAT_S3_BUCKET` is set; local mode never touches
  cloudpathlib. Env: `CCAT_S3_PREFIX`, `_REGION` (`us-east-1`),
  `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `_ENDPOINT`, `_MAX_WORKERS` (8).
- `get_client()` builds one shared `S3Client` under a double-checked lock
  (boto3 session creation is not thread-safe), sizes the pool to 2× workers,
  sets 8 MiB multipart, and registers it as cloudpathlib's default.
- `artifact_root()` → `s3://<bucket>/<prefix>/` or the local root;
  `resolve(rel)` joins a root-relative key; `scratch()` yields a temp dir
  outside the artifact root, removed on exit.
- `upload_atomic` hashes/sizes the local bytes first, then publishes
  (local: temp + `os.replace`; S3: `upload_from`) → `UploadResult(key,
  sha256, size)`; failures → `StorageError`. `download_many` runs every job
  into a caller-owned dir (bypassing cloudpathlib's racy cache), then raises
  `BatchError(failures)`.
- `presigned_get` mints a boto3 GET URL (S3 only); `probe()` does HeadBucket
  plus a PUT/GET/DELETE of `_health/readyz-probe-<pid>` and never raises.

**Screening (`screening.py`)**
- `run(cfg, redo, test, overwrite, skip_email_check, skip_address_check)`:
  `prepare_persistent_store` → `reconcile_preparation(refresh_existing)` seeds
  new finals and merges machine-owned fields → refresh `duplicate_log` /
  `dob_conflict_log` → external checks → AI targets.
- `check_emails` dedupes against `email_validation_log`, uses the bulk
  endpoint (100/call) or threaded calls, stores the verbatim response;
  out-of-credits stops the run. `check_addresses` dedupes normalized
  Nominatim queries, paces by `address_check.delay`, failures non-fatal.
- AI contract: `RESPONSE_COLUMNS`/`AdjChildRow` (strict key set, ISO dob,
  enum sizes), `PROMPT_FIELDS` only (no names/contacts), model `null` =
  "no changes". `screen_child` retries once; `screen_children` uses a thread
  pool + tqdm and cancels queued tasks on Ctrl-C.
- `_screen_targets` uses `OPENCODE_BASE_URL` or an embedded
  `opencode serve` (one session per thread, re-created once on
  `SessionNotFoundError`); `_require_opencode_v2` fails fast without CLI v2.
- `dense_final_row` overlays non-null corrections, recomputes
  `age_at_xmas`, preserves human edits unless `overwrite_new` + status
  `new`, keeps assignment/generation/audit columns. Each success persists
  on the main thread; `--redo`/`--overwrite` only clear `screened` first.

**Statistics (`stats.py`)**
- `_load_enriched` reads eligible finals via
  `audit.store.read_eligible_final_frame` (or `prepare_workbook` for `raw`),
  joins family pickup location, normalizes aliases and gender keys; the
  daily horizon is `max(today, first, last UTC day)`.
- Matplotlib (Agg) → base64 PNG; Jinja HTML → xhtml2pdf PDF with explicit
  px sizes (xhtml2pdf ignores `width: 100%`). PDF failure raises
  `StatsError` after the HTML exists.

**Zite adapter / acquire / Drive**
- `zite`: bearer auth, 120 s timeout, 5 retries honoring `Retry-After` on
  429, non-2xx → `ZiteError`; `get_table_data` accepts a dashboard URL or
  `DATABASE::TABLE_ID|NAME`, pages `records/list` at 2000 rows
  (`createdAt asc`), flattening fields plus system columns.
- `acquire`: `pull_tables` (`"TODO"` → `AcquisitionError`); `import_table`
  maps keys via `SYSTEM_COLUMN_MAP`, renames, fuzzy match ≥0.85 and
  `TABLE_SYSTEM_OVERRIDES`; `_raw_frame` applies `PL_DTYPES` strictly and
  JSON-serializes dict/list cells; `run` writes only `raw_*` under
  before/after sheet snapshots.
- `gdrive`: installed-app OAuth with a cached token; folder ID/URL/root
  alias resolution, escaped `name = ... and trashed = false` query, Drive
  v3 resumable create and chunked `get_media`.

## Flow

- Legacy CLI acquire: `ccat acquire` → `_dispatch("acquire", "acquire:run")`
  → `pull_tables` → 3× `zite.get_table_data` → `import_table` →
  `snapshot_sheets` → `write_sheets("acquire")` → drift check.
- DB acquire: API job → `jobs/handlers.acquire` → `services/db_pipeline` →
  `asyncio.to_thread(pull_tables)` → `repo.replace_raw_snapshot`.
- Screen: `ccat screen` → `screening.run` → prepare → reconcile finals →
  log sheets → email/address checks → pick unscreened children (or redo /
  overwrite / first family) → opencode sessions → per-child
  `dense_final_row` → persisted final store.
- DB screen: job → `services/db_pipeline` runs the same stages over the
  SQLite repositories, reusing screening's engines, row builders and AI
  helpers.
- Stats: `ccat stats [--raw]` → `stats.run`; the API/job path →
  `services/db_stats.stats`, which reuses `stats` constants, template and
  figure helpers against DB rows.
- Config: `load_config` → explicit JSON or settings row → seed fallback →
  `_apply_env_overrides`.
- Artifacts: service stages a file in `storage.scratch()` →
  `storage.upload_atomic` → `db.artifacts.register_file`; a download is a
  presigned redirect in S3 mode, otherwise a contained local file response.

## Integration

- `storage` consumers: `db/artifacts` (root/resolve/upload/download),
  `db/migration_io`, `services/db_pipeline`, `services/db_generate`,
  `services/db_stats`, `services/db_clarify`, `services/db_dispatch`,
  `api/routes/artifacts` (presigned GET),
  `api/routes/health` (`probe`), `api/errors` (`StorageError` → HTTP 5xx),
  and `__init__._typed_errors`.
- `config` consumers: every module takes a `Config`; `services/settings` and
  `db/settings` back the settings row (`StaleSettingsError`), `db/engine`
  derives the sync URL, and the API settings routes read/write via
  `effective_config` / `save_config`.
- `screening` consumers: `services/pipeline` (legacy run), `services/db_pipeline`
  (checks + AI internals), `jobs/handlers` and `api/errors`
  (`ScreeningError`), `db/migration_io` (log schemas),
  `services/db_duplications` and `preparation` (log contracts),
  `consolidate` (`_address_engine`),
  `clarify/email_gen` (`_require_opencode_v2`).
- `stats` consumers: `services/db_stats` (constants, template, figures),
  `api/routes/seasons` and `jobs/handlers` (`StatsError`).
- Consumers of `acquire`: `services/pipeline`, `services/db_pipeline`,
  `jobs/handlers` (`AcquisitionError`), `screening`
  (`dob_conflict_log_frame`), `preparation` (`PL_DTYPES`), `db/migration_io`
  (`DOB_CONFLICT_LOG_SCHEMA`).
- Consumers of `zite`: `acquire`, `services/db_pipeline`, `jobs/handlers`,
  `api/errors` (`ZiteError`); `config.ZiteSpec` holds the table refs.
- `pyproject.toml` entry points: `ccat = ccat:main`, `gdrive =
  ccat.gdrive:cli`, `zite = ccat.zite:cli`.
- Deps: `pydantic` + `zoneinfo` (config), `cloudpathlib` + lazily imported
  `boto3` (storage), `polars`, `requests` (zite/checks), `opencode` SDK
  (screening), `matplotlib`, `jinja2`, `xhtml2pdf`, `Pillow` (stats),
  `fire`, `openpyxl` via `ccat.io`.
