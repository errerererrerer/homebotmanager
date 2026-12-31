"""Private chunked file storage and its signed HTTP upload endpoint."""

import hashlib
import os
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, cast

from fastapi import APIRouter, HTTPException, Path as PathParam, Query, Request

from .security import DEVICE_HEADER

MAX_FILE_BYTES = 20 * 1024 * 1024
_MAX_AGE_SECONDS = 24 * 60 * 60
_MAX_FILES_PER_DEVICE = 20
_FILE_ID_PATTERN = r"^[0-9a-f]{32}$"


class PhoneFiles:
    """Serialize chunk writes and best-effort cleanup for one state directory."""

    def __init__(self, state_dir: Path) -> None:
        """Store the private root without creating it during application setup."""
        self._root = state_dir / "files"
        self._lock = threading.Lock()

    def _device_dir(self, device_id: str) -> Path:
        """Return a directory name that cannot disclose or traverse a device ID."""
        digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
        return self._root / digest

    def path(self, device_id: str, file_id: str) -> Path:
        """Return the private path of one received file."""
        return self._device_dir(device_id) / file_id

    @staticmethod
    def _unlink(path: Path) -> None:
        """Remove one file without letting a cleanup error escape."""
        with suppress(OSError):
            path.unlink()

    def _clean_device(self, device_dir: Path, now: float) -> None:
        """Clean one phone directory while ignoring individual I/O failures."""
        try:
            if device_dir.is_symlink() or not device_dir.is_dir():
                return
            entries: list[tuple[float, Path]] = []
            for path in device_dir.iterdir():
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    modified = path.stat().st_mtime
                except OSError:
                    continue
                if modified < now - _MAX_AGE_SECONDS:
                    self._unlink(path)
                else:
                    entries.append((modified, path))
            entries.sort(key=lambda entry: entry[0], reverse=True)
            for _, path in entries[_MAX_FILES_PER_DEVICE:]:
                self._unlink(path)
        except OSError:
            return

    def _clean_locked(self, now: float) -> None:
        """Run cleanup while the caller already holds the object lock."""
        try:
            device_dirs = list(self._root.iterdir())
        except OSError:
            return
        for device_dir in device_dirs:
            self._clean_device(device_dir, now)

    def clean(self, now: float) -> None:
        """Remove expired files and retain only twenty newest files per phone."""
        with self._lock:
            self._clean_locked(now)

    def write(self, device_id: str, file_id: str, offset: int, data: bytes) -> int:
        """Write one chunk at an offset and truncate after the written chunk."""
        with self._lock:
            target_dir = self._device_dir(device_id)
            path = target_dir / file_id
            try:
                current_size = path.stat().st_size
                is_new = False
            except FileNotFoundError:
                current_size = 0
                is_new = True
            if offset < 0 or offset > current_size:
                raise ValueError("wrong offset")
            new_size = offset + len(data)
            if new_size > MAX_FILE_BYTES:
                raise ValueError("file too large")
            target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._root.chmod(0o700)
            target_dir.chmod(0o700)
            if is_new:
                self._clean_locked(time.time())
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags, 0o600)
            stream: BinaryIO | None = None
            try:
                stream = cast(BinaryIO, os.fdopen(descriptor, "r+b"))
                with stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.seek(offset)
                    stream.write(data)
                    stream.truncate(new_size)
            finally:
                if stream is None:
                    os.close(descriptor)
            return new_size


def create_router(files: PhoneFiles) -> APIRouter:
    """Create the synchronous raw-body upload endpoint."""
    router = APIRouter()

    @router.post("/v1/files/{file_id}")
    def post_file(
        request: Request,
        file_id: str = PathParam(..., pattern=_FILE_ID_PATTERN),
        offset: int = Query(..., ge=0, le=MAX_FILE_BYTES),
    ) -> dict[str, int]:
        """Store a nonempty chunk and map storage failures to safe responses."""
        body = getattr(request.state, "body", b"")
        if not body:
            raise HTTPException(status_code=422, detail="invalid request")
        try:
            size = files.write(request.headers[DEVICE_HEADER], file_id, offset, body)
        except ValueError as exc:
            if str(exc) == "wrong offset":
                raise HTTPException(status_code=409, detail="wrong offset") from exc
            raise HTTPException(status_code=413, detail="file too large") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        return {"size": size}

    return router
