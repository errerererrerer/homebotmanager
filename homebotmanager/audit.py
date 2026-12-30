"""Locked JSON-lines audit events without message bodies or credentials."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from .store import _locked_state, load_phone

AuditWriter = Callable[[str, str, str, str], None]

_ACTIONS = frozenset({"pair", "revoke", "mode", "chat", "approval"})
_RESULTS = frozenset({"requested", "paired"})


def _validate_event(action: str, result: str) -> None:
    """Reject unsupported event names before reading or writing state."""
    if action not in _ACTIONS:
        raise ValueError("invalid action")
    if result not in _RESULTS:
        raise ValueError("invalid result")


def _phone_name(state_dir: Path, device_id: str) -> str:
    """Resolve the display name before taking the append lock."""
    if device_id == "cli":
        return "cli"
    phone = load_phone(state_dir, device_id)
    return "" if phone is None else phone.name


def write_audit(state_dir: Path, device_id: str, action: str, target: str, result: str) -> None:
    """Append one complete audit record while holding the shared state lock."""
    _validate_event(action, result)
    record = {
        "time": int(time.time()),
        "device_id": device_id,
        "phone": _phone_name(state_dir, device_id),
        "action": action,
        "target": target,
        "result": result,
    }
    payload = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    with _locked_state(state_dir) as directory:
        descriptor = os.open(directory / "audit.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            written = os.write(descriptor, payload)
            if written != len(payload):
                raise OSError("short write to audit log")
        finally:
            os.close(descriptor)
