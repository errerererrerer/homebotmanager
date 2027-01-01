"""Shared bot directory, environment and database path handling."""

from collections.abc import Collection
from pathlib import Path


def is_hermes_layout(bots_dir: Path) -> bool:
    """Return whether the bots directory has Hermes' direct layout markers."""
    return (bots_dir / "config.yaml").is_file() or (bots_dir / "profiles").is_dir()


def bot_directory(bots_dir: Path, bot: str) -> Path:
    """Return the bot directory for either supported layout."""
    if is_hermes_layout(bots_dir):
        if bot == "default":
            return bots_dir
        return bots_dir / "profiles" / bot
    return bots_dir / bot


def bot_env_path(bots_dir: Path, bot: str) -> Path:
    """Return the environment file belonging to one bot."""
    if is_hermes_layout(bots_dir):
        return bot_directory(bots_dir, bot) / ".env"
    return bots_dir / f"{bot}.env"


def bot_database(bots_dir: Path, bot: str) -> Path:
    """Return the state database belonging to one bot."""
    return bot_directory(bots_dir, bot) / "state.db"


def read_env(path: Path, names: Collection[str]) -> dict[str, str]:
    """Read selected UTF-8 environment values without exposing read failures."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    wanted = frozenset(names)
    values: dict[str, str] = {}
    for line in lines:
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or name not in wanted or name in values:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[name] = value
    return values
