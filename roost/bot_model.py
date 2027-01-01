"""Read bot model settings and resolve the detected model they use."""

from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from .bot_paths import bot_directory
from .config import BotConfig
from .model_discovery import DetectedModel

_MODEL_KEYS = frozenset(("default", "base_url"))


def _strip_comment(text: str) -> str | None:
    """Remove an unquoted YAML comment, or reject an unterminated quote."""
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if quote == '"':
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote = None
        elif quote == "'":
            if char == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "#":
            return text[:index]
        index += 1
    return None if quote is not None else text


def _parse_value(text: str) -> str:
    """Parse one scalar while preserving hashes inside quoted values."""
    cleaned = _strip_comment(text)
    if cleaned is None:
        raise ValueError("Unterminated quote")
    value = cleaned.strip()
    if value and value[0] in ("'", '"'):
        if len(value) < 2 or value[-1] != value[0]:
            raise ValueError("Unterminated quote")
        return value[1:-1]
    return value


def _parse_model_section(text: str) -> dict[str, str]:
    """Parse only the top-level model mapping without a YAML dependency."""
    values: dict[str, str] = {}
    in_model = False
    key_indent: int | None = None
    ignored_indent: int | None = None
    for line in text.splitlines():
        content = line.strip()
        if not content or content.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            cleaned = _strip_comment(content)
            in_model = cleaned is not None and cleaned.strip() == "model:"
            key_indent = ignored_indent = None
            continue
        if not in_model or (
            ignored_indent is not None and (indent > ignored_indent or content == "-" or content.startswith("- "))
        ):
            continue
        ignored_indent = None
        if content == "-" or content.startswith("- "):
            return {}
        key, separator, raw_value = content.partition(":")
        if not separator:
            return {}
        key = key.strip()
        if key_indent is None:
            key_indent = indent
        if indent != key_indent:
            if key in _MODEL_KEYS:
                return {}
            continue
        if key not in _MODEL_KEYS:
            ignored_indent = indent
            continue
        try:
            value = _parse_value(raw_value)
        except ValueError:
            return {}
        values.setdefault(key, value)
    return values


def read_bot_model(bots_dir: Path, bot: str) -> dict[str, str] | None:
    """Read one bot's model section, returning None for file and decoding errors."""
    path = bot_directory(bots_dir, bot) / "config.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return _parse_model_section(text)


def _valid_url_parts(parsed: SplitResult, port: int | None) -> bool:
    """Check the scheme, loopback host, user information and explicit port."""
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    return port is not None and 1 <= port <= 65535


def normalize_model_url(value: str) -> str | None:
    """Return a canonical loopback HTTP base URL or None for unsafe input."""
    if not value or "?" in value or "#" in value:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    if not _valid_url_parts(parsed, port) or parsed.path not in ("", "/", "/v1", "/v1/"):
        return None
    return f"http://127.0.0.1:{port}"


def used_detected_model(
    bots_dir: Path,
    bots: tuple[BotConfig, ...],
    detected: tuple[DetectedModel, ...],
) -> DetectedModel | None:
    """Return the first detected model confirmed by every readable bot file."""
    readable = [values for bot in bots if (values := read_bot_model(bots_dir, bot.name)) is not None]
    if not readable:
        return None
    for model in detected:
        if all(
            values.get("default") == model.name and normalize_model_url(values.get("base_url", "")) == model.url
            for values in readable
        ):
            return model
    return None
