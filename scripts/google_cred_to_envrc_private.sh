#!/usr/bin/env bash
# Store the Google service account key in .envrc.private as
# GOOGLE_SERVICE_ACCOUNT_KEY (base64 of the key file). Existing value wins.
set -euo pipefail
cd "$(dirname "$0")/.."

target=.envrc.private
key=secrets/ccat-web-service-account-key.json
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?GOOGLE_SERVICE_ACCOUNT_KEY[[:space:]]*=' "$target" 2>/dev/null; then
    echo "GOOGLE_SERVICE_ACCOUNT_KEY already set in $target; leaving it untouched." >&2
    exit 0
fi
{ printf '\nexport GOOGLE_SERVICE_ACCOUNT_KEY="'; base64 < "$key" | tr -d '\n'; printf '"\n'; } >> "$target"
echo "Wrote GOOGLE_SERVICE_ACCOUNT_KEY to $target" >&2
