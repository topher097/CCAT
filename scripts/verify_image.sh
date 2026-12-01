#!/usr/bin/env bash
# Boot the built runtime image the way a deploy does — image code, no source
# mounts, one Postgres 18 — and prove /readyz and the SPA answer
# (docs/environments-plan.md §2.3).  Scratch project: nothing persists.
#
#   just run img
set -euo pipefail

project=ccat-verify
net=${project}-net
image=ccat:verify
api_name=${project}-api
pg_name=${project}-pg
dsn=postgresql+asyncpg://ccat:verify@${pg_name}:5432/ccat

cleanup() {
  docker rm -f "$api_name" "$pg_name" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

echo "== building the runtime image =="
docker build --target runtime -t "$image" .

echo "== booting scratch postgres (18) =="
docker network create "$net" >/dev/null
docker run -d --name "$pg_name" --network "$net" \
  -e POSTGRES_USER=ccat -e POSTGRES_PASSWORD=verify -e POSTGRES_DB=ccat \
  postgres:18 >/dev/null
for _ in $(seq 1 60); do
  if docker exec "$pg_name" pg_isready -U ccat -d ccat >/dev/null 2>&1; then break; fi
  sleep 1
done

echo "== migrating with the image =="
docker run --rm --network "$net" \
  -e CCAT_CONFIG=/app/config/ccat_docker.json \
  -e CCAT_DATABASE_URL="$dsn" \
  "$image" ccat db-upgrade --config /app/config/ccat_docker.json

echo "== booting the API from the image =="
docker run -d --name "$api_name" --network "$net" -p 127.0.0.1:8999:8650 \
  -e CCAT_CONFIG=/app/config/ccat_docker.json \
  -e CCAT_DATABASE_URL="$dsn" \
  "$image" >/dev/null
ready=""
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8999/api/v1/readyz >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ -z "$ready" ]; then
  echo "verify-image: /readyz never came up" >&2
  docker logs --tail 50 "$api_name" >&2 || true
  exit 1
fi

echo "== checks =="
curl -fsS http://127.0.0.1:8999/api/v1/readyz | tee /dev/stderr >/dev/null
status=$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8999/)
content_type=$(curl -sS -o /dev/null -w '%{content_type}' http://127.0.0.1:8999/)
echo "GET / -> $status ($content_type)"
if [ "$status" != "200" ] || [[ "$content_type" != text/html* ]]; then
  echo "verify-image: the SPA did not answer with HTML" >&2
  exit 1
fi
echo "verify-image ok"
