# src/ccat/audit/

## Responsibility

Audit-state engine: row screening status computation, legacy (pre-store) audit data migration into the current schema, and submission coalescing/duplicate detection helpers.

## Design

- **Pure status logic** (`store.py`, ~2000 lines): `compute_status` / `status_of` derive row status from values; `dob_conflict_notes`, `merge_anomoly`, `coalesce_family_group` merge submissions into reviewable groups. Pure dict-in/dict-out, no ORM.
- **Migration** (`migrate.py`): `run()` overlays legacy audit artifacts onto current rows — unique-key enforcement (`_require_unique_keys`, `_keyed_by`), sponsor/child assignment carry-over (`_carried_sponsor`, `_carry_child_assignment`), legacy bool/text coercion.
- **Error surface** (`__init__.py`): `AuditError`, `RowAuditedError`.

## Flow

Legacy data or new submissions → `compute_status`/`coalesce_family_group` → per-row audit status (clean/needs-review) stored with the registry row → surfaced by `ccat.services.db_audit` and `ccat.api.routes.audit`.

## Integration

Depends on stdlib only. Consumed by `ccat.services` (audit, duplications, pipeline) and `ccat.api.routes.audit`/`diagnostics`. `migrate.run` is invoked from the one-time audit migration path alongside Alembic data migrations.
