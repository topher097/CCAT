#!/usr/bin/env bash
# Reset a database from a fresh pg_dump snapshot of production (just db-reset):
#   db_reset.sh [all|dev|local]   (default: all — dokploy dev + local)
# The VPS is reached with tailscale ssh. The prod dump is streamed into
# output/ccat-prod-<timestamp>.dump and restored into a dropped/recreated
# database. Afterwards the restored job queue is sanitized (active jobs +
# events deleted — a dev/local worker must never claim prod's work:
# environments-plan §8 decision record, runbook §11 one-worker rule) and
# email dispatch is disabled in the restored settings row so a dev/local
# run cannot send real sponsor mail. Overrides: CCAT_VPS_SSH,
# CCAT_PROD_PG, CCAT_DEV_PG, CCAT_DB_USER, CCAT_DB_NAME.
set -euo pipefail
cd "$(dirname "$0")/.."

target=${1:-all}
case "$target" in
    all|dev|local) ;;
    *)
        echo "unknown target '$target' (expected 'all', 'dev' or 'local')" >&2
        exit 2
        ;;
esac
vps=${CCAT_VPS_SSH:-tailscale ssh root@100.100.126.35}
prod_pg=${CCAT_PROD_PG:-postgres-copy-redundant-program-xyuznl}
dev_pg=${CCAT_DEV_PG:-postgres-back-up-haptic-panel-bvcujl}
db_user=${CCAT_DB_USER:-ccat}
db=${CCAT_DB_NAME:-ccat}
compose="docker compose -f docker-compose.yml -f docker-compose.local.yml"

# dokploy postgres resources run as swarm services: the appName only
# prefixes the task container name, so resolve the container first.
run() { $vps "$@"; }

mkdir -p output
dump="output/ccat-prod-$(date +%Y%m%d-%H%M%S).dump"
echo "== snapshotting production postgres ($prod_pg) =="
run "docker exec \$(docker ps -qf name=$prod_pg | head -1) pg_dump -Fc -U $db_user -d $db" > "$dump"
ls -lh "$dump"

# prod's queued/running jobs would be double-claimed or half-executed
# on another lane; their events go with them.
sanitize_sql="DELETE FROM job_events WHERE job_id IN (SELECT id FROM jobs WHERE status IN ('queued','running','cancel_requested')); DELETE FROM jobs WHERE status IN ('queued','running','cancel_requested')"
# settings live in the DB, so the restored row carries prod's
# dispatch.enabled=true (CCAT_DISPATCH_ENABLED only gates dev).
quiet_sql="UPDATE settings SET value = jsonb_set(value, '{dispatch,enabled}', 'false'::jsonb), row_version = row_version + 1 WHERE key = 'current'"

if [ "$target" != "local" ]; then
    echo "== resetting dokploy dev postgres ($dev_pg) =="
    run "docker exec \$(docker ps -qf name=$dev_pg | head -1) psql -U $db_user -d postgres -c 'DROP DATABASE \"$db\" WITH (FORCE)' -c 'CREATE DATABASE $db OWNER $db_user'"
    run "docker exec -i \$(docker ps -qf name=$dev_pg | head -1) pg_restore -U $db_user -d $db --no-owner" < "$dump"
    run "docker exec -i \$(docker ps -qf name=$dev_pg | head -1) psql -U $db_user -d $db -v ON_ERROR_STOP=1 -c \"$sanitize_sql\" -c \"$quiet_sql\""
    echo "dev database reset (dump: $dump)"
fi

if [ "$target" != "dev" ]; then
    echo "== resetting local postgres =="
    $compose up -d postgres
    for _ in $(seq 1 60); do
        $compose exec -T postgres pg_isready -U $db_user -d postgres >/dev/null 2>&1 && break
        sleep 1
    done
    $compose exec -T postgres psql -U $db_user -d postgres -c "DROP DATABASE $db WITH (FORCE)" -c "CREATE DATABASE $db OWNER $db_user"
    $compose exec -T postgres pg_restore -U $db_user -d ccat --no-owner < "$dump"
    $compose exec -T postgres psql -U $db_user -d ccat -v ON_ERROR_STOP=1 -c "$sanitize_sql" -c "$quiet_sql"
    echo "local database reset (dump: $dump)"
fi
