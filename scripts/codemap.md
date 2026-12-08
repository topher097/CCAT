# scripts/

## Responsibility

Standalone utilities and one-off tools kept out of the package: email/address verification probes, SQLite→Postgres cutover, OpenAPI export, dev infra tweaks, and workbook reports.

## Design

Flat scripts with module docstrings stating purpose; several are thin wrappers over `ccat.engines` or `ccat.io` rather than reimplementing logic.

## Flow

Each script is run directly (`python scripts/<name>.py`) with its own env/config expectations.

## Integration

- `export_openapi.py` — exports the committed OpenAPI contract to `frontend/openapi.json` (rerun after API DTO changes; regenerates `frontend/src/api/schema.d.ts` via `npm run gen:api`).
- `convert_sqlite_to_postgres.py` — one-off cutover tool (consistent snapshot through the importer).
- `check_email_exists.py` / `check_email_exists_api.py` / `check_email_smtp.py` — email deliverability probes (library, free API, live SMTP RCPT TO).
- `zerobounce_bulk_check.py` — bulk CSV email validation; `zerobounce_email_check.py`, `nominatim_address_check.py` — backward-compat shims onto `ccat.engines`.
- `dev_allow.py` — updates the Traefik allowlist guarding dev.ccat2026.com (dev DB holds real data).
- `export_contacts.py` — fire CLI exporting an eight-sheet Excel workbook of valid/invalid family and sponsor emails/phones from the final store.
- `final_child_age_formula.py`, `hancock_single_children.py`, `orphan_emails.py` — workbook report utilities.
- Shell companions (`db_reset.sh`, `run_stack.sh`, `release.sh`, `verify_image.sh`, `google_cred_to_envrc_private.sh`, `docker_entrypoint.sh`) are infra, not covered by file hashes.
