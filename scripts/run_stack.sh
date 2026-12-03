#!/usr/bin/env bash
# Run the local stack (just run):
#   dev  — live reload, :8443 via caddy-dev
#   img  — boot the built runtime image and smoke-test /readyz + SPA
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-dev}" in
    dev)
        exec docker compose -f docker-compose.yml -f docker-compose.local.yml up --build
        ;;
    img)
        # Boot the built runtime image the way a deploy does (image code,
        # one Postgres, no source mounts) and smoke-test it.
        exec ./scripts/verify_image.sh
        ;;
    *)
        echo "unknown target '${1:-}' (expected 'dev' or 'img')" >&2
        exit 2
        ;;
esac
