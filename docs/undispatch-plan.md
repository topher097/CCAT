# Plan: Rescind a sponsor's dispatched status

Sponsor #118 was dispatched with one Angel; they then asked for more, and
`Children Requested` was raised from 1 to 3. The `dispatched` status now blocks
assigning the two extra Angels. This plan adds a way to rescind the status so
matching can resume — no code changes yet.

## How the dispatched status works

- The single source of truth is `sponsor.packets_dispatched_at`
  (`src/ccat/db/models.py:307`). The UI and every guard read it; there is no
  separate boolean.
- It is stamped in two places:
  - Email send confirmed: `services/db_dispatch.py` (`stamped_store`,
    db_dispatch.py:1169).
  - Manual "mark dispatched": `services/db_manual_match.dispatch_packets`
    (db_manual_match.py:1717).
- It blocks, via `_guard_not_dispatched` (db_manual_match.py:1354):
  - `assign` (db_manual_match.py:1414) — adding Angels.
  - `release` (db_manual_match.py:1596) — moving Angels out.
  - `dispatch_packets` itself (db_manual_match.py:1700).
- It also locks duplication unaudit (db_duplications.py:561, 606) and disables
  the sponsor in the manual-match picker (`MatchView.vue:215`,
  `sponsor-card-list.test.ts:185`).
- Every send is logged in `sponsor_send_attempts` (`db/models.py:1268`) and
  survives rescind — the history is the audit trail, the sponsor stamp is the
  live state.

## Options considered

1. **Hand-edit the live DB** — violates the ground rule (Alembic-only writes;
   `AGENTS.md`). Rejected.
2. **Relax the guards** (allow assign past dispatch) — weakens the invariant
   everywhere for one edge case; the guard exists because the packet that went
   out no longer describes the sponsor. Rejected.
3. **Rescind endpoint** (recommended) — clear `packets_dispatched_at` through
   the normal repository write path, with an audit event and optimistic
   concurrency, mirroring the existing duplication `unaudit` flow
   (`api/routes/duplications.py:398`). The real-world situation ("packet sent,
   sponsor wants more") is exactly an undo-and-redo: rescind, assign the extra
   Angels, regenerate sheets/packet, resend.

## Design

### Backend

1. **Service** — `undispatch` in `services/db_manual_match.py` (next to
   `dispatch_packets`, db_manual_match.py:1661):
   - `await _guard_match_running(repo)` (same as every manual write).
   - Read the stores, resolve the sponsor, refuse 404 when unknown.
   - Refuse 409 when the sponsor is *not* dispatched (nothing to undo).
   - Refuse 409 (`send_in_flight`) when the sponsor's latest
     `sponsor_send_attempts` row is `sending` — a send is mid-flight
     (`repo.sponsor_send_attempts(sponsor_id, limit=1)`, repositories.py:3255).
   - Require the sponsor's `row_version` in the request (`expected_versions`,
     same shape as `dispatch_packets`), 412 on stale.
   - Clear `packets_dispatched_at` (set to `None`) on the sponsor row and
     commit through `repo.commit_assignments` like `dispatch_packets`
     (db_manual_match.py:1731), with an audit event
     `{"actor": "undispatch", "sponsor_id": ..., "previous_dispatched_at": ...}`
     so the record shows what was undone and when it was originally stamped.
   - Return the refreshed `_sponsor_dto`.
   - Never touch `sponsor_send_attempts` rows.
2. **DTO** — reuse `ManualDispatchRequest` shape (sponsor_id +
   expected_versions); add an `ManualUndispatchRequest` only if the schema
   needs to differ. Check `api/dto.py` alongside `dispatch_packets`'s request
   model.
3. **Route** — `POST /seasons/{season}/manual-match/undispatch`
   (`api/routes/manual_match.py`, after `post_dispatch`, line 368):
   - `require_csrf`, `require_roles("admin")` — this is a correction action,
     mirroring duplication unaudit's admin scope; coordinators can ask an admin.
   - Map `ManualMatchError` and `StaleRowVersionError` exactly like
     `post_dispatch` does.
4. **OpenAPI** — refresh `frontend/openapi.json`
   (`scripts/export_openapi.py`) and `npm run gen:api`.

### Frontend

5. **DispatchView** — on a dispatched row (email sent or manually marked),
   show an "Undo dispatch" button (admin-visible; the role map in
   `api/auth.py` `FEATURE_ROLES` drives what's visible elsewhere — follow the
   pattern the unaudit button uses). Confirm dialog stating the packet email
   already went out and must be re-sent after changes.
6. **MatchView** — no change needed: the lock derives from
   `packets_dispatched` (MatchView.vue:215), so it unlocks automatically after
   rescind.

### After rescind (the operator flow for sponsor #118)

1. Undo dispatch on #118.
2. Assign the two extra Angels in Manual Match (guards now pass).
3. Regenerate info sheets if the new children lack them
   (`db_generate` handles sheet + packet).
4. Rebuild the packet, re-draft and resend the email — the new send re-stamps
   `packets_dispatched_at` and appends a second `sponsor_send_attempts` row.

## Edge cases

- **Rescind with an email already sent**: allowed; the old email is stale the
  moment children change — the flow above always ends in a re-send. The
  confirm dialog makes that explicit.
- **Concurrent send**: refused while an attempt is `sending`; the send path
  re-stamps the sponsor at confirm (db_dispatch.py:1169), so rescind and send
  racing is the one real hazard the guard covers.
- **Duplication unaudit**: after rescind, `db_duplications`'s dispatched
  guards stop firing for #118 — consistent, since the packet no longer
  reflects the sponsor.
- **Season scoping**: the route is season-bound like its siblings; no
  cross-season writes.

## Tests

- pytest (services): `undispatch` clears the stamp, writes the audit event,
  refuses when not dispatched / when sending / when stale / unknown sponsor;
  and that `assign` succeeds after rescind.
- pytest (API): route role scope (admin-only), CSRF, 404/409/412 mapping;
  the `test_feature_map_matches_route_guards` drift test updates with the new
  route's scope.
- vitest: DispatchView button renders only for dispatched rows and calls the
  endpoint; existing dispatched-lock tests still pass.

## Verification (once implemented)

1. `just db-reset` (fresh prod snapshot).
2. As admin, Undo dispatch on sponsor #118.
3. In Manual Match, confirm the picker row is enabled again
   (`data-testid="dispatched-warning"` gone in MatchView).
4. Assign 2 Angels; confirm `assigned_count` reaches 3.
5. Rebuild packet, resend; confirm a second `sponsor_send_attempts` row and
   `packets_dispatched_at` re-stamped.
6. `pytest` (focused: `test_db_dispatch`, `test_manual_match`) + `just test-fe`.

## Non-goals

- No rework of the dispatch status model, no bulk rescind, no change to the
  send pipeline or guards' semantics.
