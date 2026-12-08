# frontend/src/composables/

## Responsibility

Reusable composition functions shared across views/components.

## Design

- `useAuditNav.ts` — audit/registry navigation state (prev/next row movement).
- `useAutoAdvance.ts` — auto-advance to next item after an action.
- `useAutoMatch.ts` — automatic matcher: loads stored run flags (`test`,
  `skip_match`) from `getRunSettings('match')`, enqueues the `match` job and
  opens it in the job popup; exposes `autoRunning`, `autoError`, `autoJobId`,
  `autoFlags`. On a 409 it surfaces the colliding job id. Takes a
  `seasonName` getter; button carries no settings of its own.
- `useChildUnmatch.ts` — unmatch-a-child flow shared by `ChildDetailView` and
  `FamilyDetailView`: fetches the child's fresh `row_version` at dialog open,
  calls `release` with `confirm: true, nullify_sheets: true` on confirm,
  holds `dialogOpen/busy/error/notice`; server errors surface, dialog stays
  open.
- `useDirtyGuard.ts` — unsaved-changes guard (confirm before leaving with dirty editor state).
- `useJobPopup.ts` — job progress popup wiring against the jobs API/polling.
- `useSelection.ts` — manual matcher selection bookkeeping: `selection` (child
  zite ids), `wholeFamilies`, plus `childInfo`/`familyInfo` maps that cache
  per-child and per-family facts (row_version, ids, gift pickup) so the
  selection survives paging. `rememberCards` refreshes caches; `toggleChild`,
  `selectFamily`, `clearSelection` mutate; `expectedVersions` emits optimistic
  `child:`/`family:`/`sponsor:` row versions for the match request.

## Flow

View/component imports composable → reactive state + handlers returned → UI binds to them.
`useAutoMatch` reads settings then enqueues a job (via `api/jobs`) and hands the
id to `useJobPopup`. `useSelection` caches match cards, mutates selection sets,
and hands expected versions to the manual-match call.

## Integration

Consumed by `views/MatchView.vue` (`useAutoMatch`, `useSelection`), audit
lists/details and job pages; call into `stores/*` and `api/*` modules
(`api/jobs`, `api/runs`, `api/manual-match`).
