# Unmatch child from sponsor — plan

Branch: `feat/unmatch-child`

## Goal

One user action, from the **child info page** and the **family info page**, that
unmatches a child from its sponsor: child returns to the match pool, sponsor's
`assigned_angel_ids` / `num_angels_assigned` recompute, dispatch status
propagates (sponsor returns to un-dispatched), and the child's generated info
sheet is nullified. Destructive-aware confirm popup before acting.

## Key finding (reuse, don't rebuild)

`POST /api/v1/seasons/{season}/manual-match/release`
(`src/ccat/api/routes/manual_match.py:348` → `db_manual_match.release`
`src/ccat/services/db_manual_match.py:1555`) already does most of it:
clears `assigned_sponsor_id` / `assignment_source`, recomputes family +
sponsor summaries via `apply_family_summary` / `apply_sponsor_summary`
(`db_assignments.py:301,336`), guards match-running, checks
`expected_versions` (`child:<zite_record_id>` format), writes audit events,
returns fresh versions. **No new endpoint, no new service function, no
Alembic revision.**

Three gaps release does not cover today:

1. Child info sheet flag untouched (`generated_info_sheet`, `models.py:191`).
2. Dispatched sponsor → release refuses outright (409 `packets_dispatched`,
   guard `_guard_not_dispatched` `db_manual_match.py:1363`); no stamp clear.
3. Sheet flag write would raise `OwnershipError`: ownership set
   `manual_match.child` = `CHILD_ASSIGNMENT_COLUMNS` only
   (`repositories.py:187`, `src/ccat/audit/store.py:70`).

## Design decisions (made; reversible)

- **One request flag, not a new endpoint**: extend `ManualReleaseRequest`
  (`src/ccat/api/dto.py:1079`) with `nullify_sheets: bool = False`. When true
  the release behaves as "unmatch": side effects 1–3 below. Plain release
  (MatchView bulk) stays byte-identical when flag absent.
- **Dispatch propagation**: if the old sponsor has `packets_dispatched_at`
  set, unmatch clears it in the same transaction (audit event
  `manual_undispatch`-style), skipping `_guard_not_dispatched` for unmatch
  only. Send-attempt history rows stay immutable (existing invariant,
  `models.py:1263`). Packet/manifest staleness is already handled downstream:
  `packet_changed` blocker (`db_dispatch._blockers:428`), `send_draft`
  refuses, generation needs `overwrite=True`.
- **Sheet nullify semantics**: clear `generated_info_sheet=False` only.
  Sheet file + `Artifact` row stay (no delete precedent, path is stable per
  angel letter; regeneration via the `generate` job rebuilds it with the new
  sponsor). `shortcut: stale sheet file remains until regenerate, upgrade to
  artifact delete only if users report confusion.`
- **Ownership**: add `"generated_info_sheet"` to the `manual_match.child`
  allowed-columns set (`repositories.py:187`) so it is one commit, one
  transaction, one version check.
- **Confirm copy**: no "cannot be undone" wording precedent exists; use the
  MatchView release tone plus an explicit consequence list. New sentence:
  "This cannot be reversed automatically." (Re-assignment is possible, but
  sheets/packets must be regenerated and re-dispatched.)

## Side effects when `nullify_sheets: true`

1. Per released child: `generated_info_sheet = False` (same commit).
2. Per old sponsor with dispatch stamp: `packets_dispatched_at = None`
   (same commit) + audit event.
3. Family + sponsor summaries recompute (already in release path).

## Lanes

### Lane A — backend (`src/ccat/`)

Scope:
- `src/ccat/api/dto.py` — `ManualReleaseRequest.nullify_sheets` field.
- `src/ccat/db/repositories.py` — ownership set extension (one line).
- `src/ccat/services/db_manual_match.py` — `release()`: read flag; skip
  `_guard_not_dispatched` when flag set; collect old sponsors with stamps;
  clear stamps + `generated_info_sheet` in the same commit; extra audit
  event(s); include affected sponsor ids in result (result DTO already
  carries `sponsors` — verify `packets_dispatched_at` exposure or note).
- No route change beyond the DTO (route validates `confirm` already).

Validation owner: Lane A. Checks: `pytest test/test_manual_match.py -n0` (or
xdist default), then targeted `test/test_db_repo.py`.

Tests (`test/test_manual_match.py`, follow existing helpers `_seed`,
`_dispatch`, `_undispatch`, `_versions`):
- unmatch (flag set) clears `generated_info_sheet` on the child.
- unmatch on dispatched sponsor clears `packets_dispatched_at`, keeps send
  attempt history, succeeds for coordinator role.
- plain release (no flag) on dispatched sponsor still 409 (behavior guard).
- plain release leaves `generated_info_sheet` untouched.
- summaries recompute (sponsor `assigned_angel_ids` loses the angel).
- version mismatch → 412; missing confirm → 422.
- audit events recorded (release + unmatch/dispatch-clear).
- ownership passes (no `OwnershipError`) — implicit via success tests.

### Lane B — frontend (`frontend/`)

Depends on Lane A: `scripts/export_openapi.py` → `frontend/openapi.json` →
`npm run gen:api`.

Scope:
- `frontend/src/api/manual-match.ts` — `release()` body type picks up
  `nullify_sheets` from regenerated schema; no client change needed beyond
  regen.
- `frontend/src/views/ChildDetailView.vue` — show current sponsor in the
  child-identity area + "Unmatch from sponsor" button when assigned;
  opens `ConfirmDialog` (dangerous); on confirm calls
  `release(season, { child_ids: [id], expected_versions, confirm: true,
  nullify_sheets: true })`. Version source: `getEntity()` fetch at dialog
  open (list/table rows carry no `row_version`).
- `frontend/src/views/FamilyDetailView.vue` — in the children table sponsor
  cell (currently a read-only link, `:82-97`), add an unmatch action per
  matched child; same `ConfirmDialog` flow. Refresh table + family state
  after success.
- Reuse `ConfirmDialog` (`frontend/src/components/ConfirmDialog.vue`,
  `dangerous` prop, precedents `MatchView.vue:1235`,
  `DispatchView.vue:623`). No Pinia store — views call the API client
  directly (existing convention).
- Copy (one dialog, both pages), title "Unmatch from sponsor", message:
  clears the child's sponsor, nullifies the child's info sheet, undoes the
  sponsor's packet dispatch; sheets and packets become stale until
  regenerated; "This cannot be reversed automatically."

Validation owner: Lane B. Checks: `cd frontend && npm run build && npx vitest run`.

Tests:
- extend `frontend/test/family.test.ts`: unmatch button renders for
  matched child, dialog text, API call payload, refresh after confirm.
- extend `frontend/test/sponsor-detail.test.ts`-style harness or a small
  child-detail test: button + call (mock `getEntity` + `release`).

### Lane C — reconcile + final

- Reconcile A+B; run `just test` and `just test-fe` once at settled state.
- Update `codemap.md` touched-folder maps only if architecture/flow notes
  change (`services`, `api/routes`, `views` — likely one-line edits).
- Final review with `caveman-review` skill before declaring done.

## Verification claims → evidence

| Claim | Evidence | Owner |
|---|---|---|
| Unmatch clears assignment + sheet flag + dispatch stamp atomically | backend pytest (new tests) | Lane A |
| Plain release behavior unchanged | existing release tests still pass + new guard test | Lane A |
| UI reachable from child + family pages, warns first, sends flag | vitest component tests | Lane B |
| Whole suite green | `just test`, `just test-fe` | Lane C |

## Out of scope (skipped deliberately)

- New endpoint, new service module, Alembic revision, artifact deletion.
- Unmatch from SponsorDetailView (not requested; sponsor page has no
  per-child actions today — trivial to add later on the same pattern).
- Sponsor packet file cleanup / email to sponsor.
