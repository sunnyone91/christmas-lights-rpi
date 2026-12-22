#!/usr/bin/env bash
# Install the auto-update systemd timer, service, and sudoers rule.
# Usage: sudo ./install-updater.sh [--render]
#   --render  print the generated unit/sudoers files without installing them
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
UNIT_NAME="christmas-lights-update"
UNIT_DIR="/etc/systemd/system"
SUDOERS_FILE="/etc/sudoers.d/christmas-lights-update"

if stat -c '%U' "$REPO_DIR" >/dev/null 2>&1; then
    REPO_USER="$(stat -c '%U' "$REPO_DIR")"
else
    REPO_USER="$(stat -f '%Su' "$REPO_DIR")"    # macOS
fi
SYSTEMCTL="$(command -v systemctl 2>/dev/null || true)"
[[ -n "$SYSTEMCTL" ]] || SYSTEMCTL="/usr/bin/systemctl"

systemd_escape() { printf '%s' "${1//%/%%}"; }
sed_escape() { printf '%s' "$1" | sed 's/[\\&|]/\\&/g'; }

render_service() {
    local repo_sed user_sed
    repo_sed="$(sed_escape "$(systemd_escape "$REPO_DIR")")"
    user_sed="$(sed_escape "$REPO_USER")"
    sed -e "s|@REPO_DIR@|$repo_sed|g" \
        -e "s|@REPO_USER@|$user_sed|g" \
        "$REPO_DIR/tree-lights-update.service"
}

render_sudoers() {
    local repo_sed systemctl_sed
    repo_sed="$(sed_escape "$REPO_DIR")"
    systemctl_sed="$(sed_escape "$SYSTEMCTL")"
    printf '%s ALL=(root) NOPASSWD: %s restart tree-lights.service, %s/install-service.sh\n' \
        "$REPO_USER" "$systemctl_sed" "$repo_sed"
}

if [[ "${1:-}" == "--render" ]]; then
    echo "# $UNIT_DIR/$UNIT_NAME.service"
    render_service
    echo "# $UNIT_DIR/$UNIT_NAME.timer"
    cat "$REPO_DIR/tree-lights-update.timer"
    echo "# $SUDOERS_FILE"
    render_sudoers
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

if [[ ! -x "$REPO_DIR/.venv/bin/python" ]]; then
    echo "Missing $REPO_DIR/.venv/bin/python" >&2
    echo "Create it first: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
fi

if [[ ! -x "$REPO_DIR/update.sh" ]]; then
    echo "Missing executable $REPO_DIR/update.sh" >&2
    exit 1
fi

render_service > "$UNIT_DIR/$UNIT_NAME.service"
chmod 644 "$UNIT_DIR/$UNIT_NAME.service"
install -m 644 "$REPO_DIR/tree-lights-update.timer" "$UNIT_DIR/$UNIT_NAME.timer"

TMP_SUDOERS="$(mktemp)"
trap 'rm -f "$TMP_SUDOERS"' EXIT
render_sudoers > "$TMP_SUDOERS"
chmod 440 "$TMP_SUDOERS"
visudo -cf "$TMP_SUDOERS" >/dev/null
install -m 440 -o root -g root "$TMP_SUDOERS" "$SUDOERS_FILE"

systemctl daemon-reload
systemctl enable "$UNIT_NAME.timer"
systemctl restart "$UNIT_NAME.timer"
echo "Installed and started $UNIT_NAME.timer (repo: $REPO_DIR)"
