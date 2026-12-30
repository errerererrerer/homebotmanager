"""Tests for private chunked phone file storage."""

import hashlib
import os
import stat
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from homebotmanager.app import create_app, serve
from homebotmanager.config import Settings
from homebotmanager.files import MAX_FILE_BYTES, PhoneFiles
from homebotmanager.security import DEVICE_HEADER

FILE_ID = "a" * 32
OTHER_FILE_ID = "b" * 32


def _file_path(state_dir: Path, device_id: str, file_id: str = FILE_ID) -> Path:
    """Return the private storage path for one phone and file."""
    digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
    return state_dir / "files" / digest / file_id


def _make_file(state_dir: Path, device_id: str, file_id: str, modified: float) -> Path:
    """Create one stored file with a controlled modification time."""
    path = _file_path(state_dir, device_id, file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    os.utime(path, (modified, modified))
    return path


def _settings(tmp_path: Path) -> Settings:
    """Build isolated server settings for HTTP tests."""
    return Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")


def _post_file(app: FastAPI, file_id: str = FILE_ID, offset: int | str = 0, body: bytes = b"x") -> Response:
    """Post one raw chunk while isolating only signature verification."""
    with patch("homebotmanager.app.verify_request"), TestClient(app) as client:
        return client.post(
            f"/v1/files/{file_id}?offset={offset}",
            content=body,
            headers={DEVICE_HEADER: "phone"},
        )


def test_write_combines_repeated_chunks_and_resets_from_zero(tmp_path: Path) -> None:
    """A repeated chunk is idempotent and offset zero replaces the old file."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)

    assert files.write("phone", FILE_ID, 0, b"abc") == 3
    assert files.write("phone", FILE_ID, 3, b"def") == 6
    path = _file_path(state_dir, "phone")
    assert path.read_bytes() == b"abcdef"
    assert files.write("phone", FILE_ID, 3, b"def") == 6
    assert path.read_bytes() == b"abcdef"
    assert files.write("phone", FILE_ID, 0, b"xy") == 2
    assert path.read_bytes() == b"xy"


def test_write_rejects_wrong_offset_without_changing_the_file(tmp_path: Path) -> None:
    """Both existing and new files reject an offset beyond their current size."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    assert files.write("phone", FILE_ID, 0, b"abc") == 3

    with pytest.raises(ValueError, match="^wrong offset$"):
        files.write("phone", FILE_ID, 4, b"x")
    assert _file_path(state_dir, "phone").read_bytes() == b"abc"

    with pytest.raises(ValueError, match="^wrong offset$"):
        files.write("phone", OTHER_FILE_ID, 1, b"x")
    assert not _file_path(state_dir, "phone", OTHER_FILE_ID).exists()


def test_write_enforces_the_size_limit_and_preserves_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The inclusive limit succeeds while a larger chunk leaves the file unchanged."""
    monkeypatch.setattr("homebotmanager.files.MAX_FILE_BYTES", 4)
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)

    assert files.write("phone", FILE_ID, 0, b"1234") == 4
    with pytest.raises(ValueError, match="^file too large$"):
        files.write("phone", FILE_ID, 0, b"12345")
    assert _file_path(state_dir, "phone").read_bytes() == b"1234"
    assert MAX_FILE_BYTES == 20 * 1024 * 1024


def test_write_uses_private_modes_and_separates_phone_directories(tmp_path: Path) -> None:
    """Equal file IDs on different phones remain separate with private permissions."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)

    assert files.write("phone-a", FILE_ID, 0, b"a") == 1
    assert files.write("phone-b", FILE_ID, 0, b"b") == 1
    first = _file_path(state_dir, "phone-a")
    second = _file_path(state_dir, "phone-b")
    assert first.read_bytes() == b"a"
    assert second.read_bytes() == b"b"
    assert stat.S_IMODE(first.stat().st_mode) == 0o600
    assert stat.S_IMODE(first.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(first.parent.parent.stat().st_mode) == 0o700


def test_write_propagates_disk_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An operating-system failure is not converted into a successful write."""
    files = PhoneFiles(tmp_path / "state")
    monkeypatch.setattr("homebotmanager.files.os.open", lambda *_args: (_ for _ in ()).throw(OSError("disk")))

    with pytest.raises(OSError, match="^disk$"):
        files.write("phone", FILE_ID, 0, b"x")


def test_write_fdopen_failure_closes_descriptor(tmp_path: Path) -> None:
    """A stream wrapper failure closes the raw file descriptor."""
    files = PhoneFiles(tmp_path / "state")
    with (
        patch("homebotmanager.files.os.fdopen", side_effect=OSError("fdopen failed")),
        patch("homebotmanager.files.os.close", wraps=os.close) as close_mock,
        pytest.raises(OSError, match="^fdopen failed$"),
    ):
        files.write("phone", FILE_ID, 0, b"x")

    assert close_mock.call_count == 1


def test_clean_removes_expired_files_and_keeps_fresh_files(tmp_path: Path) -> None:
    """Cleanup uses the 24-hour age boundary without deleting fresh data."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    old = _make_file(state_dir, "phone", FILE_ID, 1000)
    fresh = _make_file(state_dir, "phone", OTHER_FILE_ID, 90000)

    files.clean(100000)

    assert not old.exists()
    assert fresh.read_bytes() == b"x"


def test_clean_keeps_twenty_newest_files_per_phone(tmp_path: Path) -> None:
    """Retention keeps exactly the twenty newest files after age cleanup."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    now = 100000
    paths = [_make_file(state_dir, "phone", f"{index:032x}", now - index) for index in range(21)]

    files.clean(now)

    remaining = {path.name for path in paths[0].parent.iterdir()}
    assert remaining == {f"{index:032x}" for index in range(20)}


def test_clean_ignores_one_unlink_error_and_continues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One failed removal does not prevent cleanup of other expired files."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    failing = _make_file(state_dir, "phone", FILE_ID, 1000)
    removed = _make_file(state_dir, "phone", OTHER_FILE_ID, 1000)
    original_unlink = Path.unlink

    def fail_one(path: Path) -> None:
        """Fail only for the selected file and delegate all other removals."""
        if path == failing:
            raise OSError("disk")
        original_unlink(path)

    monkeypatch.setattr(Path, "unlink", fail_one)
    files.clean(100000)

    assert failing.exists()
    assert not removed.exists()


def test_write_cleans_only_when_creating_a_new_file(tmp_path: Path) -> None:
    """Existing-file writes skip cleanup while a new-file write performs it."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    _make_file(state_dir, "phone", FILE_ID, 100000)
    old = _make_file(state_dir, "phone", OTHER_FILE_ID, 0)

    assert files.write("phone", FILE_ID, 0, b"new") == 3
    assert old.exists()
    assert files.write("phone", "c" * 32, 0, b"new") == 3
    assert not old.exists()


def test_file_endpoint_returns_size_and_stores_raw_bytes(tmp_path: Path) -> None:
    """The composed application exposes the private file service and raw-body route."""
    settings = _settings(tmp_path)
    app = create_app(settings)

    response = _post_file(app, body=b"abc")

    assert (response.status_code, response.json()) == (200, {"size": 3})
    assert isinstance(app.state.files, PhoneFiles)
    assert _file_path(settings.state_dir, "phone").read_bytes() == b"abc"


def test_file_endpoint_maps_wrong_offset_to_conflict(tmp_path: Path) -> None:
    """A gap after the current file returns the planned 409 response."""
    app = create_app(_settings(tmp_path))
    assert _post_file(app, body=b"abc").status_code == 200

    response = _post_file(app, offset=4, body=b"x")

    assert (response.status_code, response.json()) == (409, {"detail": "wrong offset"})


def test_file_endpoint_maps_excess_size_to_413(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A chunk beyond the configured file limit returns the planned 413 response."""
    monkeypatch.setattr("homebotmanager.files.MAX_FILE_BYTES", 4)
    app = create_app(_settings(tmp_path))

    response = _post_file(app, body=b"12345")

    assert (response.status_code, response.json()) == (413, {"detail": "file too large"})


@pytest.mark.parametrize(
    "file_id,offset",
    [
        ("a" * 31, 0),
        ("A" * 32, 0),
        ("g" * 32, 0),
        (FILE_ID, -1),
        (FILE_ID, MAX_FILE_BYTES + 1),
        (FILE_ID, "bad"),
    ],
)
def test_file_endpoint_rejects_invalid_path_and_offset(tmp_path: Path, file_id: str, offset: int | str) -> None:
    """Malformed IDs and offsets share the generic validation response."""
    response = _post_file(create_app(_settings(tmp_path)), file_id=file_id, offset=offset)

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})


def test_file_endpoint_rejects_an_empty_body(tmp_path: Path) -> None:
    """An empty raw request is validation error rather than an empty file write."""
    response = _post_file(create_app(_settings(tmp_path)), body=b"")

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})


def test_file_endpoint_hides_disk_errors(tmp_path: Path) -> None:
    """A disk failure returns a generic 500 without exposing its path."""
    app = create_app(_settings(tmp_path))
    with patch("homebotmanager.files.PhoneFiles.write", side_effect=OSError("private /secret/path")):
        response = _post_file(app)

    assert (response.status_code, response.json()) == (500, {"detail": "internal error"})
    assert "private /secret/path" not in response.text


def test_file_endpoint_requires_a_signature(tmp_path: Path) -> None:
    """The new route remains behind the global device-key authentication."""
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        response = client.post(f"/v1/files/{FILE_ID}?offset=0", content=b"x")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_serve_cleans_files_once_before_uvicorn(tmp_path: Path) -> None:
    """Server startup performs one cleanup immediately before starting uvicorn."""
    events: list[str] = []
    with (
        patch("homebotmanager.app.TelegramRelay.start", side_effect=lambda: events.append("relay")),
        patch(
            "homebotmanager.files.PhoneFiles.clean",
            side_effect=lambda _now: events.append("clean"),
        ) as clean_mock,
        patch("homebotmanager.app.time.time", return_value=123.0),
        patch(
            "homebotmanager.app.uvicorn.run",
            side_effect=lambda *_args, **_kwargs: events.append("server"),
        ),
    ):
        serve(_settings(tmp_path))

    assert events == ["relay", "clean", "server"]
    clean_mock.assert_called_once_with(123.0)


def test_clean_ignores_non_files_and_stat_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cleanup skips non-files and continues after an individual stat failure."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    root = state_dir / "files"
    root.mkdir(parents=True)
    root_file = root / "not-a-phone"
    root_file.write_bytes(b"x")
    device_dir = _file_path(state_dir, "phone").parent
    device_dir.mkdir(parents=True)
    subdirectory = device_dir / "directory"
    subdirectory.mkdir()
    good = _make_file(state_dir, "phone", FILE_ID, 1000)
    bad = _make_file(state_dir, "phone", OTHER_FILE_ID, 1000)
    original_stat = Path.stat

    def fail_stat(path: Path, *, follow_symlinks: bool = True) -> object:
        """Fail only for one file and delegate all other stat calls."""
        if path == bad:
            raise OSError("stat")
        return original_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", fail_stat)
    files.clean(100000)
    monkeypatch.undo()

    assert root_file.read_bytes() == b"x"
    assert subdirectory.is_dir()
    assert not good.exists()
    assert bad.lstat().st_size == 1


def test_clean_continues_after_a_device_listing_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A listing failure for one phone does not stop cleanup for another."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)
    failing = _make_file(state_dir, "phone-a", FILE_ID, 1000)
    removed = _make_file(state_dir, "phone-b", FILE_ID, 1000)
    failing_dir = failing.parent
    original_iterdir = Path.iterdir

    def fail_listing(path: Path) -> object:
        """Fail only for the selected phone directory listing."""
        if path == failing_dir:
            raise OSError("list")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", fail_listing)
    files.clean(100000)

    assert failing.lstat().st_size == 1
    assert not removed.exists()


def test_clean_accepts_a_missing_files_root(tmp_path: Path) -> None:
    """Cleanup is a no-op when no phone files have been stored yet."""
    state_dir = tmp_path / "state"
    files = PhoneFiles(state_dir)

    files.clean(100000)

    assert not (state_dir / "files").exists()
