# December Fixes Plan

Four tickets on branch `fix/duplication-zite-dispatch`. Track status here.

## Ticket 1 — Audited/resolved duplicate groups must not block sponsorship

Duplicate groups that are **audited** or **resolved** currently block children
from being marked sponsored / from sponsoring. They must not. Additionally,
the match page must refresh duplication-resolution status on load so resolved
groups read as resolved.

- [x] Block rule: sponsorship gating ignores audited/resolved duplicate groups.
- [x] Match page loads duplication-resolution status and shows it updated.
- [x] Tests cover: audited group + sponsor child allowed; resolved group allowed.

## Ticket 2 — Reconcile duplication checks during screening

Screening must re-run the existing sponsor / family / child duplication checks
and update duplication resolutions with any potentially new duplicates found,
including duplicates of **assigned angel id** numbers.

- [x] Screening reconcile pass updates duplication resolutions.
- [x] Duplicate assigned angel id detection included.
- [x] Tests cover: new duplicate discovered by screening appears as a resolution; angel-id duplicates detected.

## Ticket 3 — zite attributes for sponsors: elevated budget, physical packet

Pull the `elevated budget` and `physical packet` sponsor attributes from the
zite database. Use the zite attribute mapping (names + types) as the source of
truth so the feature works end-to-end: pull → store → API → UI.

- [x] zite pull imports the two attributes via the zite attribute-type mapping.
- [x] Sponsors store the values (migration if needed).
- [x] API DTOs expose them; frontend shows them.
- [x] Tests cover the mapping and the end-to-end load.

## Ticket 4 — Dispatch email confirmation fails with EntityRemovalError

Sending dispatch emails fails at confirmation with:
`commit would remove persisted sponsor key(s): ['107', '35', '39']; final
stores are append-and-merge, not projections`. Emails send; the confirmation
commit does not. Cause: a commit in the dispatch path submits a *projected*
sponsor store (missing rows 107, 35, 39) where the repository requires the
complete append-and-merge store.

- [x] Root cause identified in the dispatch commit path.
- [x] Fix: commit carries the complete store / merges instead of projecting.
- [x] Test: dispatch confirmation succeeds with pre-existing sponsors not touched by the dispatch.

## Ticket 5 — Admin page: unsaved-changes indicator

- [x] Indicator on a user's row when it has unsaved changes.
- [x] Leaving the page with unsaved changes warns the user (beforeunload + in-app navigation guard).
- [x] Test: dirty-row indicator toggles; navigation guard blocks/permits accordingly.

## Progress log

| Date | Note |
|------|------|
| 2026-12-04 | Ticket 5 added (Lane D: AdminView.vue unsaved-changes indicator + leave warning). |
| 2026-12-04 | Ticket 3 done (Lane B): Zite checkboxes `Elevated Angel Budget` / `Physical Sponsor Packet Request` mapped in `config/ccat_2026.json` + `config/ccat_docker.json` → `elevated_budget` / `physical_packet` booleans on `RawSponsor`, new Alembic revision `20261204_0021` (after `0020`), flows raw → final → API → sponsor editor; generated contract unchanged (fields already exposed). Focused tests: 3+3+64+4 passed; ruff/ruff-format/ty pass; openapi export + gen:api no diff. Risk: existing deployments must merge the new config columns via Settings UI/reseed before the pull uses them. |
| 2026-12-04 | Ticket 5 done (Lane D): admin user rows track dirty drafts (`username`, `active`, `dev_no_password`, roles) vs last-saved API record; dirty rows show `unsaved` badge (`data-testid="admin-dirty"`); aggregate dirtiness feeds the existing shared `formDirty` / `useDirtyGuard` router guard (in-app) + page-scoped `beforeunload` (browser). `frontend/src/views/AdminView.vue` + `frontend/test/admin.test.ts` only; vitest 9 passed, `npm run build` exit 0. |
| 2026-12-04 | Tickets 1+2 done (Lane A): sponsorship gating keys off open duplicate groups only (`pending_groups_by_row` excludes audited/resolved; manual pool + auto-match admit finalized rows); `MatchView` reloads duplication resolutions before the pool. Screening reconciles duplicates over reconciled finals (catches finals-only duplicates), adds shared assigned-angel-id groups (`assigned_angel_id:<id>`), clears stale flags for audited/resolved groups. Reconciled cross-lane: test_screening fixtures gained `elevated_budget`/`physical_packet` (Lane B columns) — 66 passed. |
| 2026-12-04 | Reconciled remaining Lane-B fixture fallout (test_remediation, test_audit_store, test_match raw_sponsor fixtures). Final checks all green: pytest 1148 passed; frontend vitest 386 passed + `npm run build` ok; ruff/ruff-format/ty all-files pass. Committed. |

| Date | Note |
|------|------|
| 2026-12-04 | Branch created; plan written; lanes dispatched (A: tickets 1+2, B: ticket 3, C: ticket 4). |
| 2026-12-04 | Ticket 4 done (Lane C): `db_dispatch.send_draft` stamped the eligible-work-list sponsor projection at confirmation; the append-and-merge guard correctly rejected it (persisted keys 107/35/39 missing). Fix: confirmation re-reads the full sponsor store via `repo.final_rows("sponsor")` and stamps only the dispatched sponsor; guard untouched. Regression test `test_send_succeeds_with_untouched_persisted_sponsors`; focused pytest (test_db_dispatch + test_mail, 45 passed) + ruff/ruff-format/ty all pass. |
