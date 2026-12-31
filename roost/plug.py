"""Read validated whole-computer power measurements from a plug file."""

import json
import math
from pathlib import Path


def _number(value: object) -> float | None:
    """Convert a JSON number to a finite, non-negative float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _read_object(path: Path) -> dict[str, object] | None:
    """Read a UTF-8 JSON object, returning None for expected input failures."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def read_plug(path: Path, now: float) -> dict[str, float | None] | None:
    """Return current watts, null watts for stale data, or None for invalid input."""
    data = _read_object(path)
    if data is None:
        return None
    watts = _number(data.get("watts"))
    measured_at = _number(data.get("time"))
    if watts is None or measured_at is None:
        return None
    if abs(now - measured_at) > 60.0:
        return {"watts": None}
    return {"watts": watts}
