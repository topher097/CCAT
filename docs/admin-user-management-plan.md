# Admin user management: delete, default-active listing, dev toggle

Branch: `admin-user-delete-dev-toggle`

## Goal

Three admin-page changes:

1. Delete staff accounts that are no longer active.
2. User listing shows only active accounts by default (inactive behind a toggle).
3. Mark an account as dev (`dev_no_password`) via a checkbox.

## Contract (fixed before lanes start)

- `DELETE /api/v1/users/{user_id}` (admin + CSRF). Returns 204.
  - 404 unknown user.
  - 409 when the target is still `active` (deactivate first) or when the
    admin targets their own account (same lockout guard as PATCH).
  - Deletes dependent rows and NULLs nullable `users.id` FK columns
    (plain FKs, no `ondelete`): `sessions` rows are deleted; nullable
    snapshot columns (`created_by_id`, `last_updated_by_id`, audit
    actor ids) are set to NULL; the frozen `*_by` text names survive.
  - Audited as `user_delete` with the target username.
- `PATCH /api/v1/users/{user_id}` accepts `dev_no_password: bool` in
  `UserPatch`. 409 when an admin removes dev from their own account
  while it is their only passwordless path — kept simple: dev flag
  changes are audited under `user_update` with the field diff.
  Note: `dev_no_password=true` permits passwordless login on any lane
  (`ccat.api.auth`); UI copy warns about this.
- Frontend `User` type adds `dev_no_password` reads; `deleteUser(userId)`
  helper; `UserPatch` gains `dev_no_password?`.
- Admin list: `showInactive` defaults to `false`; inactive accounts
  render a Delete button (visible only when the row is inactive).

## Lanes

| Lane | Scope | Validation |
|------|-------|-----------|
| A (backend) | `src/ccat/api/routes/users.py`, `src/ccat/api/dto.py`, `test/` (new or existing user-route tests) | focused pytest on user-route tests |
| B (frontend) | `frontend/src/views/AdminView.vue`, `frontend/src/api/users.ts`, `frontend/test/` | vitest run on its tests only |

Shared files NOT touched by lanes: `frontend/src/api/schema.d.ts`,
`frontend/openapi.json` (regenerated in reconciliation), no Alembic
revision (no schema change).

## Progress

- [x] Recon: routes, DTOs, models, FK graph, frontend admin view
- [x] Branch created
- [x] Plan written
- [x] Lane A: backend DELETE + dev patch (5 focused tests pass)
- [x] Lane B: frontend delete button + dev checkbox + default filter (7 tests pass)
- [x] Reconcile: OpenAPI export, `gen:api`, ruff/ty pass
- [x] Full test suite (pytest) + frontend build + vitest (build + vitest 354 pass; pytest 1132 pass)
- [x] Commit

## Decisions

- No Alembic migration: `dev_no_password` column already exists; delete
  is row cleanup, not schema change.
- Delete is inactive-only instead of a free delete: matches the request
  ("delete users if they are no longer active") and keeps an audit trail
  for anyone who ever logged in — active users deactivate instead.
