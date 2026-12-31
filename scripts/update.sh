#!/usr/bin/env bash
# Pull the latest stickynotes from origin and rebuild the container, but only when the clone or the running container is behind.
# Safe to run from cron or a systemd timer. Needs: git, docker compose (or podman compose with --podman), a .env next to compose.yml.
#
# Usage: update.sh [--podman]
#   --podman   build and run with `podman compose`; without it, Podman is used when it is what runs the stickynotes container
set -euo pipefail

engine=
case "${1:-}" in
  "") ;;
  --podman) engine=podman ;;
  -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  *) echo "update.sh: unknown option '$1' (try --podman)" >&2; exit 2 ;;
esac

# Without --podman, use whichever engine has the stickynotes container; with no container yet, Docker if it is really Docker.
if [ -z "$engine" ]; then
  has() { command -v "$1" >/dev/null && "$1" inspect stickynotes >/dev/null 2>&1; }
  real_docker() { command -v docker >/dev/null && ! docker --version 2>/dev/null | grep -qi podman; }   # Fedora's podman-docker
  if real_docker && has docker; then engine=docker
  elif has podman; then engine=podman
  elif real_docker || ! command -v podman >/dev/null; then engine=docker
  else engine=podman
  fi
fi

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
# The commit the running container was built from; empty if it was built without one. Differs from HEAD after a `git pull` by hand
# or a failed build. With no container at all, only new commits start one.
if built=$("$engine" inspect stickynotes --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null); then
  built=$(printf '%s\n' "$built" | sed -n 's/^STICKY_REV=//p')
else
  built=none
fi

old=$(git rev-parse --short HEAD)
if [ "$(git rev-parse HEAD)" != "$(git rev-parse "origin/$branch")" ]; then
  git merge --ff-only --quiet "origin/$branch"   # refuses (and exits non-zero) if this clone has diverged; does nothing if only ahead
fi
new=$(git rev-parse --short HEAD)
if [ "$asked" = 0 ] && [ "$old" = "$new" ] && { [ "$built" = "$new" ] || [ "$built" = none ]; }; then
  exit 0                      # up to date
fi
echo "stickynotes: ${built:-unknown} -> $new, rebuilding"
STICKY_REV=$new "$engine" compose up -d --build
"$engine" image prune -f >/dev/null
