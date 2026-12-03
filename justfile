# CCAT local development tasks.
#
#   just ready-py       # sync the Python venv (devbox init hook)
#   just test           # Python test suite
#   just test-fe        # frontend (vitest) test suite
#   just run dev        # local stack (live reload, :8443 via caddy-dev)
#   just run img        # boot the built image and smoke-test /readyz + SPA
#   just build-opencode # build + pin the opencode LLM server image
#   just release major  # bump version, push main, ff the releases branch
#   just dev-allow ip   # allow one more source IP on dev.ccat2026.com
#   just db-reset       # reset dev (dokploy) + local DB from a prod snapshot

set export := true

# List the available recipes (this runs when just is given no recipe)
list:
    @just --list

# Initialize the python project environment
ready-py:
    uv lock
    uv sync --locked

# Run the full Python test suite
test:
    uv run pytest

# Install the frontend deps and run the frontend test suite
# (same install as the devbox init hook: jsdom 28 drops whatwg-encoding)
test-fe:
    npm install --prefix frontend --no-save --package-lock=false --no-audit --no-fund jsdom@28.1.0
    cd frontend && npx vitest run

# Run the stack: just run dev | just run img (see scripts/run_stack.sh)
run target="dev":
    bash scripts/run_stack.sh "{{ target }}"

# Build the opencode LLM server image once and pin it; deploys never rebuild
# it (docs/environments-plan.md D13).
build-opencode:
    docker build -t ccat-opencode:${OPENCODE_VERSION:-2.4.1} \
      --build-arg CONFIG_REPO=${OPENCODE_CONFIG_REPO:-https://github.com/roborew/opencode-config-v2.git} \
      --build-arg CONFIG_REF=${OPENCODE_CONFIG_REF:-main} \
      --build-arg OPENCODE_VERSION=${OPENCODE_VERSION:-2.4.1} \
      https://github.com/roborew/opencode-server.git#main

# Release: bump the version, push main, ff the releases branch
# (see scripts/release.sh)
release type:
    bash scripts/release.sh "{{ type }}"

# Reset a database from a fresh pg_dump snapshot of production:
#   just db-reset          # both: the dokploy dev postgres + local postgres
#   just db-reset dev      # dokploy dev database only (dev.ccat2026.com)
#   just db-reset local    # local compose postgres only
# The VPS is reached with tailscale ssh. The prod dump is streamed into
# output/ccat-prod-<timestamp>.dump and restored into a dropped/recreated
# database. Afterwards the restored job queue is sanitized (active jobs +
# events deleted — a dev/local worker must never claim prod's work:
# environments-plan §8 decision record, runbook §11 one-worker rule) and
# email dispatch is disabled in the restored settings row so a dev/local
# run cannot send real sponsor mail. Overrides: CCAT_VPS_SSH,
# CCAT_PROD_PG, CCAT_DEV_PG, CCAT_DB_USER, CCAT_DB_NAME.
db-reset target="all":
    bash scripts/db_reset.sh "{{ target }}"

# Allow one more source IP through dev.ccat2026.com's Traefik allowlist
# (minors' data lives in the dev database too, so dev stays gated).  The
# middleware file is global: redirect-to-https must always be re-included.
dev-allow ip="":
    python3 scripts/dev_allow.py "{{ ip }}"

# Export the live database (docker volume) to a workbook:
#   just workbook-export output/ccat_2026_live.xlsx
# Add force=1 to overwrite an existing output.
# Runs as root with umask 000: the container user (uid 10001) cannot
# write the host ./output bind mount (owned by the host user), and the
# permissive umask keeps the exported files user-writable.
workbook-export output force="0":
    docker compose -f docker-compose.yml -f docker-compose.local.yml exec -u root api sh -c 'umask 000 && ccat workbook-export --config /app/config/ccat_docker.json --output {{ output }} --force={{ force }}'

# Store the Google service account key in .envrc.private as
# GOOGLE_SERVICE_ACCOUNT_KEY (base64 of the key file). Existing value wins.
google-cred-to-envrc-private:
    bash scripts/google_cred_to_envrc_private.sh
