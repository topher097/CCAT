# Duplication-Audit Fixes — Implementation Plan

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked

Five bugs in the Duplication audit resolution (family duplicate groups in
particular). Backend lane touches `src/ccat/services/db_duplications.py`,
`src/ccat/api/dto.py`, and the backend tests; frontend lane touches
`DuplicationDetailView.vue`, `api/duplications.ts`, and its tests.

## Bug 1 — Children attributed to the wrong family entry (time-based grouping)

`_family_children_by_entry` (`src/ccat/services/db_duplications.py:2208`)
assigns a child to the *latest member submitted at-or-before the child's
time*. Children are actually submitted **just before** their family entry,
so that rule pins every child to the *previous* entry (or the first one).

Fix: a child belongs to the **first member submitted at-or-after the
child's own timestamp** (the entry that came in right behind it).
Fallbacks stay: no usable child timestamp → first member; child later
than every member → last member (latest submission of the family).

- [x] Rewrite the attribution loop (one pass: track the last member
      strictly before the stamp, stop at the first member at-or-after it).
- [x] Update the docstring.
- [x] Test: two family members t1 < t2 → child stamped between them shows
      under member 2; child stamped before both → member 1; no stamp →
      member 1. (`test/test_duplications.py`)

## Bug 2 — Family number reassignment without a prompt; un-toggling breaks

Today `not_duplicate` on a family member (`_release_family`,
`db_duplications.py:1424`) silently creates a new family row with a new
`family_id`, and un-toggling (`_undo_release_family`,
`db_duplications.py:1904`) **deletes** that row — `commit_finals` refuses
removals (append-and-merge), raising
`EntityRemovalError: commit would remove persisted family key(s):
['167']; final stores are append-and-merge, not projections`. With
children on the created family it refuses with "move them back" instead,
so the toggle is a one-way trap.

Design (append-and-merge respected; no silent reassignment):

- **Prompt (frontend)**: clicking *Not duplicate* on a **family** member
  opens a confirm dialog first ("creates a new family with a new number;
  children stay where they are until you reassign them; applied on
  save"). Child/sponsor groups keep the direct toggle.
- **Clear (backend)**: `_undo_release_family` no longer deletes anything.
  The created family row is marked **ignored** through
  `db_audit.ignore_entity_db` (same destructive-skeleton path the ignore
  decision uses), so the key stays persisted and the row drops out of
  every view. A child audited with a dispatched packet sitting on that
  family still refuses (its values are final).
- **Visibility**: children on the created family keep their
  `family_id` — they stay listed in the children table, shown against a
  now-ignored family, and the auditor must move them before the audit is
  accepted. Nothing is silently reassigned to the surviving family.
- **Group span**: `_family_ids` grows to the full span (shared family +
  live released families + trail-released families from *all*
  `duplication_audit` rows, including cleared ones whose created row is
  now the ignored tombstone). Assignment targets are the span minus
  ignored rows.
- `_group_family_row` and the `own`-row branch of `_member_row` skip
  ignored rows, so the tombstone can never be picked as the group's
  shared family row.
- `assign_group_children`: target must be a live group family; source may
  be any span family or unassigned.
- `mark_audited` (family groups): refuses to finalize while any child of
  the span sits on an ignored family — the forced re-assignment gate.

- [x] Backend: tombstone clear (no delete, no EntityRemovalError), span
      + assignable sets, ignored-row filters, mark_audited gate.
- [x] Backend tests: release → assign child to new family → clear (no
      error; row ignored; child still listed; audit refuses) → reassign →
      audit succeeds; release → clear with no children (the reported
      ['167'] repro).
- [x] Frontend: family not_duplicate confirm dialog; entity hint text.
- [x] Frontend tests: dialog on family not_duplicate; confirm queues the
      decision.

## Bug 3 — Children table lacks audit / sponsor indicators

`_group_children` / `_family_children_by_entry` child payloads carry only
name/dob/family/angel. The family audit view's children table needs each
child's audit status and sponsor-match status.

- [x] Backend: add `status` and `assigned_sponsor_id` to both child
      payload builders; extend `DuplicationChild` (`src/ccat/api/dto.py`);
      regenerate `frontend/openapi.json` + `frontend/src/api/schema.d.ts`
      (`scripts/export_openapi.py`, `npm run gen:api`).
- [x] Frontend: children table gets "Audit" (StatusBadge) and "Sponsor"
      (badge `sponsor N`, or "—") columns; `api/duplications.ts` type
      updated.
- [x] Frontend test: badges render from the payload.

## Bug 4 — Sponsor-matched children must not be ignorable

A child that already has a sponsor match must not be discardable in a
duplicate group.

- [x] Backend: `_ignore_member` refuses a child row whose
      `assigned_sponsor_id` is set (AuditError explains it).
- [x] Frontend: the Ignore checkbox is disabled for such members with an
      explanatory title.
- [x] Backend test: ignore on a matched child raises.

## Bug 5 — Un-toggling a checkbox does not update the rendered state

- Ignore: `askIgnore` early-returns when the member is already ignored
  (stored *or* pending), so the dialog never opens, no clear is queued,
  and the box visually stays checked. Fix: when already ignored, the
  click routes straight to `toggleDecision` (queues `clear`, or drops a
  pending choice); the dialog only guards a fresh ignore.
- Not duplicate: the stored-decision uncheck already queues `clear`
  locally; the box re-checked itself after reload because the server-side
  clear failed (bug 2's `EntityRemovalError`). Fixed by bug 2.
- [x] Frontend: ignore uncheck path.
- [x] Frontend tests: stored ignore uncheck queues clear; stored
      not_duplicate uncheck queues clear on a two-member (family-shaped)
      group.

## Follow-up — 'Not duplicate' logic on child and sponsor groups

Round 1 gave family groups a confirm prompt before *Not duplicate* and a
safe un-toggle (tombstone + reassignment gate). The same logic now goes
onto the child and sponsor duplication audits (the individual child/
sponsor row pages have no duplicate UI — the Duplications section owns
it):

- **Prompt (frontend)**: *Not duplicate* on a child member opens a
  confirm dialog first (it mints a new angel letter — a new angel of the
  family with its own sheet and sponsor assignment). On a sponsor member
  it confirms that both submissions stay separate sponsors (only the
  duplicate flag clears). Un-toggling an already-released member stays a
  direct click, as on family.
- **Clear guard (backend)**: un-toggling a released child whose row has
  meanwhile been sponsor-matched or audited would silently re-flow its
  angel letter under a live match / audited row. `_clear_member` refuses
  with "unassign it / un-audit its own row first" — the child mirror of
  the family dispatched-packet guard. A plain released child still
  re-joins the group's shared letter.
- **No reassignment gate needed**: a child release assigns its letter at
  decision time (protected by the guard); a sponsor release mints
  nothing. The family children gate has no child/sponsor analog.

- [x] Frontend: per-entity release prompt (child / sponsor / family),
      message text, tests.
- [x] Backend: `_clear_member` child-release guard (sponsor-matched or
      audited → AuditError), tests.
- [x] Guard ordering: both release-clear guards (child and the round-1
      family dispatched-packet guard) moved into a read-only
      `_validate_release_clear` that runs *before* the group's audited
      state is removed, so a refused clear leaves the group as it was;
      regression test asserts the state row survives a refused clear.

## Round 3 — toggles must always be accepted, never corrupt

The checkbox bindings are state-driven (`:checked` from `decisionOf` +
`@click.prevent`) and round-trip correctly; the reported stuck/reverting
boxes come from the backend refusing or corrupting the un-toggle path.
Fixes, in root-cause order:

- **Re-flow protects live rows** (root cause of round 2's refusals):
  `sync_pending_angel_letters` skips child rows that are sponsor-matched
  or audited — their letter is their own now, and a pending group's
  shared-letter re-flow must never silently change it. This also fixes
  un-auditing a matched-but-undispatched audited entry (letter was
  re-flowed under the live match).
- **Child clear guards removed**: un-toggling a released child always
  succeeds; the round-2 "matched/audited" AuditErrors go away. The
  family dispatched-packet guard stays (tombstoning a family holding a
  dispatched child's packet is true corruption).
- **Ignore → Not duplicate in one save**: the pending release replaces
  the pending clear, so the server releases a still-ignored (skeleton)
  row. `_release_child`/`_release_sponsor` un-ignore the row first; a
  family release never touches the member's row, so it needs nothing.
- **UI affordance**: a child member whose row has no family cannot be
  released ("run the audit to attach it") — its Not duplicate checkbox
  is disabled with that hint, instead of failing on save.
- **UI proof + self-healing**: stateful mock-server tests toggle → save
  → toggle → save for not-duplicate and ignore on child/family/sponsor
  groups, asserting box state and server state after each round trip;
  checkboxes gain a `@change` self-sync that re-asserts the rendered
  state from `decisionOf`, so no native-toggle path can leave a stale
  visual.

- [x] Backend: re-flow skip, guard removal, un-ignore-before-release,
      tests (flipped round-2 tests + new paths).
- [x] Frontend: no-family disable hint, `@change` self-sync, stateful
      round-trip tests.

## Round 4 — a queued un-check must count as undecided (blocker bug)

Reported repro: group `carrie@mtu.edu` (sponsor duplicate group), both
members standing `not_duplicate`; un-checking one member then pressing
*Mark audited* refused with "No submission is left to survive — discard
or release them all."

Root cause (frontend, one line): `undecidedMembers` counted a member as
decided whenever `decisionOf(member)` was non-null — but a *pending*
`clear` token is non-null while meaning "undecided again". The queued
un-check therefore counted as still-released and the audit was blocked.
`effectiveState` already mapped `clear` → surviving; only the survivor
count lied.

- [x] Frontend: `effectiveDecisionOf` (pending `clear` → null) used by
      `undecidedMembers` and `effectiveState`; regression test replays
      the repro on a sponsor group (both released → un-check → mark
      audited → posts `clear` then the audit, no blocker).
- [x] Backend: regression test for the same sequence server-side
      (sponsor group, both `not_duplicate`, clear one, `mark_audited`
      succeeds with the cleared member as the entry).

## Round 5 — real-browser root cause: canceled-click activation revert

Reported persisting symptom: the box stays visually checked while the
state is un-checked. Proven in headless Chromium (probe, `/tmp/opencode/
checkbox-probe`, real DOM, no mocks):

- `@click.prevent` cancels the click default; Chromium then applies its
  **legacy-canceled-activation** behavior — after dispatch it reverts
  the checkbox to its pre-click checkedness, stomping Vue's synchronous
  `el.checked = false` patch. Every later render sees the same vdom
  value (`false → false`), so Vue never patches again: the box stays
  checked until the state flips to another value and back.
- The `@change` self-heal (round 3) can never fire: a prevented click
  produces no `change` event.
- jsdom does not implement the revert, so every vitest run stayed green.

Fix: drop `@click.prevent` from both decision checkboxes. Let the
browser toggle natively; `@change` becomes the single state driver (one
change = one intended flip → `toggleDecision` / dialog), then snaps
`event.target.checked` to `decisionOf(...)` so the visual always ends at
the state. No canceled click ever occurs, so no revert can stomp a
patch, and any drift is snapped in the same event. Backend unchanged:
the trail (`order_by(id)`) and `group_detail` already report a cleared
member as `decision: null` (locked by tests this round).

- [x] Frontend: change-driven checkboxes, tests moved from
      `trigger('click')` to `setValue(...)` intent, vitest + build.
- [x] Backend: wire-contract lock — `group_detail` reports a cleared
      member's `decision` as null for child, family, and sponsor groups.
- [x] Real-Chromium proof: probe re-run against the fixed handler
      semantics — click, label-text click, keyboard, and dialog-confirm
      paths all end with the rendered check matching the state,
      including the previously broken un-check (visual `false` while
      state `clear`).

## Verification

- [x] Backend: `pytest test/test_duplications.py test/test_duplication_merge.py`
      (60 passed before; new tests added).
- [x] Frontend: `cd frontend && npx vitest run test/duplications.test.ts`,
      then `npm run build`.
- [x] Lint/type: `pre-commit run ruff --all-files`, `ruff-format`,
      `ty` on the touched tree.
- [x] openapi.json + schema.d.ts regenerated after DTO change.
