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

## Review-fix round 1 (findings from ponytail-review of 8fd41b0)

| # | Finding | Fix | Status |
|---|---------|-----|--------|
| R1 | Row in a resolved group + still-open group loses its blocking flag: `clear_resolved_flags` and `resolved_duplicate_record_ids` clear/allow by record id without checking the row's other groups → pending assigned-angel-id group can stop blocking; two children matched to one letter. Self-heals next screen, but a match in between is wrong. | Subtract `pending_groups_by_row` record ids from the resolved sets in `resolved_duplicate_record_ids`; in `clear_resolved_flags` skip rows still in a pending group. Extend tests: resolved email group + pending angel-id group → row stays blocked. | Done (Lane R1): shared `_pending_and_resolved()` pass; open-group members subtracted from resolved sets; flag clear skips rows in open groups. Regression verified failing pre-fix. test_duplications+test_manual_match 91 passed; ruff/format/ty pass. |
| R2 | `refreshDuplicationResolutions` in MatchView is dead code: GET result discarded, endpoint has no side effects, pool already computes selectability fresh server-side. Comment claims it "must precede the pool call" — misleading. | Delete function + import + call (~19 lines). Ticket 1 satisfied by the pool response. | Done (direct): deleted; match vitest 31 passed; `npm run build` ok. |
| R3 | Dispatch confirmation can fail again on concurrent sponsor edit: read carries row versions; an edit between `final_rows()` read and commit raises `StaleRowVersionError` → transaction rolls back → mail sent, confirmation failed (original symptom). Low odds at office scale but it is the exact failure removed. | One retry in the send path: on `StaleRowVersionError`, re-read the sponsor store and commit once more. Test: stale version during first commit attempt, success on retry. | Done (Lane R3): one retry after re-read + re-stamp; mail untouched; regression test verified failing pre-fix (412). test_db_dispatch+test_mail 46 passed; ruff/format/ty pass. |

## Ticket 6 — Admin page: role-permissions overview

Admins must see what each role can do, derived from the single source of truth
for permissions so the list updates automatically when features are added or a
feature's role scope changes.

- [x] Authoritative role→permission map identified in the backend RBAC (or introduced if none exists).
- [x] API exposes the role/permission overview (or reuses an existing endpoint).
- [x] Admin page renders the overview from that source — no hand-maintained copy in the frontend.
- [x] Test: overview reflects a feature's role scope change (fixture/contract-level).

## Progress log

| Date | Note |
|------|------|
| 2026-12-04 | Ticket 6 added (Lane R4: role-permissions overview on admin page, derived from backend RBAC source of truth). |
| 2026-12-04 | Ticket 6 done (Lane R4 + follow-up): authoritative `FEATURE_ROLES` map in `src/ccat/api/auth.py` + `role_permissions()`; admin-only `GET /api/v1/roles/permissions` (`{role, features}` per role, fixed order); `AdminView.vue` renders the API response verbatim (no frontend copy), independent error slot. Drift guard: `require_roles()` tags dependencies with `_required_roles` and `test_feature_map_matches_route_guards` asserts exact bidirectional equality between live route scopes and the map — a re-scoped route or stale map entry fails CI (mismatch proven by temporarily re-scoping a map entry). "View sensitive contact details" label dropped (handler-enforced, no route scope). Focused pytest 4 passed; ruff/format/ty pass; admin vitest 10 passed; build ok; contract regenerated. |
| 2026-12-04 | Review-fix round 1 reconciled and committed. Final checks: pytest 1155 passed; frontend vitest 387 passed + build ok; ruff/ruff-format/ty all-files pass. |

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
