# Duplication audit — "Mark Resolved" for single-survivor groups

Status: **in progress**. Branch `feature/duplication-resolve-single-survivor`, off `main`.

## 1. Background (current behavior)

A duplicate group's submissions (child / family / sponsor; also
`angel_claim_conflict`) end in one of three states (audit_architecture.md §10.5.1):

| state | trigger | meaning |
|---|---|---|
| surviving entry | left undecided | this submission *is* the entity; the group audits with it |
| released | *Not duplicate* | its own entity; row status `new`, awaits its own audit page |
| discarded | *Ignore* | thrown away; row reduced to identity skeleton |

The detail page's **Current (editable)** column is a *merged entry*: the
server folds every member's raw submission newest-first (newest non-blank
wins), the auditor edits the fold, and the group audit
(`POST /duplications/{id}/audit`) writes the carried `values` onto the
surviving entry's row (`duplication_merge_plan.md`,
audit_architecture.md §10.5.6).

Consequence the owner wants gone: when the auditor has decided every
member but one (*Ignore* / *Not duplicate*) — the state the backend
already derives as **resolved** (exactly one undecided submission) — the
merged column is still shown, still editable, and its values are still
carried as the final values of the surviving entry. At that point the
fold is not a valid source for any entry: the survivor has its own row,
and every released entry keeps its own data and is signed off on its own
audit page (child keeps its screened row `db_duplications.py:1398-1450`;
sponsor keeps its row `:1479-1518`; family gets a new row seeded from
**its own raw record** `:1552-1584`; the group audit only resets
released rows to `status=new` `:882-888`, then the ordinary
`PATCH .../{entity}` audit signs them off — blocked until the group
audit runs, `svc:221-236`).

## 2. New behavior

Trigger: **the group has at least two members and exactly one undecided
submission** (all others *Ignore*/*Not duplicate*, saved or pending) and
the group is not yet audited. Then, on the group detail page (child,
family and sponsor groups alike):

1. The primary action button reads **Mark Resolved** instead of
   *Mark Audited* (same endpoint, same handler).
2. The **Current (editable)** column is removed — no merged values, no
   sponsor-number pick, no carried `values` payload. The surviving
   entry is finalized as its stored row stands (audit body carries only
   `expected_version`).
3. Every released entry's final audit values are audited on **its own
   audit page** — already true end-to-end; the list page already warns
   "N released members still need their own audit"
   (`DuplicationListView.vue:240-246`).

Groups with two or more undecided members keep the merged-column flow.
Single-member groups (resolved with zero decided members) keep the
Current column: the fold of one submission is that entry's own data, so
it is still a valid source.

## 3. Anchors

Backend (`src/ccat/services/db_duplications.py`, `src/ccat/api/routes/duplications.py`):

- `mark_audited` `svc:706-917`: classifies members (`_classify_members`
  → `{"surviving", "released", "discarded"}`, `svc:1853-1880`), refuses
  zero/>1 survivors `:751-760`, builds `supplied`/`carried` `:764-768`,
  reads `recorded` entry key `:811` (None before first audit; unaudit
  clears the state row `:1000`), saves the target once with carried
  values + `audited` status `:889-902`, records state `:909-914`.
- Server never auto-persists the fold: values only land when carried.
- Route `POST /duplications/{id}/audit` `route:315-383`; `AuditError`
  (non-unknown) maps to 409 `conflict` (`api/errors.py:109-114`).

Frontend (`frontend/src/views/DuplicationDetailView.vue`):

- Live resolution: `undecidedMembers` `:100-102` (includes pending
  decisions), `survivingEntry` `:104-107`.
- Current column: th `:1049-1079`, cells `:1156-1170`; draft state
  `:30-31`, seeding `:366-384`, `currentRow` `:141-147`;
  `columnWritable`/`currentReadonly` `:149-157`; sponsor pick
  `:1083-1131`; binding text `:206-217`.
- Actions: `mark-audited` button `:865-874` (label
  `:873`), `markAudited` `:619-630` (blocker when undecided ≠ 1),
  dirty-changes dialog `:1331-1340` with `confirmAuditSave`/`confirmAuditDiscard`
  `:774-788`, `performAudit` `:653-685` (payload `:415-428`),
  `save()` `:712-771` (column write via `patchEntity` when
  `writesColumn`), notice `:678`.

## 4. Implementation lanes

| # | Lane | Scope | Owner | Status |
|---|---|---|---|---|
| L1 | Backend: guard + docstring + openapi + backend tests | `src/ccat/services/db_duplications.py`, `src/ccat/api/routes/duplications.py` (docstring), `frontend/openapi.json` (regen), `test/test_duplications.py` | fixer | in progress |
| L2 | Frontend: resolved mode UI + frontend tests | `frontend/src/views/DuplicationDetailView.vue`, `frontend/test/duplications.test.ts` | fixer | in progress |
| L3 | Reconcile: `npm run gen:api`, docs (`audit_architecture.md` §10.5.2/§10.5.6, merge-plan status) | docs | orchestrator | pending |
| L4 | Verify: targeted `pytest` + `npx vitest run`, full pre-commit | — | orchestrator | pending |

## 5. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | Reuse the audit endpoint and the derived `resolved` state; no new route, DTO field or DB column. | The backend already derives `resolved` and already finalizes the survivor without values (body optional); the change is which values travel and what the button says. |
| D2 | Frontend hides the Current column and sends no `values` in the resolved mode; the mode is computed live from effective decisions (pending included), so the button always says what the click will do. | The column is the only path merged values could re-enter; removing it closes the source. |
| D3 | Backend guard: `mark_audited` refuses any carried values/pick when it is the group's **first** audit (`recorded is None`), exactly one submission survives, and at least one member is decided. AuditError → 409. | The audit request is the trust boundary; the UI alone must not be the only thing keeping merged data off the survivor's row. Single-member groups and re-audits (recorded entry key) keep today's behavior. |
| D4 | New mode requires `members.length > 1`. | "All but one marked" implies a decision was made; a lone submission's fold is its own data and stays a valid source. |

## 6. Progress

- [x] Explore backend flow (explorer A)
- [x] Explore frontend flow (explorer B)
- [x] Write plan skeleton
- [x] Fill anchors from explorer maps
- [x] L1 backend (guard, route docstring, openapi, backend tests)
- [x] L2 frontend (resolved mode UI + tests; 311/311 vitest, build clean)
- [x] Restore the reachable "pick outside the group" refusal test (single-member group); the ignored-pick branch is now unreachable defensive code — kept, untested
- [x] L3 reconcile: `npm run gen:api`, audit_architecture.md §10.5.2/§10.5.6, merge-plan status note
- [x] L4 verify: full `pytest` (1033 passed) + `npx vitest run` (311 passed) + `npm run build` + ruff/ruff-format/ty all clean
- [x] Final summary

## 7. Open item (not in scope, flagged)

A group with one decided member and two or more undecided (the
intermediate state) still shows the editable Current column, but the
merged values can no longer land anywhere: the audit refuses >1
undecided anyway, and once the group reaches the resolved state the
column disappears and column edits are dropped. The UI blocker dialog
prevents any request in that state, so nothing breaks — but the column
there is now a pure preview. Tightening it (read-only as soon as any
member is decided) would exceed the requested trigger and is left
untouched.

**Status:** addressed by `docs/duplication-merge-or-resolve-plan.md`
(branch `feature/duplication-merge-or-resolve`). The column now stays
available on a pending group until a recorded state row exists — even
with one survivor left — and a value-carrying audit records `audited`;
a value-free audit records `resolved` as before.

## 8. Round 2 — the resolved view must persist after "Mark resolved"

Owner report: after clicking **Mark resolved** the view reverts — the
Current (editable) column reappears and the buttons become *Re-audit* /
*Undo audit*. Cause: `mark_audited` records the state row as `audited`
(repositories.py:1775/1783 hard-codes it), `_group_status` reports the
recorded status (svc:1912-1914), so `detail.status` flips to `audited`
and `resolvedAdjudication` (which requires `status !== 'audited'`,
view:109-115) goes false.

Fix: the state row records **`resolved`** when every member but the
survivor is decided (every multi-member audit — the guard makes those
value-free), `audited` otherwise (single-member groups). The frontend
condition then stays true across the audit and across reloads; the
primary button is hidden for `status === 'resolved'` and the admin undo
becomes **Undo resolve**.

Touchpoints found:

- `record_duplication_state` repositories.py:1739-1788 — hard-codes
  "audited"; needs a `status` param (default preserves the decide-path
  caller at svc:1693).
- `pending_groups_by_row` svc:221-224 — skips `status == audited`; must
  skip recorded `resolved` too, but NOT the *derived* pre-audit
  `resolved` (individual PATCH must stay blocked until the group audit).
- `repair_audited_groups` svc:1664 — `status != "audited"` filter must
  include `resolved`.
- `_group_status` svc:1896-1916 — no change (reports the recorded
  status); `status_counts`/list already carry `resolved`.
- `unaudit` svc:933 — no status gate; works for resolved rows; docstring
  wording.
- Guard extension svc:767-779 — a re-audit of a recorded-`resolved`
  group must also refuse carried values.
- Frontend view:883-908 — button hide/labels; `resolvedAdjudication`
  unchanged (backend records `resolved`, so the existing condition
  holds across the audit and reloads); legacy groups recorded `audited`
  keep today's read-only column view.

### Lanes (round 2)

| # | Lane | Scope | Status |
|---|---|---|---|
| R1 | Backend: state status param, guard extension, pending/repair filters, docstrings, openapi, backend tests | store.py, repositories.py, db_duplications.py, routes, test/* | in progress |
| R2 | Frontend: resolved-status view (hide primary button, Undo resolve), tests | DuplicationDetailView.vue, duplications.test.ts | in progress |
| R3 | Reconcile: gen:api, docs touch-up, verify | — | pending |

### Round 2 progress

- [x] Diagnose cause + map touchpoints
- [x] R1 backend (status param, guard extension via `_recorded_state`, pending/repair filters, docs, openapi export, tests incl. sponsor_claims fallout)
- [x] R2 frontend (primary hidden when finalized resolved via `status === 'resolved' && audited_at`, Undo resolve, notice wording, tests)
- [x] Reconcile: `npm run gen:api` (schema.d.ts updated), audit_architecture.md §10.5.2 wording, build re-run against new types
- [x] Verify: full pytest 1033 passed; vitest 312 passed; vue-tsc build clean (pre- and post-gen); ruff-format/ruff/ty clean

#### Round 2 design note

The primary button's visibility is `detail.status !== 'resolved' ||
!detail.audited_at`: a state row always writes `audited_at`, and
`unaudit` deletes the row, so after undo the derived `resolved` detail
has no `audited_at` and "Mark resolved" returns; the finalized state
hides it. Backend records `resolved` on every multi-member (value-free)
audit, `audited` for single-member groups; the decide-path backfill
still records `audited`.
