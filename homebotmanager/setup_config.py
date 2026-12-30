"""Discover bot endpoints and create a private initial configuration."""

import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import tomllib

from .config import _NAME_PATTERN, _settings_from_data, BotConfig
from .store import _fdopen


def _unquote(value: str) -> str:
    """Remove one matching pair of single or double quotes."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _read_env(path: Path) -> dict[str, str]:
    """Read only the two public setting names needed for bot discovery."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    values: dict[str, str] = {}
    for name in ("API_SERVER_KEY", "API_SERVER_PORT"):
        match = re.search(rf"(?m)^[ \t]*{name}[ \t]*=[ \t]*(.*)$", text)
        if match is not None:
            values[name] = _unquote(match.group(1).strip())
    return values


def _bot_label(name: str) -> str:
    """Turn a bot filename into a readable configuration label."""
    label = name.removeprefix("bot-").replace("-", " ").replace("_", " ")
    label = label.capitalize()
    if not label.strip() or len(label) > 40:
        return name[:40]
    return label


def find_bots(bots_dir: Path) -> list[BotConfig]:
    """Return usable bot endpoints from regular env files in filename order."""
    bots: list[BotConfig] = []
    for path in sorted(bots_dir.iterdir(), key=lambda item: item.name):
        if path.suffix != ".env" or path.is_symlink() or not path.is_file():
            continue
        name = path.stem
        if _NAME_PATTERN.fullmatch(name) is None:
            continue
        values = _read_env(path)
        api_key = values.get("API_SERVER_KEY", "")
        raw_port = values.get("API_SERVER_PORT")
        if not api_key.strip() or raw_port is None:
            continue
        if re.fullmatch(r"[0-9]+", raw_port) is None:
            continue
        try:
            port = int(raw_port)
        except ValueError:
            continue
        if not 1 <= port <= 65535:
            continue
        bots.append(BotConfig(name=name, port=port, label=_bot_label(name)))
    return bots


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
        "# HomeBotManager initial configuration.",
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
        f"{executable} -m homebotmanager check --config {quoted_config}",
        f"{executable} -m homebotmanager service --config {quoted_config}",
        f"{executable} -m homebotmanager serve --config {quoted_config}",
        f"{executable} -m homebotmanager pair --config {quoted_config}",
    ]


def init_config(bots_dir: Path, state_dir: Path, config_path: Path, port: int) -> tuple[Path, list[BotConfig]]:
    """Validate and create an initial configuration without overwriting files."""
    bots_dir = _absolute_path(bots_dir)
    state_dir = _absolute_path(state_dir)
    config_path = _absolute_path(config_path)
    if not bots_dir.is_dir():
        raise ValueError(f"Bots directory does not exist: {bots_dir}")
    bots = find_bots(bots_dir)
    if not bots:
        raise ValueError(f"No usable bots found in: {bots_dir}")
    text = _render_config(bots_dir, state_dir, port, bots)
    _settings_from_data(tomllib.loads(text))
    _ensure_private_directory(config_path.parent)
    _ensure_private_directory(state_dir)
    write_new_file(config_path, text, 0o600)
    return config_path, bots
