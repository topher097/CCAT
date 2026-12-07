# scripts/

## Responsibility

Standalone utilities and one-off tools kept out of the package: email/address verification probes, SQLite→Postgres cutover, OpenAPI export, CSV/workbook exports and reports, dev infra tweaks.

## Design

Flat scripts with module docstrings stating purpose; several are thin wrappers over `ccat.engines`, `ccat.db` models or `ccat.io` rather than reimplementing logic. CLI scripts use `fire` (`fire.Fire(<function>)` with keyword args) or `argparse`; DB-touching ones build a sync engine via `ccat.db.engine.create_sync_engine` and read the canonical store, not the workbook.

## Flow

Each script is run directly (`python scripts/<name>.py`) with its own env/config expectations. Production reads go through `DOKPLOY_CCAT_PG_*` env vars (`.envrc.private`) to the Dokploy Postgres over Tailscale; no SSH involved.

## Integration

- `export_openapi.py` — exports the committed OpenAPI contract to `frontend/openapi.json` (rerun after API DTO changes; regenerates `frontend/src/api/schema.d.ts` via `npm run gen:api`).
- `export_unsponsored_families.py` — fire CLI writing one CSV row per family whose children are all unsponsored (at least one child, `assigned_sponsor_id` NULL on every one); ignores `ignore`d families/children, defaults to the latest season (`--season`, `--out`, `--db-url` overrides), connects to prod Postgres via `DOKPLOY_CCAT_PG_PASSWORD`.
- `convert_sqlite_to_postgres.py` — one-off cutover tool (consistent snapshot through the importer).
- `check_email_exists.py` / `check_email_exists_api.py` / `check_email_smtp.py` — email deliverability probes (library, free API, live SMTP RCPT TO).
- `zerobounce_bulk_check.py` — bulk CSV email validation; `zerobounce_email_check.py`, `nominatim_address_check.py` — backward-compat shims onto `ccat.engines`.
- `dev_allow.py` — updates the Traefik allowlist guarding dev.ccat2026.com (dev DB holds real data).
- `final_child_age_formula.py`, `hancock_single_children.py`, `orphan_emails.py` — workbook report utilities; `dob_check/compare_dob_2025_2026.py` — 2025 vs 2026 workbook DOB reconciliation against `final_child`.
- Shell companions (`changelog.sh`, `db_reset.sh`, `run_stack.sh`, `release.sh`, `verify_image.sh`, `google_cred_to_envrc_private.sh`, `docker_entrypoint.sh`) are infra, not covered by file hashes.
