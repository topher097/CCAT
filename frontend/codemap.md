# frontend/

## Responsibility

Vue 3 SPA served by the FastAPI backend (`_mount_frontend` in `ccat.api`). Talkes to the API through a generated typed client. See `src/codemap.md` for the source layout and sub-maps.

## Design

- Vue 3 + TypeScript + Pinia stores; build via Vite (`npm run build`).
- API types generated from the backend OpenAPI contract: `openapi.json` → `src/api/schema.d.ts` (`npm run gen:api`).

## Flow

Built assets → served by FastAPI as static/SPA → `src/router/index.ts` views → `src/api/client.ts` → backend routes.

## Integration

Backend contract: refresh `openapi.json` via `.venv/bin/python scripts/export_openapi.py` after changing API DTOs. Tests: `npx vitest run` (or `just test-fe`).
