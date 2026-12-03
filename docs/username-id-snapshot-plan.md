# Plan: id+snapshot username attribution

Status: **done** — progress tracked in [§9](#9-progress-tracking).

## 1. Goal

Every table that attributes an action to a staff member stores the
username as a plain string at write time (`actor`, `created_by`,
`last_updated_by`, `requester`, `updated_by`, `released_by`). After the
Admin page gained username renames (branch
`users-swap-editable-fields`), those strings go stale: a renamed user's
historical attribution still shows the old name.

Adopt the **id + snapshot** method:

- Keep the existing text column as the **frozen snapshot** (the name as
  known at write time). No column renames, no read-path/DTO/UI changes.
- Add a nullable **`*_id` integer FK to `users.id`** alongside it — the
  durable identity.
- Backfill existing rows once (safe today: assume no username has been
  renamed yet, so `snapshot == users.username` and the join resolves).
- Renames then need **no propagation**: snapshots stay frozen, ids stay
  valid, and the Admin UI can always resolve the current name by id.

System/migration actors (`"system"`, `"migration"`, job-generated
strings) keep their snapshot text and get `NULL` ids — they are not
users.

## 2. Design decisions

| Decision | Choice | Why |
|---|---|---|
| Text column | Keep as-is, semantics become "snapshot at write time" | Zero read-path, DTO, or frontend churn |
| Id column | Nullable FK, same name + `_id` (`actor_id`, `created_by_id`, …) | Nullable because system actors have no user row |
| FK target | `users.id`, no `ON DELETE` | No user-delete route exists; matches `security_audit_events.user_id` style |
| Id resolution | Resolved **inside the repository** at write time from `actor` (username, unique) | No signature churn through ~15 repo methods, ~20 route callers, and the worker; usernames are unique-indexed so one cheap indexed SELECT per write |
| Rename propagation | **None** | The whole point of id+snapshot; rename only touches `users.username` |
| Rename auditability | `user_update` event `details` gains `{"username": {"from": old, "to": new}}` | Once snapshots are frozen, the event is the only trace a rename happened |

## 3. Schema changes (15 tables, 19 columns)

New nullable `Integer` FK → `users.id` columns:

| Table | New column(s) | Next to existing text column |
|---|---|---|
| `final_child` | `created_by_id`, `last_updated_by_id` | mixin `created_by` / `last_updated_by` |
| `final_family` | `created_by_id`, `last_updated_by_id` | " |
| `final_sponsor` | `created_by_id`, `last_updated_by_id` | " |
| `family_holds` | `created_by_id`, `released_by_id` | `created_by`, `released_by` |
| `acquisition_runs` | `actor_id` | `actor` |
| `screening_runs` | `actor_id` | `actor` |
| `duplication_audit` | `actor_id` | `actor` |
| `match_runs` | `actor_id` | `actor` |
| `artifacts` | `created_by_id` | `created_by` |
| `jobs` | `requester_id` | `requester` |
| `clarification_families` | `updated_by_id` | `updated_by` |
| `sponsor_drafts` | `created_by_id` | `created_by` |
| `sponsor_send_attempts` | `actor_id` | `actor` |
| `settings` | `updated_by_id` | `updated_by` |
| `settings_history` | `updated_by_id` | `updated_by` |

Out of scope (already id-based, or not actor attribution):
`security_audit_events.user_id` (FK exists), `sessions.user_id`,
`login_codes.email`, `security_audit_events.object_id` (target label,
not actor), `raw_*` tables (no attribution columns).

## 4. Alembic migration (`20261203_0018_id_snapshot_attribution`)

- `down_revision = "20261202_0017"`.
- SQLite cannot `ALTER TABLE ADD COLUMN` an FK: use
  `batch_alter_table` per table to add the new columns.
- Backfill with one correlated-subquery UPDATE per column:

  ```sql
  UPDATE jobs SET requester_id =
      (SELECT id FROM users WHERE users.username = jobs.requester);
  ```

  Rows whose text is not a username (`"system"`, `"migration"`)
  naturally stay NULL. Snapshot text is untouched.
- Downgrade: drop the added columns (batch_alter).
- Models in `src/ccat/db/models.py` updated to match (mixin gains
  `created_by_id`/`last_updated_by_id`; the three `RowVersionMixin`
  users inherit it).

## 5. Write-path changes

- `src/ccat/db/repositories.py`: module-level helper
  `async def _actor_id(session, username) -> int | None` —
  `select(User.id).where(User.username == username)` scalar, None on
  miss. At every site that writes an attribution column
  (`actor=…`, `created_by=…`, `last_updated_by=…`, `requester=…`,
  `updated_by=…`, `released_by=…`, including `hold.released_by = actor`
  updates), also set the paired `_id` column from the helper.
  - Sites with `actor or "system"` defaults: resolve `actor` when
    present, NULL when defaulted to `"system"`.
- Callers (routes, services, `jobs/worker.py`, `db/migration_io.py`)
  are **unchanged** — they still pass username strings.
- `security_audit_events` rows already carry `user_id`; unchanged.

## 6. Rename-path change (small, independent)

`src/ccat/api/routes/users.py` `patch_user`: when the username changes,
record `details={"fields": sorted(provided), "username": {"from": old,
"to": new}}` in the `user_update` audit event. No propagation call.

## 7. Tests

- `test/test_db_upgrade.py`: extend — pre-upgrade seed rows with
  username and system attribution text, run `db_upgrade`, assert every
  `_id` column resolved for username rows and is NULL for system rows,
  snapshot text unchanged; re-run idempotent.
- `test/test_db_repo.py`: write paths — hold/release, job create,
  artifact create, settings save, final-row update by a real user →
  `_id` set and snapshot text written; `actor="system"` → NULL id.
- Rename test (extend `test/test_api_otp.py::test_admin_user_patch_roundtrip`):
  rename a user that has historical rows → old snapshots unchanged, ids
  unchanged; new writes by the renamed user get the same id + new
  snapshot; `user_update` event carries from/to.
- Everything runs under xdist: per-test isolated DBs via `tmp_path`
  fixtures, no shared state.

## 8. Verification (settled state)

- `.venv/bin/python -m pytest -q` (full suite, serial `-n0` if chasing)
- `pre-commit run ruff-format --all-files`, `ruff`, `ty`
- Frontend untouched → no build/vitest rerun needed unless DTOs change
  (they do not).

## 9. Progress tracking

| # | Lane | Scope (files) | Status |
|---|---|---|---|
| 1 | Models + migration | `src/ccat/db/models.py`, `alembic/versions/20261203_0018_id_snapshot_attribution.py`, `test/test_db_upgrade.py` | done (lane 1 + repairs: inventory constants, migration re-run guard) |
| 2 | Write paths | `src/ccat/db/repositories.py`, `src/ccat/jobs/service.py`, `src/ccat/db/settings.py`, `test/test_db_repo.py` (+ jobs/settings test files) | done (lane 2) |
| 3 | Rename audit detail | `src/ccat/api/routes/users.py`, `test/test_api_otp.py` | done (lane 3) |
| 4 | Final verification | full pytest + pre-commit | done: `pytest -q` → 1114 passed; ruff-format/ruff/ty all Passed |
