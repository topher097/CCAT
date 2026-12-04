# src/ccat/services/

## Responsibility

Use-case orchestration shared by the CLI and the FastAPI API. Each `db_*` module is one workflow over the registry store: pipeline (acquire/screen/match), audit, duplications, manual match, assignments/claims, dispatch, sheet generation, stats, clarify, gift tracking, settings, special needs.

## Design

- **Service functions, not classes**: stateless module-level functions taking `cfg: Config` (+ repos/UoW) and returning plain dicts/dataclasses; shared by CLI and routes.
- **Ports & Adapters** (`ports.py`): `MailTransport`, sheet-transport protocols — engines (ZeroBounce, Twilio, mail) injected, never imported ad hoc.
- **Error contracts**: per-module exception types (`DispatchError`, `ManualMatchError`, `ClarifyError`, `StaleDraftError`) with string code constants (`NOT_FOUND`, `CONFLICT`, `STALE_VERSION`, ...) that the API maps to HTTP responses via `ccat.api.errors`.
- **Optimistic writes**: every mutation path re-checks `row_version` and reports `stale_version` instead of silently overwriting.
- Key modules: `db_pipeline.py` (orchestrates acquire → screen → match), `db_duplications.py` (largest; grouping + decisions `not_duplicate`/`ignore`/`clear`), `db_manual_match.py` (pool/sponsor/assignment/hold params), `db_dispatch.py` (sponsor packet manifests, mail send with 15-min stale-attempt window), `db_generate.py` (concurrent sheet/PDF generation, atomic writes, SHA-256), `results.py` (typed result records).

## Flow

CLI or route → service function → repositories via `UnitOfWork` (+ engines via ports) → persisted rows / generated files / sent mail → result dict → JSON view in the route or console output in the CLI.

## Integration

Consumes `ccat.db` (repos, UoW, models), `ccat.domain` (primitives), `ccat.engines` (adapters), `ccat.audit`, `ccat.clarify`, `ccat.gdrive`/`acquire` (ETL). Consumed by `ccat.api.routes.*`, `ccat.jobs.handlers`, and the CLI. See per-module details in sibling files.
