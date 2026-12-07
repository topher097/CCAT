# alembic/

## Responsibility

Schema migration environment. Alembic runs through the **sync** engine (Alembic does not support async); the FastAPI runtime uses the async engine — both must keep working against the same schema.

## Design

- `env.py` binds `Base.metadata` from `ccat.db.models` as `target_metadata` (autogenerate support) and imports `sync_url_from` from `ccat.db.engine`.
- URL resolution precedence: `CCAT_DATABASE_URL` env var (sync or async spelling, normalized by `sync_url_from`) → `alembic.ini` `sqlalchemy.url` → default `sqlite:///./output/ccat.sqlite3`.
- `render_as_batch=True` for SQLite batch ALTERs; offline mode emits SQL to stdout.
- `script.py.mako` is the template for new revisions; `versions/` holds the chain.

## Flow

`ccat db-upgrade` (or `engine.run_migrations()` programmatically) → `_resolve_url()` → `engine_from_config` online migration → revisions in `versions/` applied in linear chain.

## Integration

Consumed by `ccat.db.engine.run_migrations` (startup bootstrap, also called by `db/migration_io.py`), the CLI (`ccat.db.cli` → `ccat db-upgrade`), and the Docker entrypoint. Rules: never edit a live database by hand — add a revision. See `versions/codemap.md` for the revision chain.
