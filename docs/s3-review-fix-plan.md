# S3 Review Fix Plan (`docs/s3-storage-review.md` findings)

Source: `docs/s3-storage-review.md` (review of `feat/s3-artifact-storage`).
This plan assigns every finding to a lane, defines the smallest fix, and
tracks progress. Rules for all lanes: ponytail (smallest complete change,
no new abstractions), focused tests only, exact commands + exit status as
evidence.

## Lane overview

| Lane | Files (write scope) | Findings | Status |
|------|--------------------|----------|--------|
| A — storage hardening | `src/ccat/storage.py`, `src/ccat/api/errors.py`, `src/ccat/db/artifacts.py`, `src/ccat/api/routes/artifacts.py`, `test/test_storage.py`, `test/test_api.py` | 4, 7, 8, 9, 10, 11, 12, 13 | done (reviewed) |
| B — async + deploy guard | `src/ccat/api/routes/health.py`, `src/ccat/services/db_dispatch.py`, `src/ccat/api/__init__.py` (lifespan lives here, not `main.py`), `test/test_deployment.py` | 1 (health+dispatch sites), 3 | done (reviewed) |
| C — staging failure + loop | `src/ccat/services/db_generate.py`, `test/test_db_generate.py` | 1 (generate site), 2, 14 | done (reviewed) |
| D — compose + docs | `docker-compose.local.yml`, `docs/deployment.md`, `docs/limitations.md` | 5, 6 | done (reviewed) |
| E — reconciliation (orchestrator) | — | 15 | done (decision below) |

File-disjoint except `test/test_api.py` (A adds download-route tests, B adds
readyz tests) — different test classes; reconcile at the end.

## Findings → fixes

### Lane A — storage hardening

- [ ] **4 — S3 errors surface as raw 500s.** Wrap `upload_from` in
  `upload_atomic` (`storage.py:274`) in `try/except` → raise
  `storage.StorageError` (keep `from error`). Wrap the `is_file()` HEAD in
  `resolve_download` (`db/artifacts.py:350`) the same way. Add one exception
  handler in `api/errors.py`: `StorageError` → 503
  `{"code": "storage_unavailable"}` (follow the file's existing handler
  pattern). Test: monkeypatched failing client → 503, not 500.
- [ ] **7 — inline PDF: presign with inline disposition, delete stream path.**
  Add `disposition: str = "attachment"` param to `presigned_get`
  (`storage.py:393`); route (`artifacts.py:125-137`) redirects in both
  cases; delete `storage.stream` and the `StreamingResponse` branch.
  Restore Range/seek for free. Tests: update `test_api.py:2711` inline test
  to expect 302 with inline disposition param.
  - Verification note: needs one live check that rustfs honours
    `ResponseContentDisposition` (integration-marked test or manual curl).
    If it does not, revert to streaming — flag in the lane report.
- [ ] **8 — probe leak.** `probe()` (`storage.py:442-447`): unlink in
  `finally` when the target was written.
- [ ] **9 — filename escaping.** Escape `filename` with
  `urllib.parse.quote(filename)` in `presigned_get` and both header
  interpolations in `artifacts.py:131,143`.
- [ ] **10 — `BaseException` → `Exception`** in `download_many`
  (`storage.py:361`).
- [ ] **11 — boto3 pool size.** Pass
  `botocore.config.Config(max_pool_connections=...)` sized
  `default_workers() * 2` when building the client (`storage.py:132-137`).
- [ ] **12 — tmp collision.** Qualify the local temp name with the pid
  (`.{name}.{os.getpid()}.tmp`) in `upload_atomic` (`storage.py:270`).
- [ ] **13 — OpenAPI 302.** Document a `302` response on the download route
  (FastAPI `responses={...}` on the decorator, or the route's return
  annotation), regenerate `frontend/openapi.json` via
  `.venv/bin/python scripts/export_openapi.py` and refresh
  `frontend/src/api/schema.d.ts` with `npm run gen:api`.

Validation (Lane A): `pytest test/test_storage.py test/test_api.py -q`,
exit 0; `pre-commit run ruff-format --all-files && pre-commit run ruff
--all-files && pre-commit run ty --all-files` scoped evidence in report.

### Lane B — async + deploy guard

- [ ] **1a — readyz probe off the loop.** `health.py:114`:
  `checks["artifact_root"] = await asyncio.to_thread(_artifact_root_writable, cfg)`.
- [ ] **1b — work-list glob off the loop.** `db_dispatch.py:540`:
  `known_manifests = await asyncio.to_thread(_manifest_sponsors, cfg)`.
- [ ] **1c — zip downloads off the loop.** `build_sheets_zip`: wrap the
  `_download_sheet_members(planned)` call in `asyncio.to_thread`.
- [ ] **3 — deploy gate insurance.** In `api/main.py` startup: when
  `storage.s3_mode()` is false and the artifacts table has ≥1 row, log a
  `logger.warning("artifacts ... local mode ... container layer ...")`
  (one query at boot, never fatal). One log line + one query.

Validation (Lane B): `pytest test/test_api.py test/test_db_dispatch_storage.py -q`,
exit 0; lint/type hooks as above. Note in report: the real benefit (no stall
under dead endpoint) is only provable against a live bucket — the
integration-marked test, if runnable locally, otherwise state as unverified.

### Lane C — staging failure + generate loop

- [ ] **1d — listing off the loop.** `db_generate.py:1494`:
  `sheet_keys = await asyncio.to_thread(_listed_sheet_keys, cfg)`.
- [ ] **2 — compensating delete on stage failure.** In the staging block
  (`db_generate.py:1543-1557`): on any gathered exception, delete the
  objects that staged successfully before re-raising — reconstruct
  `storage.resolve(staged.key)` and `unlink(missing_ok=True)` per
  successfully staged result (cloudpathlib `S3Path.unlink` deletes the
  object; local mode deletes the file — both correct). No new storage API.
  Existing test `test_db_generate.py:1522` (middle-upload failure registers
  nothing) must now also assert no bucket objects remain; extend it.
- [ ] **14 — delete the vacuous guard.** `_require_writable_packet_dir`
  (`db_generate.py:884-894`) probes scratch in S3 mode and
  `/readyz` covers bucket writability — remove the S3-mode call site, keep
  local behavior. Smallest: delete the function and its caller if it is
  only reachable in local mode with the root probe; keep whatever the
  local path genuinely needs.

Validation (Lane C): `pytest test/test_db_generate.py -q`, exit 0; lint/type
hooks as above.

### Lane D — compose + docs

- [ ] **5 — local compose opt-in.** `docker-compose.local.yml`: remove the
  hardcoded `CCAT_S3_BUCKET/PREFIX/ENDPOINT/REGION` overrides on
  api/worker/api-b (they fall through the base `${CCAT_S3_*:-}` passthrough,
  so unset = local mode; a dev who wants the rustfs lane sets the vars in
  `.envrc.private`); delete the dead `ccat-local-artifacts` mounts + volume
  definition and the misleading comment at `:55-56`; document the rustfs
  lane (including the HTTPS/mixed-content caveat) in a short comment.
- [ ] **6 — operator docs.** Rewrite the `ccat-artifacts` volume sections in
  `docs/deployment.md:46,318-348,381-408` and `docs/limitations.md:105` for
  the S3 lane: artifact location (bucket/prefix), backup = bucket
  replication/lifecycle, `ccat db-import` refuses S3 mode, the deploy
  checklist item "set CCAT_S3_* before first deploy; copy old volume
  artifacts to the bucket".

Validation (Lane D): `docker compose -f docker-compose.yml -f
docker-compose.local.yml config -q`, exit 0; no code changes.

### Lane E — reconciliation (orchestrator)

- [x] **15 — `s3://` strings in result DTOs.** Decision: leave. The fields
  are display-only job-result payloads; hiding the prefix would be
  cosmetic churn with no consumer change.
- [x] Full-suite reconciliation once, at the settled state:
  `pytest` (xdist), `pre-commit run --all-files` — see evidence below.
- [x] Statuses updated.

**Evidence:** `pytest` full suite + `pre-commit run --all-files` exit 0
(reconciliation run at the settled state, after all lanes landed).

**Incident note:** Lane C ran `git stash` in the shared worktree during its
baseline; swept edits were recovered (Lane B's files restored manually,
Lane D's compose/docs verified present) and the leftover `stash@{0}` was
dropped after every lane's diff was confirmed in the worktree.

## Decisions recorded (no code)

- **Presigned-URL audit gap / 1 h shareable URL** — accepted tradeoff
  (plan §3.5), unchanged.
- **Cross-process check-then-write** — mitigated by single worker + one
  pipeline job per season; unchanged.
- **`python-dateutil` downgrade** — harmless; unchanged.
- **15 (`s3://` DTO strings)** — leave, display-only.
- **`docs/environments-plan.md` / `docs/cutover.md`** still name
  `ccat-artifacts` — left as historical design/cutover records; the
  operator-facing docs (deployment.md, limitations.md) are corrected.
- **Live check owed before merge:** one curl/integration run confirming
  rustfs honours `ResponseContentDisposition: inline` (finding 7); if not,
  revert to streaming per plan Lane A note.
