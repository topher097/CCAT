# src/ccat/

Scope: package root modules `__init__.py`, `acquire.py`, `zite.py`,
`gdrive.py`. Other subsystems (`api/`, `db/`, `services/`, `jobs/`,
`domain/`, engines) have their own codemaps.

## Responsibility

- `__init__.py` — `ccat` CLI front door. Fire command table, config loading,
  logging setup, typed-error→`SystemExit` translation.
- `acquire.py` — module 1 (data acquisition, §5): pull the sponsor/family/child
  Zite tables, apply the config allow-list/renames/system-column mapping, write
  `raw_*` sheets **verbatim**. No cleaning, validation, dedup or ID assignment.
- `zite.py` — adapter over the Zite Database REST API; returns polars
  DataFrames.
- `gdrive.py` — standalone Google Drive upload/download utility (OAuth token
  cache, folder/name resolution); no in-package callers.

## Design

**CLI (`__init__.py`)**
- `_dispatch(name, runner, config, needs_workbook, **kwargs)` is the single
  command path: `load_config` → `setup_logging(cfg.log_file)` → import
  `ccat.<module>` → call the named function with `cfg`.
- Legacy workbook commands pass `needs_workbook=True` and refuse to run when
  `cfg.excel_file` is unset; DB-era commands (`db-import`, `worker`, `serve`,
  `db-upgrade`, …) skip that gate.
- `_typed_errors()` lazily imports every typed pipeline exception
  (`AcquisitionError`, `ZiteError`-backed handlers, `SheetOwnershipError`, …)
  so failures print an actionable message, not a traceback. One central tuple;
  new modules must register their exception there.
- `main()` is the Fire entry point; per-command wrappers (`_acquire_cmd`,
  `_screen_cmd`, …) only marshal flags into `_dispatch`.
- Commands run inline; only `db-dedupe-raw` / `db-repair-duplications` open an
  engine and `asyncio.run` directly, while `serve`/`worker` delegate to
  `ccat.api` / `ccat.jobs`.

**Zite adapter (`zite.py`)**
- `_request(method, path, api_key, json_body)` — bearer auth, 120 s timeout,
  up to `_MAX_RETRIES` (5) retries honoring `Retry-After` on HTTP 429; non-2xx
  bodies become `ZiteError` with the server `error` payload.
- `get_table_data(database)` accepts a dashboard URL
  (`/workspace/{slug}/database/{tableId}/{viewId}`: last `-` segment of the
  slug is the database id) or `DATABASE::TABLE_ID|TABLE_NAME`; resolves the
  table via `_get_database_definition`.
- `_fetch_table_records` pages `POST .../records/list` at 2000 records,
  `createdAt asc` for deterministic order, until `hasMore` is false.
- `_records_to_frame` flattens each record's `fields` dict plus system columns
  `id`, `createdAt`, `updatedAt`; empty table → empty DataFrame.
- Missing `ZITE_API_KEY` raises `ZiteError` before any HTTP call.

**Acquire stage (`acquire.py`)**
- `pull_tables(cfg)` → `zite.get_table_data` for `sponsor`/`family`/`child`;
  `"TODO"` references raise `AcquisitionError`.
- `import_table(frame, table_name, cfg)` builds `key → source column` from
  `cfg.tables[...].columns`: `SYSTEM_COLUMN_MAP` (`zite_record_id → id`,
  `zite_created_at → createdAt`), else `_find_source_column` (exact / lowercase
  / snake_case rename, then unique fuzzy match ≥0.85), else
  `TABLE_SYSTEM_OVERRIDES` (sponsor `created`/`create` ← `createdAt`). Missing
  columns are a structural `AcquisitionError`.
- `_raw_frame` applies `PL_DTYPES` per declared type with strict casts; a
  column that will not cast keeps its inferred dtype (verbatim text survives,
  warning logged). `_verbatim_cell` JSON-serializes dict/list cells
  (deterministic, sorted keys) into string columns.
- `run(cfg)` writes only `raw_*` via `write_sheets(path, "acquire", ...)`,
  guarded by before/after `snapshot_sheets` + `sheets_unchanged` on the final
  sheets (§9): any mutation raises `AcquisitionError`.
- Domain column helpers (`clean_value`, ID assignment, `sibling_dob_conflicts`)
  are re-exported from `ccat.domain` for backward compatibility; this module no
  longer calls them. `dob_conflict_log_frame` + `DOB_CONFLICT_LOG_SCHEMA` build
  the screening-owned `dob_conflict_log` sheet.

**Drive utility (`gdrive.py`)**
- Installed-app OAuth: `_get_service` loads/refreshes `ccat_google_token.json`,
  else runs `InstalledAppFlow` from `ccat_google_credentials.json` (repo root)
  and caches the token. Full `drive` scope.
- `_resolve_folder` accepts an ID, a `.../folders/{id}` URL, or a My Drive root
  alias (`""`, `root`, `my drive`, …) which yields `None` (omit `parents`).
- `_find_file_id` uses an escaped `name = ... and trashed = false` query,
  optionally scoped to a parent; `upload`/`download` are thin wrappers over
  Drive v3 `files().create` (resumable) and `get_media` chunked download.

## Flow

Legacy CLI acquire:
`ccat acquire` → `main` → `_acquire_cmd` → `_dispatch("acquire", "acquire:run")`
→ `acquire.run(cfg)` → `pull_tables` → 3× `zite.get_table_data` (list → paged
records → DataFrame) → per table `import_table` → `_raw_frame` →
`snapshot_sheets` → `write_sheets("acquire")` → `snapshot_sheets` → compare →
raise on final-sheet drift.

Database acquire (current store):
HTTP/API job → `jobs/handlers.acquire` → `services/db_pipeline.acquire` →
`asyncio.to_thread(pull_tables)` → `import_table` per table →
`repo.replace_raw_snapshot("acquire", raw, actor)`.

Zite read: `get_table_data(ref)` → `_get_api_key` → `_get_database_definition`
→ `_fetch_table_records` (offset += 2000 until `hasMore` false) →
`_records_to_frame`.

Drive: `upload(local, folder)` → `_get_service` → `_resolve_folder` →
`files().create`; `download(file, local)` → `_get_service` → `_find_file_id` →
`files().get_media` → `MediaIoBaseDownload` loop.

## Integration

- Consumers of `acquire`: `services/pipeline.acquire` (legacy `run`),
  `services/db_pipeline.acquire` (`pull_tables`, `import_table`,
  `AcquisitionError`), `jobs/handlers` (`AcquisitionError`), `screening`
  (`dob_conflict_log_frame`), `preparation` (`PL_DTYPES`), `db/migration_io`
  (`DOB_CONFLICT_LOG_SCHEMA`).
- Consumers of `zite`: `acquire`, `services/db_pipeline`, `jobs/handlers`,
  `api/errors` (`ZiteError` → HTTP mapping). `config.ZiteSpec` holds the three
  table references.
- `__init__` imports `ccat.config`, `ccat.io` and, on demand, every pipeline
  module; all commands receive a `Config`. `pyproject.toml` entry points:
  `ccat = ccat:main`, `gdrive = ccat.gdrive:cli`, `zite = ccat.zite:cli`.
- `gdrive` is referenced only by its console script; `mail.py` copies its
  OAuth client-file pattern rather than importing it.
- Depends on `polars`, `requests` (zite); `google-api-python-client`,
  `google-auth*` (gdrive); `fire`, `openpyxl` via `ccat.io` (CLI/acquire).
