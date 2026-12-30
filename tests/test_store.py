"""Tests for the persistent phone and nonce store."""

import base64
import fcntl
import json
import os
import stat
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from homebotmanager.store import (
    Phone,
    _atomic_write_json,
    cleanup_nonces,
    consume_nonce,
    delete_phone,
    load_phone,
    save_phone,
)


@pytest.fixture(name="phone_keys")
def phone_keys_fixture() -> tuple[str, str]:
    """Return two distinct public P-256 keys for store tests."""
    public_keys = []
    for _ in range(2):
        private_key = ec.generate_private_key(ec.SECP256R1())
        der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        public_keys.append(base64.b64encode(der_key).decode("ascii"))
    return public_keys[0], public_keys[1]


def _make_phone(device_id: str, keys: tuple[str, str], name: str = "Test phone") -> Phone:
    """Build a phone value with the supplied public keys."""
    return Phone(
        device_id=device_id,
        device_key=keys[0],
        approval_key=keys[1],
        name=name,
    )


def _rewrite_device(tmp_path: Path, **changes: object) -> None:
    """Change selected fields in the single device JSON test record."""
    path = next(tmp_path.glob("device-*.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")


def _load_phone_in_process(arguments: tuple[Path, str]) -> Phone | None:
    """Load a phone in a separate process for persistence testing."""
    state_dir, device_id = arguments
    return load_phone(state_dir, device_id)


def _consume_in_process(arguments: tuple[Path, str, str, int]) -> bool:
    """Consume a nonce in a separate process."""
    state_dir, device_id, nonce, timestamp = arguments
    return consume_nonce(state_dir, device_id, nonce, timestamp)


def test_phone_round_trip_reads_saved_public_keys(tmp_path: Path, phone_keys: tuple[str, str]) -> None:
    """A saved phone can be loaded again with exactly the same public values."""
    phone = _make_phone("phone-123", phone_keys)

    save_phone(tmp_path, phone)

    assert load_phone(tmp_path, "phone-123") == phone


def test_consume_nonce_persists_and_rejects_reuse(tmp_path: Path) -> None:
    """A valid nonce is recorded once and cannot be consumed again."""
    nonce = "abcdefghijklmnop"

    assert consume_nonce(tmp_path, "phone-123", nonce, 100) is True
    assert consume_nonce(tmp_path, "phone-123", nonce, 100) is False


def test_consume_nonce_rejects_invalid_value_without_device_file(tmp_path: Path) -> None:
    """An invalid nonce returns False and does not create a device record."""
    assert consume_nonce(tmp_path, "phone-123", "short", 100) is False
    assert not list(tmp_path.glob("device-*.json"))


def test_delete_phone_removes_phone_and_its_nonces(tmp_path: Path, phone_keys: tuple[str, str]) -> None:
    """Deleting a device removes both its phone record and consumed nonces."""
    phone = _make_phone("phone-123", phone_keys)
    nonce = "abcdefghijklmnop"
    save_phone(tmp_path, phone)
    assert consume_nonce(tmp_path, "phone-123", nonce, 100) is True

    delete_phone(tmp_path, "phone-123")

    assert load_phone(tmp_path, "phone-123") is None
    assert not list(tmp_path.glob("device-*.json"))
    assert consume_nonce(tmp_path, "phone-123", nonce, 200) is True


def test_cleanup_nonces_removes_only_entries_older_than_120_seconds(tmp_path: Path) -> None:
    """Cleanup scans every device and retains fresh and exactly-120-second nonces."""
    old_nonce = "abcdefghijklmnop"
    boundary_nonce = "qrstuvwxyzABCDEF"
    fresh_nonce = "123456789abcdefg"
    assert consume_nonce(tmp_path, "old-phone", old_nonce, 100) is True
    assert consume_nonce(tmp_path, "old-phone", boundary_nonce, 880) is True
    assert consume_nonce(tmp_path, "fresh-phone", fresh_nonce, 900) is True

    cleanup_nonces(tmp_path, 1000)

    assert consume_nonce(tmp_path, "old-phone", old_nonce, 1000) is True
    assert consume_nonce(tmp_path, "old-phone", boundary_nonce, 1000) is False
    assert consume_nonce(tmp_path, "fresh-phone", fresh_nonce, 1000) is False


def test_state_and_nonce_survive_a_new_process(tmp_path: Path, phone_keys: tuple[str, str]) -> None:
    """A new process reads the phone and rejects an already used nonce from disk."""
    phone = _make_phone("phone-123", phone_keys)
    nonce = "abcdefghijklmnop"
    save_phone(tmp_path, phone)
    assert consume_nonce(tmp_path, "phone-123", nonce, 100) is True

    with ProcessPoolExecutor(max_workers=1) as executor:
        loaded_phone = executor.submit(_load_phone_in_process, (tmp_path, "phone-123")).result(timeout=10)
        reused_nonce = executor.submit(_consume_in_process, (tmp_path, "phone-123", nonce, 200)).result(timeout=10)

    assert loaded_phone == phone
    assert reused_nonce is False


def test_concurrent_consume_nonce_has_exactly_one_winner(tmp_path: Path) -> None:
    """Two processes cannot both consume the same nonce."""
    arguments = [(tmp_path, "phone-123", "abcdefghijklmnop", 100)] * 2

    with ProcessPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(_consume_in_process, arguments))

    assert sorted(results) == [False, True]


def test_state_permissions_and_atomic_locked_writes(tmp_path: Path, phone_keys: tuple[str, str]) -> None:
    """Writes use a temporary file, atomic replace, flock and restrictive modes."""
    phone = _make_phone("phone-123", phone_keys)

    with (
        patch("homebotmanager.store.os.replace", wraps=os.replace) as replace_mock,
        patch("homebotmanager.store.fcntl.flock", wraps=fcntl.flock) as flock_mock,
    ):
        save_phone(tmp_path, phone)

    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in tmp_path.iterdir()} == {0o600}
    assert replace_mock.call_count == 1
    source = Path(replace_mock.call_args.args[0])
    destination = Path(replace_mock.call_args.args[1])
    assert source.parent == tmp_path
    assert source != destination
    assert source.exists() is False
    assert destination == next(tmp_path.glob("device-*.json"))
    assert flock_mock.call_count == 2


@pytest.mark.parametrize("field", ["device_key", "approval_key"])
def test_save_phone_rejects_invalid_public_keys(tmp_path: Path, phone_keys: tuple[str, str], field: str) -> None:
    """Neither phone key can be replaced by a non-public-key value."""
    phone = replace(_make_phone("phone-123", phone_keys), **{field: "not-a-public-key"})

    with pytest.raises(ValueError):
        save_phone(tmp_path, phone)

    assert not list(tmp_path.glob("device-*.json"))


def test_non_object_device_json_is_rejected(tmp_path: Path) -> None:
    """A JSON array cannot be accepted as a device-state object."""
    assert consume_nonce(tmp_path, "phone-123", "abcdefghijklmnop", 100) is True
    next(tmp_path.glob("device-*.json")).write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="State file must contain a JSON object"):
        load_phone(tmp_path, "phone-123")


def test_non_object_phone_state_is_rejected(tmp_path: Path) -> None:
    """A device phone field must be an object or null."""
    assert consume_nonce(tmp_path, "phone-123", "abcdefghijklmnop", 100) is True
    _rewrite_device(tmp_path, phone=[])

    with pytest.raises(ValueError, match="Phone state must be an object or null"):
        load_phone(tmp_path, "phone-123")


def test_non_object_nonce_state_is_rejected(tmp_path: Path) -> None:
    """A device nonce field must be an object before another nonce is consumed."""
    assert consume_nonce(tmp_path, "phone-123", "abcdefghijklmnop", 100) is True
    _rewrite_device(tmp_path, nonces=[])

    with pytest.raises(ValueError, match="Nonce state must be an object"):
        consume_nonce(tmp_path, "phone-123", "qrstuvwxyzABCDEF", 200)


def test_cleanup_nonces_keeps_completed_writes_after_later_failure(tmp_path: Path) -> None:
    """A later write error propagates without rolling back earlier cleaned files."""
    first = tmp_path / "device-aaa.json"
    second = tmp_path / "device-zzz.json"
    first_data = {"phone": None, "nonces": {"abcdefghijklmnop": 100}}
    second_data = {"phone": None, "nonces": {"qrstuvwxyzABCDEF": 100}}
    first.write_text(json.dumps(first_data), encoding="utf-8")
    second.write_text(json.dumps(second_data), encoding="utf-8")
    real_atomic_write = _atomic_write_json

    def fail_on_second(path: Path, data: dict[str, object]) -> None:
        """Fail the second device write after the first update completes."""
        if path == second:
            raise OSError("disk full")
        real_atomic_write(path, data)

    with (
        patch("homebotmanager.store.Path.glob", return_value=[first, second]),
        patch("homebotmanager.store._atomic_write_json", side_effect=fail_on_second),
        pytest.raises(OSError, match="disk full"),
    ):
        cleanup_nonces(tmp_path, 1000)

    assert json.loads(first.read_text(encoding="utf-8")) == {"phone": None, "nonces": {}}
    assert json.loads(second.read_text(encoding="utf-8")) == second_data


def test_lock_fdopen_failure_closes_descriptor(tmp_path: Path) -> None:
    """A lock stream wrapper failure does not leak its raw descriptor."""
    with (
        patch("homebotmanager.store.os.fdopen", side_effect=OSError("fdopen failed")),
        patch("homebotmanager.store.os.close", wraps=os.close) as close_mock,
        pytest.raises(OSError, match="fdopen failed"),
    ):
        load_phone(tmp_path, "phone-123")

    assert close_mock.call_count == 1


def test_atomic_write_fdopen_failure_closes_descriptor(tmp_path: Path) -> None:
    """A temporary stream wrapper failure closes the descriptor and removes the file."""
    with (
        patch("homebotmanager.store.os.fdopen", side_effect=OSError("fdopen failed")),
        patch("homebotmanager.store.os.close", wraps=os.close) as close_mock,
        pytest.raises(OSError, match="fdopen failed"),
    ):
        _atomic_write_json(tmp_path / "state.json", {})

    assert close_mock.call_count == 1
    assert not list(tmp_path.glob(".state.json.*"))


def test_atomic_write_fchmod_failure_closes_descriptor(tmp_path: Path) -> None:
    """A permission failure after wrapping still closes the temporary descriptor."""
    descriptor, temporary_name = tempfile.mkstemp(dir=tmp_path)
    temporary_path = Path(temporary_name)
    with (
        patch("homebotmanager.store.tempfile.mkstemp", return_value=(descriptor, temporary_name)),
        patch("homebotmanager.store.os.fchmod", side_effect=OSError("fchmod failed")),
        pytest.raises(OSError, match="fchmod failed"),
    ):
        _atomic_write_json(temporary_path, {})

    with pytest.raises(OSError):
        os.fstat(descriptor)
    assert temporary_path.exists() is False
