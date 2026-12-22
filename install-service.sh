#!/usr/bin/env bash
# Install tree-lights.service with this checkout's path filled in.
# Usage: sudo ./install-service.sh [--render]
#   --render  print the unit file to stdout without installing it
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
UNIT_NAME="tree-lights.service"
UNIT_SRC="$REPO_DIR/$UNIT_NAME"
UNIT_DEST="/etc/systemd/system/$UNIT_NAME"

if [[ ! -x "$REPO_DIR/.venv/bin/python" ]]; then
    echo "Missing $REPO_DIR/.venv/bin/python" >&2
    echo "Create it first: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
fi

# Escape the path for sed replacement and for systemd's % specifiers.
systemd_path="${REPO_DIR//%/%%}"
sed_escaped="$(printf '%s' "$systemd_path" | sed 's/[\\&|]/\\&/g')"
render() {
    sed "s|@REPO_DIR@|$sed_escaped|g" "$UNIT_SRC"
}

if [[ "${1:-}" == "--render" ]]; then
    render
    exit 0
fi

if [[ "$(uname -s)" != "Linux" ]] || ! command -v systemctl >/dev/null 2>&1; then
    echo "This installer requires systemd on Linux." >&2
    exit 1
fi

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi

render > "$UNIT_DEST"
chmod 644 "$UNIT_DEST"
systemctl daemon-reload
systemctl enable "$UNIT_NAME"
systemctl restart "$UNIT_NAME"
echo "Installed and started $UNIT_NAME from $REPO_DIR"
