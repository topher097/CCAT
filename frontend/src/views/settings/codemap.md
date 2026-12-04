# frontend/src/views/settings/

## Responsibility

Settings shell pages: `SettingsLayout.vue` (layout + section nav), `SettingsIndexView.vue` (index/landing), `SettingsSectionView.vue` (renders one tree section).

## Design

Layout hosts `components/settings/SettingsSectionNav.vue`; section view resolves the active node from `settings/tree.ts` and renders via the recursive node components, backed by `stores/settings.ts`.

## Flow

`/settings` routes → layout → section view → store load (`GET /config`) → field edits staged in store → save (`PUT /config`).

## Integration

Depends on `components/settings/*`, `stores/settings.ts`, `api/config.ts`. Routes registered under `/settings` in `router/index.ts`.
