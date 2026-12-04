# frontend/src/router/

## Responsibility

Vue Router config mapping URL paths to views (`index.ts`).

## Design

Route table with named routes: home (`/`), `/login`, pipeline pages (`/acquire`, `/screen`, `/match`), `/registry/*` for sponsors/families/children/duplications (list + `:id` detail, nested family-child route), settings subtree, jobs, dispatch, stats, admin. Legacy `/audit/*` paths redirect to `/registry/*`. Per-route `meta.title` drives page titles.

## Flow

Navigation → route match → lazy-loaded view component → guards check session store for auth-restricted routes.

## Integration

Consumes `views/*` components and `stores/session.ts` for auth state. Path structure mirrors backend `/seasons/{season}` scoping where applicable.
