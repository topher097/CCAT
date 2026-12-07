# Deployment runbook

> **Status (2026-12):** the compose files were consolidated — one base
> `docker-compose.yml` (deployed shape) plus `docker-compose.local.yml` —
> and the environment/release model moved to
> [`environments-plan.md`](environments-plan.md). This chapter still
> describes the SQLite-era upgrade/backup steps and the retired
> `--profile prod` stack; follow the plan for the current flow until
> this runbook is rewritten.

Operator guide for the Docker/Compose stack (plan §13). Companion:
[`cutover.md`](cutover.md) for the production cutover rehearsal.

## 1. Prerequisites

- Docker Engine 24+ with the Compose v2 plugin (`docker compose version`).
- Host disk on local storage for the SQLite volume. **No NFS/SMB/Gluster for
  `ccat-db`** — SQLite locking over network filesystems corrupts data.
- A hostname (prod) and, for dev, a browser that can trust Caddy's local CA
  (or `-k` for the rehearsal).
- The image needs network access at build time (PyPI, npm, Debian packages).

## 2. Image layout

Built in three stages (`Dockerfile`):

| Stage | Contents |
|---|---|
| `frontend` | Vue SPA built with Node 24 → `/build/dist` |
| `python-builder` | `uv sync --frozen --no-dev` venv + `ccat` wheel |
| `runtime` | Python 3.12-slim, LibreOffice, non-root (uid 10001) |

The runtime installs the **wheel** (not the checkout). The application
derives its deployment root from the module path (`parents[3]` of
`ccat/db/engine.py`), which for an installed wheel is the venv's
`lib/python3.12` directory; the image links `alembic/` and
`frontend/dist` there so migrations and the SPA resolve outside the repo
checkout. The image self-checks `alembic/`, the `.ott` template and
`soffice` at build time.

Runtime paths (all config paths are absolute — no CWD dependence):

| Path | Source | Writable |
|---|---|---|
| `/data` | volume `ccat-db` (`ccat.sqlite3`, WAL files) | yes |
| `/artifacts` | local mode only: container layer (PDFs, packets, reports, exports) | yes |
| `/logs` | volume `ccat-logs` (`ccat.log`) | yes |
| `/app/config/ccat_docker.json` | volume `ccat-config` (live config) | yes |
| `/app/config/ccat_google_gmail_token.json` | volume `ccat-config` (live, refreshed Gmail token) | yes |
| `/app/config-seed/ccat_docker.json` | bind mount of the repo file, read-only | no |
| `/app/config-seed/ccat_google_credentials.json` | bind mount of the OAuth client, read-only | no |
| `/app/config-seed/ccat_google_gmail_token.json` | bind mount of the initial Gmail token, read-only | no |
| `/app/data` | bind mount, read-only | no |

Artifacts are not on a volume. With `CCAT_S3_BUCKET` set they live as
objects under `s3://<bucket>/<CCAT_S3_PREFIX>/` and `/artifacts` is unused.
Without it (local mode) writes land in the container layer, so they are
lost when the container is recreated; the API logs a warning at startup
when local mode still has artifact rows.

> **Settings tab:** the admin Settings tab rewrites the live configuration
> file (`/app/config/ccat_docker.json`). That file is a regular file on the
> `ccat-config` volume, so the atomic write (temp file + rename) succeeds
> and every service — api, worker, db-upgrade — reads the same file. It
> used to be a bind mount of the repo file: a rename onto a bind-mounted
> file fails with `EBUSY` ("Device or resource busy"), and the read-only
> prod mount rejected the write outright, so every save failed with
> `500 config_write_failed`.
>
> The repo file (`config/ccat_docker.json`) is mounted read-only as the
> *seed*. At container start the entrypoint applies it when it is newer
> than the live copy, so an operator edit wins after a restart and a
> Settings-tab save survives one — the most recent write wins. Copy the
> repo file into a running container to deploy it without a restart:
>
> ```sh
> docker compose --profile prod cp ./config/ccat_docker.json \
>   api:/app/config/ccat_docker.json
> ```

> **Frontend stage:** when `frontend/package.json` is absent the stage logs
> `frontend/package.json absent` and produces an empty dist; the image and API
> still build. Production requires a real build — `cd frontend && npm ci &&
> npm run build` before `--profile prod up` (or `docker compose build`).
> Without it Caddy serves 404s.

## 3. Development profile (live reload)

```sh
direnv allow            # .envrc carries the public settings
docker compose --profile dev up --build
# https://localhost:8443  (API + Vite HMR behind Caddy's internal CA)
```

- `api-dev`: uvicorn `--reload` with `./src` mounted at `/app/src`
  (`PYTHONPATH=/app/src` overrides the wheel).
- `web`: Vite dev server with HMR; Caddy proxies non-`/api` traffic to it.
  Its `node_modules` is a container-only volume, so the image's musl
  binaries never overwrite the host's install (the local `vitest` run).
- `worker`: runs the image command unchanged; **do not hot-reload a worker**
  while it holds a job lease — rebuild/restart when idle.
- `db-upgrade` runs once before the API starts.
- Only in this profile do the no-password dev accounts (`cmendres`,
  `lmboswell`) exist; they come from `api.auth_mode: dev`.
- `auth_mode: dev` also means **no login at all**: a request without a
  session cookie is authenticated as `cmendres` (admin), so the SPA
  never stops at a login screen. A dev login still works and outranks
  the auto identity.

Logs: `docker compose --profile dev logs -f api-dev worker`.

## 4. Production profile

```sh
# 1. Secrets go in .envrc.private (gitignored, sourced by .envrc):
#    CCAT_SESSION_SECRET, ZITE_API_KEY, ZEROBOUNCE_API_KEY,
#    TWILIO_ACCOUNT_SID + TWILIO_AUTH_TOKEN (or TWILIO_API_KEY +
#    TWILIO_API_CLIENT_SECRET), OPENCODE_SERVER_PASSWORD, OIDC_CLIENT_SECRET.
#    Public settings live in .envrc.
$EDITOR .envrc.private
python -c "import secrets; print(secrets.token_urlsafe(48))"   # session secret
direnv allow

# 1b. Set the artifact bucket before the first deploy: CCAT_S3_BUCKET,
#     CCAT_S3_PREFIX, CCAT_S3_ENDPOINT, CCAT_S3_ACCESS_KEY_ID,
#     CCAT_S3_SECRET_ACCESS_KEY (region defaults to us-east-1). On Dokploy
#     these go in the environment's env editor; locally in .envrc.private.
#     Without them the app boots in local mode and writes artifacts into
#     the container layer. If the lane already has artifacts on the old
#     volume, copy them into s3://<bucket>/<prefix>/ before deploying
#     (see §9).

# 2. Build immutable assets + image
(cd frontend && npm ci && npm run build)
docker compose --profile prod build
docker compose --profile prod up -d

# 3. Verify
curl -fsS https://$CCAT_DOMAIN/api/v1/healthz
curl -fsS https://$CCAT_DOMAIN/api/v1/readyz
docker compose --profile prod ps
```

Compose reads the shell environment (direnv puts it there), so `.envrc` /
`.envrc.private` are the only configuration files — there is no `.env`.

Profiles at a glance:

| Service | `dev` | `prod` | Notes |
|---|---|---|---|
| `api` | – | ✔ | uvicorn, no `--reload`, healthcheck |
| `api-dev` | ✔ | – | uvicorn `--reload`, source mount |
| `worker` | ✔ | ✔ | no reload; 150 s graceful stop |
| `db-upgrade` | ✔ | ✔ | `restart: "no"`, runs once |
| `caddy` | – | ✔ | :80/:443, Let's Encrypt or internal CA |
| `caddy-dev` | ✔ | – | :8443, `tls internal`, proxies Vite |
| `web` | ✔ | – | Vite HMR |
| `opencode` | ✔ | ✔ | LLM server for screening; internal only |

TLS:

- `CCAT_ACME_EMAIL` set → Caddy requests Let's Encrypt certificates for
  `CCAT_DOMAIN` (ports 80/443 must be reachable; DNS must point at the host).
- `CCAT_ACME_EMAIL` empty → `tls internal` (Caddy's local CA). Fine for a
  single-host rehearsal; browsers must trust the CA or use `-k`.

The API is never published directly; only Caddy binds host ports.

### opencode server (LLM behind AI screening)

The `screen` job (module 2) and the clarify writer (module 7) need an LLM.
The CCAT image ships no opencode CLI, so compose runs a headless **opencode
v2** server as a service; the app reaches it at `http://opencode:4097`
(`OPENCODE_BASE_URL`, set for api/worker by compose).

On Dokploy, **override `OPENCODE_BASE_URL` per environment with the
container name** (e.g. `http://compose-...-opencode-1:4097`). Every Dokploy
stack joins the shared `dokploy-network`, where the service name `opencode`
is a DNS alias claimed by *each* stack's opencode container — Docker
round-robins between them, so one request can create a session on dev's
server and the next one hit prod's (404 `SessionNotFoundError`, or a 503
"Invalid credential" from the other environment's key). Container names are
unique per stack, so they pin the client to the right server.

- **Image.** Built by compose from
  [`roborew/opencode-server`](https://github.com/roborew/opencode-server)
  (git build context). The first build clones that repo and its config repo
  and installs node/opencode — expect several minutes. Rebuild with
  `docker compose --profile prod build opencode` after upstream changes.
- **Auth.** Set `OPENCODE_SERVER_PASSWORD` in `.envrc.private`: the server
  then requires basic auth and the same value is handed to api/worker. The
  variable is **not optional** — with an empty value opencode invents a
  random password and every client request is rejected with 401.
- **Credentials.** The provider key is an env var, not a file: both
  `opencode` and `opencode-go` read `OPENCODE_API_KEY` (models.dev catalog
  `env`), so compose passes `${OPENCODE_API_KEY:-}` straight into the
  container. Generate the key in the [opencode console](https://opencode.ai/console)
  and set it in `.envrc.private` (local) and the Dokploy env editor
  (deployed lanes). Check it before wiring it in:

  ```sh
  curl -s -H "Authorization: Bearer $OPENCODE_API_KEY" \
    https://opencode.ai/inference/go/v1/usage
  ```

  A 401 means the key is dead/revoked; a 403 with `EntitlementError` means
  the key is valid but the workspace has no active Go subscription.
- **Model.** The opencode-go provider serves key-authed models, including
  the free `iceman-contributor-free`; the keyless anonymous free tier
  (e.g. `opencode/iceman-free`) is served under the plain `opencode`
  provider. `config/ccat_docker.json` asks for
  `opencode-go/glm-5.3-flash`. Check what the server offers with
  `docker compose --profile prod exec opencode opencode models`.
- **Ordering.** `worker` waits for `condition: service_healthy` on
  `opencode`, so screening jobs never start against a cold server.
- **Verify.**

  ```sh
  docker compose --profile prod exec opencode \
    curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:4097/api/info
  docker compose --profile prod logs opencode | tail -20
  ```

  `401` means the server is up and asking for the password; `200` means it is
  up without auth.

### Sponsor packet email (Gmail)

Sending stays off until `dispatch.enabled` is true and
`dispatch.sender_email` is set. The sender must be the authorized Gmail
account or a verified send-as alias. The existing Drive OAuth **client** is
reused, but Gmail has a separate token with only the `gmail.send` scope; the
Drive token is not read or changed.

Compose mounts these host files read-only (the paths shown are the defaults;
`CCAT_GOOGLE_CLIENT_FILE` and `CCAT_GMAIL_TOKEN_FILE` override them):

- `./ccat_google_credentials.json` at
  `/app/config-seed/ccat_google_credentials.json`;
- `./ccat_google_gmail_token.json` at
  `/app/config-seed/ccat_google_gmail_token.json`.

Authorize and install the token before enabling dispatch:

1. On a machine with a browser, the project virtualenv and the OAuth client
   file, run:

   ```sh
   ccat mail-authorize --config config/ccat_2026.json
   chmod 600 ccat_google_gmail_token.json
   ```

   The command opens the one-time Google consent and writes the token beside
   the client file. Do not run this consent command on the headless container
   host; it needs the browser callback.
2. Copy the read-only seed into the live `ccat-config` volume. This one-shot
   command does not start dependencies; root reads the host's mode-600 seed,
   then gives the live copy to the runtime user (uid 10001):

   ```sh
   docker compose --profile prod run --rm --no-deps --user root --entrypoint sh api \
     -c 'cp /app/config-seed/ccat_google_gmail_token.json /app/config/ccat_google_gmail_token.json && chown 10001:10001 /app/config/ccat_google_gmail_token.json && chmod 600 /app/config/ccat_google_gmail_token.json'
   ```

   For the dev profile, use `--profile dev` and `api-dev` instead.
3. Set `dispatch.sender_email`, the optional `reply_to`, and
   `dispatch.enabled: true` in the live configuration (or in the repo seed
   before it is applied).

The runtime uses `/app/config/ccat_google_gmail_token.json`, not the seed. It
refreshes expired access tokens and atomically replaces that live file, so
the refreshed credential survives container recreation. Do not point
`dispatch.token_file` at either read-only mount: a single-file bind mount also
rejects the atomic rename with `EBUSY`. The seed can become stale after a
refresh; the live token is authoritative.

If Google revokes the refresh token or it expires, the send is recorded as
`failed`; the app cannot repair consent during a request. Re-run
`ccat mail-authorize` on the browser machine, reinstall the token with the
command above, and retry the failed send. Google's "Testing" publishing
status issues seven-day refresh tokens, so production needs a published and
verified OAuth app. An `unknown` send is different: reconcile it in Gmail
before any retry because the provider may already have accepted it.

### Service account credentials

`dispatch.credential_source` picks where the sending credentials come from:

| Value | Credentials | Needs |
| --- | --- | --- |
| `oauth` (default) | The Gmail token written by `ccat mail-authorize` | One browser consent, as the sending account |
| `service_account` | The base64 service account key in `GOOGLE_SERVICE_ACCOUNT_KEY` | A Workspace domain that authorized the client id |

The service account key is read from the environment as base64 and decoded
back to the JSON Google issued. Export it as the base64 of the key file
(`base64 < key.json | tr -d '\n'`); the app never writes the key to disk.

A service account owns **no mailbox**, so Gmail refuses its sends
("Precondition check failed") unless the account impersonates a Workspace
user. That is domain-wide delegation, and it needs both halves:

1. `dispatch.service_account_subject` names the Workspace user to
   impersonate.
2. The domain administrator authorizes the service account's client id
   (the key's `client_id`) for the `https://www.googleapis.com/auth/gmail.send`
   scope: Admin console → Security → Access and data control → API controls
   → Domain-wide delegation.

Without the subject the send is refused before it leaves Google. Consumer
accounts (`@gmail.com`) cannot be impersonated at all, so an account like
`coppercountryangeltree@gmail.com` must use the `oauth` source: run
`ccat mail-authorize` while signed in as that account, and set
`dispatch.sender_email` to it.

## 5. Migrations (controlled release step)

Schema migrations are **not** run by the API/worker replicas. Compose runs a
one-shot `db-upgrade` service (`ccat db-upgrade`) and `api`/`worker` wait for
`condition: service_completed_successfully`.

```sh
docker compose --profile prod run --rm db-upgrade
```

`ccat db-upgrade` is idempotent and touches schema only. Data import is
separate (`ccat db-import`, see `cutover.md`). `CCAT_RUN_MIGRATIONS=1` on the
entrypoint exists for bare-container bootstraps; do not combine it with
multiple replicas.

## 6. Backup and restore

**Never copy a live SQLite file.** Use the online backup API so WAL content is
consistent. Artifacts are backed up in the bucket, not with the database:
enable versioning, lifecycle rules or replication on the object store and
keep the retention schedule in decision D9.

```sh
# database (online backup, safe while api/worker run)
docker compose --profile prod exec -T worker \
  python -c "import sqlite3; src=sqlite3.connect('/data/ccat.sqlite3'); \
dst=sqlite3.connect('/tmp/backup.sqlite3'); src.backup(dst); dst.close()" \
  && docker compose --profile prod cp worker:/tmp/backup.sqlite3 \
       ./backups/ccat-$(date +%Y%m%d-%H%M).sqlite3

# logs
docker compose --profile prod cp worker:/logs ./backups/logs-$(date +%Y%m%d-%H%M)

# live configuration (the Settings tab writes it; the repo file is only
# the seed)
docker compose --profile prod cp worker:/app/config/ccat_docker.json \
  ./backups/config-$(date +%Y%m%d-%H%M).json
```

A database dump alone is insufficient: packets/PDFs are not in SQLite, and
the artifact rows point at objects under `s3://<bucket>/<prefix>/` that must
survive too. Enable bucket encryption and restrict access — the objects
contain minors' data. In local mode (no `CCAT_S3_*`) artifacts are only in
the container layer, so copy `/artifacts` out before any redeploy.

Restore:

```sh
docker compose --profile prod stop api worker
docker compose --profile prod run --rm --entrypoint sh db-upgrade -c \
  "rm -f /data/ccat.sqlite3 /data/ccat.sqlite3-wal /data/ccat.sqlite3-shm"
docker compose --profile prod cp ./backups/ccat-YYYYmmdd-HHMM.sqlite3 db-upgrade:/data/ccat.sqlite3
docker compose --profile prod cp ./backups/config-YYYYmmdd-HHMM.json worker:/app/config/ccat_docker.json
docker compose --profile prod run --rm db-upgrade       # schema at head
docker compose --profile prod up -d api worker
curl -fsS https://$CCAT_DOMAIN/api/v1/readyz
```

Artifacts are restored bucket-side: roll the bucket back to the chosen
version, or sync a replication target / the cold pre-cutover volume copy
into `s3://<bucket>/<prefix>/`.

## 7. Upgrade and rollback

Upgrade: backup → `docker compose --profile prod pull/build` → `db-upgrade`
→ `up -d` → verify `/readyz` and one read-only page.

Rollback (image):

```sh
CCAT_IMAGE_TAG=previous docker compose --profile prod up -d
```

Rollback after new writes is a data problem, not an image problem: if the new
schema/rows are already in use, take an explicit reverse path
(`ccat workbook-export` + validation, plan §10) instead of restoring the old
workbook, which is only a snapshot. See `cutover.md` §7.

## 8. Health checks and observability

- `GET /api/v1/healthz` — liveness only (used by the compose healthcheck).
- `GET /api/v1/readyz` — database reachable, migration at head, artifact
  storage writable (a bucket probe in S3 mode, the root directory in local
  mode); 503 with check names (no internals) when not ready.
- Logs rotate via the json-file driver (10 MB × 5 per service). Request logs
  carry `request_id`, method, path, status, duration, user/roles — no payloads.
- The `opencode` healthcheck asks `GET /api/info` inside the container:
  `401` = up with basic auth, `200` = up without auth.
- Watch: queue age/failures/heartbeat (`job` table), disk space on
  `ccat-db`, bucket errors/usage, `database is locked` errors, LibreOffice
  conversion failures, worker restarts.
- `ccat.log` on the `ccat-logs` volume mirrors stderr for pipeline detail.

## 9. Artifact storage: bucket or container layer

In S3 mode (`CCAT_S3_BUCKET` set) artifacts are objects under
`s3://<bucket>/<CCAT_S3_PREFIX>/`; no volume is involved and `/artifacts`
is unused. `/readyz` checks the bucket and writes, reads and removes one
probe object, so a wrong endpoint, credential or bucket permission fails
it before the lane serves traffic.

In local mode writes land under `/artifacts` in the container layer: they
survive a restart but not a redeploy that recreates the container. Copy
them out first, or set the bucket variables.

Downloads redirect to `CCAT_S3_ENDPOINT`, so it must be https: the SPA is
served over https and browsers block an `http://` download as mixed
content. The endpoint host must also be reachable from users' browsers.

Before the first S3 deploy, set the variables in §4 and copy any existing
artifacts into the bucket. From the old volume on the host:

```sh
docker run --rm -v ccat-heuolz_ccat-artifacts:/src:ro \
  -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY amazon/aws-cli \
  s3 sync /src s3://ccat2026/prod/ \
  --endpoint-url https://s3-rustfs-45a6f4-179-66-158-201.sslip.io
```

`/logs` is still a docker volume. If it was populated by a container
running as another user, restore the runtime user's ownership:

```sh
docker compose --profile prod stop api worker
docker compose --profile prod run --rm --no-deps --user root --entrypoint sh api \
  -c 'chown -R 10001:10001 /logs'
docker compose --profile prod up -d api worker
```

## 10. The database is at a revision this build does not contain

The deployment runs one branch's migrations against a shared volume, so
the database can end up at a revision the deployed build does not
contain — for example when a branch that added a migration ran once and
a later build comes from a branch without it. Alembic cannot resolve
the stored revision, so `db-upgrade` fails and the stack never starts:

```
alembic.util.exc.CommandError: Can't locate revision identified by '20261123_0010'
```

The migration runner now says so in one line (`the build and the
database are out of step`). Two ways out:

```sh
# 1. deploy the branch that owns the migration (nothing to repair), or
# 2. stamp the database to this build's head:
docker compose --profile dev run --rm --no-deps --entrypoint sh api-dev \
  -c 'CCAT_DATABASE_URL=sqlite:////data/ccat.sqlite3 \
      /app/.venv/bin/alembic -c /app/alembic.ini stamp --purge head'
```

`stamp --purge` is needed because a plain `stamp` resolves the stored
revision first, which is exactly what fails. Stamping only rewrites the
version pointer; the schema stays as it is, and a revision that is
already applied is skipped when it is taken again.

Switching branches while the volume holds a migration from another
branch will hit this again. Either merge the branch that owns the
migration, or stamp after switching.

## 11. Single-host SQLite constraints

- **One writer.** Keep exactly one `worker` and one API process; do not add
  uvicorn `--workers` or scale replicas. WAL allows concurrent readers, not
  multiple writers.
- Connections already set `journal_mode=WAL`, `busy_timeout=15000`,
  `synchronous=NORMAL`, `foreign_keys=ON` (`ccat/db/engine.py`).
- The database must live on a local filesystem volume; network volumes break
  locking and `fsync` semantics.
- Scale-out to PostgreSQL is a planned portability follow-up (decision D11),
  not a configuration switch.

## 12. Security checklist (plan §8)

- [ ] TLS terminates at Caddy; HSTS/security headers on (in `Caddyfile`).
- [ ] Session cookie is `HttpOnly`, `SameSite`, `Secure` outside dev auth
      mode; `CCAT_SESSION_SECRET` is random and **not** in the image.
- [ ] CSRF header enforced on cookie-authenticated mutations (already in the
      API); keep the API on the same origin as the SPA.
- [ ] Login rate limiting active (in-process in the API; single-process only).
- [ ] No dev no-password accounts on a public route. `api.auth_mode: dev` in
      `config/ccat_docker.json` is a **pre-production gate**: the OIDC adapter
      is still a stub (decision D2, `[human]`). Dev mode grants every
      request the admin auto identity (`cmendres`) without a login, so
      the whole stack must stay behind localhost/a trusted network until a
      real auth mode replaces `dev`. Do not expose the stack beyond
      localhost/a trusted network until OIDC lands.
- [ ] Secrets (`ZITE_API_KEY`, `ZEROBOUNCE_API_KEY`, `TWILIO_*`,
      `CCAT_SESSION_SECRET`, OIDC, `OPENCODE_SERVER_PASSWORD`) live in
      `.envrc.private` only — never image layers, Vue build args, compose
      files, logs or reports.
- [ ] The host `~/.local/share/opencode/auth.json` is a secret: it is mounted
      read-only into the opencode service and copied there; never commit it.
      Set `OPENCODE_SERVER_PASSWORD` unless the compose network is private.
- [ ] The Gmail OAuth client and both token copies are access-controlled and
      never committed. The live token on `ccat-config` is a long-lived
      credential; include it in credential backup/rotation decisions.
- [ ] Rotate provider/session secrets on staff changes; restart api/worker.
- [ ] Backups encrypted and access-controlled; retention schedule agreed
      (decision D9, `[human]`).
- [ ] API/worker/opencode ports unpublished; only Caddy binds host ports.
- [ ] Logs contain no child/family payloads, emails, addresses or AI prompts.

## 13. LibreOffice dependency

`soffice` renders `.ott` info sheets through py3o; Python wheels alone cannot
convert documents. The runtime installs `libreoffice-writer` plus
`fonts-liberation`/`fonts-dejavu-core` (metric-compatible substitutes keep page
layout stable). Symptoms of a broken runtime: `InfoSheetError`, empty PDFs, or
`soffice` not found in worker logs. Test after any base-image change:

```sh
docker compose --profile prod run --rm --entrypoint soffice worker --version
```

## 14. Known deviations / follow-ups

- `Caddyfile.dev` is an extra dev-only file: Caddy cannot switch from
  `file_server` to a Vite proxy by env var alone.
- The prod profile runs the API in `dev` auth mode until OIDC is implemented
  (see checklist), which also means it hands every request the admin auto
  identity. Treat `docker compose --profile prod` on a public host as
  blocked.
- Frontend builds are conditional at image-build time; a production image
  built before the SPA landed must be rebuilt.
