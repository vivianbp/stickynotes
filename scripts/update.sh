#!/usr/bin/env bash
# Pull the latest stickynotes from origin and rebuild the container, but only when something changed.
# Safe to run from cron or a systemd timer. Needs: git, docker compose, a .env next to compose.yml.
set -euo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.."

exec 9>.update.lock
flock -n 9 || exit 0          # a previous run is still going

git fetch --quiet origin
branch=$(git rev-parse --abbrev-ref HEAD)
if [ "$(git rev-parse HEAD)" = "$(git rev-parse "origin/$branch")" ]; then
  exit 0                      # up to date
fi

old=$(git rev-parse --short HEAD)
git merge --ff-only --quiet "origin/$branch"   # refuses (and exits non-zero) if this clone has local commits
echo "stickynotes: $old -> $(git rev-parse --short HEAD), rebuilding"
STICKY_REV=$(git rev-parse --short HEAD) docker compose up -d --build
docker image prune -f >/dev/null
