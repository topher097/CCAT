#!/usr/bin/env bash
# Generate a CHANGELOG.md section from conventional commits since the
# last version tag (runs on `just release`, before the version bump).
#   feat -> Major, fix/perf -> Minor, everything else -> Misc.
# Prints the next version (bare, e.g. 1.4.0) on stdout.
set -euo pipefail
cd "$(dirname "$0")/.."

type=${1:?usage: changelog.sh major|minor|patch}
case "$type" in
    major|minor|patch) ;;
    *) echo "unknown type '$type' (expected 'major', 'minor' or 'patch')" >&2; exit 2 ;;
esac

current=$(bump-my-version show current_version)
IFS=. read -r maj min pat <<<"$current"
case "$type" in
    major) maj=$((maj + 1)); min=0; pat=0 ;;
    minor) min=$((min + 1)); pat=0 ;;
    patch) pat=$((pat + 1)) ;;
esac
version="${maj}.${min}.${pat}"
date=$(date +%Y-%m-%d)

last=$(git describe --tags --match 'v[0-9]*' --abbrev=0)
range="${last}..HEAD"
if [ -z "$(git log --oneline "$range")" ]; then
    echo "no commits since ${last}; nothing to release" >&2
    exit 1
fi

major=""; minor=""; misc=""
while IFS= read -r line; do
    case "$line" in
        Merge*) continue ;;
        feat*) major+="- $line"$'\n' ;;
        fix*|perf*) minor+="- $line"$'\n' ;;
        *) misc+="- $line"$'\n' ;;
    esac
done < <(git log --reverse --format='%s' "$range")

[ -f CHANGELOG.md ] || printf '# Changelog\n' > CHANGELOG.md

tmp=$(mktemp)
{
    head -1 CHANGELOG.md
    printf '\n## v%s - %s\n' "$version" "$date"
    if [ -n "$major" ]; then printf '\n### Major\n\n%s' "$major"; fi
    if [ -n "$minor" ]; then printf '\n### Minor\n\n%s' "$minor"; fi
    if [ -n "$misc" ]; then printf '\n### Misc\n\n%s' "$misc"; fi
    tail -n +2 CHANGELOG.md
} > "$tmp"
mv "$tmp" CHANGELOG.md
echo "$version"
