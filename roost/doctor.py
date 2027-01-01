"""Run secret-free configuration and environment checks."""

import json
import os
from pathlib import Path
import re
import subprocess

from .bots import BotRegistry
from .bot_paths import bot_env_path
from .config import Settings
from .status import CommandRunner

_TAILSCALE_WARNING = "WARN Tailscale: install and enable Tailscale, then run tailscale status"
_TAILSCALE_NOT_INSTALLED = "WARN Tailscale: not installed; install it, then run sudo tailscale up"
_TAILSCALE_SIGNED_OUT = "WARN Tailscale: not signed in; run sudo tailscale up"
_TAILSCALE_TURNED_OFF = "WARN Tailscale: turned off; run sudo tailscale up"
_TAILSCALE_STATE_WARNINGS = {
    "NeedsLogin": _TAILSCALE_SIGNED_OUT,
    "NoState": _TAILSCALE_SIGNED_OUT,
    "Stopped": _TAILSCALE_TURNED_OFF,
}
_TAILSCALE_OPTIONS = {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "timeout": 5.0}
_DNS_PATTERN = re.compile(r"[A-Za-z0-9.-]+")


def _bots_directory_line(settings: Settings) -> str:
    """Report whether the configured bot directory exists."""
    if settings.bots_dir.is_dir():
        return f"OK Bots directory: {settings.bots_dir}"
    return f"FAIL Bots directory: {settings.bots_dir} does not exist"


def _state_directory_line(settings: Settings) -> str:
    """Report writability without creating the state directory or its parents."""
    current = settings.state_dir
    while not os.path.lexists(current):
        current = current.parent
    if not current.is_dir() or not os.access(current, os.W_OK | os.X_OK):
        return f"FAIL State directory: {settings.state_dir} is not writable or creatable"
    return f"OK State directory: {settings.state_dir}"


def _bot_lines(registry: BotRegistry, bots_dir: Path) -> list[str]:
    """Translate bot health states into actionable check lines."""
    lines: list[str] = []
    for status in registry.statuses():
        if status.state == "running":
            lines.append(f"OK Bot {status.name}: running")
        elif status.state == "stopped":
            lines.append(f"WARN Bot {status.name}: stopped; check that the bot service is running")
        elif status.state == "unresponsive":
            bot = registry.get(status.name)
            if bot is not None and not bot.api_key:
                env_path = bot_env_path(bots_dir, status.name)
                lines.append(f"WARN Bot {status.name}: API_SERVER_KEY is missing; set API_SERVER_KEY in {env_path}")
            else:
                lines.append(f"WARN Bot {status.name}: unresponsive; check the bot API key and endpoint")
        else:
            lines.append(f"WARN Bot {status.name}: unknown state; check the bot status")
    return lines


def _model_lines(settings: Settings) -> list[str]:
    """Check each active model command without executing it."""
    lines: list[str] = []
    for model in settings.models:
        executable = Path(model.command[0])
        if executable.is_file() and os.access(executable, os.X_OK):
            lines.append(f"OK Model {model.id}: executable")
        else:
            lines.append(f"FAIL Model {model.id}: command is not executable")
    return lines


def _tailscale_json_object(output: str) -> dict[str, object] | None:
    """Return a JSON object, or None when the response is unreadable."""
    try:
        data = json.loads(output)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _tailscale_address(data: dict[str, object], port: int) -> str | None:
    """Extract a safe phone address from parsed Tailscale data."""
    self_data = data.get("Self")
    if not isinstance(self_data, dict):
        return None
    dns_name = self_data.get("DNSName")
    if not isinstance(dns_name, str):
        return None
    dns_name = dns_name.removesuffix(".")
    if not dns_name.endswith(".ts.net") or _DNS_PATTERN.fullmatch(dns_name) is None:
        return None
    return f"OK Tailscale address: http://{dns_name}:{port}"


def _tailscale_line(settings: Settings, runner: CommandRunner) -> str:
    """Return a Tailscale address or a safe installation warning."""
    try:
        result = runner(["tailscale", "status", "--json"], **_TAILSCALE_OPTIONS)
    except FileNotFoundError:
        return _TAILSCALE_NOT_INSTALLED
    except (OSError, subprocess.SubprocessError):
        return _TAILSCALE_WARNING
    data = _tailscale_json_object(result.stdout)
    if data is None:
        return _TAILSCALE_WARNING
    backend_state = data.get("BackendState")
    if isinstance(backend_state, str) and backend_state in _TAILSCALE_STATE_WARNINGS:
        return _TAILSCALE_STATE_WARNINGS[backend_state]
    if result.returncode != 0:
        return _TAILSCALE_WARNING
    address = _tailscale_address(data, settings.port)
    return address if address is not None else _TAILSCALE_WARNING


def check_settings(settings: Settings, runner: CommandRunner, registry: BotRegistry | None = None) -> list[str]:
    """Return one English OK, WARN or FAIL line for each requested check."""
    if registry is None:
        registry = BotRegistry(settings.bots_dir, bots=settings.bots)
    lines = [_bots_directory_line(settings), _state_directory_line(settings)]
    lines.extend(_bot_lines(registry, settings.bots_dir))
    lines.extend(_model_lines(settings))
    lines.append(_tailscale_line(settings, runner))
    return lines
