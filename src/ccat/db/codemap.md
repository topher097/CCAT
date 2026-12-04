# src/ccat/db/

## Responsibility

Persistence layer: SQLAlchemy models, repositories, unit of work, engine/session factories, workbook import/export (`migration_io`), artifact storage, app settings, seed data, and CLI helpers. The single active store is SQLite (Postgres reachable via URL variants).

## Design

- **Declarative ORM** (`models.py`): `Base` + `RowVersionMixin` — every persistent entity row carries `row_version` for optimistic concurrency. Core entities: `Season`, `FinalChild`, `FinalFamily`, `FinalSponsor`, `FamilyHold`, `GiftTracking*`, `AcquisitionRun`, users/sessions.
- **Unit of Work** (`uow.py`): `UnitOfWork` owns session lifecycle and hands out repositories (`SeasonStoreRepository`, settings, users).
- **Repository layer** (`repositories.py`, `settings.py`): typed specs (`_FinalSpec`/`_RowSpec`) map between ORM models and dict payloads; ownership/staleness rules live here, raising `StaleRowVersionError` / `OwnershipError`.
- **Error hierarchy** (`errors.py`): `DbStoreError` base with domain-specific subclasses (stale row versions, migration state, key validation).
- **Engine** (`engine.py`): async + sync engine factories with SQLite PRAGMAs and `run_migrations()` (programmatic Alembic upgrade).
- **Workbook I/O** (`migration_io.py`, ~2000 lines): imports/exports the Excel workbook (staged import with SHA-256 snapshots, Detroit-timezone sidecars); the workbook is an interchange format, not a second store.

## Flow

Config → engine/session factory → `UnitOfWork` → repositories → ORM models → SQLite. Import/export enters through `migration_io` (file → staged validation → rows) and exits via workbook export. Artifacts are registered and resolved as files on disk plus DB metadata (`artifacts.py`).

## Integration

Consumed by `ccat.services.*` (use cases), `ccat.api.deps` (FastAPI dependency wiring), `ccat.jobs` (worker persistence), and the CLI (`cli.py`, `ccat.db-upgrade`). `engine.run_migrations` and `alembic/env.py` share `sync_url_from`. Models are the target of every Alembic revision.
