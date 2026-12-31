"""Read-only verification of saved approval decisions."""

import base64
import binascii
import json
from pathlib import Path
from typing import cast

from .approvals import _ORDER_ID, _read_file
from .decisions import DecisionRequest
from .security import canonical_request, is_valid_nonce, is_valid_timestamp, verify_signature
from .store import Phone, load_phone


class InvalidDecision(Exception):
    """Raised when a saved decision cannot be verified safely."""


def _read_decision(path: Path) -> tuple[dict[str, object] | None, str | None]:
    """Read one bounded regular file and normalize all unsafe input errors."""
    try:
        raw = _read_file(path)
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        return None, "unable to read decision file"
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None, "invalid decision JSON"
    if not isinstance(value, dict):
        return None, "decision must be a JSON object"
    return cast(dict[str, object], value), None


def _parse_signed_body(value: object) -> tuple[DecisionRequest, bytes] | None:
    """Decode and validate the signed body without trusting record fields."""
    if not isinstance(value, str):
        return None
    try:
        body = base64.b64decode(value, validate=True)
    except (binascii.Error, TypeError, ValueError):
        return None
    try:
        payload = DecisionRequest.model_validate_json(body)
    except (ValueError, RecursionError):
        return None
    return payload, body


def _validate_identity(record: dict[str, object], order_id: str) -> None:
    """Check the record identity and the signed request metadata."""
    if (
        record.get("id") != order_id
        or record.get("method") != "POST"
        or record.get("path") != f"/v1/approvals/{order_id}"
    ):
        raise InvalidDecision("decision request does not match")
    nonce = record.get("nonce")
    device_id = record.get("device_id")
    signature = record.get("signature")
    if (
        not isinstance(nonce, str)
        or not is_valid_nonce(nonce)
        or not isinstance(device_id, str)
        or not device_id
        or not isinstance(signature, str)
    ):
        raise InvalidDecision("invalid decision request fields")


def _validated_times(record: dict[str, object]) -> tuple[int, int]:
    """Check the request time against the decision time in the saved record."""
    timestamp = record.get("time")
    decided_at = record.get("decided_at")
    if not is_valid_timestamp(timestamp, decided_at):
        raise InvalidDecision("invalid decision timestamp")
    return cast(int, timestamp), cast(int, decided_at)


def _current_phone(state_dir: Path, device_id: object) -> Phone:
    """Load the currently paired phone or normalize state and lookup errors."""
    if not isinstance(device_id, str) or not device_id:
        raise InvalidDecision("invalid decision request fields")
    phone: Phone | None = None
    failed = False
    try:
        phone = load_phone(state_dir, device_id)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        failed = True
    if failed:
        raise InvalidDecision("unable to load paired phone")
    if (
        phone is None
        or phone.device_id != device_id
        or not isinstance(phone.name, str)
        or not isinstance(phone.approval_key, str)
    ):
        raise InvalidDecision("phone is not paired")
    return phone


def _verify_record_signature(phone: Phone, record: dict[str, object], body: bytes) -> None:
    """Verify the approval-key signature over the exact saved request bytes."""
    method = cast(str, record.get("method"))
    path = cast(str, record.get("path"))
    timestamp = cast(int, record.get("time"))
    nonce = cast(str, record.get("nonce"))
    signature = cast(str, record.get("signature"))
    valid = False
    try:
        signed_text = canonical_request(method, path, timestamp, nonce, body)
        valid = verify_signature(phone.approval_key, signature, signed_text)
    except (binascii.Error, TypeError, ValueError):
        valid = False
    if not valid:
        raise InvalidDecision("invalid decision signature")


def load_verified_decision(state_dir: Path, order_id: str) -> dict[str, object] | None:
    """Return one verified public decision, or None only when its file is absent."""
    if not isinstance(order_id, str) or _ORDER_ID.fullmatch(order_id) is None:
        raise InvalidDecision("invalid decision id")
    record, error = _read_decision(state_dir / "decisions" / f"{order_id}.json")
    if error is not None:
        raise InvalidDecision(error)
    if record is None:
        return None
    _validate_identity(record, order_id)
    _timestamp, decided_at = _validated_times(record)
    parsed = _parse_signed_body(record.get("body_base64"))
    if parsed is None:
        raise InvalidDecision("invalid signed decision body")
    payload, body = parsed
    if (
        record.get("decision") != payload.decision
        or record.get("plan") != payload.plan
        or record.get("groups") != payload.groups
        or record.get("plan_sha256") != payload.plan_sha256
    ):
        raise InvalidDecision("signed fields do not match")
    phone = _current_phone(state_dir, record.get("device_id"))
    _verify_record_signature(phone, record, body)
    return {
        "id": order_id,
        "decision": payload.decision,
        "plan": payload.plan,
        "groups": payload.groups,
        "plan_sha256": payload.plan_sha256,
        "decided_at": decided_at,
        "phone": phone.name,
    }
