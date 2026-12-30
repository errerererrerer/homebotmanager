"""Persistent, locked phone, pairing and nonce state for homebotmanager."""

import fcntl
import hashlib
import hmac
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO, cast

from .security import is_valid_nonce, load_public_key


@dataclass
class Phone:
    """Public keys and display name for one paired phone."""

    device_id: str
    device_key: str
    approval_key: str
    name: str


@dataclass
class PairingState:
    """Persistent metadata for a one-time pairing code."""

    code_hash: str
    created_at: int
    failures: int


def _device_path(state_dir: Path, device_id: str) -> Path:
    """Return a safe per-device filename without exposing the device ID."""
    digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
    return state_dir / f"device-{digest}.json"


def _conversation_directory(state_dir: Path, device_id: str) -> Path:
    """Return the private conversation directory for one device."""
    digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
    return state_dir / "conversations" / digest


def _fdopen(descriptor: int, mode: str) -> TextIO:
    """Wrap a descriptor and close it if the stream wrapper cannot be created."""
    stream: TextIO | None = None
    try:
        stream = cast(TextIO, os.fdopen(descriptor, mode, encoding="utf-8"))
        return stream
    finally:
        if stream is None:
            os.close(descriptor)


@contextmanager
def _locked_state(state_dir: Path) -> Iterator[Path]:
    """Serialize store operations with an inter-process exclusive lock."""
    directory = Path(state_dir)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    lock_path = directory / ".lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    with _fdopen(descriptor, "r+") as lock_file:
        os.fchmod(lock_file.fileno(), 0o600)
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield directory
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _read_json(path: Path) -> dict[str, object]:
    """Read a JSON object, returning an empty mapping when it is absent."""
    try:
        stream = path.open("r", encoding="utf-8")
    except FileNotFoundError:
        return {}
    with stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"State file must contain a JSON object: {path}")
    return cast(dict[str, object], value)


def _atomic_write_json(path: Path, data: dict[str, object]) -> None:
    """Write JSON through a mode-0600 temporary file and atomic replacement."""
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with _fdopen(descriptor, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _read_device(path: Path) -> dict[str, object]:
    """Read one device record and supply defaults for new records."""
    data = _read_json(path)
    if not data:
        return {"phone": None, "nonces": {}}
    data.setdefault("phone", None)
    data.setdefault("nonces", {})
    return data


def _phone_to_data(phone: Phone) -> dict[str, object]:
    """Serialize only the public phone fields."""
    return {
        "device_id": phone.device_id,
        "device_key": phone.device_key,
        "approval_key": phone.approval_key,
        "name": phone.name,
    }


def _validate_phone_keys(phone: Phone) -> None:
    """Require both phone keys to use the group 2 public-key format."""
    load_public_key(phone.device_key)
    load_public_key(phone.approval_key)


def _phone_from_data(value: object) -> Phone | None:
    """Deserialize and validate an optional phone record."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Phone state must be an object or null")
    phone = Phone(
        device_id=cast(str, value["device_id"]),
        device_key=cast(str, value["device_key"]),
        approval_key=cast(str, value["approval_key"]),
        name=cast(str, value["name"]),
    )
    _validate_phone_keys(phone)
    return phone


def load_phone(state_dir: Path, device_id: str) -> Phone | None:
    """Load the current phone record from disk, or return None when absent."""
    with _locked_state(state_dir) as directory:
        data = _read_device(_device_path(directory, device_id))
        return _phone_from_data(data["phone"])


def _save_phone_unlocked(directory: Path, phone: Phone) -> None:
    """Save a phone while the caller holds the state lock."""
    _validate_phone_keys(phone)
    path = _device_path(directory, phone.device_id)
    data = _read_device(path)
    data["phone"] = _phone_to_data(phone)
    _atomic_write_json(path, data)


def save_phone(state_dir: Path, phone: Phone) -> None:
    """Validate and atomically save a phone while preserving its nonces."""
    with _locked_state(state_dir) as directory:
        _save_phone_unlocked(directory, phone)


def _pairing_path(state_dir: Path) -> Path:
    """Return the single pairing-metadata file path."""
    return state_dir / "pairing.json"


def _pairing_to_data(state: PairingState) -> dict[str, object]:
    """Serialize only the permitted pairing metadata fields."""
    return {
        "code_hash": state.code_hash,
        "created_at": state.created_at,
        "failures": state.failures,
    }


def _pairing_from_data(data: dict[str, object]) -> PairingState:
    """Deserialize pairing metadata from its JSON object."""
    return PairingState(
        code_hash=cast(str, data["code_hash"]),
        created_at=cast(int, data["created_at"]),
        failures=cast(int, data["failures"]),
    )


def load_pairing_state(state_dir: Path) -> PairingState | None:
    """Load pairing metadata from disk, or return None when no code exists."""
    with _locked_state(state_dir) as directory:
        data = _read_json(_pairing_path(directory))
        if not data:
            return None
        return _pairing_from_data(data)


def save_pairing_state(state_dir: Path, state: PairingState) -> None:
    """Atomically replace the persistent pairing metadata."""
    with _locked_state(state_dir) as directory:
        _atomic_write_json(_pairing_path(directory), _pairing_to_data(state))


def _nonce_map(data: dict[str, object]) -> dict[str, int]:
    """Return the mutable nonce timestamp map from a device record."""
    value = data.get("nonces", {})
    if not isinstance(value, dict):
        raise ValueError("Nonce state must be an object")
    return cast(dict[str, int], value)


def consume_nonce(state_dir: Path, device_id: str, nonce: str, timestamp: int) -> bool:
    """Atomically consume a valid nonce once and reject invalid or reused values."""
    with _locked_state(state_dir) as directory:
        if not is_valid_nonce(nonce):
            return False
        path = _device_path(directory, device_id)
        data = _read_device(path)
        nonces = _nonce_map(data)
        if nonce in nonces:
            return False
        nonces[nonce] = timestamp
        data["nonces"] = nonces
        _atomic_write_json(path, data)
        return True


def pair_phone(state_dir: Path, code_hash: str, phone: Phone, now: int) -> bool:
    """Consume a valid pairing code and save its phone under one lock."""
    with _locked_state(state_dir) as directory:
        pairing_path = _pairing_path(directory)
        data = _read_json(pairing_path)
        if not data:
            return False
        state = _pairing_from_data(data)
        if now - state.created_at > 300 or state.failures >= 5:
            return False
        if not hmac.compare_digest(state.code_hash, code_hash):
            state.failures += 1
            _atomic_write_json(pairing_path, _pairing_to_data(state))
            return False
        _validate_phone_keys(phone)
        try:
            pairing_path.unlink()
        except FileNotFoundError:
            return False
        _save_phone_unlocked(directory, phone)
        return True


def delete_phone(state_dir: Path, device_id: str) -> None:
    """Delete a device record, its nonces and all saved conversations."""
    with _locked_state(state_dir) as directory:
        _device_path(directory, device_id).unlink(missing_ok=True)
        try:
            shutil.rmtree(_conversation_directory(directory, device_id))
        except FileNotFoundError:
            pass


def cleanup_nonces(state_dir: Path, now: int) -> None:
    """Remove nonce timestamps older than 120 seconds from every device."""
    with _locked_state(state_dir) as directory:
        updates: list[tuple[Path, dict[str, object]]] = []
        for path in directory.glob("device-*.json"):
            data = _read_json(path)
            nonces = _nonce_map(data)
            fresh_nonces = {nonce: timestamp for nonce, timestamp in nonces.items() if now - timestamp <= 120}
            if fresh_nonces != nonces:
                data["nonces"] = fresh_nonces
                updates.append((path, data))
        for path, data in updates:
            _atomic_write_json(path, data)
