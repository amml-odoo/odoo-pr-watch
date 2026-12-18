#!/bin/sh
set -eu

version="${1:?usage: scripts/release.sh X.Y.Z}"
tag="v$version"
cd "$(dirname "$0")/.."

echo "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || { echo "version must look like 1.2.3" >&2; exit 1; }
[ "$(git branch --show-current)" = main ] || { echo "release from main" >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "commit or stash your changes first" >&2; exit 1; }
git fetch -q origin
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "main differs from origin/main" >&2; exit 1; }
grep -q '^## Unreleased$' CHANGELOG.md || { echo "CHANGELOG.md has no '## Unreleased' section" >&2; exit 1; }

uv run ruff check .
uv run ruff format --check .
uv run pytest -q

sed -i "s/^version = \".*\"/version = \"$version\"/" pyproject.toml
sed -i "s/^__version__ = \".*\"/__version__ = \"$version\"/" src/prwatch/__init__.py
sed -i "s/^## Unreleased$/## $version - $(date +%F)/" CHANGELOG.md
uv lock -q

notes="$(awk -v head="## $version - " 'index($0, head) == 1 {on = 1; next} on && /^## / {exit} on' CHANGELOG.md)"
git add pyproject.toml src/prwatch/__init__.py uv.lock CHANGELOG.md
git commit -q -m "Release $version"
git tag -a "$tag" -m "prwatch $version"
git push origin main "$tag"
printf '%s\n' "$notes" | gh release create "$tag" --title "prwatch $version" --notes-file -
echo "Released $tag"
