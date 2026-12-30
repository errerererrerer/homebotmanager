"""Canonical request signing helpers for homebotmanager."""

import base64
import hashlib
import re
import time
from typing import NoReturn

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key
from fastapi import Request

from .config import Settings

DEVICE_HEADER = "X-HomeBotManager-Device"
KEY_HEADER = "X-HomeBotManager-Key"
TIME_HEADER = "X-HomeBotManager-Time"
NONCE_HEADER = "X-HomeBotManager-Nonce"
SIGNATURE_HEADER = "X-HomeBotManager-Signature"

_NONCE_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,64}")


def _is_integer(value: object) -> bool:
    """Return whether a value is an integer, excluding booleans."""
    return isinstance(value, int) and not isinstance(value, bool)


def canonical_request(method: str, path: str, timestamp: int, nonce: str, body: bytes) -> bytes:
    """Return the five-line UTF-8 text covered by a request signature."""
    body_hash = hashlib.sha256(body).hexdigest()
    lines = [method.upper(), path, str(timestamp), nonce, body_hash]
    return "\n".join(lines).encode("utf-8")


def is_valid_nonce(nonce: str) -> bool:
    """Return whether a nonce uses the allowed alphabet and length limits."""
    return isinstance(nonce, str) and _NONCE_PATTERN.fullmatch(nonce) is not None


def is_valid_timestamp(timestamp: int, now: int) -> bool:
    """Return whether a timestamp is within the inclusive 60-second window."""
    if not _is_integer(timestamp) or not _is_integer(now):
        return False
    return abs(now - timestamp) <= 60


def _decode_base64(value: str, field: str) -> bytes:
    """Decode strict Base64 and normalize malformed input to ValueError."""
    try:
        return base64.b64decode(value, validate=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {field} Base64") from exc


def load_public_key(public_key_b64: str) -> EllipticCurvePublicKey:
    """Load a Base64 DER SubjectPublicKeyInfo key and require P-256."""
    der_bytes = _decode_base64(public_key_b64, "public key")
    try:
        public_key = load_der_public_key(der_bytes)
    except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
        raise ValueError("Invalid public key DER") from exc
    if not isinstance(public_key, EllipticCurvePublicKey) or public_key.curve.name != "secp256r1":
        raise ValueError("Public key must use the P-256 curve")
    return public_key


def verify_signature(public_key_b64: str, signature_b64: str, signed_text: bytes) -> bool:
    """Verify a Base64 DER ECDSA P-256 SHA-256 signature without raising parse errors."""
    try:
        public_key = load_public_key(public_key_b64)
        signature = _decode_base64(signature_b64, "signature")
        public_key.verify(signature, signed_text, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, TypeError, ValueError, UnsupportedAlgorithm):
        return False
    return True


class AuthenticationError(Exception):
    """Raised for an authentication failure without exposing its details to clients."""


def _unauthorized(reason: str) -> NoReturn:
    """Raise one controlled authentication exception with a safe log reason."""
    raise AuthenticationError(reason)


def _required_header(request: Request, name: str) -> str:
    """Return a non-empty signature header or reject the request."""
    value = request.headers.get(name)
    if value is None or value == "":
        _unauthorized("missing signature header")
    return value


def _parse_timestamp(value: str) -> int:
    """Parse a decimal Unix timestamp or reject the request."""
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise AuthenticationError("invalid timestamp") from exc


def _request_path(request: Request) -> str:
    """Return the raw path and query exactly as they were sent."""
    raw_path = request.scope.get("raw_path")
    if raw_path is None:
        raw_path = request.scope["path"].encode("utf-8")
    query_string = request.scope.get("query_string", b"")
    try:
        path = raw_path.decode("utf-8")
        query = query_string.decode("utf-8")
    except (AttributeError, UnicodeDecodeError) as exc:
        raise AuthenticationError("invalid raw path") from exc
    if query:
        path += "?" + query
    return path


def _request_body(request: Request) -> bytes:
    """Return the body cached by the authentication middleware."""
    body = getattr(request.state, "body", None)
    if not isinstance(body, bytes):
        _unauthorized("missing request body")
    return body


def _requires_approval(request: Request) -> bool:
    """Return whether a non-read method targets an approval-protected path."""
    if request.method in ("GET", "HEAD"):
        return False
    path = request.scope["path"]
    approval_prefixes = ("/v1/mode", "/v1/approvals")
    return any(path == prefix or path.startswith(prefix + "/") for prefix in approval_prefixes)


def verify_request(request: Request, settings: Settings) -> None:
    """Verify headers, time, phone key, signature and finally the one-time nonce."""
    device_id = _required_header(request, DEVICE_HEADER)
    key_id = _required_header(request, KEY_HEADER)
    timestamp_value = _required_header(request, TIME_HEADER)
    nonce = _required_header(request, NONCE_HEADER)
    signature = _required_header(request, SIGNATURE_HEADER)

    now = int(time.time())
    timestamp = _parse_timestamp(timestamp_value)
    if not is_valid_timestamp(timestamp, now):
        _unauthorized("invalid timestamp")

    store = request.app.state.store
    phone = store.load_phone(settings.state_dir, device_id)
    if phone is None:
        _unauthorized("unknown phone")
    if key_id not in ("device", "approval"):
        _unauthorized("invalid key selector")
    if _requires_approval(request) and key_id != "approval":
        _unauthorized("approval key required")
    public_key = phone.device_key if key_id == "device" else phone.approval_key
    signed_text = canonical_request(
        request.method,
        _request_path(request),
        timestamp,
        nonce,
        _request_body(request),
    )
    if not verify_signature(public_key, signature, signed_text):
        _unauthorized("invalid signature")
    if not is_valid_nonce(nonce):
        _unauthorized("invalid nonce")
    if not store.consume_nonce(settings.state_dir, device_id, nonce, timestamp):
        _unauthorized("reused nonce")
    store.cleanup_nonces(settings.state_dir, now)
