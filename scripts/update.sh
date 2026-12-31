#!/usr/bin/env bash
# Pull the latest stickynotes from origin and rebuild the container, but only when something changed.
# Safe to run from cron or a systemd timer. Needs: git, docker compose (or podman compose with --podman), a .env next to compose.yml.
#
# Usage: update.sh [--podman]
#   --podman   build and run with `podman compose` instead of `docker compose`
set -euo pipefail

engine=docker
case "${1:-}" in
  "") ;;
  --podman) engine=podman ;;
  -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  *) echo "update.sh: unknown option '$1' (try --podman)" >&2; exit 2 ;;
esac

# Rootless Podman maps the container's root to you; any other user inside the container can't write the board folder.
if [ "$engine" = podman ] && [ "$(id -u)" != 0 ]; then
  export STICKY_UID=0 STICKY_GID=0
fi

cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.."

exec 9>.update.lock
flock -n 9 || exit 0          # a previous run is still going

# The page's Update button leaves this file (see deploy/stickynotes-update.path): rebuild even if the clone is already current.
flag="$HOME/.local/share/stickynotes/update-requested"
asked=0
if [ -e "$flag" ]; then asked=1; rm -f "$flag"; fi   # removed first, so a failing build can't retrigger itself

git fetch --quiet origin
branch=$(git rev-parse --abbrev-ref HEAD)
if [ "$asked" = 0 ] && [ "$(git rev-parse HEAD)" = "$(git rev-parse "origin/$branch")" ]; then
  exit 0                      # up to date
fi

old=$(git rev-parse --short HEAD)
git merge --ff-only --quiet "origin/$branch"   # refuses (and exits non-zero) if this clone has local commits
echo "stickynotes: $old -> $(git rev-parse --short HEAD), rebuilding"
STICKY_REV=$(git rev-parse --short HEAD) "$engine" compose up -d --build
"$engine" image prune -f >/dev/null
