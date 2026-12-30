"""Pairing-code creation, validation and phone registration."""

import hashlib
import secrets
import time
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .security import load_public_key
from .store import PairingState, Phone, pair_phone, save_pairing_state

PAIRING_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PAIRING_CODE_LENGTH = 10
PAIRING_TTL_SECONDS = 300


def _code_hash(code: str) -> str:
    """Return the SHA-256 digest persisted for a pairing code."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def create_pairing_code(state_dir: Path, now: int | None = None) -> str:
    """Create and persist a one-time code, replacing any previous code."""
    created_at = int(time.time()) if now is None else now
    code = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_CODE_LENGTH))
    state = PairingState(code_hash=_code_hash(code), created_at=created_at, failures=0)
    save_pairing_state(state_dir, state)
    return code


def validate_pairing(name: str, device_key: str, approval_key: str) -> None:
    """Validate a phone name and two distinct P-256 public keys."""
    if not isinstance(name, str) or not 1 <= len(name) <= 40:
        raise ValueError("name must contain 1 to 40 characters")
    if device_key == approval_key:
        raise ValueError("device_key and approval_key must be different")
    device_public_key = load_public_key(device_key)
    approval_public_key = load_public_key(approval_key)
    device_der = device_public_key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    approval_der = approval_public_key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    if device_der == approval_der:
        raise ValueError("device_key and approval_key must be different")


def register_phone(state_dir: Path, code: str, phone: Phone, now: int) -> bool:
    """Validate a phone and consume its pairing code through the store."""
    validate_pairing(phone.name, phone.device_key, phone.approval_key)
    return pair_phone(state_dir, _code_hash(code), phone, now)
