# Match page review and implementation plan

## Progress

Branch: `match-page-review-fixes`. Lanes run as subagents with disjoint
file scopes; the orchestrator commits.

| Finding | Lane | Status |
|---|---|---|
| 1 sort destroys ranking | A (frontend) | done |
| 2 run-state endpoint + poll rework | B (routes) + A (frontend) | done |
| 3 stale page after run | A (frontend) | done |
| 4 sponsor picker cap/filter | A (frontend) | done |
| 5 non-binary warning drift | C (service) | done |
| 6 regex-parsed job ids | A (frontend) | done |
| 7 page-scoped conflict scan | C (service) | done |
| 8 composable extraction | A (frontend) | done |
| 9 location shortcut comments | A + B | done |
| 10 fit score badge | C (service/DTO) + A (frontend) | done |
| 11 vestigial code | C (service) + orchestrator (route call site) | done |

Reconcile done: `get_sponsors` call site updated for the `sponsors(repo, params)`
signature; OpenAPI exported and `frontend/src/api/schema.d.ts` regenerated.
Lane evidence: B `pytest test/test_manual_match_run_state.py` 2 passed; C
`pytest test/test_manual_match.py` 42 passed, ruff/ty clean; A vitest 405
passed + `vue-tsc --noEmit` clean. Final full `pytest` and `just test-fe`
running at commit time.

Post-review polish (commit after `9c895be`): run-finish refresh no longer
refetches the pool it just read (`load()` → `loadSponsors()`); a filtered
sponsor picker merges the selected sponsor back in when a capacity filter
hides it; unused `request` param dropped from `get_sponsors`. New test
`merges a selected full sponsor back into the filtered picker`.

Follow-ups (user-directed): hold filter chips refetch the pool — `writeUrl`
never wrote `hold`, so the route watcher never fired (commit `e764a45`);
sponsor picker simplified to one client-side search, availability defaults
to has-capacity, include-full checkbox removed (commit `7d4e90c`).

Review of the `/match` page: the manual matcher end to end —
`frontend/src/views/MatchView.vue`, `frontend/src/api/manual-match.ts`,
`src/ccat/api/routes/manual_match.py`, `src/ccat/services/db_manual_match.py`,
and the components they lean on (`FamilyCard`, `SponsorCardList`,
`SponsorAngelsModal`).

Assumed load: one small gift program per season — a handful of
coordinators, hundreds to low-thousands of family/sponsor/child rows.
Findings are judged against that scale, not against a busy multi-tenant API.

## What works (keep)

- Optimistic writes: `expected_versions` checked server-side before any
  write, 412 carries the fresh row, and the UI offers a reload instead of
  failing silently.
- Selection survives paging (child/family version maps), so a coordinator
  can shop across pages and assign once.
- Local advisories (`liveWarnings`) give instant feedback before any write;
  the server recomputes them so the client can't be trusted to be the only
  gate.
- Automatic-run guard: manual writes are refused while the auto matcher
  runs; the page disables assignment and says why.
- Clean layering: routes map service errors to HTTP; the service knows
  nothing about HTTP; the DTO layer is separate.
- a11y basics present: `aria-pressed` chips, labelled controls, roles,
  `role="alert"`/`status` regions, testids throughout.

## Findings

Order: must fix, should fix, nice to have. Each names the files to touch.

### Must fix

#### 1. Client re-sort destroys the sponsor fit ranking

`MatchView.vue:L98-102`. When a sponsor is chosen, the server orders the
pool by fit score descending (`db_manual_match.py:L684-685`) — that ranking
is the whole point of shopping for a specific sponsor. `sortedItems` then
re-sorts every page by numeric family id, throwing the ranking away.

**Fix:** delete `sortedItems` and iterate `items` directly. The server
already orders by family id when no sponsor is chosen. Net −4 lines plus
test updates in `frontend/test/match.test.ts`.

**If skipped:** coordinators shop a "best fit first" list that is silently
reshuffled into id order; the feature looks broken.

#### 2. Pool is polled every 10 s even when nothing is running

`MatchView.vue:L114,L932-940`. `startPolling` runs unconditionally from
mount. Every 10 s, each open tab triggers `GET /pool`, which reads all
three full stores plus duplicate resolution, holds, and the job row
(`db_manual_match.py:L604-608`). With three tabs open that is ~18 full
store rebuilds a minute while the page sits idle.

**Fix (two parts):**
- While `automaticRun.active` is false, poll a new cheap endpoint
  `GET /manual-match/run-state` that returns only the
  `ManualMatchAutomaticRun` shape (one `active_match_job()` query).
  When it flips to active, do one full `fetchPool()` and switch the poll
  to the pool.
- While active, keep polling the pool (the pool genuinely changes under
  a running matcher).

Backend: one ~20-line route in `manual_match.py` reusing
`repo.active_match_job()`. Frontend: rework `startPolling` (~30 lines).
Add a service test for the new route and a frontend test for the idle→active
poll switch.

**If skipped:** idle pages burn server CPU proportional to open tabs, and
the cost grows if the page is left open on a shared machine.

#### 3. After an automatic run finishes, the page shows stale data

`MatchView.vue:L505-508`. When `fetchPool` detects the run ended it
re-reads the pool once — but not the sponsors and not the match report.
Sponsor cards keep pre-run `assigned_count`/`remaining`, and the "Last
automatic run" panel (`loadReport` is only called at mount,
`MatchView.vue:L950`) shows the previous run's report until a full page
reload.

**Fix:** in the run-finished branch call `load()` (pool + sponsors) and
`loadReport()` instead of the recursive `fetchPool()`. Extend
`frontend/test/match.test.ts` with a run-finish case asserting sponsors and
report refresh.

**If skipped:** right after the highest-stakes operation the page offers
(the auto matcher), the numbers on screen are wrong.

### Should fix

#### 4. Sponsor list is silently capped at 200 and unfiltered

`MatchView.vue:L511-514`. `listSponsors(seasonName, { page_size: 200 })`
takes one fixed page of at most 200 (the API's cap, `manual_match.py:L219`).
No search box, no pagination, and the API's `has_capacity` filter is never
used. With more than 200 sponsors the rest silently do not exist; full
sponsors are shown alongside available ones all season.

**Fix:** default the picker to `has_capacity: true` with a toggle to show
full sponsors, and pass the pool's search text (or a small sponsor search
input) as `q`. Keep page_size 200; if a season ever exceeds that, paginate
the picker (do not pre-build this).

**If skipped:** with a large sponsor roster, sponsors are unassignable from
the UI with no error anywhere.

#### 5. Advisory warning rules have already drifted between client and server

`MatchView.vue:L277-360` vs `db_manual_match.py:L1095-1173`. Same rules,
two implementations. Drift is observable today: the client special-cases
non-binary children against a gendered sponsor preference
(`MatchView.vue:L314-317`) and says a manual assignment is allowed; the
server's warning compares gender for exact equality with no non-binary
leniency (`db_manual_match.py:L1127-1131`). So the pre-write preview and
the post-write result warn differently for the same child.

**Fix (smallest):** make the server match the client's intent — treat a
non-binary child as satisfying a "Male"/"Female" preference with an
advisory, in `_assignment_warnings`. Then add one service test pinning the
non-binary case on both sides. Do not merge the two implementations into a
shared runtime; the client's copy exists so feedback is instant, and the
server's is the authority — the fix is keeping the *rules* identical, with
tests that fail when they diverge again.

**If skipped:** coordinators get contradictory guidance mid-workflow and
learn to ignore warnings.

#### 6. Job and sponsor ids parsed out of error message strings

`MatchView.vue:L720-723` and `L905-908` regex `/#(\d+)/` against
`failure.message` to find the blocking job id. The server already sends
these as structured context (`MATCH_RUNNING` carries `job_id`;
`ApiError.context` is populated by `frontend/src/api/client.ts:L38-40`).

**Fix:** read `failure.context.job_id` (fall back to nothing). Delete both
regexes. Verify the client maps `detail` fields into `context` in one
existing 409 test.

**If skipped:** any copy change to the server's error message silently
breaks the "Open job #N" buttons.

#### 7. Sibling-DOB conflict scan runs over the whole store on every pool read

`db_manual_match.py:L640-647`. `_conflict_family_ids` gets the set of
conflicting family ids for **every live child in the season** on every
`GET /pool` — including every poll tick — but the result is only used to
annotate the 25 cards on the current page (`_family_card`).
`_assignment_warnings` recomputes the same thing per assign.

**Fix:** compute conflicts only for the page's family ids after slicing
`page_items` (move the call below the sort/slice, feed it only
`page_items`' children). Same input shape, so `_family_card` is unchanged.
For `assign`, the scan over all children is acceptable (it runs once per
write, not per poll). Add a service test that a conflicting family outside
the current page still warns when paged onto the screen.

**If skipped:** each poll pays a full-season DOB parse to label at most
25 cards.

### Nice to have

#### 8. MatchView is a god component

`MatchView.vue` (1,425 lines) mixes five jobs: URL filter state, pool
fetch/poll, selection bookkeeping, write flows, and the automatic-match
panel. It is testable today but every change re-reads all of it.

**Fix (incremental, only when next touched):** extract `useAutoMatch`
(settings load, enqueue, error/job handling) and `useSelection`
(selection/wholeFamilies/childInfo/familyInfo maps) into composables.
Do not split further; the dialogs and filter plumbing are fine where they
are.

#### 9. Location options hardcoded in three places

`MatchView.vue:L85,L1108-1112`, `manual_match.py:L68`
(`Literal["any","hancock","calumet"]`), and `cfg.location_groups` in
config. Adding a pickup location means editing config plus code in two
languages.

**Fix:** expose the location buckets from an existing config/season
endpoint and drive both the select options and (longer term) the Literal
from it. Until then leave as-is — two hardcoded buckets are cheap — but add
a `shortcut:` comment at each site naming this limit.

#### 10. Fit score invisible

The server ranks by score but the UI shows no "why". Add the score (or a
coarse good/ok band) to `ManualMatchFamilyCard` when `sponsor_id` is set
and render it as a small badge on `FamilyCard`. Only worth doing after
finding 1, since the ranking is currently discarded anyway.

#### 11. Vestigial code

- `db_manual_match.py:L648-650,L682,L703`: the 4th `None` element in the
  candidates tuples is never read — drop it.
- `db_manual_match.py:L798-799`: `sponsors()` takes `cfg` "for symmetry"
  and never uses it — drop the parameter (and update the route's call).
- `MatchView.vue:L98-102` dies with finding 1.

## Suggested order

1. Findings 1, 3, 6 — small frontend diffs, each independently testable.
2. Finding 2 — new endpoint + poll rework (backend and frontend land
   together).
3. Finding 7 — backend-only, service test.
4. Finding 5 — backend rule alignment + pinning tests on both sides.
5. Finding 4 — frontend filter work.
6. 8–11 opportunistically.

## Verification

- Backend: `pytest test/test_manual_match.py test/test_match.py` (new tests
  for the run-state route, page-scoped conflicts, non-binary warning).
- Frontend: `just test-fe` (updated `frontend/test/match.test.ts` cases:
  ranking preserved, run-finish refresh, poll switch, context-based job id).
- Manual: `just run dev`, walk assign → poll → auto-run → report refresh
  on `https://localhost:8443/match`.
