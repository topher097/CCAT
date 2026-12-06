# Duplication resolution — choose "merge here" or "resolve only"

Status: **not started**. Companion to the root-level
`duplication_resolve_plan.md` (the `e598a29` "mark resolved when one
survivor remains" change) and `duplication_merge_plan.md` (the merged
Current column).

## Background

Live case: manual group `manual:34|99` (id `edb966b5ebbb548e`, sponsors).
The owner wants to keep sponsor 34 and copy sponsor 99's contact info
onto it, marking 99 as *Ignore*. Today that is impossible:

- `e598a29` removed the **Current (editable)** column and dropped value
  writes as soon as every member but one is decided
  (`resolvedAdjudication`, `DuplicationDetailView.vue:111–117`;
  backend refusal in `mark_audited`,
  `src/ccat/services/db_duplications.py:873–887`).
- `manual:*` groups write both members with `survivor=None`
  (`db_duplications.py:1284`), so the column binds to nothing on load
  (`boundMember = null` → blank cells; `save()` returns silently at
  `:733–735`).

`duplication_resolve_plan.md` §7 flagged the first gap as an open item.
This plan closes it by making the mode an **explicit auditor choice**
instead of an automatic gate:

| mode | UI action | values | recorded state | survivor audit |
|---|---|---|---|---|
| Merge here | **Save** (decisions + Current values) | carried onto surviving row | `audited` | done in resolution |
| Resolve only | **Mark resolved** (decisions only) | none | `resolved` | later, on the sponsor page |

Checkbox semantics (unchanged): *Ignore* ⇒ discarded (absorb the row —
the merge case); *Not duplicate* ⇒ released back to `status=new` (two
different sponsors — no merge, its own audit page).

Guards that must keep working untouched:

- Audited target row is readonly; carried values onto an audited,
  dispatched sponsor refused (`db_duplications.py:981–990`).
- Round 2 resolved-view persistence: a recorded-`resolved` group shows
  the resolved view across reloads; re-audit of a recorded-resolved
  group still refuses carried values.
- Individual PATCH on a row in a still-pending group is blocked
  (`duplicate_pending`, `api/routes/audit.py:661–672`).

## Ticket 1 — Backend: allow carried values on a pending multi-member audit

Currently `mark_audited` refuses supplied values whenever
`resolved_outcome` (any released/discarded member) and the group is not
yet recorded audited (`db_duplications.py:873–887`). Relax it to allow
values while the group is pending, provided the target row itself is not
audited; keep every audited-row refusal.

- [x] Replace the pending-group value refusal with a target-row-status
      check: values allowed iff target row `status != "audited"`.
- [x] Keep refusal for recorded-`resolved` groups (Round 2 guard).
- [x] Keep refusal for audited targets, incl. dispatched+audited
      (`:981–990`) and the dispatched child lock (`:965–980`).
- [x] `record_duplication_state` records `audited` when the audit
      carried values, `resolved` when it did not (keeps Round 2's
      resolve-view persistence for resolve-only groups; merged groups
      read as fully adjudicated, consistent with single-member audits).
- [x] Tests: values + decided members + non-audited target → written;
      audited target → 409; recorded-resolved re-audit with values →
      409; resolve-only body → no values written, state `resolved`.

## Ticket 2 — Frontend: column availability keyed on recorded status

`resolvedAdjudication` currently triggers on *pending-decision count*
(`DuplicationDetailView.vue:111–117`), hiding the column the moment one
member is decided — even before the group is finalized.

- [x] Gate on the **recorded** group status instead: column/Save
      available while `detail.status` is pending; removed when the group
      is recorded `resolved` or `audited` (Round 2 view persists).
- [x] `columnWritable` / `writesColumn` / `performAudit` follow the same
      recorded-status trigger (`:171–177`, `:736–737`, `:676–679`).
- [x] Keep the two-button choice visible while pending: Save (merge
      here) and Mark resolved (resolve only) — labels unchanged unless
      review says otherwise.
- [ ] Tests: column renders and Save body carries values when one member
      is decided and the group is pending; column absent and
      resolve-only body sent when recorded `resolved`.

## Ticket 3 — Frontend: bind manual groups to a real row

Manual groups have no survivor, so the column is blank and `save()`
no-ops until the auditor picks a sponsor number — and picking does not
seed the draft until reload.

- [x] `pickSponsor` calls `seedDraft()` after rebinding
      (`:421–428`), so cells fill immediately.
- [x] Fallback bind for unbound pending groups: `preferredMember`
      falls back to the first member (`:119–121`), guarded to pending
      groups so resolved groups are unaffected.
- [x] Test fixture: manual-group payload with `survivor: false` on all
      members (existing fixtures hardcode `survivor: true`,
      `frontend/test/duplications.test.ts:41–55`) covering blank-column
      and bound-column states.

## Ticket 4 — Reconcile and docs

- [x] `npm run gen:api` if any route DTO changed (expected: none).
- [x] `audit_architecture.md` §10.5.2/§10.5.6: document the two-mode
      choice and the values-carried ⇒ `audited` recording rule.
- [x] `duplication_resolve_plan.md` §7 open item: mark addressed, link
      this plan.
- [x] `pre-commit run ruff-format --all-files`, `ruff`, `ty`.

## Ticket 5 — Verify

- [x] `pytest` (full suite, xdist) green.
- [x] `cd frontend && npx vitest run` green; `npm run build` clean.
- [x] Live smoke on the running stack: group `edb966b5ebbb548e` —
      un-audit sponsor 34 (admin PATCH `status=new`), pick 34 in the
      group, decide 99 = Ignore, edit Current cells, Save; verify
      `final_sponsor` 34 carries 99's email/phone (`psql`, read-only)
      and the group reads `audited`.
- [x] Resolve-only smoke: create a manual group, decide one member,
      Mark resolved — no values written, group reads `resolved`,
      resolved view persists after reload.

## Ticket 6 — Drop the unaudit dispatched-packet refusal

The undo path's guard is redundant: the audit path already carries
values onto a dispatched row when the target is not audited, and PATCH
edits non-audited dispatched rows freely — while `unaudit` itself
changes no values (row status back to `new`, state row deleted).
Keeping the refusal adds friction without protection.

- [x] Remove the `RowAuditedError` branch in `_remove_audited_state`
      (`src/ccat/services/db_duplications.py:1124–1132`); unaudit works
      regardless of the entry's dispatch state. The value-write guards
      in `mark_audited` (audited + dispatched target) stay.
- [x] Update backend tests asserting the unaudit refusal
      (`test/test_duplications.py`) — dispatched + audited entry now
      undoes cleanly.
- [x] `audit_architecture.md`: update the unaudit description ("An
      entry whose packet is dispatched refuses") to state that undo
      reopens the group regardless of dispatch; the mailed packet is a
      snapshot the system never regenerates.
- [x] Focused checks: duplication test files green; full pre-commit at
      commit time.

## Risks

- `e598a29`'s gate also prevented **accidental** value writes during
  resolve-only flows. Reverting it restores that surface; a write now
  requires typing values + explicit Save, but the silent column removal
  is gone. If unacceptable, add a confirm dialog on Save when values are
  carried and another member is decided.
- Merged groups recording `audited` (not `resolved`) change the button
  view for those groups (Re-audit / Undo audit instead of the resolved
  view). Intentional: a values-carried merge is a full adjudication.
- Legacy groups recorded `audited` by Round 2 keep today's read-only
  column view — no migration needed.

## Implementation notes (as built)

- Recorded-state marker in the frontend is `detail.audited_at != null`:
  the API's `status` is *derived* (one undecided survivor reads
  `resolved` before any audit), so it cannot distinguish a pending
  group from a recorded-resolved one.
- Recorded-`audited` groups keep the read-only column view
  (duplication_resolve_plan.md §8 legacy behavior) instead of hiding it.
- The pending one-survivor state shows the two modes as **side-by-side
  buttons**: **Mark audited** (values + pick → `audited`) and **Mark
  resolved** (value-free → `resolved`); a dirty draft opens the shared
  confirm dialog (primary keeps values → `audited`, alternate drops
  them → `resolved`).
