# Registry page review

Review of `/registry` (`frontend/src/views/AuditLandingView.vue` + `frontend/src/api/audit.ts` +
`GET /api/v1/seasons/{season}/search`). Two passes: UX critique and code review, reconciled here.
Assumed load: internal staff tool, few concurrent auditors, hundreds–low thousands of rows per
entity table, one API process on SQLite (`docs/limitations.md`), interactive searches.

Reviews were source-level; the page was not exercised in a browser or with a screen reader.
Findings shared by both passes are merged and listed once.

## Fix first

1. **Clearing filters leaves stale results on screen, and Search can be a no-op**
   (`AuditLandingView.vue:177-188, 218-226, 237-243`)

   `applySearch()` only writes the URL; the fetch lives in the `route.fullPath` watcher, which
   skips `loadSearch()` when `hasFilters()` is false. So: search "doe" → clear → Search leaves
   the Doe rows and "3 rows" under filters showing "any". And `router.replace` to an identical
   query produces no route change, so pressing Search again (e.g. after a pipeline finished)
   never reloads.

   Fix: drive the fetch from the handlers — call `loadSearch()` directly in
   `applySearch`/`searchGo`; in `applySearch`, reset `searchRows`/`searchTotal`/`searched` (and
   `searchError`) when `!hasFilters()`. Keep the watcher for back/forward only, guarded by a
   flag set in `writeUrl()` so it does not double-fetch. This also resolves UX-13 (a search
   error outliving the search) and UX-15.

2. **A page past the end claims "Nothing in the registry matches" while rows exist**
   (`AuditLandingView.vue:158, 367, 412-418`; backend slice `src/ccat/api/routes/audit.py:380-382`)

   `readUrl()` clamps `page` only to `>= 1`; the backend returns `items: []` for `page=5` when
   `total=7`. A bookmarked/stale shared link shows the empty state plus "Page 5 of 1 (12 total)"
   — the user concludes the registry is empty.

   Fix (frontend only): after `searchTotal.value = result.total`, if
   `items.length === 0 && searchTotal > 0 && searchPage > 1`, set `searchPage = searchPages`
   and re-run `loadSearch()`.

3. **Cards show zero on every load and stay zero if the overview fails**
   (`AuditLandingView.vue:108-111, 284-298`; `stores/overview.ts:28-41`)

   The grid renders `0 valid · 0 total` immediately; if `GET /overview` fails, nothing replaces
   the zeros. An operator can conclude the season was wiped. `HomeView.vue:106-117` already has
   the pattern to copy: loading line, error line, Retry button.

   Fix: render `overview.loading` / `overview.error` + Retry above the grid; hide the grid
   until `overview.data` exists.

## Code findings

4. **Out-of-order search responses overwrite the newer one** (`AuditLandingView.vue:190-216`)
   No request sequencing; both responses write `searchRows`/`searchTotal`. Type "jhon" (slow
   fuzzy path) then quickly pick status "audited": the cheap request lands first, the slow one
   overwrites the table under the new filter. Fix: `const seq = ++searchSeq` before each
   request; apply results only `if (seq === searchSeq)`.

5. **Search reads all three `final_*` tables in full and fuzzy-matches in the event loop**
   (`src/ccat/services/db_audit.py:207-236, 239-266, 359-361, 414`; `src/ccat/db/repositories.py:704-737`)
   `search_all` loads whole tables, filters/sorts in Python, then slices one page — no SQL
   `WHERE`/`LIMIT`. Measured ~100 ms per 1 000 rows × 20 text columns for a substring query,
   ~320 ms for a typo query; on ~1k children each search blocks the single API process
   (job polling, `/readyz`, other clicks) for ~1 s. Two smallest wins:
   (a) run the substring pass over the whole set first, run the fuzzy pass only when that
   yields zero matches — the docstring already promises this but it is implemented per row;
   (b) push `q`, `status`, `ignore` into the repository query. If only one: (a), a few lines.

6. **Risky search logic is untested** (`frontend/test/audit-landing.test.ts:283-321`)
   No test covers Next/Previous, `page` restored from the URL, clearing filters, or the
   `ignore` param (the filter test sets it but asserts only `sponsored`). Add ~8 lines:
   assert `params.get('ignore') === 'true'`; click Next → `page=2` in request; clear `q` +
   submit → results table disappears.

7. **Card derivation near-copied from HomeView** (`AuditLandingView.vue:30-106` vs
   `HomeView.vue:26-80, 186-190`)
   `SECTIONS`/`cards`/`noteFor` reimplement `ENTITY_CARDS`/`validCount`, same status strings.
   Move the derivation into one helper (e.g. `frontend/src/utils/sectionCards.ts` returning
   cards from `EntityCounts`) and render from both views.

8. **Deep-link search silently dropped when the season is not loaded at mount**
   (`AuditLandingView.vue:190-191, 232-235`; `stores/session.ts:74-90`)
   The search `onMounted` runs while the first hook still awaits `loadSeason()`; `loadSearch()`
   returns early on empty `seasonName` and nothing retries. Only bites when
   `GET /seasons/current` fails once (swallowed) — then `/registry?q=doe` shows no results, no
   error, permanently. Fix: after `await session.loadSeason()` in the first hook, add
   `if (hasFilters()) void loadSearch()`.

9. **Location filter hardcodes `hancock`/`calumet` while buckets are config**
   (`AuditLandingView.vue:328-335`; `config/ccat_2026.json:519`; `frontend/src/settings/tree.ts:66`)
   An admin renames or adds a bucket in Settings → the dropdown offers values
   `canonical_location` can never produce and misses new ones. Either source the options from
   the configured keys, or leave the literals with a comment that they must match
   `location_groups`. (Also rename the label: "Drop-off / pickup area" with title-case
   options — see UX-21.)

## UX findings

10. **Search is below the fold; the page leads with a maintenance action**
    (`AuditLandingView.vue:253-300`)
    First thing after `<h1>Registry` is the pipeline block, then four tall cards; "Search the
    registry" sits at or below the fold on a laptop or phone, and there is no search in the
    global nav (`App.vue:21-33`). One page, three unrelated jobs (UX-4): pipeline, section
    browse, search. Fix: move a compact search field directly under the `<h1>` and demote the
    pipeline to a collapsed `<details>` below the cards (or a link to `/jobs`).

11. **"Sponsored" means something different per row type** (`AuditLandingView.vue:391-407`;
    `AuditListView.vue:409-432`, `api/audit.ts:36-37`)
    For a sponsor row, `sponsored: false` means "not fully matched" — "unsponsored sponsor" is
    nonsense. Reuse the per-entity label helpers from `AuditListView.vue:117-141`, or show the
    badge only for child/family rows. Related (UX-20): the "Ignored/Sponsored: any/yes/no"
    selects are double negatives — prefer "all / only ignored / not ignored" and an
    entity-aware sponsorship label.

12. **Card progress bar can never reach 100%** (`AuditNavCard.vue:26-29, 57-59`;
    `AuditLandingView.vue:90-97`)
    Percent is `done / total` but the headline is `valid = total − ignored`: 100 rows, 10
    ignored, 90 audited → "90 of 100 (90%)" forever. Use `done / (total − ignored)` for
    non-duplication cards (guard divide-by-zero).

13. **Sections that look like headings are not headings** (`AuditNavCard.vue:42-45`;
    `PipelineRunForm.vue:238-251`)
    Card labels are `<span>`s; collapsed pipeline cards are `<button>`s. The outline reads
    Registry → Data pipeline → Search only; Children/Families/Sponsors/Duplications cannot be
    jumped to. Render the labels/toggles as `<h2>` (button inside the heading).

14. **Card accessible name hides the progress signal** (`AuditNavCard.vue:31-33, 54-64`)
    `aria-label` replaces the readable content, and a nameless `role="progressbar"` widget is
    nested inside the link. Append progress to the name ("…, 820 of 1000 audited, 82%") and
    drop the nested progressbar role (or move it outside the link).

15. **No "not searched yet" state** (`AuditLandingView.vue:360, 363-371`)
    First visit shows the form, "0 rows" and nothing else; not-searched, no-matches and
    loading look near-identical. Show the total only after `searched`; add a pre-search hint
    line and a "Clear filters" button in the empty state.

16. **Paging from the bottom happens off-screen** (`AuditLandingView.vue:363, 412-426`)
    Next/Previous sit under the table; after a click the new rows and the "Searching…" line
    are above the viewport, and the table collapses during load so scroll position jumps.
    Scroll/focus the results table on `searchGo`; keep table height stable while loading.

17. **Result count and page changes are not announced** (`AuditLandingView.vue:360, 416-418`)
    Only the loading line has `role="status"`. Put it on the total span and the page indicator
    too.

18. **Results table: no caption, no header scope, unexplained "Key" column**
    (`AuditLandingView.vue:371-387`)
    Add `<caption>`, `scope="col"` on `<th>`s, rename "Key" to "Record ID" with a tooltip
    naming its source (`zite_record_id`).

19. **Internal vocabulary with no glossary** (`AuditLandingView.vue:259-263, 54-78, 320-326`)
    "raw snapshot", "final registry", "durable job", "orphans", "raw missing", "pending AI".
    The landing page is where users first meet it. One muted glossary line under the cards, or
    move the list view's footnote (`AuditListView.vue:466-469`) up here. Also (UX-21): drop
    "(fuzzy)" from the placeholder ("Search names, emails and IDs").

20. **Duplication counts labelled "rows"** (`AuditLandingView.vue:90-97`;
    `AuditNavCard.vue:44-45, 61`)
    Duplications are groups, not rows. Add a `unit` prop to `AuditNavCard`.

21. **Family-size fields have no validation or scoping** (`AuditLandingView.vue:336-343,
    204-205`)
    Shown for every Type, any number accepted; min > max yields an unexplained empty result,
    negatives hit a 422 that lands in the generic error line. Check `min <= max` before
    sending with an inline message; hide/disable both when Type is child/sponsor.

22. **Filter controls differ from the lists they lead to** (`AuditLandingView.vue:310-359` vs
    `AuditListView.vue:253-302`)
    Dropdowns here, chips one click away on the entity lists; the lists also expose
    duplicate-pending and page size, search does not. Reuse the chip pattern for
    status/ignored/sponsored; keep selects for Type and Location.

## What works

- Search state lives in the URL — shareable links, Back/Forward behave.
- Real loading/error/empty/retry states with `role="status"`/`role="alert"` and test ids;
  pagination buttons bound at both ends.
- Search takes no SQL from the client (no injection surface); endpoint behind the
  router-level `current_user` guard (`src/ccat/api/__init__.py:200-210`);
  `encodeURIComponent`/`URLSearchParams` round-trip special characters.
- Cards: one large click target, visible focus, reused status badges; `PipelineRunForm`
  confirms destructive scope and links the conflicting job on 409.
- Muted text passes AA contrast in both themes.
- Frontend `page_size` stays under the backend's 200 cap.

## Suggested order

Findings 1-3 (wrong data shown), then 4-5 (wrong/missing results under load), then the test
gaps (6), then polish (7-22 in rough priority: 10, 11, 12 above the rest).

## Progress

Track each finding as it is fixed on branch `registry-review-fixes`.

| Finding | Status | Owner | Notes |
|---|---|---|---|
| 1 Stale results after clearing filters | pending | FE-1 | |
| 2 Page past end shows false empty state | pending | FE-1 | |
| 3 Cards zero on load / on overview failure | pending | FE-1 | |
| 4 Out-of-order search responses | pending | FE-1 | |
| 5 Backend full scan per search | pending | BE | |
| 6 Missing search tests | pending | FE-1 | |
| 7 Card derivation near-copy | pending | FE-2 | |
| 8 Deep-link search dropped on failed season load | pending | FE-1 | |
| 9 Location filter hardcodes buckets | pending | FE-1 | |
| 10 Search below fold / pipeline first | pending | FE-1 | |
| 11 "Sponsored" meaning varies per row type | pending | FE-1 | |
| 12 Card progress bar never 100% | pending | FE-2 | |
| 13 Card labels not headings | pending | FE-2 | |
| 14 Card accessible name hides progress | pending | FE-2 | |
| 15 No "not searched yet" state | pending | FE-1 | |
| 16 Paging happens off-screen | pending | FE-1 | |
| 17 Count/page changes not announced | pending | FE-1 | |
| 18 Table caption/scope/Key column | pending | FE-1 | |
| 19 Internal vocabulary glossary + placeholder | pending | FE-1 | |
| 20 Double-negative filter labels | pending | FE-1 | |
| 21 Family-size validation/scoping | pending | FE-1 | |
| 22 Filter controls differ from lists (chips) | deferred | — | Bigger pattern change; revisit after 1-5 |

## Not checked

- No browser, keyboard, or screen-reader session; all findings are source-level.
- Performance numbers are micro-benchmarks of `matches_query` on synthetic rows, not timings
  against a real imported registry; production row counts are not documented.
- `PipelineRunForm`/`AuditNavCard` internals beyond the cited lines (covered by
  `test/run-forms.test.ts`).
