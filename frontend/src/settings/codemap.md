# frontend/src/settings/

## Responsibility

Settings-tree definitions: which settings sections exist (`sections.ts`) and their tree structure (`tree.ts`), rendered by the settings views/components.

## Design

Declarative section/tree data (labels, field types, grouping) consumed by `stores/settings.ts` and the settings UI (`components/settings/*`, `views/settings/*`).

## Flow

Settings view loads tree → store maps it against `GET/PUT /config` backend state → components render fields per node type.

## Integration

Backend: `src/ccat/api/routes/config.py` and the run settings tree (`routes/runs.py` `_effective_tree`). Add a new backend setting by extending these definitions.
