"""Tests for canonical request signing and signature validation."""

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from homebotmanager.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
    is_valid_nonce,
    is_valid_timestamp,
    load_public_key,
    verify_signature,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "signing_vectors.json"


def test_header_constants_match_the_request_contract() -> None:
    """The public header constants have the exact names required by the contract."""
    assert (DEVICE_HEADER, KEY_HEADER, TIME_HEADER, NONCE_HEADER, SIGNATURE_HEADER) == (
        "X-HomeBotManager-Device",
        "X-HomeBotManager-Key",
        "X-HomeBotManager-Time",
        "X-HomeBotManager-Nonce",
        "X-HomeBotManager-Signature",
    )


def _load_fixture() -> dict[str, Any]:
    """Load the shared public signing vectors from the test fixture."""
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _vector(name: str) -> dict[str, Any]:
    """Return one named vector from the shared fixture."""
    fixture = _load_fixture()
    return next(vector for vector in fixture["vectors"] if vector["name"] == name)


def _canonical_from_vector(vector: dict[str, Any], **changes: Any) -> bytes:
    """Build signing text from a fixture vector with optional field changes."""
    values = dict(vector)
    values.update(changes)
    return canonical_request(
        values["method"],
        values["path"],
        values["timestamp"],
        values["nonce"],
        values["body"].encode("utf-8"),
    )


def test_canonical_request_uses_five_exact_utf8_lines() -> None:
    """The canonical text preserves the raw path and hashes the UTF-8 body."""
    body = "Crème brûlée – test 日本".encode("utf-8")
    path = "/v1/chat/bot-planner?mode=raw&message=a%2Fb"
    nonce = "ABCDEFGHIJKLMNOP_1234-"

    result = canonical_request("post", path, 1700000060, nonce, body)

    expected = (
        "post".upper() + "\n" + path + "\n1700000060\n" + nonce + "\n" + hashlib.sha256(body).hexdigest()
    ).encode("utf-8")
    assert result == expected


def test_canonical_request_uses_the_empty_body_hash() -> None:
    """An empty body contributes the SHA-256 digest of the empty byte string."""
    result = canonical_request("GET", "/v1/status", 0, "0123456789abcdef", b"")

    assert result == (
        b"GET\n/v1/status\n0\n0123456789abcdef\n" b"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


@pytest.mark.parametrize("nonce", ["0123456789abcdef", "A" * 16, "A" * 64, "ABCDEFGHIJKLMNOP_1234-"])
def test_nonce_accepts_allowed_characters_and_length_boundaries(nonce: str) -> None:
    """Nonces contain only the specified alphabet and are 16 to 64 characters long."""
    assert is_valid_nonce(nonce) is True


@pytest.mark.parametrize(
    "nonce",
    ["", "a" * 15, "a" * 65, "abcdefghijklmnop!", "abcdefghijklmnop\n", "crèmebrûlée12345"],
)
def test_nonce_rejects_invalid_length_and_characters(nonce: str) -> None:
    """Short, long, non-ASCII and punctuation-containing nonces are rejected."""
    assert is_valid_nonce(nonce) is False


@pytest.mark.parametrize(
    ("timestamp", "now", "expected"),
    [
        (60, 0, True),
        (-60, 0, True),
        (0, 60, True),
        (0, -60, True),
        (61, 0, False),
        (-61, 0, False),
        (0, 61, False),
        (0, -61, False),
        (True, 0, False),
        (0, True, False),
    ],
)
def test_timestamp_accepts_only_the_inclusive_sixty_second_window(timestamp: int, now: int, expected: bool) -> None:
    """Both timestamp boundaries are inclusive and both 61-second errors are rejected."""
    assert is_valid_timestamp(timestamp, now) is expected


@pytest.mark.parametrize("name", ["empty_body", "utf8_body"])
def test_shared_signing_vectors_verify(name: str) -> None:
    """Both fixed public test vectors verify with their original canonical text."""
    fixture = _load_fixture()
    vector = _vector(name)

    result = verify_signature(fixture["public_key_b64"], vector["signature_b64"], _canonical_from_vector(vector))

    assert result is True


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("method", "DELETE"),
        ("path", "/v1/other?full=1&tag=a%2Fb"),
        ("path", "/v1/status?full=1&tag=a/b"),
        ("timestamp", 1700000001),
        ("nonce", "fedcba9876543210"),
        ("body", "changed body"),
    ],
)
def test_changing_each_signed_field_invalidates_the_signature(field: str, replacement: str | int) -> None:
    """Changing method, path, timestamp, nonce or body invalidates the fixed signature."""
    fixture = _load_fixture()
    vector = _vector("empty_body")
    changed_text = _canonical_from_vector(vector, **{field: replacement})

    result = verify_signature(fixture["public_key_b64"], vector["signature_b64"], changed_text)

    assert result is False


def test_canonical_request_preserves_query_order_and_encoding() -> None:
    """The path line retains query order and percent escapes without normalization."""
    path = "/v1/status?b=2&a=1%2F2"

    result = canonical_request("GET", path, 0, "0123456789abcdef", b"")

    assert result.split(b"\n")[1] == path.encode("ascii")


def test_utf8_vector_hashes_the_utf8_body() -> None:
    """The UTF-8 body fixture uses its UTF-8 bytes and the stored lowercase digest."""
    vector = _vector("utf8_body")
    body = vector["body"].encode("utf-8")

    assert vector["body_sha256"] == hashlib.sha256(body).hexdigest()
    assert _canonical_from_vector(vector).split(b"\n")[4] == vector["body_sha256"].encode("ascii")


def test_load_public_key_accepts_p256_subject_public_key_info() -> None:
    """A Base64 DER SubjectPublicKeyInfo P-256 key can be loaded."""
    key = load_public_key(_load_fixture()["public_key_b64"])

    assert isinstance(key, EllipticCurvePublicKey)
    assert key.curve.name == "secp256r1"


@pytest.mark.parametrize(
    "public_key_b64",
    ["not-base64!", base64.b64encode(b"not DER").decode("ascii")],
)
def test_load_public_key_rejects_invalid_base64_and_der(public_key_b64: str) -> None:
    """Malformed Base64 and non-DER public keys raise ValueError."""
    with pytest.raises(ValueError):
        load_public_key(public_key_b64)


def test_load_public_key_rejects_a_non_p256_curve() -> None:
    """A valid DER key on another elliptic curve is rejected."""
    private_key = ec.generate_private_key(ec.SECP384R1())
    public_key_b64 = base64.b64encode(
        private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode("ascii")

    with pytest.raises(ValueError, match="P-256"):
        load_public_key(public_key_b64)


@pytest.mark.parametrize(
    "signature_b64",
    ["not-base64!", base64.b64encode(b"not DER").decode("ascii")],
)
def test_verify_signature_rejects_invalid_signature_encoding(signature_b64: str) -> None:
    """Malformed Base64 and non-DER signatures return False."""
    fixture = _load_fixture()
    vector = _vector("empty_body")

    result = verify_signature(fixture["public_key_b64"], signature_b64, _canonical_from_vector(vector))

    assert result is False


def test_verify_signature_rejects_a_signature_for_different_text() -> None:
    """A valid DER signature does not authenticate different signed text."""
    fixture = _load_fixture()
    vector = _vector("empty_body")
    changed_text = _canonical_from_vector(vector) + b"\n"

    result = verify_signature(fixture["public_key_b64"], vector["signature_b64"], changed_text)

    assert result is False


@pytest.mark.parametrize(
    "public_key_b64",
    ["not-base64!", base64.b64encode(b"not DER").decode("ascii")],
)
def test_verify_signature_rejects_invalid_public_keys(public_key_b64: str) -> None:
    """Signature verification returns False instead of leaking key parsing errors."""
    vector = _vector("empty_body")

    result = verify_signature(public_key_b64, vector["signature_b64"], _canonical_from_vector(vector))

    assert result is False


def test_fixture_contains_only_public_test_material() -> None:
    """The shared fixture has a public key and no private-key fields in its schema."""
    fixture = _load_fixture()
    expected_vector_fields = {
        "name",
        "method",
        "path",
        "timestamp",
        "nonce",
        "body",
        "body_sha256",
        "signature_b64",
    }

    assert set(fixture) == {"public_key_b64", "vectors"}
    assert all(set(vector) == expected_vector_fields for vector in fixture["vectors"])
