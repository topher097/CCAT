# Review: `feat/s3-artifact-storage` (branch vs main)

Reviewed: all 9 commits, 28 files, ~3.5k added lines. Method: three read-only
explorer passes (storage module + seam; services write/read paths; API, tests,
deploy) with findings re-verified against the source before writing here.
Reviewed with the ponytail-review checklist; this report changes no code.

## What this change does

Moves artifact storage (child sheets, sponsor packets, reports, exports) from
a Docker volume on disk to S3, using the `cloudpathlib` library. A new
`src/ccat/storage.py` provides one seam: `CCAT_S3_BUCKET` set means S3, unset
means the old local disk mode. Write paths (generation, packets, reports) and
read paths (downloads, dispatch, work list) are ported to it; S3 downloads are
served as a presigned-URL redirect, so PDF bytes no longer pass through the
API. Local dev now points at a shared rustfs bucket under the `local/` prefix.

Load assumption: a small deployment (two API replicas, one worker, hundreds to
low-thousands of artifacts per season). Findings are judged against that.

## Findings

### Must fix

1. **S3 calls still block the async event loop** (`src/ccat/api/routes/health.py:114`,
   `src/ccat/services/db_dispatch.py:540` and `build_sheets_zip` ~`:810`,
   `src/ccat/services/db_generate.py:1494`)
   - **What this is:** FastAPI runs `async def` routes on one event loop per
     process. These four call sites do synchronous network I/O to S3 directly
     on that loop: `/readyz` runs a 4-round-trip probe
     (`head_bucket` + PUT + GET + DELETE); the work-list GET runs a bucket
     glob (`_manifest_sponsors`); the sheets-zip route runs batched S3
     downloads inline; generation runs a paginated bucket listing
     (`_listed_sheet_keys`) outside its `to_thread` block.
   - **Problem:** One slow S3 endpoint stalls *every* request in that
     process, not just the one touching artifacts. botocore's default
     timeouts are 60 s, so a blackholed endpoint can freeze an API replica
     for minutes on a single `/readyz` poll. The branch's own plan listed
     this class of bug as R3 ("done"), but these sites are left over.
   - **Fix:** Wrap each in `asyncio.to_thread` — the pattern already used at
     `db_generate.py:1525` and `db_dispatch.py:1341`. Four one-line changes,
     no structure change. (The plan's R3a/b/c fixes cover other sites; these
     are the remaining ones.)
   - **If we skip it:** An S3 blip takes down the whole API, including
     non-artifact pages, and can fail the deploy gate while doing so.

2. **A failed packet upload orphans bucket objects and poisons the next run**
   (`src/ccat/services/db_generate.py:1543-1557`, complete-check at `:1019-1023`)
   - **What this is:** Packets stage all files concurrently
     (`asyncio.gather`), then commit DB rows serially. If any upload fails,
     the run raises, inserts zero rows — but the files that *did* upload
     stay in the bucket, and their local sources are already deleted.
   - **Problem:** The rerun skip check asks the bucket whether the packet
     looks complete (HEAD/manifest). The half-uploaded packet therefore
     looks complete next run, is skipped, and never gets artifact rows.
     Dispatch reads manifests straight from the bucket, so it can offer a
     packet whose download returns 404. Concrete case: upload of a packet's
     4th file fails → files 1–3 orphaned → next run skips → sponsor sees a
     packet in the work list that cannot be downloaded.
   - **Fix:** On failure, delete the objects that staged successfully
     (compensating delete — `upload_atomic` returns the key, so the gather
     results already carry it). Alternative: make the complete-check require
     DB rows too. The delete path is smaller.
   - **If we skip it:** Every mid-batch failure leaves silently broken
     packets that only a manual bucket cleanup recovers.

3. **Deploy gate: production can silently fall back to lossy local mode**
   (`docker-compose.yml:41-50,53-64`, `docker-compose.local.yml:45-48`)
   - **What this is:** The base compose file no longer mounts any artifacts
     volume; local mode (`CCAT_S3_BUCKET` unset) writes into the container's
     writable layer. The Dokploy env editor must set the five `CCAT_S3_*`
     vars for production to run in S3 mode.
   - **Problem:** If production deploys before the env editor has the vars,
     the app runs in local mode with no error: `/readyz` passes, artifacts
     are written to the container layer, and the next redeploy erases them.
     Existing artifact rows (stored paths on the old, now-unmounted
     `ccat-artifacts` volume) 404 either way until cutover copy happens.
   - **Fix:** Before merging/deploying: confirm the Dokploy env editor has
     bucket, prefix, endpoint, and both keys, and copy the old volume's
     artifacts into the bucket (no copy command exists in the codebase; the
     plan hands this to `aws cli`). Cheap insurance in code: at startup, log
     loudly — or refuse — when local mode is on and the artifacts table has
     rows. Nothing else changes.
   - **If we skip it:** The failure mode is silent until a redeploy deletes
     children's PDFs.

### Should fix

4. **Real S3 errors surface as generic 500s, not the promised `StorageError`**
   (`src/ccat/db/artifacts.py:149-152,350`; `src/ccat/api/errors.py` has no
   handler; `src/ccat/storage.py:274`)
   - **What this is:** `stage_file`'s docstring promises `storage.StorageError`
     on upload failure, but `upload_atomic` lets raw botocore errors
     (`ClientError`, `EndpointConnectionError`, `NoCredentialsError`) escape.
     The download route's existence check (`is_file()` HEAD) raises them too.
     `api/errors.py` maps neither, so every handler ends in a generic 500.
   - **Problem:** Concrete case: rustfs creds expire → every download and
     every generate job returns unexplained 500s, while the one path that
     *does* raise `StorageError` (dispatch zip) maps to a friendly 409.
   - **Fix:** One `try/except` in `upload_atomic` wrapping `upload_from` into
     `StorageError`, and a mapping in `api/errors.py`: `StorageError` → 503
     "storage unavailable". Two small edits.
   - **If we skip it:** Every storage outage is a mystery 500 to users and
     on-call.

5. **Local dev lane requires remote credentials and ships mixed-content URLs**
   (`docker-compose.local.yml:45-48,55-57`, `src/ccat/storage.py:414-424`)
   - **What this is:** `docker-compose.local.yml` hardcodes
     `CCAT_S3_BUCKET=ccat2026` and an `http://…sslip.io` endpoint; the
     credentials come from `.envrc.private`. Local mode ("no bucket") is no
     longer reachable via `just run dev`, which contradicts the plan's own
     promise (s3-storage-plan.md §4.7). The `/artifacts` volume kept in this
     file is dead — S3 mode ignores it (its comment claims the opposite).
   - **Problem:** Fresh clone + `just run dev` without rustfs creds →
     `NoCredentialsError`: `/readyz` is 503, all artifact ops 500. And the
     page is served over Caddy HTTPS while the presigned redirect goes to
     `http://`, so browsers block the download as mixed content even with
     creds present.
   - **Fix:** Make the local overrides opt-in (leave `CCAT_S3_BUCKET` empty
   unless `S3_*` vars exist in the environment, or read them from env like
   the base file does), and delete the dead volume mount. For mixed content:
   either serve rustfs over HTTPS or proxy it through Caddydev. The
   credentials-gated variant is the smaller change.
   - **If we skip it:** Local dev works only for the one machine with
     `.envrc.private` filled in, and downloads still break in the browser.

6. **Operator docs still describe the removed artifacts volume**
   (`docs/deployment.md:46,318-348,381-408`, `docs/limitations.md:105`)
   - **What this is:** Both files tell operators to back up, size, and fix
     permissions on the `ccat-artifacts` volume, which no longer exists.
   - **Problem:** An operator following deployment.md today backs up an
     empty directory and skips backing up the bucket that actually holds
     the artifacts.
   - **Fix:** Rewrite those sections for the S3 lane (bucket name, prefix,
     backup = bucket lifecycle/replication, `ccat db-import` no longer runs
     in S3 mode). Doc-only change the plan already promised (§4.7).
   - **If we skip it:** Data-loss-adjacent operator mistake.

7. **Inline PDF streaming loses HTTP Range support and fails mid-body**
   (`src/ccat/api/routes/artifacts.py:126-132`, `src/ccat/storage.py:367-390`)
   - **What this is:** Inline PDFs are streamed through the API because the
     presigned URL forces an attachment disposition. `StreamingResponse`
     ignores Range headers, and a failure mid-stream arrives after the 200
     as a truncated file.
   - **Problem:** Browser PDF viewers request ranges when seeking; each seek
     re-downloads the whole packet. A dropped connection yields a corrupt
     PDF with no error surfaced.
   - **Fix:** Mint the presigned URL with an inline
     `ResponseContentDisposition` instead and redirect for inline PDFs too —
     that deletes `storage.stream`, the `is_file()` HEAD, and the branch:
     ~25 lines removed, one code path for all downloads.
   - **If we skip it:** Slow, unseekable PDFs on mobile connections.

### Nice to have

8. **`probe()` leaks its probe object when the read fails**
   (`src/ccat/storage.py:442-447`) — `unlink` runs only if `read_text`
   succeeds; every failed read leaves `_health/readyz-probe-<pid>` in the
   bucket forever. Move the unlink (or cleanup) into a `finally`. Two lines.

9. **Filename interpolated raw into Content-Disposition**
   (`src/ccat/storage.py:419-421`, `src/ccat/api/routes/artifacts.py:131,143`) —
   a `"` or CRLF in the stored filename breaks or injects into the header.
   Filenames are system-generated ASCII today, so this is latent. Escape
   with `urllib.parse.quote` when building the header. Two lines.

10. **`download_many` catches `BaseException`** (`src/ccat/storage.py:361`) —
    folds `KeyboardInterrupt`/`SystemExit` into a `BatchError`. Catch
    `Exception` instead. One line.

11. **boto3 connection pool undersized for the stage fan-out**
    (`src/ccat/storage.py:132-137`) — 8 staging tasks × multipart
    `max_concurrency=10` contend with the default pool of 10 connections,
    causing connection churn. Pass
    `botocore.config.Config(max_pool_connections=default_workers() * 2)`.
    One line.

12. **Local `upload_atomic` uses a fixed `.{name}.tmp` sibling**
    (`src/ccat/storage.py:270-272`) — two concurrent publishers to the same
    key interleave. Destinations are unique per angel today, so qualify the
    temp name with `os.getpid()`/thread id or leave a `shortcut:` comment.

13. **OpenAPI still documents only `200` for the download route**
    (`frontend/openapi.json:5764`, generated `schema.d.ts`) — the route now
    answers `302` in production. Regenerate the export with a `302`
    response documented so generated clients don't assume a body.

14. **`_require_writable_packet_dir` guard is vacuous in S3 mode**
    (`src/ccat/services/db_generate.py:884-894`) — it probes the scratch dir,
    so the "volume not writable" deployment guard never checks the bucket;
    unwritable bucket fails later at the first PUT. `/readyz` covers bucket
    writability, so consider deleting the guard in S3 mode rather than
    duplicating it.

15. **Result DTOs carry `s3://…` strings in S3 mode**
    (`src/ccat/services/db_generate.py:1576-1577`, similar in
    `db_stats.py`/`db_clarify.py` results) — display-only fields (job result
    payload) now show bucket URLs. Cosmetic; strip to the key prefix or
    leave.

## Accepted decisions (checked, not findings)

- **Check-then-write across processes:** the rerun skip compares against the
  bucket, so two concurrent generation runs could interleave. Mitigated by
  the job registry (single worker, one pipeline job per season,
  `src/ccat/jobs/service.py:12`). Fine at this load; don't fix.
- **Presigned URLs bypass download auditing:** audit logs the redirect, not
  the object fetch; a shared URL works for 1 h without audit. Documented
  tradeoff in the plan (§3.5). Acceptable for the threat model; revisit if
  URLs are ever shared externally.
- **`python-dateutil` downgrade 4.0.0 → 2.9.0.post0** (botocore pin): no
  `dateutil`/`six` usage in `src/`. Harmless.
- **`S3Path.resolve()` being a no-op:** path-escape safety comes from the
  explicit `..`/root checks (`db_dispatch.py:777-781`,
  `db/artifacts.py:274-307`), which are present and tested.
- **Legacy local-mode CLI modules** (`consolidate.py`, `sponsor_packets.py`,
  etc.) still write local dirs — untouched by this branch, consistent with
  the workbook as import/export format.

## Verdict

Verdict: fix 1, 2 and 4 first; confirm 3 before any production deploy.

Not checked: live rustfs behavior (presigned `ResponseContentDisposition`,
multipart abort, mixed-content blocking) — the plan itself flags these as
unverified (§5.11, :443); actual S3 outage latency against a real endpoint;
frontend anchor downloads following a cross-origin 302; current production
Dokploy env state.
