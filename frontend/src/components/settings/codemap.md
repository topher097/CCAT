# frontend/src/components/settings/

## Responsibility

Settings-rendering components: the generic node/section renderer for the declarative settings tree.

## Design

- `SettingsSectionNav.vue` — left navigation over the settings tree.
- `SettingsGroup.vue` / `SettingsList.vue` / `SettingsMap.vue` / `SettingsNode.vue` — recursive renderers keyed by node type from `settings/tree.ts`.
- `SettingsField.vue` — single field editor bound to store state.
- `AiPanel.vue` — AI (opencode) settings panel.

## Flow

Settings view → store (`stores/settings.ts`) → tree walk → recursive node components → `SettingsField.vue` edits → `PUT /config`.

## Integration

Depends on `settings/tree.ts`, `stores/settings.ts`, `api/config.ts`. Consumed by `views/settings/*`.
