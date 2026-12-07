# frontend/src/

## Responsibility

SPA source: views (pages), components, Pinia stores, composables, typed API client, router, settings-tree definitions, and pure helpers.

## Design

- **Layers**: `views/` (route pages) → `components/` (reusable UI) → `stores/` (Pinia: session, overview, settings, theme, simulated role overrides) → `api/` (typed client, one module per backend feature) → backend routes.
- `api/` mirrors backend route areas; `api/users.ts` also carries the roles/permissions API, `api/dispatch.ts` the sponsor-flag packet flow. `schema.d.ts` is generated.
- `composables/`: `useAutoMatch` (auto-match enqueue + settings), `useSelection` (manual-matcher selection state), `useAuditNav`, `useAutoAdvance`, `useDirtyGuard`, `useJobPopup`.
- `router/index.ts` maps URL paths to views; legacy `/audit/*`, `/acquire`, `/screen`, `/generate`, `/match/manual` redirect to their current pages. Guards: auth, admin meta, unsaved-changes, and `?embed=1` pop-up framing.
- `settings/sections.ts` + `settings/tree.ts` define the configurable settings tree; rendered by `views/settings/*` and `components/settings/*`.
- `utils/`: `conflict`, `diff`, `format`, `specialNeeds`, `sponsor`, `status`, and `sectionCards` (overview landing cards from entity counts).

## Flow

Route change → guard/session check → view mounts → store action or composable → `api/*.ts` call → `api/client.ts` HTTP → backend route → typed JSON → reactive UI.

## Integration

Sub-maps: `api/`, `router/`, `composables/`, `stores/`, `utils/`, `settings/`, `components/`, `views/`. Types mirror `src/ccat/api` DTOs; regenerate after backend contract changes. Component tests live in `frontend/test/` and drive views through the router.
