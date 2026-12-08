# src/ccat/services/

## Responsibility

Use-case orchestration shared by the CLI and the FastAPI API. Each `db_*` module is one workflow over the registry store: pipeline (acquire/screen/match), audit (tri-state save, search, neighbours), duplications, manual match (pool/sponsors/assign/release/holds + dispatch stamps), dispatch (work list, drafts, sends), sheet/packet generation, stats, clarify, gift tracking, settings, special needs. `pipeline.py`/`audit.py` are the older workbook wrappers re-exported by `__init__.py`.

## Design

- **Service functions, not classes**: stateless module-level functions taking `cfg: Config` (+ repos/UoW) and returning plain dicts/dataclasses; shared by CLI and routes.
- **Ports & Adapters** (`ports.py`): `MailTransport`, sheet-transport protocols — engines (ZeroBounce, Twilio, mail) injected, never imported ad hoc.
- **Error contracts**: per-module exception types (`DispatchError`, `ManualMatchError`, `ClarifyError`, `StaleDraftError`) with string code constants (`NOT_FOUND`, `CONFLICT`, `STALE_VERSION`, `SPONSOR_FULL`, `SEND_IN_FLIGHT`, `MATCH_RUNNING`, `PACKETS_DISPATCHED`, ...) that the API maps to HTTP responses via `ccat.api.errors`.
- **Optimistic writes**: every mutation path re-checks `row_version` (drafts, saves, assignments) and reports `stale_version` instead of silently overwriting.
- Key modules: `db_pipeline.py` (acquire → screen → match, cancellable, provider calls outside transactions), `db_assignments.py` (child row is the assignment grain; derives family/sponsor summaries for both auto and manual writers), `db_duplications.py` (largest; grouping + `not_duplicate`/`ignore`/`clear`), `db_manual_match.py` (pool/sponsor/assignment/hold params; `dispatch_packets` freezes a fully slotted sponsor, `undispatch` rescinds unless a send is in flight; `release` with `nullify_sheets` doubles as unmatch — clears the child's info-sheet flag and the old sponsors' dispatch stamps in the same commit, refusing on send-in-flight), `db_dispatch.py` (manifest-authoritative packets + draft rendering, attempt rows with `sent`/`failed`/`unknown`, 15-min stale window via `recover_stale_attempts`, sheet ZIP download), `db_generate.py` (concurrent sheet/PDF generation, atomic writes, SHA-256), `db_audit.py` (DB tri-state save + search/neighbours), `results.py` (typed result records).

## Flow

CLI or route → service function → repositories via `UnitOfWork` (+ engines/transports via ports) → persisted rows / generated files / sent mail → result dict → JSON view in the route or console output in the CLI. Manual match and dispatch mutate child-grain assignments and dispatch stamps in one commit; dispatch drafts render from `manifest.json`, and sends re-check manifest vs live assignment before claiming an attempt.

## Integration

Consumes `ccat.db` (repos, UoW, models), `ccat.domain` (primitives incl. `sibling_dob_conflicts`), `ccat.engines` (adapters), `ccat.audit`, `ccat.clarify`, `ccat.match`, `ccat.preparation`, `ccat.gdrive`/`acquire` (ETL), and the pure `ccat.stats` calculation/rendering helpers (`db_stats` swaps only the row sourcing; `pipeline.stats` uses the legacy path). Consumed by `ccat.api.routes.*`, `ccat.jobs.handlers`, and the CLI. See per-module details in sibling files.
