# src/ccat/jobs/

## Responsibility

Durable background job system: registry, enqueue/cancel/query service, long-running worker, and job handlers that wrap the long services (acquire, screen, match, reconcile, generate, stats).

## Design

- **Registry pattern** (`registry.py`): `JobContext` carries per-job config, cancellation token, and logging; handlers are looked up by job type string.
- **Handler functions** (`handlers.py`): `error_json`, `acquire`, `screen`, `match`, `reconcile`, `generate`, `stats` — each wraps one `ccat.services` workflow and normalizes options via `_options(ctx)`.
- **Service** (`service.py`): `enqueue_job` / `get_job` / `list_jobs` / `request_cancel` / `append_job_event`; canonical options via `_canonical` and `request_hash` for idempotent enqueueing.
- **Worker** (`worker.py`): `Worker` class + `run_worker()` entrypoint; single asyncio task loop, cooperative cancellation through `CancelState` / `JobCancelRequested`, crash-safe (jobs survive restarts via registry state).
- **Log capture** (`logs.py`): `LogBuffer` + `JobLogHandler` turn stdlib logging into structured JSON events tailable through the jobs API.
- **Errors** (`errors.py`): `JobError`, `JobConflictError`, `JobNotFound`.

## Flow

Route/CLI → `enqueue_job(cfg, type, options)` → persisted job row → `Worker.run_worker` polls → handler runs the service workflow with `JobContext` → progress logs streamed as events → job status/event tail returned to the API.

## Integration

Consumes `ccat.services.*` (one handler per workflow) and `ccat.db` (job persistence). Consumed by `ccat.api.routes.jobs` (enqueue/status/events) and the CLI. Job types are started from the frontend's Jobs views.
