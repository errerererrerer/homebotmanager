"""Validated TOML configuration for the roost server."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import tomllib
from typing import cast


@dataclass(frozen=True)
class BotConfig:
    """Validated configuration for one bot endpoint."""

    name: str
    port: int
    label: str


@dataclass(frozen=True)
class ModelConfig:
    """Validated configuration for one switchable model."""

    id: str
    label: str
    service: str
    command: tuple[str, ...]
    running_bots: tuple[str, ...] = ()
    stopped_bots: tuple[str, ...] = ()
    model: str | None = None


@dataclass(frozen=True)
class RepoConfig:
    """Validated configuration for one Git repository."""

    name: str
    path: str
    git: tuple[str, ...] = ("git",)
    since: datetime | None = None


DEFAULT_BOTS: tuple[BotConfig, ...] = tuple(
    BotConfig(name=name, port=port, label=name)
    for name, port in (
        ("bot-planner", 8645),
        ("bot-coder", 8642),
        ("bot-reviewer", 8644),
        ("bot-admin", 8646),
        ("bot-assistant", 8647),
    )
)


@dataclass(frozen=True)
class _SettingsBase:
    """Validated network, directory and bot settings for the server."""

    host: str
    port: int
    bots_dir: Path
    state_dir: Path
    note_prefix: str = ""
    note_aside: str = ""
    bots: tuple[BotConfig, ...] = DEFAULT_BOTS


@dataclass(frozen=True)
class Settings(_SettingsBase):
    """Validated server settings, including optional model configuration."""

    models: tuple[ModelConfig, ...] = ()
    approvals: bool = True
    model_url: str = ""
    bot_home: str = ""
    photos: bool = False
    repos: tuple[RepoConfig, ...] = ()


_FIELD_NAMES = ("host", "port", "bots_dir", "state_dir")
_OPTIONAL_FIELD_NAMES = ("note_prefix", "note_aside", "approvals", "model_url", "bot_home", "photos")
_BOT_FIELDS = frozenset(("name", "port", "label"))
_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_BOTS_ERROR = "Invalid bots configuration"
_MODEL_URL_PATTERN = re.compile(r"http://127\.0\.0\.1:([0-9]+)", flags=re.ASCII)
_MODEL_URL_ERROR = "Invalid model_url: expected a loopback HTTP address with a valid port"


def _validate_bots(raw_bots: object) -> tuple[BotConfig, ...]:
    """Validate a TOML bots array without exposing unrelated settings."""
    if not isinstance(raw_bots, list) or not raw_bots or len(raw_bots) > 20:
        raise ValueError(_BOTS_ERROR)

    configs: list[BotConfig] = []
    names: set[str] = set()
    ports: set[int] = set()
    for item in raw_bots:
        if not isinstance(item, dict) or "name" not in item or "port" not in item:
            raise ValueError(_BOTS_ERROR)
        if set(item) - _BOT_FIELDS:
            raise ValueError(_BOTS_ERROR)

        name = item["name"]
        port = item["port"]
        label = item.get("label", name)
        if not isinstance(name, str) or _NAME_PATTERN.fullmatch(name) is None:
            raise ValueError(_BOTS_ERROR)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError(_BOTS_ERROR)
        if not isinstance(label, str) or not label.strip() or len(label) > 40:
            raise ValueError(_BOTS_ERROR)
        if name in names or port in ports:
            raise ValueError(_BOTS_ERROR)

        names.add(name)
        ports.add(port)
        configs.append(BotConfig(name=name, port=port, label=label))
    return tuple(configs)


_MODEL_FIELDS = frozenset(("id", "label", "service", "command", "running_bots", "stopped_bots", "model"))
_SERVICE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}")
_MODELS_ERROR = "Invalid models configuration"


def _validate_command(value: object) -> tuple[str, ...]:
    """Validate one configured argument vector without using a shell."""
    if not isinstance(value, list) or not value:
        raise ValueError(_MODELS_ERROR)
    if any(not isinstance(part, str) or not part or "\x00" in part for part in value):
        raise ValueError(_MODELS_ERROR)
    command = cast(list[str], value)
    if not Path(command[0]).is_absolute():
        raise ValueError(_MODELS_ERROR)
    return tuple(command)


def _validate_bot_requirements(value: object, bot_names: set[str]) -> tuple[str, ...]:
    """Validate model bot requirements against the configured bot list."""
    if not isinstance(value, list) or any(not isinstance(name, str) or name not in bot_names for name in value):
        raise ValueError(_MODELS_ERROR)
    return tuple(cast(list[str], value))


def _validate_models(raw_models: object, bots: tuple[BotConfig, ...]) -> tuple[ModelConfig, ...]:
    """Validate a TOML models array and its references to configured bots."""
    if not isinstance(raw_models, list) or len(raw_models) > 10:
        raise ValueError(_MODELS_ERROR)

    configs: list[ModelConfig] = []
    ids: set[str] = set()
    bot_names = {bot.name for bot in bots}
    for item in raw_models:
        if not isinstance(item, dict) or not {"id", "service", "command"}.issubset(item):
            raise ValueError(_MODELS_ERROR)
        if set(item) - _MODEL_FIELDS:
            raise ValueError(_MODELS_ERROR)

        model_id = item["id"]
        label = item.get("label", model_id)
        service = item["service"]
        if not isinstance(model_id, str) or _NAME_PATTERN.fullmatch(model_id) is None or model_id == "mixed":
            raise ValueError(_MODELS_ERROR)
        if not isinstance(label, str) or not label.strip() or len(label) > 40:
            raise ValueError(_MODELS_ERROR)
        if not isinstance(service, str) or _SERVICE_PATTERN.fullmatch(service) is None:
            raise ValueError(_MODELS_ERROR)

        model = item.get("model")
        if "model" in item and (not isinstance(model, str) or not model.strip()):
            raise ValueError(_MODELS_ERROR)

        command = _validate_command(item["command"])
        running_bots = _validate_bot_requirements(item.get("running_bots", []), bot_names)
        stopped_bots = _validate_bot_requirements(item.get("stopped_bots", []), bot_names)
        if model_id in ids:
            raise ValueError(_MODELS_ERROR)
        ids.add(model_id)
        configs.append(
            ModelConfig(
                id=model_id,
                label=label,
                service=service,
                command=command,
                running_bots=running_bots,
                stopped_bots=stopped_bots,
                model=cast(str | None, model),
            )
        )
    return tuple(configs)


_REPO_FIELDS = frozenset(("name", "path", "git", "since"))
_REPO_NAME_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}", flags=re.ASCII)
_REPOS_ERROR = "Invalid repos configuration"


def _validate_repos(raw_repos: object) -> tuple[RepoConfig, ...]:
    """Validate the repository table array and build immutable configurations."""
    if not isinstance(raw_repos, list) or len(raw_repos) > 10:
        raise ValueError(_REPOS_ERROR)

    configs: list[RepoConfig] = []
    names: set[str] = set()
    for item in raw_repos:
        if not isinstance(item, dict) or not {"name", "path"}.issubset(item):
            raise ValueError(_REPOS_ERROR)
        if set(item) - _REPO_FIELDS:
            raise ValueError(_REPOS_ERROR)
        name = item["name"]
        path = item["path"]
        if not isinstance(name, str) or _REPO_NAME_PATTERN.fullmatch(name) is None or name.strip(".") == "":
            raise ValueError(_REPOS_ERROR)
        if not isinstance(path, str) or not path or "\x00" in path or not Path(path).is_absolute():
            raise ValueError(_REPOS_ERROR)
        if name in names:
            raise ValueError(_REPOS_ERROR)
        names.add(name)
        git = item.get("git", ["git"])
        if (
            not isinstance(git, list)
            or not git
            or any(not isinstance(part, str) or not part or "\x00" in part for part in git)
        ):
            raise ValueError(_REPOS_ERROR)
        since = item.get("since")
        if "since" in item and (not isinstance(since, datetime) or since.tzinfo is None or since.utcoffset() is None):
            raise ValueError(_REPOS_ERROR)
        configs.append(
            RepoConfig(
                name=name,
                path=path,
                git=tuple(cast(list[str], git)),
                since=cast(datetime | None, since),
            )
        )
    return tuple(configs)


def _read_toml(path: Path) -> dict[str, object]:
    """Read a TOML document and normalize file and parsing errors."""
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Cannot read configuration path {path}: {exc}") from exc


def _validate_type(field: str, value: object) -> None:
    """Require the TOML type of one setting, excluding booleans as ports."""
    if field in ("approvals", "photos"):
        valid = isinstance(value, bool)
        expected = "bool"
    elif field == "port":
        valid = isinstance(value, int) and not isinstance(value, bool)
        expected = "int"
    else:
        valid = isinstance(value, str)
        expected = "str"
    if not valid:
        raise ValueError(f"Invalid type for {field}: expected {expected}")


def _validate_model_url(value: str, server_port: int) -> str:
    """Validate an optional exact loopback HTTP model server address."""
    if not value:
        return value
    match = _MODEL_URL_PATTERN.fullmatch(value)
    if match is None:
        raise ValueError(_MODEL_URL_ERROR)
    port_text = match.group(1).lstrip("0") or "0"
    if len(port_text) > 5:
        raise ValueError(_MODEL_URL_ERROR)
    model_port = int(port_text)
    if not 1 <= model_port <= 65535 or model_port == server_port:
        raise ValueError(_MODEL_URL_ERROR)
    return value


def _settings_from_data(data: dict[str, object]) -> Settings:
    """Validate required fields and construct an immutable Settings value."""
    for field in _FIELD_NAMES:
        if field not in data:
            raise ValueError(f"Missing configuration field: {field}")
        _validate_type(field, data[field])

    for field in _OPTIONAL_FIELD_NAMES:
        if field in data:
            _validate_type(field, data[field])

    host = cast(str, data["host"])
    if host != "127.0.0.1":
        raise ValueError("host must be 127.0.0.1")

    port = cast(int, data["port"])
    if not 1024 <= port <= 65535:
        raise ValueError("Server port must be between 1024 and 65535")
    model_url = _validate_model_url(cast(str, data.get("model_url", "")), port)
    bot_home = cast(str, data.get("bot_home", ""))
    if bot_home and not Path(bot_home).is_absolute():
        raise ValueError("bot_home must be an absolute path")

    bots = _validate_bots(data["bots"]) if "bots" in data else DEFAULT_BOTS
    models = _validate_models(data["models"], bots) if "models" in data else ()
    repos = _validate_repos(data["repos"]) if "repos" in data else ()
    if any(bot.port == port for bot in bots):
        raise ValueError("Server port must differ from every bot port")

    bots_dir = Path(cast(str, data["bots_dir"]))
    if not bots_dir.is_absolute():
        raise ValueError("bots_dir must be an absolute path")

    state_dir = Path(cast(str, data["state_dir"]))
    if not state_dir.is_absolute():
        raise ValueError("state_dir must be an absolute path")

    return Settings(
        host=host,
        port=port,
        bots_dir=bots_dir,
        state_dir=state_dir,
        note_prefix=cast(str, data.get("note_prefix", "")),
        note_aside=cast(str, data.get("note_aside", "")),
        bots=bots,
        models=models,
        approvals=cast(bool, data.get("approvals", True)),
        model_url=model_url,
        bot_home=bot_home,
        photos=cast(bool, data.get("photos", False)),
        repos=repos,
    )


def load_settings(path: Path) -> Settings:
    """Load and validate server settings from an absolute TOML path."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError(f"Configuration path must be absolute: {path}")
    return _settings_from_data(_read_toml(path))
