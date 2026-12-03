# Environments plan: one system, three lanes

Status: proposal. Nothing in this file is implemented yet.
Supersedes the compose, migration and upgrade chapters of
[`deployment.md`](deployment.md) once phases 1-5 land.

Goal: local, deployed-development and deployed-production run the **same
image, the same compose file, the same database engine, the same ingress
semantics and the same migration step**. An environment differs only in
variables, data and traffic routing. Promotion is `main` → `releases`.

---

## 1. What exists today

### 1.1 The three lanes

| | local dev | local prod | deployed (Dokploy) |
|---|---|---|---|
| command | `docker compose --profile dev up --build` | `docker compose --profile prod up -d --build` | Dokploy: `docker compose -p ccat-heuolz -f docker-compose.dokploy.yml up -d --build --remove-orphans` |
| ingress | `caddy-dev` :8443, `tls internal` | `caddy` :80/:443, ACME or internal | no sidecar; `dokploy-traefik` routes via container labels → `api:8650` |
| `/api` proxy target | `api-dev:8650` | `api:8650` | `ccat-heuolz-api-1:8650` |
| SPA served by | vite dev server (HMR) | Caddy `file_server` from host `./frontend/dist` | FastAPI `_mount_frontend` from `/app/frontend/dist` in the image |
| SPA built by | nothing | `npm run build` on the host | Dockerfile `frontend` stage |
| API process | uvicorn `--reload`, `./src` bind-mounted | uvicorn, image code | uvicorn, image code, 1 process |
| database | `postgres:17-alpine` service | `postgres:17-alpine` service | Dokploy Postgres **18** resource `ccat-postgres` |
| DB URL source | `CCAT_DATABASE_URL` in compose | same | `CCAT_DATABASE_URL` built from `CCAT_DB_*` |
| migrations | `db-upgrade` one-shot | same | same |
| config | `config/ccat_docker.json` → seeded into `ccat-config` volume | same | `../files/ccat_docker.json` staged per deploy |
| secrets | `.envrc` + `.envrc.private` | same | Dokploy env editor → `.env` |
| artifacts/logs | `ccat-artifacts`, `ccat-logs` volumes | same | same names, project-prefixed `ccat-heuolz_*` |
| LLM | `opencode` service, built from remote git | same | same |
| security headers | none at ingress; FastAPI sets them | Caddy sets them **and** FastAPI sets them | FastAPI only |
| deploy trigger | manual | manual | GitHub push → webhook → `autoDeploy` on `main` (8 deployments recorded) |
| downtime per deploy | n/a | n/a | ≈5 s (measured: container start 17:47:56.9Z, app ready 17:48:01.1Z) |

### 1.2 Measured facts (2026-12-01)

- VPS: 2 vCPU, 7.7 GiB RAM, 96 GB disk (25% used). Live stack uses
  ≈1.3 GiB (api 171 MiB, worker 152 MiB, opencode 122 MiB, postgres 53 MiB),
  Dokploy itself 663 MiB + 78 MiB.
- Prod image build on the host: ≈53 s (from the deployment log).
- `www.ccat2026.com` → same host; `dev.ccat2026.com` **already resolves** to
  it and returns 404 (Traefik has no router) — free to claim.
- Alembic: 17 revisions, single linear head `20261201_0016`.
- Dokploy build concurrency is already 1 (`buildsConcurrency: 1`), so a dev
  deploy queues behind a prod deploy rather than competing for the 2 vCPUs.
- Test suite: 1056 tests, collected in 3.3 s; vitest suite for the SPA.
- Dokploy: project `CCAT 2026` (`cjrno7jaBDLZse0y7pDlE`), **one** environment
  `production` (default), holding compose `ccat` (appName `ccat-heuolz`,
  branch `main`, `autoDeploy: true`) and Postgres `ccat-postgres`.
- Traefik config: swarm + docker + file providers; `exposedByDefault: false`;
  domains of compose apps are container **labels** (applied by Dokploy at
  deploy time, `com.docker.compose.service=<serviceName>`), and a
  hand-written file-provider config (`/etc/dokploy/traefik/dynamic/ccat.yml`)
  routes the same host — two routers, equal priority, same target.
- Postgres resource has **no backups configured** (`backups: []`).
- No CI: the 1056 tests, ruff and ty run only from the developer's
  pre-commit hook; there is no `.github/` directory.

### 1.3 Drift and gaps (each one is a reason for this plan)

| # | Drift | Where |
|---|---|---|
| D1 | Three different SPA serving paths, so the artifact that production serves is only exercised in one lane | `Caddyfile:25-29`, `api/__init__.py:252-296`, `docker-compose.yml:269-283` |
| D2 | Two compose files with duplicated service definitions (profiles vs no profiles, postgres service vs external resource, bind mounts vs `../files`, `./data` mount only locally) | `docker-compose.yml`, `docker-compose.dokploy.yml` |
| D3 | Postgres major mismatch (local 17, deployed 18) and a different data-dir path in pg18 images | `docker-compose.yml:310-317` |
| D4 | Two config truths on the VPS: the repo seed and `files/ccat_docker.json`; neither is versioned with the code | `docker-compose.dokploy.yml:50-53` |
| D5 | The deployed config carries a SQLite DSN (`storage.database_url`) that every deployment overrides via env; one code path already forgot the override and broke prod | `config/ccat_docker.json` `storage`, commit `ed59699` |
| D6 | Different security headers per ingress; `Referrer-Policy` is `no-referrer` in Caddy and `same-origin` in the app | `Caddyfile:38`, `api/__init__.py:243` |
| D7 | `auth_mode` is `otp` in both configs, and `dev` auth mode is documented as a pre-production gate — there is no dev-only lane | `config/ccat_docker.json:api`, `deployment.md` §12 |
| D8 | Inert env vars: `CCAT_SESSION_SECRET` (only a config field, never read) and the three `OIDC_*` variables are passed by both compose files but nothing reads them — the OIDC adapter raises `NotImplementedError` (`api/auth.py:114-136`) | `config.py:584`, `api/auth.py:114-136`, both compose files |
| D9 | No CI and no branch protection, so `main` can reach production untested | repo root |
| D10 | No database backups; the runbook still documents the retired SQLite `sqlite3.backup()` | `deployment.md` §6 |
| D11 | One environment only, tracking `main`: every merge to main is a production release | Dokploy state |
| D12 | No immutable image identity — `ccat:latest` is rebuilt on the host each deploy, and the documented rollback (`CCAT_IMAGE_TAG=previous`) has no tag to point at | `docker-compose.dokploy.yml:62-65` |
| D13 | `opencode` is built from a remote git context on every compose deploy, so a release can trigger a multi-minute external build | `docker-compose.dokploy.yml:124-133` |
| D14 | The SPA build is gitignored and only bind-mounted in the local prod profile; a fresh clone plus `docker compose --profile prod up` serves 404s | `frontend/.gitignore`, `.dockerignore` |
| D15 | SQLite-only surfaces (SQL console `PRAGMA`, workbook import/export requiring a file-backed URL) cannot run against the deployed Postgres | `api/routes/dbconsole.py:137-150`, `db/migration_io.py:195-205` |
| D16 | Two routers claim the same host with equal priority (Dokploy label router from the domain record + a hand-written file-provider `ccat.yml`): the winner is undefined, and a domain flip through `domain.update` cannot move labels without a redeploy | `/etc/dokploy/traefik/dynamic/ccat.yml`, Dokploy domain record |

---

## 2. Target architecture

### 2.1 The three lanes, after this plan

| | local | development (VPS) | production (VPS) |
|---|---|---|---|
| purpose | write code, fast loop | prove a `main` commit deploys cleanly | serve real users |
| branch | working tree | `main` | `releases` |
| trigger | `just run` | push to `main` → Dokploy webhook | `just release` (ff push + tag) → webhook deploys |
| compose file | `docker-compose.yml` + `docker-compose.local.yml` | `docker-compose.yml` | `docker-compose.yml` |
| ingress | Caddy `:8443` internal CA (override) | Traefik, `dev.ccat2026.com`, LE | Traefik, `www.ccat2026.com`, LE |
| SPA | vite HMR (override) | image, served by FastAPI | image, served by FastAPI |
| api services | `api` (reload + src bind) | `api` + `api-b` (api-b idles, unrouted) | `api` + `api-b`, both behind a health-gated router |
| database | `postgres:18` container | Dokploy Postgres 18 resource | Dokploy Postgres 18 resource |
| migrations | `db-upgrade` one-shot | `db-upgrade` one-shot | `db-upgrade` one-shot, then readiness gate |
| deploy downtime | n/a | a few seconds (acceptable) | none for HTTP once both colours exist |
| data | fixtures + local DB | own DB, synthetic or snapshot-seeded | real |

The three lanes share the image, the compose file, the config document, the
migration runner, the health endpoints and the header policy. What differs is
written down in one place (section 2.5).

### 2.2 Promotion flow

```
working tree ──push──> main ──auto-deploy──> development (dev.ccat2026.com)
                          │                        │  green? DB migrated? smoke ok?
                          │                        ▼
                          └──ff push + tag──> releases ──webhook──> production
                                                                            │
                                                   build → db-upgrade → recreate
                                                   colours sequentially → healthy
                                                   colour serves throughout
```

- `releases` is a **fast-forward mirror of `main`**, never a development
  branch. A release is `git push origin main:releases` plus a version tag
  (`v2026.12.1`). With no commit of its own, the prod image is byte-identical
  to the commit that passed development, and there are no merge conflicts to
  resolve later. Release branches are a legitimate tradeoff for non-CD teams
  ([trunkbaseddevelopment.com](https://trunkbaseddevelopment.com/branch-for-release/))
  and the branch gives one stable deploy pointer the platform can watch.
- Security and schema patches follow the same path: fix on `main`, let it
  pass development, then fast-forward `releases`. Never hotfix `releases`
  directly — that is where the mirror property dies.

### 2.3 One compose file

`docker-compose.yml` becomes the only application definition. Dokploy points
`composePath` at it; local work adds an override.

| file | used by | contents |
|---|---|---|
| `docker-compose.yml` | Dokploy (dev + prod), `just run` | every service, no profiles, no host ports, images referenced by tag (`pull_policy: never` where the service has no build section) |
| `docker-compose.local.yml` | `just run` only | ports, `./src` mount + `--reload`, `./output` mount, `postgres` service, Caddy `:8443`, vite `web` service |
| `docker-compose.dokploy.yml` | deleted | its content merges into the base; `../files` staging stays (Dokploy file mounts), made explicit in the runbook |

Concrete deltas to implement:

1. Move the Dokploy file's env/volume/network scaffolding into the base and
   delete `docker-compose.dokploy.yml`; add the local-only bits to the
   override. `composePath` in Dokploy becomes `docker-compose.yml`.
2. Remove `profiles:` entirely. A profile with no profile flag (`Dokploy` runs
   `up` bare) is exactly how the two files diverged in the first place.
3. Keep the `postgres` service **only** in the local override; deployed lanes
   use a Dokploy Postgres resource.
4. Pin `opencode` to a locally built image (`ccat-opencode:2.3.0`, built once
   with `just build-opencode`) and drop its remote `build:` context from the
   deploy path (D13).
5. Add `pull_policy: never` to services that consume a locally built tag
   without a build section (`worker`, `db-upgrade`) so a missing tag fails at
   deploy instead of pulling an unrelated `docker.io/library/ccat`.

Why not switch the compose app to Dokploy's Swarm mode (`composeType: stack`)
for its start-first health-gated updates: stack mode cannot build images, and
its bind-mount and `restart:` semantics differ (the staged `../files` mounts
are relative — unsupported in stacks). That migration is larger than the
blue-green switch in section 2.7 and buys nothing it does not already buy.

### 2.4 Database: one engine, one rule, one backup

- **Postgres 18 everywhere** (local container, both deployed resources). Local
  currently runs 17 (`docker-compose.yml:310`). Note that the pg18 image moved
  `PGDATA` to `/var/lib/postgresql/18/docker`, so the volume mount path must
  change with it or initdb writes outside the volume.
- **One database per environment, no sharing.** Development gets its own
  Dokploy Postgres resource (≈55 MiB) with its own credentials. A dev
  migration must never be able to touch production rows.
- **Expand/contract** (parallel change) is the migration rule: a release may
  only add columns/tables/indexes or backfill; dropping or renaming happens in
  a later release, after the old code is gone. This is what makes an image
  rollback safe without a database rollback
  ([Martin Fowler, ParallelChange](https://martinfowler.com/bliki/ParallelChange.html),
  and Fowler's own warning that blue-green databases need the schema change
  split from the app change).
- **Migrations run as a one-shot step before the new code serves traffic**
  (`db-upgrade`), never from the API or the worker, and never from a replica.
  `alembic upgrade head` is idempotent at head; `alembic stamp` is a
  break-glass tool, not a deploy step
  ([Alembic `stamp`](https://alembic.sqlalchemy.org/en/latest/api/commands.html#alembic.command.stamp)).
- **Alembic `downgrade()` must not be the rollback plan.** Many revisions do
  not implement it, and a downgrade destroys data the old code cannot restore.
- **Backups**: nightly `pg_dump -Fc` (logical, portable across majors —
  [PostgreSQL backup-dump](https://www.postgresql.org/docs/current/backup-dump.html))
  plus a copy of the `ccat-artifacts` and `ccat-config` volumes, stored off
  the host, encrypted, retained per policy. A dump is not a backup of the app:
  packets/PDFs live on the artifacts volume. Postgres major upgrades use
  dump/restore (or `pg_upgrade` with a verified backup taken first,
  [`pg_upgrade`](https://www.postgresql.org/docs/current/pgupgrade.html)).
  **Restore once, on purpose, before trusting the backup.**

### 2.5 Config and secrets

- **One config document**, `config/ccat_docker.json`, identical in both
  deployed lanes. Anything that differs between environments is an env var,
  per [twelve-factor III](https://12factor.net/config): config lives in the
  environment, not in a per-environment file.
- **Remove the DSN from the config file** (D5). `storage.database_url` stays
  absent in deployed configs and `CCAT_DATABASE_URL` is required there; the
  local config keeps a SQLite/Postgres default for unit tests. This kills the
  class of bug that already produced a production 500 (`ed59699`).
- **Same variable names in both Dokploy environments**, different values, held
  in Dokploy's env editor (never in the repo). Provider keys can be
  environment-level shared variables; DB credentials are per-resource.
- **Delete the inert variables** (`CCAT_SESSION_SECRET`, `OIDC_*` are never
  read; `TWILIO_API_SCI` is a typo of `TWILIO_ACCOUNT_SID`). Every variable in
  the compose file must be read by something, or it is a lie in the runbook.
- `auth_mode: otp` in both deployed lanes. `auth_mode: dev` (auto-login) stays
  a local-only override and must never be reachable from a public host
  (`deployment.md` §12 already says this).

### 2.6 Ingress, SPA and headers

- **The app owns its headers.** FastAPI already sets nosniff, frame options,
  referrer policy and HSTS (`api/__init__.py:225-249`); Caddy must stop
  setting a conflicting copy (`Caddyfile:31-40`) — keep only TLS and proxying
  there. One policy, one place.
- **The SPA has one production serving path**: FastAPI from the image
  (`_mount_frontend`). Local HMR is the only exception, because a dev server
  is the point of local. Delete the local `prod` profile; `just run img` boots
  the real image against the local Postgres and curls `/readyz` — that is the
  smoke test that proves the artifact.
- **History mode needs the fallback** ([Vue Router history mode](https://router.vuejs.org/guide/essentials/history-mode));
  FastAPI already implements it. Add the cache policy the SPA needs:
  `index.html` `Cache-Control: no-cache`, hashed `/assets/*`
  `public, max-age=31536000, immutable`
  ([web.dev HTTP cache](https://web.dev/articles/http-cache),
  [Vite build](https://vite.dev/guide/build.html) warns that a new deploy
  removes old chunks, so the HTML must not be cached).
- Same-origin everywhere: relative `/api/v1` calls, `SameSite=Strict` cookie,
  CSRF header. No CORS configuration exists in any lane, and none is needed.
- The dev environment is reachable at `dev.ccat2026.com` but holds real
  people's data: protect it (phase 3, step 8). Options are a Traefik
  IP-allowlist middleware, or tailnet-only reachability.

### 2.7 Blue-green on a single host

Dokploy's zero-downtime and auto-rollback features are Swarm features of its
*application* service type; a compose service is deployed with
`docker compose up -d --build --remove-orphans`, which stops a container
before starting its replacement. That is the ≈5 s gap measured today. Dokploy
adds no `--wait` and no health gating to a compose deploy — gating lives in
the compose file and in the proxy.

The compose app is the right unit anyway (four services, one database
migration step), so blue-green is two identical API services plus a
health-gated load balancer, not a Swarm migration:

```yaml
api:     { build: {context: ., target: runtime}, image: ccat:${CCAT_IMAGE_TAG:-prod} }
api-b:   { build: {context: ., target: runtime}, image: ccat:${CCAT_IMAGE_TAG:-prod} }
worker:  { image: ccat:${CCAT_IMAGE_TAG:-prod} }   # single instance
db-upgrade: { image: ccat:${CCAT_IMAGE_TAG:-prod} }
```

Both colours mount the same artifacts/config volumes and talk to the same
database. Traefik routes the host to **both** and health-checks them:

```yaml
services:
  ccat-svc:
    loadBalancer:
      passHostHeader: true
      healthCheck: {path: /api/v1/readyz, interval: 2s, timeout: 1s}
      servers:
        - url: http://ccat-heuolz-api-1:8650
        - url: http://ccat-heuolz-api-b-1:8650
```

(Traefik's load-balancer health check removes a server from rotation while it
fails `/readyz`; `depends_on: service_healthy` in compose only gates start
order — the two are not the same mechanism, and the proxy needs the first.)

Why this works with `up -d --build`: Compose recreates only services whose
configuration or resolved image changed, and it recreates them one at a time.
So on a release, `db-upgrade` runs first, then the colours are stopped and
started sequentially — at any instant at least one colour is up and passing
`/readyz`, and Traefik only routes there. Verified on the target host with a
throwaway project:

```
bump only TAG_B  →  api-a: Container Running   (same container ID)
                    api-b: Recreated           (new container ID)
```

Sequential recreation is Compose's normal behaviour; the second colour exists
because of it. Traffic never flips, no state is kept, no script decides
which colour is live.

Release sequence (everything idempotent):

1. `git push origin main:releases` (fast-forward by construction) and
   `git tag v<version>` on `main`.
2. The webhook fires Dokploy's `up -d --build` on the `releases` checkout.
3. `db-upgrade` applies the expand-only migration; the running colour keeps
   serving old code against the new schema.
4. Colours recreate one at a time; Traefik routes to the healthy one.
5. `worker` recreates with a 150 s grace; jobs are leased and recovered by
   `_recover_leases`, not lost.
6. Verify `/readyz` and one SPA route (§4).

Rollback: `git push origin <previous-tag>:releases` (or redeploy the previous
commit) — the previous version is rebuilt and rolled out the same way. Data
written by the new code is the real constraint, which is why migrations are
expand-only.

What blue-green does **not** cover, stated plainly:

- The worker: single instance by design (the queue has no `SKIP LOCKED`
  claim), so it restarts once per release and drains for up to 150 s.
- Migrations: a one-shot step, not switchable. Expand/contract is the
  mitigation.
- Cost: 2 × 170 MiB for the API colours, and `up -d --build` builds the image
  twice (the second build is cache-warm).
- The opencode service is shared by both colours and restarts only when its
  pinned image changes.
- A colour that fails `/readyz` on boot leaves the healthy colour serving
  forever — deploy failures must still be watched (`composeStatus`,
  deployment notifications), not discovered by users.

The alternative, if two colours in one compose project ever feel too clever:
a single `api` service and accept the ~5 s 502 window per release. That is
today's behaviour and remains the fallback (decision D-1 in §5). A scripted
traffic flip (`POST /api/domain.update {serviceName}` + `compose.redeploy`)
is also possible and gives instant rollback to a *running* old container, but
it costs a release script, server-side state and a second routing mechanism.

### 2.8 Standards this follows

| Decision | Reference | Claim used |
|---|---|---|
| Named environments, one deploy target each | [GitLab environments](https://docs.gitlab.com/ci/environments/) | an environment is a named deployment target with its own deploy history and rollback |
| Release branch for production | [trunkbaseddevelopment.com](https://trunkbaseddevelopment.com/branch-for-release/) | a release branch is a stable pointer cut just-in-time; bug fixes go trunk-first, never branch-first |
| Config in env vars, not files per env | [12factor.net/config](https://12factor.net/config) | config is everything that varies between deploys; named per-environment config sets are an anti-pattern |
| Immutable artifacts | [Docker image digests](https://docs.docker.com/reference/cli/docker/image/pull/), [build best practices](https://docs.docker.com/build/building/best-practices/) | tags are mutable; pinning by digest is what makes a deploy reproducible |
| Expand/contract schema change | [Martin Fowler, ParallelChange](https://martinfowler.com/bliki/ParallelChange.html) | split a breaking change into expand → migrate → contract, so both versions work during the switch |
| Blue-green switch + fast rollback | [Martin Fowler, BlueGreenDeployment](https://martinfowler.com/bliki/BlueGreenDeployment.html) | two identical environments, switch the router; separate schema deployment from app upgrade |
| Canary (not used here) | [Google SRE workbook](https://sre.google/workbook/canarying-releases/) | canarying needs per-version metrics and a traffic split; not worth it on one host with no traffic data |
| Health-gated routing | [Traefik load balancing](https://doc.traefik.io/traefik/reference/routing-configuration/http/load-balancing/service/), [compose depends_on](https://docs.docker.com/reference/compose-file/workload-spec/) | health checks remove unhealthy servers from rotation; `service_healthy` gates start order, not request routing |
| Logical vs physical backups | [PostgreSQL backup-dump](https://www.postgresql.org/docs/current/backup-dump.html), [continuous archiving](https://www.postgresql.org/docs/current/continuous-archiving.html) | dumps are portable and version-independent; PITR needs WAL archiving |
| Major version upgrade path | [PostgreSQL upgrading](https://www.postgresql.org/docs/current/upgrading.html), [`pg_upgrade`](https://www.postgresql.org/docs/current/pgupgrade.html) | dump/restore or `pg_upgrade`; `--link` leaves no rollback point |
| Alembic in a deploy step | [Alembic `stamp`](https://alembic.sqlalchemy.org/en/latest/api/commands.html#alembic.command.stamp) | `upgrade head` is idempotent; `stamp` only baselines, it does not migrate |
| SPA history fallback + cache | [Vue Router history mode](https://router.vuejs.org/guide/essentials/history-mode), [web.dev HTTP cache](https://web.dev/articles/http-cache), [Vite build](https://vite.dev/guide/build.html) | serve `index.html` for unknown paths; immutable caching for hashed assets only, never the HTML |

---

## 3. Implementation plan

Conventions used below: `VPS = 100.100.126.35` (tailscale `hostinger-ccat`,
public 179.66.158.201), `BASE = http://100.100.126.35:3000/api`,
`K = DOKPLOY_CCAT_API_KEY` (already in `.envrc.private`), Dokploy v0.31.4.
API contracts were taken from the running server's OpenAPI document plus its
deploy logs; every mutating step is followed by a verification command.

### Phase 0 — safety net and cleanup (no behaviour change)

| # | Step | Command / evidence |
|---|---|---|
| 0.1 | Backup the production database and volumes before anything else | `pg_dump` from the postgres container into `backups/`, plus `docker run --rm -v ccat-heuolz_ccat-artifacts:/a -v ccat-heuolz_ccat-config:/c alpine tar czf - /a /c > backups/artifacts-$(date +%F).tar.gz` |
| 0.2 | Configure real backups (D10): S3-compatible destination + nightly logical dump | `POST /destination.create` then `POST /backup.create {postgresId, databaseType:"postgres", schedule:"0 3 * * *", prefix:"ccat-prod", destinationId, keepLatestCount:14}`; verify with `POST /backup.manualBackupPostgres` and `GET /backup.listBackupFilesByBackupId` |
| 0.3 | Schedule the artifacts/config volume backups the same way (native feature, no hand script) | `POST /volumeBackups.create {name:"ccat-artifacts", volumeName:"ccat-heuolz_ccat-artifacts", prefix:"ccat-prod-artifacts", cronExpression:"0 4 * * *", destinationId, composeId, serviceName:"worker"}` and again for `ccat-config`; verify with `POST /volumeBackups.runManually` and `GET /volumeBackups.list` |

> After the settings-in-database cutover (`docs/settings-db-plan.md`) the
> nightly Postgres backup (0.2) also carries all application settings
> (`settings` table); the `ccat-config` volume backup demotes to a seed-file
> backup and can be dropped once a first restore drill proves the DB backup
> alone restores a working system.
| 0.4 | Fix the duplicate router (two providers currently route `Host(www.ccat2026.com)` with equal priority — undefined winner) | Deferred to phase 4, which decides the survivor: the hand-written file-provider config stays (it becomes the health-gated router), the Dokploy domain record is removed. Do not change routing twice. |
| 0.5 | Record the exact current state (env vars, domain record, container list, alembic head) | `GET /api/compose.one`, `GET /api/domain.byComposeId`, `docker inspect`, `docker compose exec api ccat db-upgrade --check`-style probe; store under `backups/state-<date>/` |
| 0.6 | Confirm the GitHub webhook for the prod app exists and works (autoDeploy has been firing on `main`) | GitHub repo → Settings → Webhooks; the URL is `http://<dokploy>/api/deploy/compose/<refreshToken>` with `refreshToken` from `GET /api/compose.one` |

Nothing here changes how the app serves traffic, except 0.4, which removes a
latent routing conflict.

### Phase 1 — repo consolidation (safe to land on `main`)

Each item is a small, independently verifiable commit; the current prod
environment tracks `main`, so every push deploys and must be green.

1. **Config, not files (D5, D8).**
   - `config.py` refuses to start a containerized process without a DSN:
     `_apply_env_overrides` raises `ConfigError` when
     `CCAT_DATABASE_URL` is unset and `CCAT_CONFIG` is set (the image and
     compose always set it), so the SQLite default can never silently
     serve a deployment. Remove the SQLite DSN from
     `config/ccat_docker.json`.
   - Delete the never-read `CCAT_SESSION_SECRET` and `OIDC_*` entries from
     both compose files and the config (`session_secret_env` is a field
     nobody reads; the OIDC adapter raises until it is implemented). The
     Twilio variables are correctly wired (`TWILIO_API_SCI` +
     `TWILIO_API_CLIENT_SECRET` are what the engine reads) and stay. Every
     variable in the env contract must be read by code, or removed.
2. **One header policy (D6).** Delete Caddy's `header` block
   (`Caddyfile:31-40`); FastAPI owns the headers everywhere. Add the SPA cache
   policy in `_mount_frontend`: `index.html` → `no-cache`, `/assets/*` →
   `public, max-age=31536000, immutable`.
3. **One compose file (D2, D3, D13).**
   - `docker-compose.yml` = the deployed shape: `api`, `api-b`, `worker`,
     `db-upgrade`, `opencode` (pinned image, no remote build), external
     `dokploy-network`, no profiles, no host ports,
     `CCAT_DATABASE_URL: ${CCAT_DATABASE_URL:?required}`.
   - `docker-compose.local.yml` = local-only: `postgres:18` service
     (`ccat-pg-data` → `/var/lib/postgresql/18/docker`), source bind mounts +
     `--reload`, `./output` mount, `caddy-dev` (`Caddyfile.dev`), `web` (vite),
     port publishing, `networks: {dokploy-network: {external: false,
     name: ccat-local}}`.
   - Delete `docker-compose.dokploy.yml`; `just run dev` becomes
     `docker compose -f docker-compose.yml -f docker-compose.local.yml up
     --build`.
   - `api` and `api-b` are byte-identical except the service key; both carry
     the image build (`build: {context: ., target: runtime}`, `image:
     ccat:${CCAT_IMAGE_TAG:-prod}`, with `CCAT_IMAGE_TAG=prod` in the Dokploy
     env editor). `api` is the service the dev environment's domain targets,
     so no domain churn later; in the dev environment `api-b` idles unrouted.
    - The base file passes `CCAT_DATABASE_URL` through to the containers
      (`${CCAT_DATABASE_URL:-}`) instead of assembling a DSN from
      `CCAT_DB_*`; `config.py` refuses to start a containerized process
      (the image sets `CCAT_CONFIG`) without one. Add the
      `CCAT_DATABASE_URL` line to each deployed env editor (UI or
      `compose.update env`) before the first deploy of the consolidated
      file.
    - Services that consume a locally built tag without a build section
      (`worker`, `db-upgrade`) get `pull_policy: never` so a missing tag
      fails the deploy instead of reaching `docker.io/library/ccat`.
   - **Seed paths are env-driven, not per-file.** The config/OAuth/Gmail
     mounts become `${CCAT_SEED_DIR:-./config}/ccat_docker.json:/app/config-seed/...`
     (Dokploy sets `CCAT_SEED_DIR=../files` in its env editor; local lanes use
     the repo paths). `./data:/app/data` and `./output:/app/output` live only
     in the local override, and the local override adds the `postgres` service
     plus `db-upgrade.depends_on.postgres: service_healthy` (depends_on maps
     merge across files; deployed lanes have no postgres service to wait for).
   - **Ordering rule for the switch-over**: the current prod app still points
     `composePath` at `docker-compose.dokploy.yml`. Change it to
     `docker-compose.yml` with `POST /api/compose.update {composeId,
     composePath:"docker-compose.yml"}` (a DB-only change, no redeploy),
     immediately followed by the commit that lands the new base file and
     deletes the old one. Doing it the other way round makes the next
     prod deploy reference a file that no longer exists.
4. **`just build-opencode`**: build the opencode image once on the host, tag
   `ccat-opencode:2.3.0`, drop the remote `build:` context from compose.
5. **Kill the local `prod` profile** (D1, D14) and add `just run img`: boots
   the runtime image against the local Postgres and curls `/readyz` — the
   artifact smoke test that replaces "npm build + caddy" locally.
6. **CI (D9).** `.github/workflows/ci.yml`: ruff + `ty check` + `uv run
   pytest -n auto` + frontend `npm ci && npm run build && npx vitest run` +
   OpenAPI drift check (`scripts/export_openapi.py` → `git diff --exit-code
   frontend/openapi.json`). Branch protection on `main`: require this check.

Verification for the phase: `pre-commit run --all-files` locally, CI green,
`just run img` passes `/readyz`, and a push to `main` deploys to the current
prod environment with `/readyz` 200 (it is still the only environment).

### Phase 2 — `releases` branch and the production pointer

1. Create the branch from current `main` (fast-forward mirror):
   `git push origin main:releases`.
2. Flip the prod compose app to it:
   `POST /api/compose.update {composeId, customGitBranch:"releases"}` — the
   partial update leaves everything else untouched. Keep `autoDeploy: true`.
3. GitHub: add a second repo webhook pointing at the same Dokploy host but
   the prod app's `/api/deploy/compose/<refreshToken>` URL, push events.
   The old webhook (main) now answers 301 "Branch Not Match" and is inert —
   delete it.
4. Branch protection: `releases` may only receive fast-forward pushes
   (`git push origin main:releases` is fast-forward by construction); nobody
   commits to it directly. Protect `main` on the CI check.
5. Verify: push a trivial commit to `main` → **no** prod deploy; push
   `main:releases` → prod deploy fires, `deployment.allByCompose` shows a new
   `done` entry with the release commit as title.

From here, "deploy to main to test on the VPS" is not yet true (no dev
environment yet), but production is now release-gated.

### Phase 3 — the development environment (D7, D11)

Order matters: create the environment, its database, the compose app, then
the domain, then seed files, then deploy once and verify.

1. `POST /api/environment.create {name:"development", projectId:"cjrno7jaBDLZse0y7pDlE", description:"deploys main"}` → capture `environmentId`.
2. `POST /api/postgres.create {name:"ccat-dev-postgres", environmentId, databaseName:"ccat", databaseUser:"ccat", databasePassword:"<generated>", dockerImage:"postgres:18"}` → capture `postgresId` and `appName` (that appName **is** the internal hostname; no suffix needed). Then `POST /api/postgres.deploy {postgresId}`.
3. `POST /api/compose.create {name:"ccat-dev", environmentId, sourceType:"git", composeType:"docker-compose"}` → capture `composeId` and the **suffixed** `appName` (e.g. `ccat-dev-xq7m2k`) — the appName is randomised and immutable.
4. `POST /api/compose.update {composeId, sourceType:"git", customGitUrl:"https://github.com/topher097/CCAT.git", customGitBranch:"main", composePath:"docker-compose.yml", autoDeploy:true, triggerType:"push", createEnvFile:true, watchPaths:["src/**","alembic/**","frontend/**","config/**","docker-compose.yml","Dockerfile"], env:"<the dev env block>"}`.
   - The env block is prod's env block with `CCAT_DB_HOST` / `CCAT_DB_PASSWORD`
     pointing at the dev Postgres appName/password. Copy prod's editor content
     from the VPS (`/etc/dokploy/compose/ccat-heuolz/code/.env`), replace the
     DB lines, keep every value single-line (Dokploy re-emits values unquoted;
     a multi-line value corrupts the file).
   - `watchPaths` only affects webhook deploys and needs a provider that sends
     commit file lists (GitHub does); without it every docs commit rebuilds.
5. Stage the per-app files (config seed, OAuth client, Gmail token, opencode
   auth) over SSH: `ssh root@100.100.126.35 'cp -r /etc/dokploy/compose/ccat-heuolz/files/. /etc/dokploy/compose/<dev-appName>/files/'`. These are
   credentials — tailscale SSH only, never commit them.
6. `POST /api/compose.deploy {composeId, title:"initial dev deploy"}` (fresh
   clone of `main`, writes `.env`, `up -d --build`). Poll
   `GET /api/compose.one?composeId=` until `composeStatus:"done"`.
7. `POST /api/domain.create {host:"dev.ccat2026.com", composeId, serviceName:"api", port:8650, https:true, certificateType:"letsencrypt", domainType:"compose", path:"/", internalPath:"/", stripPath:false, enabled:true}` — **then `POST /api/compose.redeploy {composeId}`**: compose domains are container labels and nothing routes until the next redeploy.
8. Protect it (real people's data): write an IP allowlist into the Traefik
   middlewares file and attach it to the domain.
   `POST /api/settings.updateMiddlewareTraefikConfig` with the **full**
   middlewares YAML (it is a full-file replace — always re-include
   `redirect-to-https`):

   ```yaml
   http:
     middlewares:
       redirect-to-https:
         redirectScheme:
           scheme: https
           permanent: true
       dev-allowlist:
         ipAllowList:
           sourceRange:
             - 100.64.0.0/10        # tailnet range; add your home IP
   ```

   then `POST /api/domain.update {domainId, host:"dev.ccat2026.com", middlewares:["dev-allowlist@file"]}` and one more `compose.redeploy`. There is no
   compose-capable basic-auth or forward-auth route in this Dokploy version
   (`security.create` is application-only); the allowlist middleware is the
   supported path. OTP login stays the second gate.
9. Seed the dev database (decision D-3 in §5): either synthetic data, or
   `pg_dump` of prod restored into dev — flagged because it copies minors'
   data to a second host.
10. Verify: `curl -fsS https://dev.ccat2026.com/api/v1/readyz` from the
    tailnet; a push to `main` auto-deploys; a push to `releases` does not.

### Phase 4 — blue-green in production

The compose change from phase 1 (identical `api` + `api-b` services) is
already on `main` and deployed in development. Promote it in three moves so
that routing never depends on a container that does not exist yet:

1. **Routing first.** Replace `/etc/dokploy/traefik/dynamic/ccat.yml` with the
   health-gated router listing **both** colours (api-b is still down at this
   point — Traefik's health check marks it down and keeps routing to `api`):

   ```yaml
   http:
     routers:
       ccat-web:
         rule: Host(`www.ccat2026.com`)
         service: ccat-svc
         entryPoints: [web]
         middlewares: [redirect-to-https]
       ccat-websecure:
         rule: Host(`www.ccat2026.com`)
         service: ccat-svc
         entryPoints: [websecure]
         tls: {certResolver: letsencrypt}
     services:
       ccat-svc:
         loadBalancer:
           passHostHeader: true
           healthCheck: {path: /api/v1/readyz, interval: 2s, timeout: 1s}
           servers:
             - url: http://ccat-heuolz-api-1:8650
             - url: http://ccat-heuolz-api-b-1:8650
   ```

   Traefik removes a server from rotation while it fails `/readyz`
   ([load-balancer health checks](https://doc.traefik.io/traefik/reference/routing-configuration/http/load-balancing/service/)),
   so during a recreate the healthy colour keeps serving. Certificates keep
   the existing `letsencrypt` resolver and its stored cert. Verify
   `https://www.ccat2026.com/api/v1/readyz` still answers.
2. **Remove the competing router.** `POST /api/domain.delete {domainId}` for
   the prod domain, so the label router and the file router stop fighting
   over `Host(www.ccat2026.com)`. Keep `redirect-to-https` in
   `middlewares.yml` (referenced as `redirect-to-https@file`). Verify again.
3. **Second colour.** `git push origin main:releases` → Dokploy deploys the
   two-colour compose. This one deploy has a single ~5 s window (both colours
   change at once, so nothing warm covers the recreate of the first); every
   later release is covered because one colour is always up and healthy.
   Run it at a quiet hour.
4. **Drills** (deploy drill and rollback drill, §4 is the checklist) before
   treating the switch as done. Record both in `docs/deployment.md`. The same
   drill runs first in development, where the window costs nothing.

Result: a push to `releases` is a zero-downtime production deploy with no
script, no traffic flip and no server-side state. Rollback is a redeploy of
the previous commit; the schema rule (expand/contract) is what makes that
safe. The release action itself (version tag) stays a human step — see
`just release` in phase 5.

### Phase 5 — release mechanics

1. `just release <version>` (new recipe, ~40 lines of bash):
   - refuse when the tree is dirty or the branch is not `main`;
   - `git tag -a v<version> -m "release <version>"` on `main`
     (`bump-my-version` is already in devbox and can own the version bump);
   - `git push origin main:releases` (fast-forward by construction), then
     `git push origin v<version>`;
   - poll `GET /api/deployment.allByCompose?composeId=<prod>` until the new
     entry is `done` (or `error`, which aborts with the log path); the
     recipe reads `DOKPLOY_URL`, `DOKPLOY_CCAT_API_KEY` and
     `DOKPLOY_PROD_COMPOSE_ID` from `.envrc.private`;
   - verify `https://www.ccat2026.com/api/v1/readyz` and one SPA route, print
     the container states for both colours.
2. Update `docs/deployment.md`: replace the SQLite-era upgrade/rollback and
   backup chapters with this flow, and delete the sections this plan
   supersedes. Keep the opencode and Gmail consent chapters (still true).
3. Add the drill to the runbook: a scheduled `just release` once per week in
   the first month, so the path is exercised before it is needed.

### Phase 6 — hardening, after the flow is stable

| Item | Why | How |
|---|---|---|
| Immutable images from CI | tags are mutable; digest-pinned deploys are reproducible | GitHub Actions builds `ghcr.io/topher097/ccat:<sha>` on `releases`, pushes; Dokploy gets a registry (`POST /registry.create`) and `pullImages: true`; compose `image:` gains the registry prefix |
| No builds on the VPS | 2 vCPU; a build steals CPU from prod | same as above (the build moves to CI) |
| Worker claim correctness | `SKIP LOCKED` absent; a second worker would double-claim | Postgres `SELECT … FOR UPDATE SKIP LOCKED` in `jobs/worker.py:216-265`, then `replicas` may scale |
| Retire SQLite-only surfaces (D15) | the SQL console and workbook import/export cannot run on Postgres | port to Postgres or hide behind a `sqlite only` feature flag |
| Monitoring | queue age, disk, `database is locked`-equivalent lock waits | Dokploy notifications (`POST /notification.*`) on deploy failure + `volumeBackups`/`schedule` jobs that check disk and `/readyz` |
| Secrets hygiene (D8) | inert vars are a lie in the runbook | done in phase 1; rotate provider keys on staff changes |
| Dev data policy (D-3) | dev holds real people's data | tailnet allowlist + OTP (phase 3); prefer synthetic seed; rotate/reset dev DB monthly |

---

## 4. Verification matrix

| Claim | Check | Expected |
|---|---|---|
| One compose file drives all three lanes | `docker compose -f docker-compose.yml config` renders without `dokploy-network` present (local override active) | no error |
| Deployed dev tracks `main` | `GET /api/compose.one?composeId=<dev>` | `customGitBranch: main`, `autoDeploy: true` |
| Prod tracks `releases` | same for prod | `customGitBranch: releases` |
| Push to `main` does not deploy prod | push a docs commit; `deployment.allByCompose` | no new prod entry |
| Push to `releases` deploys prod | `git push origin main:releases` | new `done` entry, commit message matches |
| Blue-green holds under deploy | watch `docker stats`/`docker ps` during a release and `curl -w '%{time_total}' https://www.ccat2026.com/api/v1/readyz` in a loop | no non-200 response |
| Readiness gates traffic | `docker exec ccat-heuolz-api-1 curl -fsS localhost:8650/api/v1/readyz` | 200 with all three checks true |
| Migration at head after deploy | `/readyz` `migration_head` | true |
| Rollback works | flip `releases` back (redeploy previous tag) and re-drill | site serves previous version |
| Backups exist and restore | `backup.listBackupFilesByBackupId` + restore into a scratch Postgres | `readyz` true on the scratch stack |
| Dev is not public | `curl` from a non-tailnet IP | 403 from Traefik allowlist |
| CI gates `main` | open a PR with a failing test | merge blocked |
| Frontend types match the API | CI drift check | no diff |

---

## 5. Decisions needed (recommended defaults marked ★)

| # | Decision | Options |
|---|---|---|
| D-1 | Blue-green mechanism | ★ Traefik health-gated dual colour (no script, zero downtime, +170 MiB) · scripted `domain.update` flip (instant rollback, more moving parts) · accept the ~5 s recreate window (no change) |
| D-2 | Prod deploy trigger | ★ autoDeploy on push to `releases` · `autoDeploy: false` + `just release` triggers the deploy |
| D-3 | Dev database contents | ★ synthetic seed · `pg_dump` snapshot of prod (PII on a second host) |
| D-4 | Dev network exposure | ★ tailnet allowlist middleware · public with OTP only · both |
| D-5 | Image source now or later | ★ build on the VPS now, GHCR + digest pinning in phase 6 · move to CI immediately |
| D-6 | Keep appName `ccat-heuolz` | ★ keep (volumes keep their names; a rename orphans data) · rename to `ccat-prod` with a volume migration |
| D-7 | Versioning | ★ git tag only (`v2026.12.1`) · `bump-my-version` writing a version constant into the image |

---

## 6. Risks and accepted tradeoffs

- **Traefik health-check window.** A colour that stops is removed from
  rotation within the check interval; with `interval: 2s` a 502 burst of
  <2 s is possible per colour switch. The one-time cutover deploy (phase 4,
  step 3) has a single ~5 s window because nothing warm covers the first
  recreate; every later release is covered. Verify with the drill; if real
  users notice, lengthen `interval` and keep both colours healthy rather
  than tuning further.
- **Compose recreates sequentially, not atomically.** It stops and starts one
  service at a time; that is the property the second colour exists to cover.
  Do not add a third colour or `--parallel`.
- **`releases` has no CI of its own** — it is a fast-forward of a CI-green
  `main`, so its content is already tested. A direct push to `releases` would
  bypass that; branch protection plus the runbook rule is the guard.
- **The opencode image is a pinned local tag**; a bump requires
  `just build-opencode` on the host. Acceptable at 2 vCPU; revisit with the
  GHCR move.
- **Dev shares nothing with prod by design** (separate Postgres, volumes,
  config copy, opencode). The cost is ≈670 MiB and a duplicated credential
  set on the same host; the benefit is that no dev action can touch prod.
- **Alembic has no downgrade contract.** Rollback of a schema change is not a
  plan; expand/contract is. Enforce it in review, not in code.
- **`up -d --build` builds twice** (once per colour) on 2 vCPU; the second
  build is cache-warm (seconds). If build time ever matters, it disappears
  with the GHCR move.
- **Postgres 18 vs 17 (D3).** The pg18 image uses `/var/lib/postgresql/18/docker`
  for `PGDATA`; the local override must mount that path or initdb writes
  outside the volume. The existing deployed volume is already 18-shaped.

---

## 7. Open questions carried from the catalogue

- `config/ccat_docker.json` ships `dispatch.enabled: true`. Email sending is
  live in both lanes; confirm the dev environment is meant to send real mail
  (probably not — consider a dev-only `dispatch.enabled` override or a test
  sender).
- The Dokploy file mounts read-only seeds from `../files` (bind mounts
  outside `../files` are wiped per deploy); phase 1 keeps that constraint by
  making the seed directory an env var instead of a second compose file.
- Phase 0 assumes a webhook already fires prod deploys (8 deployments with
  commit-message titles). If it turns out those were manual, phase 2's
  webhook step is the only automation to add — verify before relying on it.

---

## 8. Decision record: where the development environment lives (2026-12-01)

> **Executed 2026-12-02.** Environment `development` created; dev Postgres
> resource, compose app (`ccat-dev`, branch `main`, watch-paths) and domain
> `dev.ccat2026.com` live behind an IP allowlist (`just dev-allow <ip>`);
> dev image tags as `ccat:dev`; dev seeds config from the repo file and runs
> with `CCAT_DISPATCH_ENABLED=false`; GitHub webhooks created for both
> apps (ping 200). The dev database starts empty-but-migrated; restoring a
> prod dump remains opt-in and must sanitize the job queue first.

Three architectures were considered for the dev lane (the one that tracks
`main` and rehearses releases):

| Option | Shape | Verdict |
|---|---|---|
| B | second compose service (`ccat-dev`) inside the `production` environment, **sharing the production Postgres** | rejected — failure modes below are concrete and already documented in this repo |
| A' | second Dokploy **environment** (`development`) in project `CCAT 2026`: own Postgres resource, own compose app on `main`, own domain | chosen — this is phase 3 as written |
| A | second Dokploy **project** ("dev") with the same content | same machinery as A' with extra UI sprawl and no added isolation boundary on one host and one Traefik; rejected as strictly worse |

Dokploy models project → environments → services; an environment carries its
own env-var store, its own database resources and its own domains, which is
exactly the axis this split needs
([GitLab environments](https://docs.gitlab.com/ci/environments/) models the
same thing).

### Why a shared production database is disqualifying

All seven failure modes below are documented behavior of this codebase, not
theory.

1. **Revision skew stops prod cold.** Dev tracks `main`, prod tracks
   `releases`; they hold different builds. A dev deploy migrates the shared
   DB to a revision prod's build does not contain, and prod's next
   `db-upgrade` raises `MigrationStateError` ("the build and the database
   are out of step") — `api`/`worker` then refuse to start
   (`db/engine.py:165-173`, runbook §10 documents a real occurrence).
2. **Unreviewed migrations hit production data.** With `autoDeploy` on
   `main`, every push runs `alembic upgrade head` against children's real
   rows before any human makes a release decision — the exact gate
   `main` → `releases` exists to create.
3. **Two workers, one queue.** The job claim is a CAS update with no
   `SKIP LOCKED` and a documented one-worker rule (runbook §11); a dev
   worker double-claims prod jobs — double emails, double artifacts.
4. **Job exclusivity collides.** One active pipeline-class job per season is
   enforced at enqueue: a dev screening run makes prod's a 409.
5. **Real side effects.** The live config ships `dispatch.enabled: true`; a
   dev worker sends real sponsor email, and a dev API writes real
   user/role/config rows.
6. **PII blast radius.** A second public-ish endpoint over minors' real
   data: one auth/RBAC regression on `main` exposes it. With a separate DB
   the dev copy can be sanitized.
7. **It makes the expand/contract window permanent.** Two app versions
   against one schema is the transitional state parallel change exists to
   keep *brief*
   ([Fowler](https://martinfowler.com/bliki/ParallelChange.html));
   GitLab's migration guide describes the same failure shape — stale
   schema assumptions in processes running older code
   ([avoiding downtime in migrations](https://docs.gitlab.com/development/database/avoiding_downtime_in_migrations/)).

### Blue-green and the database

Blue-green switches the **app tier**; the data tier is what it cannot switch.
Inside one environment the colours share that environment's database safely
because they run the same version against expand-only migrations, and there
is exactly one writer (the worker). Across environments the versions always
differ, so the databases must differ too
([Fowler, BlueGreenDeployment](https://martinfowler.com/bliki/BlueGreenDeployment.html):
"databases can often be a challenge… separate the deployment of schema
changes from application upgrades").

### Parity is similarity, not sharing

Twelve-factor factor X prescribes dev/prod parity as **the same type and
version of every backing service**
([12factor.net/dev-prod-parity](https://12factor.net/dev-prod-parity)) —
the same image, the same compose file, the same Postgres 18, the same
migration runner. It never prescribes the same *instance*: sharing one
database is not parity, it is the production database with two audiences.
What dev additionally needs — realistic data — is served by restoring a
`pg_dump` of prod into dev's own Postgres (a refreshable seed, never shared
access), with the PII caveat that non-production environments should carry
synthetic or masked data unless they are gated as tightly as production
([Microsoft Security](https://www.microsoft.com/en-us/security/blog/2018/07/11/p-np-cloud-data-protection-in-vulnerable-non-production-environments/)):
the plan's decision D-3 therefore prefers a synthetic seed, with a dump
refresh as the opt-in.

### Capacity (measured 2026-12-01, after v1.0.0)

2 vCPU, **5.5 GiB RAM available**, 79 GB disk free. A dev stack is
≈0.6 GiB (api + api-b ≈ 350 MiB, worker ≈ 160 MiB, its Postgres ≈ 60 MiB,
opencode ≈ 105 MiB if not shared with prod). Builds serialize behind
`buildsConcurrency: 1`, so a dev deploy queues behind a prod deploy instead
of stealing its CPU. It fits with room to spare.

### What may be shared across environments

Only stateless services: optionally the opencode LLM server (cross-stack DNS
on `dokploy-network`, `OPENCODE_BASE_URL`), at the cost of coupling dev's AI
screening to prod's server. Volumes, config and databases: never.

---

## 9. Appendix: Dokploy inventory (as catalogued 2026-12-01)

| Thing | Value |
|---|---|
| Dokploy version / URL | v0.31.4, `http://100.100.126.35:3000` (panel), tailscale `hostinger-ccat` |
| API key | `DOKPLOY_CCAT_API_KEY` in `.envrc.private` |
| Project | `CCAT 2026` → `cjrno7jaBDLZse0y7pDlE` |
| Environment | `production` → `bsHBResI1j1xkplZoY6-e` (default; the only one) |
| Compose app | `ccat` → `oSrcNfNID6gBa7z51dU_H`, appName `ccat-heuolz` (immutable), branch `main`, `autoDeploy: true`, `composePath: docker-compose.dokploy.yml` |
| Deploy webhook | `POST /api/deploy/compose/<refreshToken>` (token via `GET /api/compose.one?composeId=…`) |
| Domain | `www.ccat2026.com` → `Wmlm3cYjovnJ3NmRdccbv`, serviceName `api`, port 8650, letsencrypt |
| Postgres | `ccat-postgres` → `6Qz6V1SBp4onP4Fu8tbzI`, image `postgres:18`, internal host = its appName, **no backups** |
| Volumes | `ccat-heuolz_{ccat-artifacts,ccat-logs,ccat-config,opencode-data,caddy-data,caddy-config}` (caddy volumes are leftovers from the removed sidecar) |
| Traefik | file dir `/etc/dokploy/traefik/dynamic`, providers swarm+docker+file, `redirect-to-https` in `middlewares.yml`, hand-written `ccat.yml` + label router both on `www.ccat2026.com` |

