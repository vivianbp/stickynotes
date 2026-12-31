#!/usr/bin/env bash
# Release the server and web page: test, set VERSION, commit, tag, push and publish a GitHub release. Running servers that are older
# then show an Update button.   scripts/release.sh X.Y.Z
# RELEASE_TRAILERS adds trailers to the release commit.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "release: $*" >&2; exit 1; }
VER="${1:-}"
[[ "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: scripts/release.sh X.Y.Z"
TAG="v$VER"
[[ -z $(git status --porcelain) ]] || die "working tree has uncommitted changes"
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null && die "$TAG already exists"
command -v gh >/dev/null || die "needs the GitHub CLI (gh)"
python3 -I server/test_ai.py
python3 -I server/test_update.py
python3 -I files/test.py
python3 -I files/test_loop.py
echo "$VER" > VERSION
git diff --quiet -- VERSION || git commit -q -m "Release $TAG" ${RELEASE_TRAILERS:+-m "$RELEASE_TRAILERS"} -- VERSION
git tag -a "$TAG" -m "Stickynotes $VER"
git push -q --follow-tags origin HEAD
gh release create "$TAG" --verify-tag --title "Stickynotes $VER" --generate-notes
