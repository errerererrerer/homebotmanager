"""Secure delivery of received phone files into bot directories."""

import os
import re
import shutil
import stat
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, cast

from pydantic import BaseModel, Field

from .bot_paths import bot_directory
from .files import MAX_FILE_BYTES, PhoneFiles

_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW


class ChatFile(BaseModel):
    """Validate metadata for one file received from a phone."""

    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=200)
    size: int = Field(strict=True, ge=1, le=MAX_FILE_BYTES)


@contextmanager
def _directory(path: str | Path, dir_fd: int | None = None) -> Iterator[int]:
    """Open one directory without following a final symbolic link."""
    if dir_fd is None:
        descriptor = os.open(path, _DIRECTORY_FLAGS)
    else:
        descriptor = os.open(path, _DIRECTORY_FLAGS, dir_fd=dir_fd)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _open_bot_directory(bots_dir: Path, bot: str) -> Iterator[int]:
    """Open the shared bot directory component by component without links."""
    relative = os.path.relpath(bot_directory(bots_dir, bot), bots_dir)
    with _directory(bots_dir) as bots_fd, ExitStack() as stack:
        descriptor = bots_fd
        for component in relative.split(os.sep):
            descriptor = stack.enter_context(_directory(component, descriptor))
        yield descriptor


@contextmanager
def _child_directory(parent_fd: int, name: str) -> Iterator[int]:
    """Create a private child directory if needed and open it safely."""
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    with _directory(name, parent_fd) as descriptor:
        os.fchmod(descriptor, 0o700)
        yield descriptor


@contextmanager
def _fd_stream(descriptor: int, mode: str) -> Iterator[BinaryIO]:
    """Own a descriptor and close it when stream wrapping or copying fails."""
    stream: BinaryIO | None = None
    try:
        stream = cast(BinaryIO, os.fdopen(descriptor, mode))
        yield stream
    finally:
        if stream is None:
            os.close(descriptor)
        else:
            stream.close()


def _safe_name(file_id: str, name: str) -> str:
    """Build a single safe destination name while preserving its extension."""
    safe_name = _UNSAFE_NAME_CHARS.sub("_", name)
    return f"{file_id[:8]}-{safe_name[-100:]}"


def _checked_source(uploads: PhoneFiles, device_id: str, chat_file: ChatFile) -> Path:
    """Return a regular source only when its exact size matches metadata."""
    source = uploads.path(device_id, chat_file.id)
    try:
        info = source.lstat()
    except OSError as exc:
        raise LookupError("unknown file") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size != chat_file.size:
        raise LookupError("unknown file")
    return source


def _remove_existing(home_fd: int, name: str) -> None:
    """Remove an old destination entry without following it."""
    with suppress(FileNotFoundError):
        os.unlink(name, dir_fd=home_fd)


def _copy_file(source: Path, home_fd: int, name: str) -> None:
    """Copy one source into an exclusive no-follow destination file."""
    _remove_existing(home_fd, name)
    with _fd_stream(os.open(source, _READ_FLAGS), "rb") as source_stream:
        destination = os.open(name, _WRITE_FLAGS, 0o600, dir_fd=home_fd)
        with _fd_stream(destination, "wb") as destination_stream:
            os.fchmod(destination_stream.fileno(), 0o600)
            shutil.copyfileobj(source_stream, destination_stream)


def _clean_old_files(home_fd: int) -> None:
    """Best-effort removal of regular destination files older than 30 days."""
    try:
        names = os.listdir(home_fd)
    except OSError:
        return
    now = time.time()
    for name in names:
        with suppress(OSError):
            info = os.stat(name, dir_fd=home_fd, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_mtime < now - _MAX_AGE_SECONDS:
                os.unlink(name, dir_fd=home_fd)


def _validate_bot(bot: str) -> None:
    """Reject path components that could escape the configured bots directory."""
    if not bot or bot in {".", ".."} or Path(bot).name != bot or "\x00" in bot:
        raise OSError("invalid bot")


def _returned_path(bot_home: str, pc_home: Path, name: str) -> str:
    """Return the container path as text, or the actual PC path when unset."""
    if bot_home:
        return str(Path(bot_home) / "cache" / "roost" / name)
    return str(pc_home / name)


@dataclass
class BotFiles:
    """Copy validated phone uploads into one bot's private file directory."""

    _uploads: PhoneFiles
    _bots_dir: Path
    _bot_home: str

    def __init__(self, uploads: PhoneFiles, bots_dir: Path, bot_home: str) -> None:
        """Store upload, PC destination and container path dependencies."""
        self._uploads = uploads
        self._bots_dir = bots_dir
        self._bot_home = bot_home

    def deliver(self, device_id: str, bot: str, files: list[ChatFile]) -> list[str]:
        """Prevalidate all sources, copy sequentially, then remove sources."""
        if not files:
            return []
        sources = [_checked_source(self._uploads, device_id, item) for item in files]
        _validate_bot(bot)
        pc_home = bot_directory(self._bots_dir, bot) / "cache" / "roost"
        returned: list[str] = []
        with _open_bot_directory(self._bots_dir, bot) as bot_fd:
            with _child_directory(bot_fd, "cache") as cache_fd:
                with _child_directory(cache_fd, "roost") as home_fd:
                    _clean_old_files(home_fd)
                    for item, source in zip(files, sources, strict=True):
                        name = _safe_name(item.id, item.name)
                        _copy_file(source, home_fd, name)
                        returned.append(_returned_path(self._bot_home, pc_home, name))
        for source in sources:
            with suppress(OSError):
                source.unlink()
        return returned
