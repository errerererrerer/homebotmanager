"""Byte-preserving bot model settings and transactional file updates."""

from dataclasses import dataclass, field, replace
from typing import NamedTuple, cast
from contextlib import suppress
import json
import os
from pathlib import Path
import stat
import tempfile
from .bot_paths import bot_directory
from .config import BotConfig


@dataclass(frozen=True)
class BotSettingsItem:
    """Immutable snapshot of one bot configuration file."""

    bot: BotConfig
    path: Path
    original: bytes = field(repr=False)
    mode: int
    updated: bytes | None = field(default=None, repr=False)


class BotSettingsUnsupported(ValueError):
    """Report an unsupported configuration without exposing its contents."""

    def __init__(self) -> None:
        super().__init__("bot settings not supported")


class BotSettingsSaveError(RuntimeError):
    """Report a failed transaction without exposing paths or file data."""

    def __init__(self) -> None:
        super().__init__("bot settings not saved")


class _Field(NamedTuple):
    key: str
    line_index: int
    start: int
    end: int
    indent: bytes


def _line_parts(line: bytes) -> tuple[bytes, bytes]:
    if line.endswith(b"\r\n"):
        return line[:-2], b"\r\n"
    if line.endswith((b"\n", b"\r")):
        return line[:-1], line[-1:]
    return line, b""


def _indent(body: bytes) -> int:
    return len(body) - len(body.lstrip(b" \t"))


def _comment_start(body: bytes, start: int) -> int | None:
    quote = 0
    index = start
    while index < len(body):
        char = body[index]
        if quote == 34:
            if char == 92:
                index += 2
                continue
            if char == quote:
                quote = 0
        elif quote == 39:
            if char == quote:
                if index + 1 < len(body) and body[index + 1] == quote:
                    index += 2
                    continue
                quote = 0
        elif char in (34, 39):
            quote = char
        elif char == 35 and (index == start or body[index - 1] in (32, 9)):
            return index
        index += 1
    return None


def _make_field(body: bytes, line_index: int, indent: int) -> _Field | None:
    colon = body.find(b":")
    if colon <= 0:
        return None
    key = body[:colon].strip().decode("utf-8")
    comment = _comment_start(body, colon + 1)
    limit = len(body) if comment is None else comment
    start = colon + 1
    while start < limit and body[start] in (32, 9):
        start += 1
    end = limit
    while end > start and body[end - 1] in (32, 9):
        end -= 1
    return _Field(key, line_index, start, end, body[:indent])


def _model_header(lines: list[bytes]) -> int:
    header: int | None = None
    for index, line in enumerate(lines):
        body, _ = _line_parts(line)
        if _indent(body) != 0 or not body.strip() or body.lstrip().startswith(b"#"):
            continue
        colon = body.find(b":")
        if colon < 0 or body[:colon].strip() != b"model":
            continue
        rest = body[colon + 1 :]
        comment = _comment_start(rest, 0)
        value = rest if comment is None else rest[:comment]
        if value.strip() or header is not None:
            raise BotSettingsUnsupported()
        header = index
    if header is None:
        raise BotSettingsUnsupported()
    return header


def _section_end(lines: list[bytes], header: int) -> int:
    for index in range(header + 1, len(lines)):
        body, _ = _line_parts(lines[index])
        if body.strip() and not body.lstrip().startswith(b"#") and _indent(body) == 0:
            return index
    return len(lines)


def _direct_fields(lines: list[bytes], header: int, end: int) -> dict[str, _Field]:
    indents: list[int] = []
    for line in lines[header + 1 : end]:
        body, _ = _line_parts(line)
        if body.strip() and not body.lstrip().startswith(b"#") and _indent(body) > 0:
            indents.append(_indent(body))
    if not indents:
        raise BotSettingsUnsupported()
    direct_indent = min(indents)
    fields: dict[str, _Field] = {}
    seen: set[str] = set()
    known = {"default", "base_url", "context_length", "provider"}
    for index in range(header + 1, end):
        body, _ = _line_parts(lines[index])
        indent = _indent(body)
        if not body.strip() or body.lstrip().startswith(b"#") or indent != direct_indent:
            continue
        current = _make_field(body, index, indent)
        if current is None or current.key in seen:
            raise BotSettingsUnsupported()
        seen.add(current.key)
        if current.key not in known:
            continue
        if current.start == current.end:
            raise BotSettingsUnsupported()
        fields[current.key] = current
    return fields


def _parse(content: bytes) -> tuple[list[bytes], dict[str, _Field]]:
    content.decode("utf-8")
    lines = content.splitlines(keepends=True)
    header = _model_header(lines)
    end = _section_end(lines, header)
    fields = _direct_fields(lines, header, end)
    if not {"default", "base_url"}.issubset(fields):
        raise BotSettingsUnsupported()
    provider = fields.get("provider")
    if provider is not None:
        line, _ = _line_parts(lines[provider.line_index])
        value = line[provider.start : provider.end].strip()
        if len(value) >= 2 and value[:1] in (b"'", b'"') and value[-1:] == value[:1]:
            value = value[1:-1]
        if value != b"custom":
            raise BotSettingsUnsupported()
    return lines, fields


def prepare_bot_settings(bots_dir: Path, bots: tuple[BotConfig, ...]) -> tuple[BotSettingsItem, ...]:
    """Read and validate every configured bot before returning snapshots."""
    snapshots: list[tuple[BotConfig, Path, bytes, int]] = []
    try:
        for bot in bots:
            configured = bot_directory(bots_dir, bot.name) / "config.yaml"
            path = configured.resolve(strict=True) if configured.is_symlink() else configured
            original = path.read_bytes()
            mode = stat.S_IMODE(path.stat().st_mode)
            snapshots.append((bot, path, original, mode))
        for _, _, original, _ in snapshots:
            _parse(original)
        return tuple(BotSettingsItem(*snapshot) for snapshot in snapshots)
    except (OSError, UnicodeError, RuntimeError, BotSettingsUnsupported):
        error = BotSettingsUnsupported()
    raise error


def _preferred_ending(lines: list[bytes], index: int) -> bytes:
    return next(
        (ending for line in [lines[index], *reversed(lines[:index])] if (ending := _line_parts(line)[1])),
        b"\n",
    )


def _render_single(content: bytes, model: str, base_url: str, context_length: int) -> bytes:
    lines, fields = _parse(content)
    replacements = {
        "default": json.dumps(model, ensure_ascii=False).encode("utf-8"),
        "base_url": json.dumps(base_url, ensure_ascii=False).encode("utf-8"),
        "context_length": str(context_length).encode("ascii"),
    }
    for key, value in replacements.items():
        current = fields.get(key)
        if current is not None:
            index = current.line_index
            lines[index] = lines[index][: current.start] + value + lines[index][current.end :]
    if "context_length" not in fields:
        base = fields["base_url"]
        inserted = (
            base.indent
            + b"context_length: "
            + str(context_length).encode("ascii")
            + _preferred_ending(lines, base.line_index)
        )
        lines.insert(base.line_index, inserted)
    return b"".join(lines)


def render_bot_settings(
    items: tuple[BotSettingsItem, ...], model: str, base_url: str, context_length: int
) -> tuple[BotSettingsItem, ...]:
    """Return new snapshots with only the three model values changed."""
    if not isinstance(model, str) or not isinstance(base_url, str):
        raise BotSettingsUnsupported()
    if isinstance(context_length, bool) or not isinstance(context_length, int) or context_length < 0:
        raise BotSettingsUnsupported()
    try:
        return tuple(
            replace(item, updated=_render_single(item.original, model, base_url, context_length)) for item in items
        )
    except (UnicodeError, BotSettingsUnsupported):
        error = BotSettingsUnsupported()
    raise error


def _write_private(path: Path, data: bytes, mode: int) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            if stream.write(data) != len(data):
                raise OSError("short write")
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _replace(item: BotSettingsItem, data: bytes, expected: bytes, mode: int) -> None:
    descriptor, name = tempfile.mkstemp(prefix=f".{item.path.name}.", dir=item.path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            os.fchmod(stream.fileno(), mode)
            if stream.write(data) != len(data):
                raise OSError("short write")
        current, current_mode = item.path.read_bytes(), stat.S_IMODE(item.path.stat().st_mode)
        if current != expected or current_mode != mode:
            raise BotSettingsSaveError()
        os.replace(temporary, item.path)
    finally:
        if descriptor >= 0:
            with suppress(OSError):
                os.close(descriptor)
        with suppress(OSError):
            if os.path.lexists(temporary):
                temporary.unlink()


def _rollback(replaced: list[tuple[BotSettingsItem, bytes]]) -> BotSettingsSaveError | None:
    """Restore replaced files, retrying failed safe writes."""
    error = None
    for item, updated in reversed(replaced):
        for attempt in range(3):
            try:
                _replace(item, item.original, updated, item.mode)
                break
            except (OSError, BotSettingsSaveError):
                if attempt:
                    error = BotSettingsSaveError()
    return error


def save_bot_settings(items: tuple[BotSettingsItem, ...], state_dir: Path) -> None:
    """Save all rendered snapshots with private backups and rollback."""
    if not items:
        return
    replaced: list[tuple[BotSettingsItem, bytes]] = []
    try:
        for item in items:
            if not isinstance(item.updated, bytes):
                raise BotSettingsSaveError()
            current, mode = item.path.read_bytes(), stat.S_IMODE(item.path.stat().st_mode)
            if current != item.original or mode != item.mode:
                raise BotSettingsSaveError()
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        state_dir.chmod(0o700)
        for item in items:
            _write_private(state_dir / f"{item.bot.name}.config.yaml.bak", item.original, 0o600)
        for item in items:
            updated = cast(bytes, item.updated)
            _replace(item, updated, item.original, item.mode)
            replaced.append((item, updated))
        return
    except (OSError, BotSettingsSaveError):
        error = BotSettingsSaveError()
    error = _rollback(replaced) or error
    raise error
