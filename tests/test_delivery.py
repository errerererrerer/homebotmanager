"""Tests for secure delivery of received files into bot directories."""

import hashlib
import os
import shutil
import stat
from pathlib import Path
from typing import BinaryIO
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from homebotmanager.delivery import BotFiles, ChatFile
from homebotmanager.files import MAX_FILE_BYTES, PhoneFiles

DEVICE_ID = "phone"
BOT = "bot-coder"
FILE_ID = "a" * 32
OTHER_FILE_ID = "b" * 32


def _store(uploads: PhoneFiles, device_id: str, file_id: str, data: bytes) -> Path:
    """Store one received file and return its private source path."""
    uploads.write(device_id, file_id, 0, data)
    return uploads.path(device_id, file_id)


def _setup(tmp_path: Path, bot_home: str = "") -> tuple[BotFiles, PhoneFiles, Path]:
    """Build an isolated bot directory and its delivery service."""
    bots_dir = tmp_path / "bots"
    (bots_dir / BOT).mkdir(parents=True)
    uploads = PhoneFiles(tmp_path / "state")
    home = bots_dir / BOT / "cache" / "homebotmanager"
    return BotFiles(uploads, bots_dir, bot_home), uploads, home


def test_phone_files_path_returns_received_file(tmp_path: Path) -> None:
    """The path method uses the hashed phone directory and exact file ID."""
    uploads = PhoneFiles(tmp_path / "state")

    path = _store(uploads, DEVICE_ID, FILE_ID, b"data")

    digest = hashlib.sha256(DEVICE_ID.encode("utf-8")).hexdigest()
    assert path == tmp_path / "state" / "files" / digest / FILE_ID
    assert path.read_bytes() == b"data"


def test_chat_file_accepts_documented_boundaries() -> None:
    """Valid metadata preserves its exact values at both size boundaries."""
    first = ChatFile(id=FILE_ID, name="report.pdf", size=1)
    last = ChatFile(id=OTHER_FILE_ID, name="x" * 200, size=MAX_FILE_BYTES)

    assert first.model_dump() == {"id": FILE_ID, "name": "report.pdf", "size": 1}
    assert (last.name, last.size) == ("x" * 200, MAX_FILE_BYTES)


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"id": "a" * 31, "name": "x", "size": 1}, "id"),
        ({"id": "A" * 32, "name": "x", "size": 1}, "id"),
        ({"id": "g" * 32, "name": "x", "size": 1}, "id"),
        ({"id": FILE_ID, "name": "", "size": 1}, "name"),
        ({"id": FILE_ID, "name": "x" * 201, "size": 1}, "name"),
        ({"id": FILE_ID, "name": "x", "size": 0}, "size"),
        ({"id": FILE_ID, "name": "x", "size": MAX_FILE_BYTES + 1}, "size"),
        ({"id": FILE_ID, "name": "x", "size": True}, "size"),
        ({"id": FILE_ID, "name": "x", "size": "1"}, "size"),
    ],
)
def test_chat_file_rejects_invalid_metadata(payload: dict[str, object], field: str) -> None:
    """Malformed IDs, names and non-strict or out-of-range sizes are rejected."""
    with pytest.raises(ValidationError) as caught:
        ChatFile.model_validate(payload)

    assert caught.value.errors()[0]["loc"] == (field,)


def test_deliver_copies_two_files_with_private_modes(tmp_path: Path) -> None:
    """Two copies have exact contents and private modes before source removal."""
    bot_files, uploads, home = _setup(tmp_path)
    first = _store(uploads, DEVICE_ID, FILE_ID, b"first")
    second = _store(uploads, DEVICE_ID, OTHER_FILE_ID, b"second")
    first_name = f"{FILE_ID[:8]}-one.txt"
    second_name = f"{OTHER_FILE_ID[:8]}-two.txt"

    returned = bot_files.deliver(
        DEVICE_ID,
        BOT,
        [
            ChatFile(id=FILE_ID, name="one.txt", size=5),
            ChatFile(id=OTHER_FILE_ID, name="two.txt", size=6),
        ],
    )

    assert returned == [str(home / first_name), str(home / second_name)]
    assert (home / first_name).read_bytes() == b"first"
    assert (home / second_name).read_bytes() == b"second"
    assert stat.S_IMODE((home / first_name).stat().st_mode) == 0o600
    assert stat.S_IMODE((home / second_name).stat().st_mode) == 0o600
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert stat.S_IMODE(home.parent.stat().st_mode) == 0o700
    assert not first.exists()
    assert not second.exists()


def test_deliver_bot_home_changes_only_returned_text(tmp_path: Path) -> None:
    """The container path changes returned text without creating a PC directory."""
    bot_home = str(tmp_path / "bot-home")
    bot_files, uploads, home = _setup(tmp_path, bot_home)
    _store(uploads, DEVICE_ID, FILE_ID, b"data")
    name = f"{FILE_ID[:8]}-report.pdf"

    returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.pdf", size=4)])

    assert returned == [f"{bot_home}/cache/homebotmanager/{name}"]
    assert (home / name).read_bytes() == b"data"
    assert not Path(bot_home).exists()


def test_deliver_empty_list_returns_empty_list(tmp_path: Path) -> None:
    """An empty attachment list has no destination side effects."""
    bot_files, _uploads, home = _setup(tmp_path)

    returned = bot_files.deliver(DEVICE_ID, BOT, [])
    assert isinstance(returned, list)
    assert not returned
    assert not home.exists()


@pytest.mark.parametrize(
    "phone_name,expected_name",
    [
        ("my report.pdf", "my_report.pdf"),
        ("../secret.txt", ".._secret.txt"),
        ("file-😀.txt", "file-_.txt"),
        ("a" * 150 + ".pdf", "a" * 96 + ".pdf"),
    ],
)
def test_deliver_sanitizes_and_truncates_names(tmp_path: Path, phone_name: str, expected_name: str) -> None:
    """Unsafe characters are replaced and only the last 100 name characters remain."""
    bot_files, uploads, home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"x")
    expected = f"{FILE_ID[:8]}-{expected_name}"

    returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name=phone_name, size=1)])

    assert returned == [str(home / expected)]
    assert (home / expected).read_bytes() == b"x"


def test_deliver_rejects_missing_file_before_any_copy(tmp_path: Path) -> None:
    """A missing later source prevents the earlier valid source from copying."""
    bot_files, uploads, home = _setup(tmp_path)
    first = _store(uploads, DEVICE_ID, FILE_ID, b"data")

    with pytest.raises(LookupError, match="^unknown file$"):
        bot_files.deliver(
            DEVICE_ID,
            BOT,
            [
                ChatFile(id=FILE_ID, name="one.txt", size=4),
                ChatFile(id=OTHER_FILE_ID, name="missing.txt", size=1),
            ],
        )

    assert not home.exists()
    assert first.read_bytes() == b"data"


def test_deliver_rejects_wrong_size_without_copying(tmp_path: Path) -> None:
    """A source whose length differs from metadata remains untouched."""
    bot_files, uploads, home = _setup(tmp_path)
    source = _store(uploads, DEVICE_ID, FILE_ID, b"abc")

    with pytest.raises(LookupError, match="^unknown file$"):
        bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert not home.exists()
    assert source.read_bytes() == b"abc"


def test_deliver_copy_failure_preserves_sources_and_retry_works(tmp_path: Path) -> None:
    """A second copy failure leaves both sources and a retry replaces partial copies."""
    bot_files, uploads, home = _setup(tmp_path)
    first = _store(uploads, DEVICE_ID, FILE_ID, b"first")
    second = _store(uploads, DEVICE_ID, OTHER_FILE_ID, b"second")
    first_name = f"{FILE_ID[:8]}-one.txt"
    second_name = f"{OTHER_FILE_ID[:8]}-two.txt"
    metadata = [
        ChatFile(id=FILE_ID, name="one.txt", size=5),
        ChatFile(id=OTHER_FILE_ID, name="two.txt", size=6),
    ]
    original_copy = shutil.copyfileobj
    calls = 0

    def fail_second(source: BinaryIO, destination: BinaryIO) -> None:
        """Copy the first file and fail the second copy."""
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk")
        original_copy(source, destination)

    with patch("homebotmanager.delivery.shutil.copyfileobj", side_effect=fail_second) as copy_mock:
        with pytest.raises(OSError, match="^disk$"):
            bot_files.deliver(DEVICE_ID, BOT, metadata)

    assert copy_mock.call_count == 2
    assert first.exists()
    assert second.exists()
    assert (home / first_name).read_bytes() == b"first"

    returned = bot_files.deliver(DEVICE_ID, BOT, metadata)

    assert returned == [str(home / first_name), str(home / second_name)]
    assert (home / first_name).read_bytes() == b"first"
    assert (home / second_name).read_bytes() == b"second"
    assert not first.exists()
    assert not second.exists()


def test_deliver_ignores_source_unlink_errors(tmp_path: Path) -> None:
    """A failed source cleanup does not turn a successful copy into an error."""
    bot_files, uploads, home = _setup(tmp_path)
    source = _store(uploads, DEVICE_ID, FILE_ID, b"data")
    name = f"{FILE_ID[:8]}-report.txt"

    with patch.object(Path, "unlink", autospec=True, side_effect=OSError("cleanup")):
        returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert returned == [str(home / name)]
    assert (home / name).read_bytes() == b"data"
    assert source.exists()


def test_deliver_requires_existing_bot_directory(tmp_path: Path) -> None:
    """The server never creates the bot directory itself."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    uploads = PhoneFiles(tmp_path / "state")
    source = _store(uploads, DEVICE_ID, FILE_ID, b"data")
    bot_files = BotFiles(uploads, bots_dir, "")

    with pytest.raises(OSError):
        bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert source.exists()
    assert not (bots_dir / "cache").exists()


@pytest.mark.parametrize("bot", ["", ".", "..", "../outside", "/tmp"])
def test_deliver_rejects_bot_path_components(tmp_path: Path, bot: str) -> None:
    """A bot value cannot escape the configured bots directory."""
    bot_files, uploads, home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"data")

    with pytest.raises(OSError, match="^invalid bot$"):
        bot_files.deliver(DEVICE_ID, bot, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert not home.exists()


@pytest.mark.parametrize("folder", ["cache", "homebotmanager"])
def test_deliver_rejects_symlinked_directories(tmp_path: Path, folder: str) -> None:
    """A symlinked cache or home directory cannot redirect a write."""
    bot_files, uploads, home = _setup(tmp_path)
    source = _store(uploads, DEVICE_ID, FILE_ID, b"data")
    bot_dir = home.parent.parent
    external = tmp_path / "external"
    external.mkdir()
    if folder == "cache":
        (bot_dir / "cache").symlink_to(external, target_is_directory=True)
    else:
        (bot_dir / "cache").mkdir()
        (bot_dir / "cache" / "homebotmanager").symlink_to(external, target_is_directory=True)

    with pytest.raises(OSError):
        bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert not list(external.iterdir())
    assert source.exists()


def test_deliver_replaces_destination_symlink_without_touching_target(tmp_path: Path) -> None:
    """A destination symlink is unlinked, while its target keeps its contents."""
    bot_files, uploads, home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"new")
    home.mkdir(parents=True)
    target = tmp_path / "target"
    target.write_bytes(b"original")
    name = f"{FILE_ID[:8]}-report.txt"
    destination = home / name
    destination.symlink_to(target)

    returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=3)])

    assert returned == [str(destination)]
    assert destination.read_bytes() == b"new"
    assert target.read_bytes() == b"original"
    assert not destination.is_symlink()
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600


def test_deliver_cleans_only_old_regular_files(tmp_path: Path) -> None:
    """Retention removes old regular files but keeps fresh, boundary and directories."""
    bot_files, uploads, home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"new")
    home.mkdir(parents=True)
    now = 2_000_000_000
    max_age = 30 * 24 * 60 * 60
    old = home / "old.txt"
    fresh = home / "fresh.txt"
    boundary = home / "boundary.txt"
    directory = home / "directory"
    old.write_bytes(b"old")
    fresh.write_bytes(b"fresh")
    boundary.write_bytes(b"boundary")
    directory.mkdir()
    os.utime(old, (now - max_age - 1, now - max_age - 1))
    os.utime(fresh, (now, now))
    os.utime(boundary, (now - max_age, now - max_age))
    name = f"{FILE_ID[:8]}-report.txt"

    with patch("homebotmanager.delivery.time.time", return_value=now):
        returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=3)])

    assert returned == [str(home / name)]
    assert not old.exists()
    assert fresh.read_bytes() == b"fresh"
    assert boundary.read_bytes() == b"boundary"
    assert directory.is_dir()
    assert (home / name).read_bytes() == b"new"


def test_deliver_ignores_cleanup_listing_errors(tmp_path: Path) -> None:
    """A cleanup listing failure does not prevent a valid copy."""
    bot_files, uploads, home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"data")
    name = f"{FILE_ID[:8]}-report.txt"

    with patch("homebotmanager.delivery.os.listdir", side_effect=OSError("cleanup")):
        returned = bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert returned == [str(home / name)]
    assert (home / name).read_bytes() == b"data"


def test_deliver_fdopen_failure_closes_descriptors(tmp_path: Path) -> None:
    """A stream wrapping failure closes the source and all directory descriptors."""
    bot_files, uploads, _home = _setup(tmp_path)
    _store(uploads, DEVICE_ID, FILE_ID, b"data")

    with (
        patch("homebotmanager.delivery.os.fdopen", side_effect=OSError("fdopen failed")),
        patch("homebotmanager.delivery.os.close", wraps=os.close) as close_mock,
        pytest.raises(OSError, match="^fdopen failed$"),
    ):
        bot_files.deliver(DEVICE_ID, BOT, [ChatFile(id=FILE_ID, name="report.txt", size=4)])

    assert close_mock.call_count == 5
