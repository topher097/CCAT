# src/ccat/clarify/

## Responsibility

Clarification workflow: extract ambiguous rows from the workbook/registry into tables, generate per-family clarification emails (optionally via AI), and persist family clarification status.

## Design

- **Typed models** (`email_gen.py`): Pydantic `AngelEntry`, `FamilyEntry`, `ClarifyEmail`; `build_prompt` creates an AI prompt, `parse_email_response` parses the reply back into a `ClarifyEmail`; `render_email`/`render_email_fragment` produce final text.
- **Extraction** (`extract.py`): `ClarifyError`; `build_table(excel_file)` → polars DataFrame of rows needing clarification, `_contact_status_columns` and `write_csv` produce the handoff artifact; CSV-cell formula-injection escaping lives upstream (`_ESCAPABLE_PREFIXES` in services).
- **Status persistence** (`status.py`): `FamilyStatus` model keyed by family ID, JSON file at `status_path(cfg)`; `load_statuses`/`store_statuses`.

## Flow

Registry rows → `extract.build_table` → families grouped by `group_families` → AI prompt/response or template → `ClarifyEmail` → rendered email → send; statuses written back via `status.store_statuses`.

## Integration

Consumed by `ccat.services.db_clarify` (drafts, extraction, transport) and `ccat.api.routes.clarify` (list/detail/status endpoints). Depends on polars, Pydantic, and `ccat.config` (paths, AI settings).
