# frontend/src/api/

## Responsibility

Typed HTTP client for the backend. One module per backend feature area, all sharing `client.ts`; `schema.d.ts` holds generated types from the OpenAPI contract.

## Design

- `client.ts`: shared fetch wrapper (base URL, cookies/session handling, error normalization).
- Per-feature modules mirror `src/ccat/api/routes`: `auth.ts`, `users.ts`, `audit.ts`, `clarify.ts`, `duplications.ts`, `manual-match.ts`, `dispatch.ts`, `jobs.ts`, `runs.ts`, `config.ts`, `dbconsole.ts`, `environment.ts`, `gift-tracking.ts`, `statsData.ts`, `ai.ts`, `commands.ts`.
- `schema.d.ts` is generated — never edit by hand.

## Flow

Store/view calls module function → `client.ts` request → backend router → typed response.

## Integration

Regeneration: `cd frontend && npm run gen:api` after refreshing `openapi.json` (`scripts/export_openapi.py`). Consumers: stores and views across the app.
