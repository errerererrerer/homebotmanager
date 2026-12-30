"""Tests for persistent pairing state and atomic phone pairing."""

import hashlib
import json
import stat
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from homebotmanager.store import Phone, PairingState, load_pairing_state, load_phone, pair_phone, save_pairing_state

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "signing_vectors.json"


@pytest.fixture(name="pairing_public_key")
def pairing_public_key_fixture() -> str:
    """Return the shared public P-256 key for pairing tests."""
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return cast(str, fixture["public_key_b64"])


@pytest.fixture(name="phone")
def phone_fixture(pairing_public_key: str) -> Phone:
    """Build a phone using only the shared public test key."""
    return Phone(
        device_id="phone-123",
        device_key=pairing_public_key,
        approval_key=pairing_public_key,
        name="Test phone",
    )


def _code_hash(code: str) -> str:
    """Return the SHA-256 digest persisted for a pairing code."""
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _pair_in_process(arguments: tuple[Path, str, Phone, int]) -> bool:
    """Pair a phone in a separate process."""
    state_dir, code_hash, phone, now = arguments
    return pair_phone(state_dir, code_hash, phone, now)


def test_pairing_state_round_trip_reads_saved_metadata_in_new_process(tmp_path: Path) -> None:
    """A new process loads exactly the persisted pairing metadata."""
    state = PairingState(code_hash=_code_hash("1234567890"), created_at=100, failures=2)

    save_pairing_state(tmp_path, state)

    with ProcessPoolExecutor(max_workers=1) as executor:
        loaded_state = executor.submit(load_pairing_state, tmp_path).result(timeout=10)
    assert loaded_state == state
    assert json.loads((tmp_path / "pairing.json").read_text(encoding="utf-8")) == {
        "code_hash": state.code_hash,
        "created_at": 100,
        "failures": 2,
    }


def test_pair_phone_consumes_boundary_code_once_and_saves_phone(tmp_path: Path, phone: Phone) -> None:
    """A code exactly 300 seconds old pairs once and cannot be reused."""
    code_hash = _code_hash("1234567890")
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=0))

    assert pair_phone(tmp_path, code_hash, phone, 400) is True

    assert load_phone(tmp_path, "phone-123") == phone
    assert load_pairing_state(tmp_path) is None
    assert pair_phone(tmp_path, code_hash, phone, 400) is False


def test_pair_phone_rejects_code_older_than_300_seconds(tmp_path: Path, phone: Phone) -> None:
    """An expired code cannot save a phone and remains unchanged."""
    code_hash = _code_hash("1234567890")
    state = PairingState(code_hash=code_hash, created_at=100, failures=0)
    save_pairing_state(tmp_path, state)

    assert pair_phone(tmp_path, code_hash, phone, 401) is False

    assert load_phone(tmp_path, "phone-123") is None
    assert load_pairing_state(tmp_path) == state


def test_pair_phone_wrong_code_increments_persisted_failures(tmp_path: Path, phone: Phone) -> None:
    """A wrong hash increments the failure count without saving a phone."""
    code_hash = _code_hash("1234567890")
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=1))

    assert pair_phone(tmp_path, _code_hash("wrong-code"), phone, 200) is False

    assert load_pairing_state(tmp_path) == PairingState(code_hash=code_hash, created_at=100, failures=2)
    assert load_phone(tmp_path, "phone-123") is None


def test_pair_phone_disables_code_after_five_wrong_attempts(tmp_path: Path, phone: Phone) -> None:
    """The fifth wrong attempt disables the code even for the correct hash."""
    code_hash = _code_hash("1234567890")
    wrong_hash = _code_hash("wrong-code")
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=0))

    for expected_failures in range(1, 6):
        assert pair_phone(tmp_path, wrong_hash, phone, 200) is False
        assert load_pairing_state(tmp_path) == PairingState(
            code_hash=code_hash, created_at=100, failures=expected_failures
        )

    assert pair_phone(tmp_path, code_hash, phone, 200) is False
    assert load_phone(tmp_path, "phone-123") is None


def test_pair_phone_rejects_pairing_removed_before_consumption(tmp_path: Path, phone: Phone) -> None:
    """A pairing file removed during validation cannot register a phone."""
    code_hash = _code_hash("1234567890")
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=0))

    def remove_pairing_code(_stored_hash: str, _provided_hash: str) -> bool:
        """Remove the pairing file and report a matching hash."""
        (tmp_path / "pairing.json").unlink()
        return True

    with patch("homebotmanager.store.hmac.compare_digest", side_effect=remove_pairing_code):
        assert pair_phone(tmp_path, code_hash, phone, 200) is False

    assert load_phone(tmp_path, "phone-123") is None
    assert load_pairing_state(tmp_path) is None


def test_pair_phone_rejects_invalid_phone_keys_without_consuming_code(tmp_path: Path, phone: Phone) -> None:
    """Invalid public keys raise before the pairing code is consumed."""
    code_hash = _code_hash("1234567890")
    state = PairingState(code_hash=code_hash, created_at=100, failures=0)
    save_pairing_state(tmp_path, state)
    invalid_phone = replace(phone, device_key="not-a-public-key")

    with pytest.raises(ValueError):
        pair_phone(tmp_path, code_hash, invalid_phone, 200)

    assert load_pairing_state(tmp_path) == state
    assert load_phone(tmp_path, "phone-123") is None


def test_pair_phone_phone_write_failure_consumes_code_without_rollback(tmp_path: Path, phone: Phone) -> None:
    """A phone-write error propagates and a retry cannot reuse the code."""
    code_hash = _code_hash("1234567890")
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=0))

    with (
        patch("homebotmanager.store._atomic_write_json", side_effect=OSError("phone write failed")),
        pytest.raises(OSError, match="phone write failed"),
    ):
        pair_phone(tmp_path, code_hash, phone, 200)

    assert load_pairing_state(tmp_path) is None
    assert pair_phone(tmp_path, code_hash, phone, 200) is False


def test_save_pairing_state_replaces_previous_state_and_removes_sensitive_fields(tmp_path: Path) -> None:
    """Replacing pairing state leaves only the hash, timestamp and failure count."""
    raw_code = "1234567890"
    first = PairingState(code_hash=_code_hash(raw_code), created_at=100, failures=0)
    second = PairingState(code_hash="b" * 64, created_at=200, failures=3)
    save_pairing_state(tmp_path, first)
    pairing_path = tmp_path / "pairing.json"
    contaminated = json.loads(pairing_path.read_text(encoding="utf-8"))
    contaminated.update({"code": raw_code, "private_key": "private", "signature": "signature"})
    pairing_path.write_text(json.dumps(contaminated), encoding="utf-8")

    save_pairing_state(tmp_path, second)

    pairing_text = pairing_path.read_text(encoding="utf-8")
    assert load_pairing_state(tmp_path) == second
    assert json.loads(pairing_text) == {
        "code_hash": second.code_hash,
        "created_at": 200,
        "failures": 3,
    }
    assert raw_code not in pairing_text
    assert "private_key" not in pairing_text
    assert "signature" not in pairing_text


def test_pairing_state_uses_restrictive_permissions(tmp_path: Path) -> None:
    """Pairing persistence keeps the state directory and file modes restrictive."""
    save_pairing_state(tmp_path, PairingState(code_hash="a" * 64, created_at=100, failures=0))

    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "pairing.json").stat().st_mode) == 0o600


def test_non_object_pairing_json_is_rejected(tmp_path: Path) -> None:
    """A JSON array cannot be accepted as pairing state."""
    (tmp_path / "pairing.json").write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="State file must contain a JSON object"):
        load_pairing_state(tmp_path)


def test_concurrent_pair_phone_has_one_winner_and_one_phone(tmp_path: Path, phone: Phone) -> None:
    """Two processes cannot pair the same code into two phone records."""
    code_hash = _code_hash("1234567890")
    phones = [phone, replace(phone, device_id="phone-456", name="Other phone")]
    save_pairing_state(tmp_path, PairingState(code_hash=code_hash, created_at=100, failures=0))
    arguments = [(tmp_path, code_hash, candidate, 200) for candidate in phones]

    with ProcessPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(_pair_in_process, arguments))

    assert sorted(results) == [False, True]
    assert load_pairing_state(tmp_path) is None
    assert len(list(tmp_path.glob("device-*.json"))) == 1
    winning_phone = phones[results.index(True)]
    losing_phone = phones[results.index(False)]
    assert load_phone(tmp_path, winning_phone.device_id) == winning_phone
    assert load_phone(tmp_path, losing_phone.device_id) is None
