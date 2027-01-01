#!/usr/bin/env bash
# Installs or updates the Roost server on this PC. Safe to run again.
# Usage: ./install.sh [directory with the bots]
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
config="$HOME/.config/roost/roost.toml"
unit="$HOME/.config/systemd/user/roost.service"

fail() {
    echo "Error: $1" >&2
    exit 1
}

if [ ! -f "$config" ] && [ -z "${1:-}" ] && [ ! -t 0 ]; then
    fail "Directory with your bots is required when no terminal is available."
fi

command -v systemctl >/dev/null || fail "systemd is required"
command -v python3 >/dev/null || fail "Python 3.12 or newer is required"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail "Python 3.12 or newer is required"

echo "Installing the server..."
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    python3 -m venv --clear .venv || fail "Python could not create .venv. On Debian or Ubuntu run: sudo apt install python3-venv, then run ./install.sh again."
fi
.venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade .

if [ ! -f "$config" ]; then
    bots_dir="${1:-}"
    if [ -z "$bots_dir" ]; then
        default_bots_dir="${HERMES_HOME:-}"
        [ -n "$default_bots_dir" ] || [ ! -d "$HOME/.hermes" ] || default_bots_dir="$HOME/.hermes"
        prompt="Directory with your bots"
        [ -z "$default_bots_dir" ] || prompt="$prompt [$default_bots_dir]"
        while true; do
            read -rp "$prompt: " bots_dir
            bots_dir="${bots_dir:-$default_bots_dir}"
            if [ -z "$bots_dir" ]; then echo "Error: directory with your bots cannot be empty." >&2; continue; fi
            bots_dir="${bots_dir/#\~/$HOME}"
            if .venv/bin/python -m roost bots --bots-dir "$bots_dir"; then
                read -rp "Use these bots? [Y/n] " answer
                [[ "$answer" =~ ^[Nn] ]] || { .venv/bin/python -m roost init --bots-dir "$bots_dir" >/dev/null; break; }
            fi
        done
    else
        bots_dir="${bots_dir/#\~/$HOME}"
        .venv/bin/python -m roost bots --bots-dir "$bots_dir" || fail "No ready bots. Set API_SERVER_ENABLED=true and API_SERVER_KEY in the bot .env; use different API_SERVER_PORT values for multiple bots."
        .venv/bin/python -m roost init --bots-dir "$bots_dir" >/dev/null
    fi
fi
[ -f "$unit" ] || .venv/bin/python -m roost service --config "$config" >/dev/null

systemctl --user daemon-reload
systemctl --user enable --quiet roost
systemctl --user restart roost

port=$(sed -n 's/^port = \([0-9]*\)$/\1/p' "$config" | head -n 1)
serve="tailscale serve --bg --tcp $port tcp://127.0.0.1:$port"
if ! command -v tailscale >/dev/null; then
    echo "Tailscale is not installed. Install it and sign in, then run ./install.sh again."
elif ! tailscale status >/dev/null 2>&1; then
    echo "Tailscale is not signed in or is turned off. Run: sudo tailscale up, then run ./install.sh again."
elif ! $serve >/dev/null 2>&1; then
    echo "Tailscale was not set up. Run this yourself: sudo $serve"
fi

.venv/bin/python -m roost check --config "$config" || echo "Fix the FAIL lines above, then run ./install.sh again."
if [ -t 0 ]; then
    read -rp "Pair a phone now? [Y/n] " answer
    [[ "$answer" =~ ^[Nn] ]] || exec .venv/bin/python -m roost pair --config "$config"
fi
echo "To pair a phone: .venv/bin/python -m roost pair --config $config"
