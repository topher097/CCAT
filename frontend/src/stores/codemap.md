# frontend/src/stores/

## Responsibility

Pinia state stores: session/auth, overview data, settings tree state, theme, and simulated roles for testing permissions.

## Design

- `session.ts` — current user, login/logout via `api/auth.ts`, permission flags.
- `overview.ts` — season overview/counts/stats fetched once and shared across views.
- `settings.ts` — settings-tree state and edits (pairs with `settings/sections.ts`).
- `theme.ts` — dark/light theme persistence.
- `simulatedRoles.ts` — role simulation for permission testing (no Pinia persistence).

## Flow

Component/store consumer → action → `api/*` call → reactive state update → components re-render.

## Integration

Consumed by views, components, router guards (session), and settings views. Backend contract lives in `api/schema.d.ts`.
