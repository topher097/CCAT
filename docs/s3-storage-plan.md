# S3 storage plan: move generated files from the artifacts volume to rustfs

Status: plan. Nothing implemented yet.
Companion to [`environments-plan.md`](environments-plan.md) (lane architecture) and
[`deployment.md`](deployment.md) (backup/restore chapters it will amend).

Goal: every file the web-app backend generates or serves is stored in and read
from the rustfs S3 bucket `ccat2026` instead of the `ccat-artifacts` docker
volume, on both deployed environments. The current artifact tree is preserved
verbatim under `prod/` (production) and `dev/` (development). Access uses
[`cloudpathlib`](https://cloudpathlib.drivendata.org/stable/) (`S3Client` /
`S3Path`) with thread-safe, multithreaded upload/download utilities.

---

## 1. Decisions already made

| Decision | Choice |
|---|---|
| Endpoint | Public TLS domain `https://s3-rustfs-45a6f4-179-66-158-201.sslip.io` (rustfs S3 API, port 9000 behind Traefik; same value the existing Dokploy backup destination uses) |
| Bucket / region | `ccat2026` / `us-east-1` (bucket and `prod/`, `dev/` prefixes already exist) |
| Credentials | `rustfsadmin` + its secret, delivered as env vars (`.envrc.private` locally, Dokploy env editor per environment) — never in the repo |
| Lane prefix | `prod/` in the production environment, `dev/` in the development environment — explicit env var, not inferred from `CCAT_ENVIRONMENT` |
| Existing artifacts | One-time copy of the `ccat-heuolz_ccat-artifacts` volume into `s3://ccat2026/prod/` before cutover; no dual-read fallback code |
| Library | `cloudpathlib[s3]` (brings `boto3`) |

Out of scope (stays on local disk):

- **Logs** (`ccat-logs` volume, `/logs/ccat.log`): operational logs, not generated
  artifacts; container stdout already rotates via `x-logging`. Keeping them local
  avoids a chatty log shipper. Revisit only if logs must survive host loss.
- **Config volume** (`ccat-config`): live `ccat_docker.json` + the Gmail OAuth
  token the API refreshes (`mail.py:183-193`) — credentials, written
  transactionally, read by every process. Local is correct.
- **Read-only seeds** (`/app/config-seed`, `/app/data` templates/instructions):
  baked into the image / bind-mounted; they are inputs, not generated files.
- **Legacy CLI flows** (`ccat acquire/screen/match/audit-*`, workbook
  import/export): operator tooling with local workbooks; unchanged. One exception
  noted in §5.9 (migration import artifact keys).
- **`gdrive.py`** downloads and `scripts/` utilities: standalone, not runtime.

---

## 2. Target architecture

### 2.1 One seam, one rule

Today everything generated flows through `src/ccat/db/artifacts.py`
(`artifact_root`, `register_file`, `resolve_download`) — that stays the seam.
New rule:

> **Any configured path that sits under `storage.artifact_root` maps to the S3
> bucket at the same root-relative key.** Everything outside `artifact_root`
> (templates in `/app/data`, config, tokens, logs) stays local.

This mirrors the current structure exactly and requires **no config-file edits
and no DB schema change**: artifact rows already store paths *relative to the
artifact root* (`register_file`, `db/artifacts.py:111-136`), so a row's
`stored_path` becomes a bucket key one-to-one:

| Today (volume) | After (bucket `ccat2026`) |
|---|---|
| `/artifacts/child_sheets/<loc>/AT…pdf` | `s3://ccat2026/prod/child_sheets/<loc>/AT…pdf` |
| `/artifacts/sponsor_packets/<id>/…` | `s3://ccat2026/prod/sponsor_packets/<id>/…` |
| `/artifacts/clarify/…`, `/artifacts/reports/…`, `/artifacts/match/…` | `s3://ccat2026/{dev\|prod}/clarify/…`, etc. |

`storage.artifact_root` (`config.py:562-564`) keeps its meaning for local mode
(`output/artifacts`) but is no longer consumed in S3 mode; the S3 root is
`s3://<bucket>/<prefix>/`.

### 2.2 New module: `src/ccat/storage.py`

All S3 concerns live in one module. Nothing else imports boto3 or cloudpathlib
directly.

```python
"""S3-backed artifact storage via cloudpathlib.

S3 mode is on iff CCAT_S3_BUCKET is set; otherwise the same API serves local
paths (cloudpathlib.local backend) so tests and local dev need no credentials.
"""

# Path type handed out by this module:
ArtifactPath = S3Path  # or LocalPath in local mode / tests

def get_client() -> S3Client: ...
    # singleton, built once from env (§3.2); S3Client is thread-safe after
    # construction (boto3 clients are); construction happens at startup, never
    # inside a worker thread.

def artifact_root() -> ArtifactPath: ...          # client.CloudPath(f"s3://{bucket}/{prefix}/")
def to_key(abs_path: Path) -> str: ...            # relpath(abs, artifact_root_cfg) — the §2.1 rule
def resolve(rel: str) -> ArtifactPath: ...        # root / rel  (replaces resolve_download's path math)

# scratch + atomicity (§3.3)
@contextmanager
def scratch() -> Iterator[Path]: ...              # mkdtemp under tempfile.gettempdir()
def upload_atomic(local: Path, dest: ArtifactPath) -> UploadResult: ...
    # hash+size measured on the local bytes, then one upload; S3 PUT is atomic
    # per object, so the key never holds a partial file

# batch utilities (§3.4) — threaded
def upload_many(jobs: list[tuple[Path, ArtifactPath]], *, workers: int = 8) -> list[UploadResult]: ...
def download_many(paths: Sequence[ArtifactPath], dest_dir: Path, *, workers: int = 8) -> list[Path]: ...

# streaming + serving (§3.5)
def stream(path: ArtifactPath) -> Iterator[bytes]: ...
def presigned_get(path: ArtifactPath, *, filename: str, expires: int = 3600) -> str: ...

# health (§5.11)
def probe() -> bool: ...
```

`UploadResult = (key, sha256_hex, size)` — exactly what `register_file` records
today, so DB rows keep their shape.

### 2.3 Why cloudpathlib specifically

- `S3Path` implements the `pathlib` surface this codebase already uses
  (`exists`, `is_file`, `read_text/read_bytes`, `stat`, `iterdir`, `glob`,
  `parent`, `name`, `relative_to`): most call sites change their import, not
  their logic.
- `S3Client(endpoint_url=…)` is the documented path for S3-compatible stores
  (rustfs ≈ MinIO-class); server-side copy/move, presigned URLs and
  `TransferConfig`-managed multipart transfers are built in.
- The `cloudpathlib.local` backend (`LocalPath`/`LocalClient`) lets the whole
  suite run with zero cloud SDKs and no moto/MinIO test rig.
- Caveat kept visible: `S3Path.open("rb")`/`read_*` download through a local
  file cache, so per-thread concurrent reads of the *same* key share a cache
  file. Batch reads therefore download into caller-owned directories
  (`download_many`), never through the shared cache; the cache is used only for
  small single reads (`read_manifest`).

---

## 3. The storage utilities in detail

### 3.1 Client construction (once, at startup)

```python
TransferConfig(
    multipart_threshold=8 * MB,   # rustfs gets real multipart for PDFs/packets
    multipart_chunksize=8 * MB,
    use_threads=True,             # boto3-level parallel parts within ONE file
    max_concurrency=10,
)
```

- `S3Client(endpoint_url=CCAT_S3_ENDPOINT, aws_access_key_id=…, aws_secret_access_key=…, boto3_transfer_config=tc)` —
  note cloudpathlib also honors `AWS_ENDPOINT_URL`, but CCAT names its own vars
  (§3.6) so they can't collide with other tooling.
- `client.set_as_default_client()` so any stray `CloudPath("s3://…")` resolves
  against the right endpoint.
- Path-style addressing (default) is correct for rustfs; do not pass
  `addressing_style="virtual"`.

### 3.2 Thread safety

- **boto3 rule**: a `Session` is not thread-safe to *create*; clients/resources
  created from it are safe to share across threads. `get_client()` builds the
  `S3Client` once at process startup (API lifespan, worker startup), then every
  thread shares it. No per-thread clients.
- **cloudpathlib rule**: the default client is a process-level singleton —
  `S3Path` instances are cheap immutable handles, safe to create per request.
- **Transfers**: `TransferConfig(use_threads=True)` parallelizes parts of one
  file on boto3's own pool; our `upload_many`/`download_many` parallelize
  *across* files with a `ThreadPoolExecutor`. Keep the pools bounded
  (≤ 8 workers × ≤ 10 part-conns) — the VPS is 2 vCPU and rustfs shares it.
- **No shared mutable cache in hot paths**: batch downloads target
  caller-owned scratch dirs (§2.3).

### 3.3 Atomicity and scratch

Every current "atomic" write is `write → os.replace` on one filesystem
(`db_generate.py:464,718,730`, `artifacts.py:121` move, `config.py:1056`,
`mail.py:193`, `clarify/status.py:130`, `io.py:505`). S3 has no rename and no
partial-key visibility, so the pattern becomes:

1. render/write the complete file into a **local scratch dir**
   (`tempfile.gettempdir()/ccat-<jobid>`, not under the artifact root —
   `db_generate.py:1243` currently misuses the artifact tree as scratch);
2. hash + size the local bytes;
3. one upload to the final key (single PUT atomic; multipart PUT atomic at
   `CompleteMultipartUpload`);
4. register the DB row only after a successful upload (jobs already commit
   per-item, `db_generate.py:1288-1307`).

Consequence: a crashed upload leaves an orphaned scratch dir, never a broken
artifact row. Scratch cleanup is a `finally: shutil.rmtree`.

`register_file`'s current `shutil.move`-into-root semantic ("adopt an external
file") becomes "upload from scratch, delete source". No caller passes
out-of-root files in the DB-mode jobs — verified in the inventory.

### 3.4 Batch utilities

```python
def upload_many(jobs, *, workers=8):
    # ThreadPoolExecutor over (local, dest); each job = upload_atomic
    # failures are collected and raised together (list of (dest, exc))

def download_many(paths, dest_dir, *, workers=8):
    # ThreadPoolExecutor over path.download_to(dest_dir/key_name)
    # returns local Paths in input order
```

Where they're used: `build_sheets_zip` (N sheets → one zip),
`_packet_attachments` (per-send), `_sponsors_missing_sheets` (existence checks —
actually replaceable by one `list_objects_v2` prefix listing, see §5.4),
migration inventory. Tuning note: existence checks batch to one listing; only
byte-transfers get threads.

### 3.5 Serving files to browsers

`api/routes/artifacts.py:98-126` and `db_dispatch.build_sheets_zip` are the two
read surfaces. Replace `FileResponse(path)` with a **presigned-GET redirect**:

- `presigned_get()` (boto3 `generate_presigned_url` via the cloudpathlib client)
  → 302 to a time-limited URL; `ResponseContentDisposition` extra arg carries
  the filename so the download UX is unchanged.
- Why not stream through uvicorn: saves memory + proxy time on 2 vCPU, and the
  endpoint is already public HTTPS (user decision §1). Files are minors'-data
  PDFs — presigned URLs expire (default 1 h) and are only minted after the same
  RBAC checks the route runs today.
- Fallback if rustfs presigning misbehaves: `stream()` via
  `client.client.get_object` (boto3 client under the cloudpathlib client) +
  `StreamingResponse`. Decision gate: §7 step 2.

The ZIP path (`get_sheets_zip`) keeps zipping in memory (unchanged), but pulls
bytes with `download_many` into scratch first (bounded pool), not N sequential
cached reads.

### 3.6 Environment variables (new)

| Var | Example (prod) | Notes |
|---|---|---|
| `CCAT_S3_BUCKET` | `ccat2026` | **presence toggles S3 mode**; unset ⇒ local mode (tests, local dev) |
| `CCAT_S3_PREFIX` | `prod` / `dev` | lane prefix; one of the two, no trailing slash |
| `CCAT_S3_ENDPOINT` | `https://s3-rustfs-45a6f4-179-66-158-201.sslip.io` | |
| `CCAT_S3_ACCESS_KEY_ID` | `rustfsadmin` | Dokploy env editor / `.envrc.private` |
| `CCAT_S3_SECRET_ACCESS_KEY` | (secret) | |
| `CCAT_S3_REGION` | `us-east-1` | |
| `CCAT_S3_MAX_WORKERS` | `8` | batch pool size; optional |

Twelve-factor rule (environments-plan §2.5): same names in both Dokploy
environments, different `CCAT_S3_PREFIX`. Config JSON unchanged (§2.1 rule does
the mapping). `/readyz` gains an S3 check (§5.11) so a bad endpoint fails the
deploy instead of serving.

### 3.7 Parallel artifact registration (packets)

After `_build_packets` completes, staging/uploads of the built files run
concurrently (`asyncio.gather` bounded by `CCAT_S3_MAX_WORKERS`, default 8);
DB registration stays serial because the repository shares one
`AsyncSession`. Measured on dev: 560 objects upload at ~42 obj/s serial
(latency-bound PUTs); 8-way concurrency scales ~4x on rustfs, cutting the
upload phase from ~13 s to ~2 s. A producer-consumer queue overlapping upload
with generation was evaluated and rejected: it saves only the residual ~2 s
and adds cross-thread backpressure/error/cancel plumbing. The info-sheet path
already overlaps generation and registration via its executor pool. On
staging failure, all files are attempted before the first error propagates
(same semantics as `storage.download_many`).

---

## 4. What changes, file by file

Write paths (worker), read paths (API), health, config. Line refs from the
I/O inventory. "L" = keep logic, change path type; "R" = rewrite around
scratch+upload; "D" = delete.

### 4.1 Core seam

| Site | Change |
|---|---|
| `db/artifacts.py:37-46` `artifact_root` | R — returns `storage.artifact_root()` (S3Path or LocalPath) |
| `db/artifacts.py:64-77` `_sha256` | L — input becomes local scratch bytes (hash at upload time instead) |
| `db/artifacts.py:111-136` `register_file` | R — signature `register_bytes(scratch_file, kind, …)`; hash+size from local file, `upload_atomic`, no `shutil.move` |
| `db/artifacts.py:139-170` `resolve_download` | R — returns `(ArtifactPath, content_type, filename)` from the DB row; `is_relative_to` → key-prefix check (path traversal guard preserved as prefix + no-`..` check) |
| `api/routes/artifacts.py:98-126` | R — 302 to `presigned_get` (or `stream()` fallback), same auth/audit lines |
| `api/routes/health.py:47-54,108` | R — `storage.probe()` (HeadBucket + put/delete `_health/probe` object) replaces touch/unlink |

### 4.2 Generation (`services/db_generate.py`, worker)

| Site | Change |
|---|---|
| `1238-1255` scratch under artifact root | R — `storage.scratch()`; LibreOffice profile + ODT/PDF intermediates stay local (LibreOffice/pypdf need real files) |
| `311-376` LibreOffice + `_pdf_valid` | L — local scratch paths |
| `436-464` `_outcome` ODT→PDF→publish | R — publish = `upload_atomic` to `child_sheets/<loc>/…`; `os.replace` deleted |
| `517-527` `_sponsors_missing_sheets` | R — one prefix listing of `child_sheets/` instead of per-child `is_file` |
| `664-686` `_merge_sheets_pdf` | R — `download_many(packet sheets)` → scratch, merge, upload packet PDF |
| `690-730` `_sha256_file`/`_write_atomic`/`_copy_atomic` | D — replaced by `upload_atomic` / `storage.copy` (server-side `S3Path.copy` when source is already in the bucket, e.g. instructions copy: one rustfs-side copy, no bytes over the wire) |
| `733-756` `_require_writable_packet_dir` | D — replaced by `storage.probe()` once per job, not per packet |
| `868-1005` `_build_packet_batch` HTML/manifest/instructions | R — each artifact via scratch+upload; manifest built after all parts uploaded, `upload_many` for the flat parts |
| `1288-1307` per-item `register_file` | L — calls new `register_bytes` |

### 4.3 Other write paths (worker)

| Site | Change |
|---|---|
| `db_pipeline.py:1566-1584` match CSV | R — write CSV to scratch (`pl.write_csv`), upload, register |
| `db_stats.py:804-842` (+ `stats.py:848-896`) | R — HTML/PDF to scratch, upload both, register |
| `db_clarify.py:316-338` drafts | R — scratch + `upload_many` (html + json), register both |
| `db_clarify.py:629-667` clarify CSV | R — scratch + upload |

### 4.4 Read paths (API + dispatch)

| Site | Change |
|---|---|
| `db_dispatch.py:135-165` `_packet_dir`, `read_manifest` | L — `S3Path` joins; `read_text` through the cloudpathlib cache (small file) |
| `db_dispatch.py:515` manifest reads in `list_rows` | L — unchanged behavior; N small cached reads. *Optional later:* store manifest JSON on the packet DB row to kill the N×GET (flagged, not in scope) |
| `db_dispatch.py:648-717` `build_sheets_zip` | R — `download_many` → scratch → zip into `BytesIO` |
| `db_dispatch.py:1033-1071` `_packet_attachments` | R — per-file `read_bytes` (small) or `download_many`; sha256 comparison uses the stored row hash first, object hash only if the row lacks it |
| `db_pipeline.py` match CSV consumers | none — CSVs are served through the artifact download route |

### 4.5 Health, config, logging

| Site | Change |
|---|---|
| `api/routes/health.py` probe | R — §4.1 |
| `config.py` | L — no new fields (env-only, §3.6); `storage.artifact_root` keeps local-mode duty; document in the field's docstring |
| `io.py:253-280` `setup_logging` | none — logs stay local (§1) |
| `mail.py`, `gdrive.py`, auth/OTP token writes | none — config volume stays |

### 4.6 Legacy/CLI (explicitly out of scope, with one fix)

| Site | Change |
|---|---|
| `clarify/*`, `audit/*`, `io.py` workbook, `match.py`, `db/migration_io.py` SQLite flows | none — local CLI only |
| `db/migration_io.py:942-1090` `_inventory_artifacts` | fix while touching storage: it registers verbatim absolute paths (`:971,990,1019,1047,1069`) that only resolve if files sit under `artifact_root`; change to root-relative keys so a future S3 import works, and point it at `storage.resolve()` |

### 4.7 Packaging / deployment

| Site | Change |
|---|---|
| `pyproject.toml` | add `cloudpathlib[s3]` (runtime); nothing else — no boto3 direct dep (cloudpathlib owns it) |
| `docker-compose.yml:43-55,188-192` | drop `ccat-artifacts:/artifacts` + the `ccat-artifacts` volume after cutover (§7 step 6); `ccat-logs`, `ccat-config`, seeds stay |
| `docker-compose.local.yml` | nothing (local lane runs in local mode without `CCAT_S3_*`) |
| Dockerfile | nothing |
| Both Dokploy env editors | add the §3.6 vars (`prod` vs `dev` prefix); `.envrc.private` gets the same vars for local smoke tests |
| `docs/deployment.md` §6/§9, `docs/limitations.md:105-106` | rewrite: artifact backup = S3 lifecycle/versioning on the bucket instead of volume copies; `/artifacts` uid-10001 writability chapter retires |

---

## 5. Implementation phases

Each phase lands on `main` green (dev environment auto-deploys; prod tracks
`releases` per environments-plan §2).

### Phase 1 — storage module + tests (no behavior change)

1. Add `cloudpathlib[s3]` to `pyproject.toml`.
2. Write `src/ccat/storage.py` exactly per §2.2–§3.6.
3. Unit tests on the `cloudpathlib.local` backend (no creds needed): key
   building under root/`to_key` mapping rule, `upload_atomic` result
   (hash/size), `register_bytes` + `resolve` round trip on a temp dir,
   `upload_many`/`download_many` ordering + failure collection, presign
   argument shape, `probe()`. Add one integration-marked test skipped unless
   `CCAT_S3_*` is set (runs against rustfs from a dev shell).
4. Nothing imports the module yet; suite green.

### Phase 2 — wire the worker (writes)

1. Port `db_generate`, `db_pipeline`, `db_stats`, `db_clarify` write sites per
   §4.2–§4.3. All go through `storage`; local mode behaves byte-for-byte as
   today (LocalPath backend) so existing tests stay green without edits.
2. Update the artifacts tests to exercise both backends via a fixture that
   parameterizes local/S3-local.
3. Verify: full pytest; then a local smoke with real rustfs creds
   (`CCAT_S3_*` in a throwaway shell): run one `generate` job, confirm the
   object lands at `s3://ccat2026/dev/child_sheets/…` (use the `dev` prefix in
   local smoke — never write `prod/` from a laptop).

### Phase 3 — wire the API (reads) + health

1. Port `resolve_download`, the artifact download route (presign redirect),
   `build_sheets_zip`, `_packet_attachments`, dispatch manifest reads per §4.4.
2. Port the health probe (§4.1); `/readyz` now includes the bucket check.
3. Verify: pytest; `just run img` with S3 vars pointed at rustfs — download a
   registered artifact through the API (302 → 200), `get_sheets_zip` builds,
   `/readyz` shows the S3 check.

### Phase 4 — cutover

1. **One-time copy.** From the VPS (or any host with docker + awscli2, already
   in devbox):

   ```
   docker run --rm -v ccat-heuolz_ccat-artifacts:/src:ro -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY amazon/aws-cli \
     s3 sync /src s3://ccat2026/prod/ --endpoint-url https://s3-rustfs-45a6f4-179-66-158-201.sslip.io
   ```

   Verify counts (`s3 sync` prints its tally; compare `find /src -type f | wc -l`
   vs `aws s3 ls --recursive --summarize s3://ccat2026/prod/`).
2. **Dev environment**: add `CCAT_S3_*` (prefix `dev`) to the env editor,
   redeploy `ccat-dev`, run the §7 verification matrix. Real traffic flows
   worker → S3 → API with no volume.
3. **Prod**: add `CCAT_S3_*` (prefix `prod`), `git push origin main:releases`,
   watch the deployment, run the matrix against `www.ccat2026.com`.
4. **Cleanup commit**: remove `ccat-artifacts` mount + volume from
   `docker-compose.yml` (§4.7); update `docs/deployment.md` (backups chapter:
   bucket lifecycle/versioning replaces the volume-copy; restore drill =
   `aws s3 sync` from bucket into a scratch volume) and
   `docs/limitations.md`. Keep the volume on the host untouched for one
   release cycle as a cold backup, then delete.

---

## 6. Verification matrix

| Claim | Check | Expected |
|---|---|---|
| Key structure mirrors the old tree | generate one child sheet + packet in dev | `s3://ccat2026/dev/child_sheets/<loc>/<AT>.pdf`, `…/sponsor_packets/<id>/{packet.pdf, manifest.json, …}` |
| DB rows resolve | download route for a pre-migration row | 302 → 200 with correct filename |
| Atomicity | kill the worker mid-`upload_atomic` | no partial object at the final key; job resumable (scratch orphan only) |
| Threading is real | a packet batch ≥ 20 sheets, time it | wall time ≪ sequential; rustfs log shows concurrent GETs |
| Health gate | point `CCAT_S3_ENDPOINT` at a dead port | `/readyz` fails → deploy aborted |
| No volume dependency | `docker compose … down && up` with volume removed | generate → download round trip works |
| Legacy untouched | full pytest + `ccat` CLI smoke | unchanged |
| Migration keys | run `db-import` inventory against a scratch copy | rows carry root-relative keys |

---

## 7. Risks and open items

- **rustfs compatibility** is the first thing to prove, not the last: boto3
  multipart uploads, presigned URLs and list pagination against rustfs before
  Phase 2 lands (Phase 1's integration test + a 20-line smoke script). If
  presigning fails, the `stream()` fallback (§3.5) already has a designed slot.
- **Public-endpoint round trip**: every artifact op now leaves the VPS over
  public HTTPS (sslip.io cert). Fine for this scale (2 vCPU, low volume);
  revisit an internal-network endpoint if latency ever shows in job times.
- **Presigned URL exposure**: URLs carry auth for 1 h and ride in browser
  history. Mitigated by short expiry + same RBAC gate on minting. If that's
  unacceptable for minors' data, switch the route to `stream()` — one function.
- **Local file cache**: single small reads use cloudpathlib's tmp cache;
  concurrent same-key writes through the cache are the known race — avoided by
  routing all bulk/batch reads through `download_many` (§2.3).
- **Dispatch list N×manifest GET** stays (small files, cached). If latency
  shows, store manifests in the packet DB row — flagged as the next lazy fix.
- **Bucket lifecycle/versioning** (backup story) is a rustfs console task, not
  code — schedule it in Phase 4 alongside the `docs/deployment.md` rewrite.
- **Not checked**: rustfs presign/multipart behavior (needs the live smoke),
  real artifact count on the prod volume (run before the sync), and behavior of
  `S3Path.iterdir` on rustfs for very large prefixes (child_sheets grows one
  dir per location; listing depth is shallow).

---

## 8. Post-implementation review findings (R1–R7)

Branch review (ponytail-review, 2026-12-06). Statuses tracked here;
each lane runs targeted tests only — the orchestrator reconciles with the
full suite and commits.

### R1 — `db-import` crashes in S3 mode (must fix) — status: done (lane A)

`migration_io.py:906` `_artifact_key`'s outside-root shortcut returns an
absolute path; `:1105-1118` then registers from `storage.resolve(path)` —
the bucket — so in S3 mode `stat()` raises `NoStatError` (uncatchable by
the CLI's OSError handler) on the first scanned file. Failing case: any
`ccat db-import` run with `CCAT_S3_BUCKET` set, including first import into
an empty bucket. Fix: in S3 mode either upload scanned files via
`upload_atomic` before registering, or refuse at import start with a clear
`StorageError`. Owner: lane A.

### R2 — vanished bucket object returns 500 instead of 409 (must fix) — status: done (lane B)

`db_dispatch.py:1091-1100` (`_read_attachments`) and `:759`
(`build_sheets_zip`): the pre-read `is_file()` check no longer covers the
actual read; an object disappearing between check and `download_many`
raises `BatchError`, which `routes/dispatch.py` does not catch → 500 where
the pre-branch code mapped to 409 `packet_changed`. Fix: catch
`storage.BatchError`/`StorageError` at both call sites and raise the
existing `DispatchError(CONFLICT, packet_changed)`. Owner: lane B.

### R3 — blocking S3 round trips on the async event loop (should fix) — status: done (3a lane A, 3b lane B, 3c lane C)

Three surfaces, three owners:

- **3a** `db/artifacts.py` `register_file` S3 branch does its hash+PUT
  synchronously; 900-sheet generate blocks the worker loop 1–2 min and
  delays `cancel()`. Fix: wrap the S3 branch in `asyncio.to_thread`.
  Owner: lane A.
- **3b** `db_dispatch.py:151-168` `read_manifest` does 3–4 sequential
  round trips per sponsor; `list_rows` with 400 sponsors ≈ 1200 blocking
  trips. Fix: one batched listing (or `to_thread` off the loop).
  Owner: lane B.
- **3c** `db_generate.py:590` `_sponsors_missing_sheets` does one HEAD per
  eligible child, sequentially on the loop, and `_merge_sheets_pdf`
  re-HEADs/re-GETs the same sheets per packet; plan §4.2 wanted one prefix
  listing. Fix: single `ListObjectsV2` under `child_sheets/` per run,
  reuse across packets. Owner: lane C.

### R4 — dead seam API + near-copy (should fix) — status: done (lane A)

`storage.to_key` and `storage.upload_many` have no production callers
(tests only, ~60 lines); `migration_io._artifact_key` re-implements
`to_key`'s mapping with a different outside-root policy. Fix: delete both
functions and their tests, or make `_artifact_key` call `to_key` and keep
only the fallback. Owner: lane A.

### R5 — `/readyz` probe race (nice to have) — status: done (lane A)

`storage.py:483-496` `probe()` writes/deletes the shared
`_health/readyz-probe` object; two concurrent `/readyz` requests can race
and one reports a false 503. Fix: include the PID in the probe key.
Owner: lane A.

### R6 — nested download pools inside `to_thread` (nice to have) — status: done (lane C)

`db_generate.py:742`: each packet merge spawns its own 8-thread pool
inside the outer `to_thread` worker → oversubscription on 2 vCPU.
Fix: reuse one pool per run (or cap `workers=2`). Owner: lane C.

### R7 — latent key-flattening in `register_file` (nice to have) — status: done (lane A)

`db/artifacts.py:135-140`: a non-local `root=` (e.g. `S3Path`) or a source
outside the root silently collapses the key to `<kind>/<filename>` —
every packet's manifest would land on `sponsor_packet/manifest.json`.
All 7 call sites pass a local scratch root today. Fix: raise
`ArtifactError` loudly on the unexpected-root case. Owner: lane A.
