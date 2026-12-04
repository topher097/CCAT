# frontend/src/

## Responsibility

SPA source: views (pages), components, Pinia stores, composables, typed API client, router, and settings-tree definitions.

## Design

- **Layers**: `views/` (route pages) → `components/` (reusable UI) → `stores/` (Pinia: session, overview, settings, theme) → `api/` (typed client modules per backend feature) → backend routes.
- `router/index.ts` maps URL paths to views; audit/registry paths redirect legacy `/audit/*` → `/registry/*`.
- `settings/sections.ts` + `settings/tree.ts` define the configurable settings tree rendered by the settings views.

## Flow

Route change → view mounts → store action → `api/*.ts` call → `api/client.ts` HTTP → backend route → JSON → reactive UI.

## Integration

Sub-maps: `api/`, `router/`, `composables/`, `stores/`, `utils/`, `settings/`, `components/`, `views/`. Types mirror `src/ccat/api` DTOs; regenerate after backend contract changes.
