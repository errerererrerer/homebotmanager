#!/usr/bin/env bash
# Installs or updates the HomeBotManager server on this PC. Safe to run again.
# Usage: ./install.sh [directory with the bots]
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
config="$HOME/.config/homebotmanager/homebotmanager.toml"
unit="$HOME/.config/systemd/user/homebotmanager.service"

fail() {
    echo "Error: $1" >&2
    exit 1
}

command -v systemctl >/dev/null || fail "systemd is required"
command -v python3 >/dev/null || fail "Python 3.12 or newer is required"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail "Python 3.12 or newer is required"

echo "Installing the server..."
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade .

if [ ! -f "$config" ]; then
    bots_dir="${1:-}"
    if [ -z "$bots_dir" ]; then
        read -rp "Directory with your bots: " bots_dir
    fi
    bots_dir="${bots_dir/#\~/$HOME}"
    .venv/bin/python -m homebotmanager init --bots-dir "$bots_dir" >/dev/null
fi
[ -f "$unit" ] || .venv/bin/python -m homebotmanager service --config "$config" >/dev/null

systemctl --user daemon-reload
systemctl --user enable --quiet homebotmanager
systemctl --user restart homebotmanager

port=$(sed -n 's/^port = \([0-9]*\)$/\1/p' "$config" | head -n 1)
serve="tailscale serve --bg --tcp $port tcp://127.0.0.1:$port"
if ! $serve >/dev/null 2>&1; then
    echo "Tailscale was not set up. Run this yourself: sudo $serve"
fi

.venv/bin/python -m homebotmanager check --config "$config" || echo "Fix the FAIL lines above, then run ./install.sh again."
if [ -t 0 ]; then
    read -rp "Pair a phone now? [Y/n] " answer
    [[ "$answer" =~ ^[Nn] ]] || exec .venv/bin/python -m homebotmanager pair --config "$config"
fi
echo "To pair a phone: .venv/bin/python -m homebotmanager pair --config $config"
