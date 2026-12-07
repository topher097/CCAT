# src/ccat/db/

## Responsibility

Persistence layer: SQLAlchemy models, repositories, unit of work, engine/session factories, workbook import/export (`migration_io`), artifact registration/resolution (`artifacts.py`), app settings, seed data, and CLI helpers. The single active store is SQLite (Postgres reachable via URL variants); the workbook is an interchange format.

## Design

- **Declarative ORM** (`models.py`): `Base` with `NAMING_CONVENTION`, portable types only, `JSON_DOCUMENT` = JSON with a JSONB Postgres variant. `RowVersionMixin` gives every mutable entity `row_version` (optimistic concurrency) plus `created_*`/`last_updated_*` attribution. Model groups: `final_*` (`FinalChild`/`FinalFamily`/`FinalSponsor`), raw acquisition snapshots (`RawChild`/`RawFamily`/`RawSponsor`, `AcquisitionRun`), diagnostics (`ScreeningRun`, `DuplicateLog`, `DuplicationAudit`/`DuplicationState`, `DobConflictLog`), validation (`EmailCheck*`, `AddressCheck`, `PhoneCheck*`), match (`MatchRun`/`MatchReportRow`/`MatchAssignmentSnapshot`), `Artifact`, jobs (`Job`/`JobEvent`), auth (`User`/`Session`/`LoginCode`/`SecurityAuditEvent`), clarification/sponsor drafts, and `Setting`/`SettingHistory`.
- **Unit of Work** (`uow.py`): `UnitOfWork` wraps one async engine; `session()` commits/rolls back one context, `store()` yields a `SeasonStoreRepository` on a fresh session with the season ensured. Repository writes commit their own short transactions.
- **Repository layer** (`repositories.py`, `settings.py`): `SeasonStoreRepository` serves one season per async session. Typed specs (`_FinalSpec`/`_RowSpec`) map ORM columns ↔ legacy workbook dict vocabulary (two renames translated at the boundary); ownership rules (`WRITABLE_ENTITIES`/`ALLOWED_CHANGES`), staleness checks (`StaleRowVersionError`/`OwnershipError`), no-row-disappearance (`EntityRemovalError`), key validation, and derived recompute (age, sponsor age bounds) live here. `SettingsRepository` adds `StaleSettingsError`.
- **Errors** (`errors.py`): `DbStoreError` base with migration-state, stale-version, removal, ownership and key-validation subclasses.
- **Engine** (`engine.py`): async + sync engine factories with SQLite PRAGMAs, `sync_url_from`, and `run_migrations()` (programmatic Alembic upgrade).
- **Artifacts** (`artifacts.py`): `stage_file` (existence check, S3 upload or local move, hash/size) then `commit_staged` (row insert) so uploads run concurrently and inserts serially; `register_file` is the combined wrapper. `resolve_download` rejects paths escaping the artifact root and picks a safe content type. Local vs S3 mode is decided by `ccat.storage`.
- **Workbook I/O** (`migration_io.py`, ~2000 lines): staged import with pre/post SHA-256, guards against aliasing/nonempty targets (backup required with `--force`), atomic merge (workbook rows win, later acquisition rows survive), validation gate with restore on failure, reuse of a completed batch for the same source hash. Export is read-only rollback evidence. S3 mode refuses `db-import`.

## Flow

Config → engine/session factory → `UnitOfWork` → repositories → ORM models → SQLite. `migration_io` imports a workbook (file → guards → staged validation → repository writes → validation gate) and exports one back. Artifacts flow local file → `stage_file` (S3 upload or local move/hash) → `commit_staged` row; downloads resolve id → contained key → `ArtifactPath`.

## Integration

Consumed by `ccat.services.*` (use cases), `ccat.api.deps` (FastAPI dependency wiring), `ccat.jobs` (worker persistence), and the CLI (`cli.py`, `ccat.db-upgrade`/`db-import`/`workbook-export`). Imports `ccat.domain` (age bounds, key guards) and `ccat.config`; `artifacts.py` and `migration_io.py` import `ccat.storage` (the S3/local seam). `engine.run_migrations` and `alembic/env.py` share `sync_url_from`; models are the target of every Alembic revision.
