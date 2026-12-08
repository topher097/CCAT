# Match Pool States Fix — Implementation Plan

Branch: `fix/match-pool-states` (off `main`)
Status legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked

## Goal

Three fixes to the `/match` pool, driven by coordinator feedback:

1. The `partial` filter must show every family with **any** unplaced
   child; `split` is only for **fully** placed families spanning 2+
   sponsors.
2. Children placed with a sponsor whose packets were dispatched are
   frozen: not selectable for another sponsor, with a distinct visual
   state.
3. Children on a family card sort by angel id (1A, 1B, 1C top to
   bottom).

## Lanes

### Lane 1 — assignment state semantics (owner: backend, validation: pytest)

- [x] `src/ccat/services/db_assignments.py` `assignment_state`:
  `split` only when every child is placed and the placed children span
  2+ sponsors; any unplaced child → `partial` (or `unassigned` when
  nothing is placed). One function, shared by the pool, audit page and
  match report, so all consumers stay consistent.
- [x] `test/test_manual_match.py`: split-across-sponsors family with an
  unplaced child filters as `partial`.

### Lane 2 — dispatched children frozen (owner: backend + SPA, validation: pytest + vitest)

- [x] `src/ccat/services/db_manual_match.py`: pool cards mark a placed
  child of a sponsor with `packets_dispatched_at` as
  `selectable: false`, reason `"sponsor packets dispatched"` — mirroring
  the 409 the assign route already enforces.
- [x] SPA: checkbox disabled; select-all skips frozen children.

### Lane 3 — child order and visual states (owner: frontend, validation: vitest)

- [x] `frontend/src/components/FamilyCard.vue`: sort angel ids by
  family number then letters, matching the backend `angel_sort_key`
  (`1A < 1B < 2A`); unparseable ids last.
- [x] `frontend/src/components/ChildSummary.vue` visual states:

  | Child state | Background | Selectable |
  |---|---|---|
  | Matched **and** dispatched | transparent green (`--ok-bg`, 55%) | no (frozen) |
  | Matched, **not** dispatched | transparent yellow (`--warn-bg`, 70%) | **yes** |
  | Unselectable for another reason (duplicate, no angel id) | grey (opacity 0.55) | no |
  | Neither | none | yes |

## Validation

- [x] `pytest` full suite (pre-commit) — passed
- [x] `vitest` + frontend build — passed
- [x] ruff, ruff-format, ty, openapi drift — passed

## Known limits

- The seasons overview page (`src/ccat/api/routes/seasons.py`) derives
  its own split count from family summary columns; its "split"
  definition may differ from the match page. Not in scope.
- Match report `split_family_ids` now counts only fully split families.
