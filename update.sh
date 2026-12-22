#!/usr/bin/env bash
# Pull the latest main from GitHub and apply it if anything changed.
# Installed as a systemd timer by install-updater.sh.
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
exec 9>"${XDG_CACHE_HOME:-$HOME/.cache}/christmas-lights-update.lock"
flock -n 9 || exit 0

git fetch --quiet origin main
if git diff --quiet HEAD origin/main; then
    exit 0
fi

BEFORE=$(git rev-parse HEAD)
git merge --ff-only --quiet origin/main
echo "Updated $(git rev-parse --short "$BEFORE") -> $(git rev-parse --short HEAD)"
CHANGED=$(git diff --name-only "$BEFORE" HEAD)

if grep -qx 'requirements.txt' <<<"$CHANGED"; then
    "$REPO_DIR/.venv/bin/pip" install --quiet -r "$REPO_DIR/requirements.txt"
fi

if grep -qx 'tree-lights.service' <<<"$CHANGED"; then
    sudo "$REPO_DIR/install-service.sh"
else
    sudo systemctl restart tree-lights.service
fi
