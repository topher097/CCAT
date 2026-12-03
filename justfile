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

set export := true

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

# Run the stack: just run dev | just run img
run target="dev":
    #!/usr/bin/env bash
    set -euo pipefail
    case "{{ target }}" in
        dev)
            exec docker compose -f docker-compose.yml -f docker-compose.local.yml up --build
            ;;
        img)
            # Boot the built runtime image the way a deploy does (image code,
            # one Postgres, no source mounts) and smoke-test it.
            exec ./scripts/verify_image.sh
            ;;
        *)
            echo "unknown target '{{ target }}' (expected 'dev' or 'img')" >&2
            exit 2
            ;;
    esac

# Build the opencode LLM server image once and pin it; deploys never rebuild
# it (docs/environments-plan.md D13).
build-opencode:
    docker build -t ccat-opencode:${OPENCODE_VERSION:-2.4.1} \
      --build-arg CONFIG_REPO=${OPENCODE_CONFIG_REPO:-https://github.com/roborew/opencode-config-v2.git} \
      --build-arg CONFIG_REF=${OPENCODE_CONFIG_REF:-main} \
      --build-arg OPENCODE_VERSION=${OPENCODE_VERSION:-2.4.1} \
      https://github.com/roborew/opencode-server.git#main

# Release: bump the version (bump-my-version, major|minor|patch), push
# main, then fast-forward the releases branch (a deploy pointer: prod
# deploys from it, never from main).  Non-fast-forward release pushes
# fail by construction.
release type:
    #!/usr/bin/env bash
    set -euo pipefail
    case "{{ type }}" in
        major|minor|patch) ;;
        *)
            echo "unknown type '{{ type }}' (expected 'major', 'minor' or 'patch')" >&2
            exit 2
            ;;
    esac
    git fetch origin
    test -z "$(git status --porcelain)" || { echo "tree is dirty" >&2; exit 1; }
    [ "$(git branch --show-current)" = "main" ] || { echo "must be on main" >&2; exit 1; }
    [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || {
        echo "local main is not origin/main; pull or push first" >&2
        exit 1
    }
    bump-my-version bump "{{ type }}"
    version=$(bump-my-version show current_version)
    git push origin main
    git push origin "main:releases"
    # Sync the local releases branch: a stale local copy is the one
    # thing that can later force-push releases backwards.
    git fetch origin "releases:releases"
    git push origin "v${version}"
    echo "released v${version}: main pushed, releases fast-forwarded, tag pushed"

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
    #!/usr/bin/env bash
    set -euo pipefail
    target="{{ justfile_directory() }}/.envrc.private"
    key="{{ justfile_directory() }}/secrets/ccat-web-service-account-key.json"
    if grep -Eq '^[[:space:]]*(export[[:space:]]+)?GOOGLE_SERVICE_ACCOUNT_KEY[[:space:]]*=' "$target" 2>/dev/null; then
        echo "GOOGLE_SERVICE_ACCOUNT_KEY already set in $target; leaving it untouched." >&2
        exit 0
    fi
    { printf '\nexport GOOGLE_SERVICE_ACCOUNT_KEY="'; base64 < "$key" | tr -d '\n'; printf '"\n'; } >> "$target"
    echo "Wrote GOOGLE_SERVICE_ACCOUNT_KEY to $target" >&2
