"""Tests for pairing-code creation, validation and PC commands."""

import base64
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from homebotmanager.__main__ import main
from homebotmanager.pairing import create_pairing_code, register_phone, validate_pairing
from homebotmanager.store import PairingState, Phone, load_pairing_state, load_phone, save_phone

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "signing_vectors.json"


@pytest.fixture(name="pairing_keys")
def pairing_keys_fixture() -> tuple[str, str]:
    """Return two distinct public P-256 keys for pairing tests."""
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    device_key = cast(str, fixture["public_key_b64"])
    private_key = ec.generate_private_key(ec.SECP256R1())
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    approval_key = base64.b64encode(der_key).decode("ascii")
    return device_key, approval_key


@pytest.fixture(name="valid_phone")
def valid_phone_fixture(pairing_keys: tuple[str, str]) -> Phone:
    """Build a valid phone with distinct public keys."""
    return Phone(
        device_id="phone-123",
        device_key=pairing_keys[0],
        approval_key=pairing_keys[1],
        name="Test phone",
    )


@pytest.fixture(name="cli_config")
def cli_config_fixture(tmp_path: Path) -> Path:
    """Create an isolated absolute TOML configuration for CLI tests."""
    path = tmp_path / "homebotmanager.toml"
    path.write_text(
        'host = "127.0.0.1"\n'
        "port = 8650\n"
        f"bots_dir = \"{tmp_path / 'bots'}\"\n"
        f"state_dir = \"{tmp_path / 'state'}\"\n",
        encoding="utf-8",
    )
    return path


def _digest(code: str) -> str:
    """Return the persisted SHA-256 digest for a code."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def test_create_pairing_code_replaces_previous_and_persists_only_metadata(tmp_path: Path) -> None:
    """A new code atomically replaces the old hash and stores no raw code."""
    choices = ["A"] * 10 + ["B"] * 10
    with patch("homebotmanager.pairing.secrets.choice", side_effect=choices):
        first = create_pairing_code(tmp_path, now=100)
        second = create_pairing_code(tmp_path, now=200)

    assert first == "A" * 10
    assert second == "B" * 10
    expected = PairingState(code_hash=_digest(second), created_at=200, failures=0)
    assert load_pairing_state(tmp_path) == expected
    pairing_text = (tmp_path / "pairing.json").read_text(encoding="utf-8")
    assert json.loads(pairing_text) == {
        "code_hash": _digest(second),
        "created_at": 200,
        "failures": 0,
    }
    assert first not in pairing_text
    assert second not in pairing_text


def test_create_pairing_code_uses_ten_unambiguous_characters(tmp_path: Path) -> None:
    """Generated codes have the required length and exclude confusing characters."""
    code = create_pairing_code(tmp_path, now=100)

    assert len(code) == 10
    assert set(code).issubset(set("ABCDEFGHJKMNPQRSTUVWXYZ23456789"))
    assert set(code).isdisjoint(set("0O1IL"))


@pytest.mark.parametrize("name", ["", "x" * 41])
def test_validate_pairing_rejects_names_outside_limits(name: str, pairing_keys: tuple[str, str]) -> None:
    """Names shorter than one character or longer than forty are rejected."""
    with pytest.raises(ValueError, match="name must contain 1 to 40 characters"):
        validate_pairing(name, pairing_keys[0], pairing_keys[1])


@pytest.mark.parametrize("name", ["x", "x" * 40])
def test_validate_pairing_accepts_name_boundaries(name: str, pairing_keys: tuple[str, str]) -> None:
    """Names of exactly one and forty characters are accepted."""
    assert validate_pairing(name, pairing_keys[0], pairing_keys[1]) is None


def test_validate_pairing_rejects_identical_keys(pairing_keys: tuple[str, str]) -> None:
    """Device and approval keys must be different public keys."""
    with pytest.raises(ValueError, match="must be different"):
        validate_pairing("Test phone", pairing_keys[0], pairing_keys[0])


@pytest.mark.parametrize("field", ["device_key", "approval_key"])
def test_validate_pairing_rejects_same_key_with_noncanonical_base64(field: str, pairing_keys: tuple[str, str]) -> None:
    """Different Base64 spellings of one public key are rejected in both positions."""
    original = pairing_keys[0]
    last_character = len(original.rstrip("=")) - 1
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    replacement = alphabet[alphabet.index(original[last_character]) ^ 1]
    noncanonical = original[:last_character] + replacement + original[last_character + 1 :]
    assert noncanonical != original
    assert base64.b64decode(noncanonical, validate=True) == base64.b64decode(original, validate=True)
    keys = {"device_key": original, "approval_key": original}
    keys[field] = noncanonical

    with pytest.raises(ValueError, match="must be different"):
        validate_pairing("Test phone", keys["device_key"], keys["approval_key"])


@pytest.mark.parametrize("field", ["device_key", "approval_key"])
def test_validate_pairing_rejects_invalid_public_keys(field: str, pairing_keys: tuple[str, str]) -> None:
    """Each key position rejects malformed Base64 public-key input."""
    keys = {"device_key": pairing_keys[0], "approval_key": pairing_keys[1]}
    keys[field] = "not-a-public-key"

    with pytest.raises(ValueError, match="Invalid public key Base64"):
        validate_pairing("Test phone", keys["device_key"], keys["approval_key"])


@pytest.mark.parametrize("field", ["device_key", "approval_key"])
def test_validate_pairing_rejects_non_p256_public_key(field: str, pairing_keys: tuple[str, str]) -> None:
    """Each key position rejects a valid DER public key on another curve."""
    private_key = ec.generate_private_key(ec.SECP384R1())
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    other_curve_key = base64.b64encode(der_key).decode("ascii")
    keys = {"device_key": pairing_keys[0], "approval_key": pairing_keys[1]}
    keys[field] = other_curve_key

    with pytest.raises(ValueError, match="Public key must use the P-256 curve"):
        validate_pairing("Test phone", keys["device_key"], keys["approval_key"])


def test_register_phone_consumes_code_and_saves_public_phone(tmp_path: Path, valid_phone: Phone) -> None:
    """Registration delegates to pair_phone and persists only the public phone."""
    code = create_pairing_code(tmp_path, now=100)

    assert register_phone(tmp_path, code, valid_phone, now=200) is True

    assert load_phone(tmp_path, "phone-123") == valid_phone
    assert load_pairing_state(tmp_path) is None
    assert register_phone(tmp_path, code, valid_phone, now=200) is False
    device_text = next(tmp_path.glob("device-*.json")).read_text(encoding="utf-8")
    assert json.loads(device_text) == {
        "phone": {
            "device_id": "phone-123",
            "device_key": valid_phone.device_key,
            "approval_key": valid_phone.approval_key,
            "name": "Test phone",
        },
        "nonces": {},
    }


def test_register_phone_wrong_code_returns_false_and_counts_failure(tmp_path: Path, valid_phone: Phone) -> None:
    """A wrong code is handled by pair_phone without saving the phone."""
    code = create_pairing_code(tmp_path, now=100)

    assert register_phone(tmp_path, "wrong-code", valid_phone, now=200) is False

    state = load_pairing_state(tmp_path)
    assert state == PairingState(code_hash=_digest(code), created_at=100, failures=1)
    assert load_phone(tmp_path, "phone-123") is None


def test_register_phone_validates_before_consuming_code(tmp_path: Path, valid_phone: Phone) -> None:
    """Invalid phone data raises before the pairing code is consumed."""
    code = create_pairing_code(tmp_path, now=100)
    invalid_phone = replace(valid_phone, device_key="not-a-public-key")

    with pytest.raises(ValueError, match="Invalid public key Base64"):
        register_phone(tmp_path, code, invalid_phone, now=200)

    assert load_pairing_state(tmp_path) == PairingState(code_hash=_digest(code), created_at=100, failures=0)
    assert load_phone(tmp_path, "phone-123") is None


def test_pair_command_creates_code_from_config(cli_config: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The pair PC command prints a code persisted with the configured state."""
    with patch("homebotmanager.pairing.time.time", return_value=1000):
        result = main(["pair", "--config", str(cli_config)])

    captured = capsys.readouterr()
    code = captured.out.strip()
    assert result == 0
    assert len(code) == 10
    assert captured.err == ""
    assert load_pairing_state(cli_config.parent / "state") == PairingState(
        code_hash=_digest(code), created_at=1000, failures=0
    )


def test_revoke_command_deletes_phone_from_config(
    cli_config: Path, valid_phone: Phone, capsys: pytest.CaptureFixture[str]
) -> None:
    """The revoke PC command removes the requested phone from disk."""
    state_dir = cli_config.parent / "state"
    save_phone(state_dir, valid_phone)
    assert load_phone(state_dir, "phone-123") == valid_phone

    result = main(["revoke", "phone-123", "--config", str(cli_config)])

    captured = capsys.readouterr()
    assert result == 0
    assert captured.out == ""
    assert captured.err == ""
    assert load_phone(state_dir, "phone-123") is None
