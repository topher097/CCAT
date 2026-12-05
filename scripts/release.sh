#!/usr/bin/env bash
# Release: bump the version (bump-my-version, major|minor|patch), push
# main, then fast-forward the releases branch (a deploy pointer: prod
# deploys from it, never from main).  Non-fast-forward release pushes
# fail by construction.
# A changelog section is generated from the commits since the last tag
# (scripts/changelog.sh) and committed before the bump: bump-my-version
# refuses a dirty tree.
set -euo pipefail
cd "$(dirname "$0")/.."

type=$1
case "$type" in
    major|minor|patch) ;;
    *)
        echo "unknown type '$type' (expected 'major', 'minor' or 'patch')" >&2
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
version=$(bash scripts/changelog.sh "$type")
git add CHANGELOG.md
git commit --no-verify -m "docs: changelog for v${version}"
bump-my-version bump "$type"
version=$(bump-my-version show current_version)
git push origin main
git push origin "main:releases"
# Sync the local releases branch: a stale local copy is the one
# thing that can later force-push releases backwards.
git fetch origin "releases:releases"
git push origin "v${version}"
echo "released v${version}: main pushed, releases fast-forwarded, tag pushed"
