"""Discover bot endpoints and create a private initial configuration."""

import json
import os
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path
import shlex
import sys
import tempfile
import tomllib

from .bot_paths import bot_directory, bot_env_path, is_hermes_layout, read_env
from .config import _NAME_PATTERN, _settings_from_data, BotConfig
from .store import _fdopen

NO_READY_BOTS_MESSAGE = (
    "No ready bots. Set API_SERVER_ENABLED=true and API_SERVER_KEY in the bot .env; "
    "use different API_SERVER_PORT values for multiple bots."
)
_ENV_NAMES = frozenset(("API_SERVER_KEY", "API_SERVER_PORT", "API_SERVER_ENABLED"))
_DISABLED_API_VALUES = frozenset(("false", "0", "no", "off"))
_CONFIGURATION_LIMIT = 20


@dataclass(frozen=True)
class SkippedBot:
    """Describe one discovered bot that cannot enter the initial configuration."""

    name: str
    reason: str


_Candidate = namedtuple("_Candidate", "name env_path hermes reserved_default", defaults=(False,))


def _candidates(bots_dir: Path) -> list[_Candidate]:
    """Find regular env candidates in the stable order required by discovery."""
    if not bots_dir.is_dir():
        return []
    if not is_hermes_layout(bots_dir):
        return [
            _Candidate(path.stem, path, False)
            for path in sorted(bots_dir.iterdir(), key=lambda item: item.name)
            if path.suffix == ".env" and path.stem and path.is_file() and not path.is_symlink()
        ]
    candidates: list[_Candidate] = []
    default_env = bot_directory(bots_dir, "default") / ".env"
    if default_env.is_file() and not default_env.is_symlink():
        candidates.append(_Candidate("default", default_env, True))
    profiles_dir = bots_dir / "profiles"
    if not profiles_dir.is_dir() or profiles_dir.is_symlink():
        return candidates
    for directory in sorted(profiles_dir.iterdir(), key=lambda item: item.name):
        if directory.is_symlink() or not directory.is_dir():
            continue
        name = directory.name
        env_path = directory / ".env" if name == "default" else bot_env_path(bots_dir, name)
        if env_path.is_file() and not env_path.is_symlink():
            candidates.append(_Candidate(name, env_path, True, name == "default"))
    return candidates


def _bot_label(name: str) -> str:
    """Turn a bot filename into a readable configuration label."""
    label = name.removeprefix("bot-").replace("-", " ").replace("_", " ")
    label = label.capitalize()
    if not label.strip() or len(label) > 40:
        return name[:40]
    return label


def _read_env(path: Path) -> dict[str, str]:
    """Read discovery settings through the shared environment parser."""
    return read_env(path, _ENV_NAMES)


def _validate_candidate(candidate: _Candidate) -> tuple[BotConfig | None, str]:
    """Return a ready configuration or the public reason it was skipped."""
    if candidate.reserved_default or _NAME_PATTERN.fullmatch(candidate.name) is None:
        return None, "bad name"
    values = _read_env(candidate.env_path)
    api_key = values.get("API_SERVER_KEY", "").strip()
    if not api_key or len(api_key) < 16:
        return None, "missing key" if not api_key else "key too short"
    raw_port = values.get("API_SERVER_PORT", "8642")
    try:
        port = int(raw_port)
    except ValueError:
        port = 0
    if not raw_port.isascii() or not raw_port.isdigit() or not 1 <= port <= 65535:
        return None, "bad port"
    enabled = values.get("API_SERVER_ENABLED", "").strip().lower()
    if enabled in _DISABLED_API_VALUES:
        return None, "API disabled"
    label = "Hermes" if candidate.hermes and candidate.name == "default" else _bot_label(candidate.name)
    return BotConfig(name=candidate.name, port=port, label=label), ""


def discover_bots(bots_dir: Path) -> tuple[list[BotConfig], list[SkippedBot]]:
    """Return ready bots and ordered skip reasons without writing anything."""
    ready: list[BotConfig] = []
    skipped: list[SkippedBot] = []
    ports: dict[int, str] = {}
    for candidate in _candidates(bots_dir):
        bot, reason = _validate_candidate(candidate)
        if bot is None:
            skipped.append(SkippedBot(candidate.name, reason))
            continue
        existing = ports.get(bot.port)
        if existing is not None or len(ready) >= _CONFIGURATION_LIMIT:
            reason = f"same port as {existing}" if existing is not None else "configuration limit"
            skipped.append(SkippedBot(bot.name, reason))
            continue
        ready.append(bot)
        ports[bot.port] = bot.name
    return ready, skipped


def find_bots(bots_dir: Path) -> list[BotConfig]:
    """Return only ready bot endpoints from regular env files."""
    return discover_bots(bots_dir)[0]


def write_new_file(path: Path, text: str, mode: int) -> None:
    """Atomically create a new file without ever replacing an existing path."""
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with _fdopen(descriptor, "w") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _absolute_path(path: Path) -> Path:
    """Expand a user path and make it absolute without resolving symlinks."""
    return Path(os.path.abspath(os.path.expanduser(path)))


def _ensure_private_directory(path: Path) -> None:
    """Create each missing directory in a private hierarchy with mode 0700."""
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        raise NotADirectoryError(f"Not a directory: {current}")
    for directory in reversed(missing):
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)


def _toml_string(value: str) -> str:
    """Encode one string as a TOML basic string."""
    return json.dumps(value, ensure_ascii=False)


def _render_config(bots_dir: Path, state_dir: Path, port: int, bots: list[BotConfig]) -> str:
    """Render initial settings with secret-free English guidance comments."""
    lines = [
        "# Roost initial configuration.",
        "# Set approvals = true to enable the approval queue.",
        '# To add a model, first remove the line "models = []" and append the table at the end of this file.',
        "# [[models]]",
        '# id = "example"',
        '# label = "Example"',
        '# service = "example-server"',
        '# command = ["/absolute/path/to/script", "example"]',
        "models = []",
        'host = "127.0.0.1"',
        f"port = {port}",
        f"bots_dir = {_toml_string(str(bots_dir))}",
        f"state_dir = {_toml_string(str(state_dir))}",
        'note_prefix = ""',
        'note_aside = ""',
        "approvals = false",
    ]
    for bot in bots:
        lines.extend(
            [
                "",
                "[[bots]]",
                f"name = {_toml_string(bot.name)}",
                f"port = {bot.port}",
                f"label = {_toml_string(bot.label)}",
            ]
        )
    return "\n".join(lines) + "\n"


def next_commands(config_path: Path) -> list[str]:
    """Return the documented post-init commands in their display order."""
    executable = shlex.quote(sys.executable)
    quoted_config = shlex.quote(str(config_path))
    return [
        f"{executable} -m roost check --config {quoted_config}",
        f"{executable} -m roost service --config {quoted_config}",
        f"{executable} -m roost serve --config {quoted_config}",
        f"{executable} -m roost pair --config {quoted_config}",
    ]


def init_config_report(
    bots_dir: Path, state_dir: Path, config_path: Path, port: int
) -> tuple[Path, list[BotConfig], list[SkippedBot]]:
    """Create initial settings and return ready and skipped bot reports."""
    bots_dir, state_dir, config_path = map(_absolute_path, (bots_dir, state_dir, config_path))
    if not bots_dir.is_dir():
        raise ValueError(f"Bots directory does not exist: {bots_dir}")
    if os.path.lexists(config_path):
        raise FileExistsError(config_path)
    bots, skipped = discover_bots(bots_dir)
    if not bots:
        return config_path, bots, skipped
    text = _render_config(bots_dir, state_dir, port, bots)
    _settings_from_data(tomllib.loads(text))
    _ensure_private_directory(config_path.parent)
    _ensure_private_directory(state_dir)
    write_new_file(config_path, text, 0o600)
    return config_path, bots, skipped


def init_config(bots_dir: Path, state_dir: Path, config_path: Path, port: int) -> tuple[Path, list[BotConfig]]:
    """Validate and create an initial configuration without overwriting files."""
    report = init_config_report(bots_dir, state_dir, config_path, port)
    if not report[1]:
        raise ValueError("No usable bots found")
    return report[0], report[1]
