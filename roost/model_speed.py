"""Read model slot state and calculate current token rates."""

import http.client
import json
import math
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, cast

from .bot_client import (
    BotError,
    _check_response_status,
    _close_http_error,
    _close_response,
    _get_opener,
    _read_body,
)
from .plug import _number


@dataclass(frozen=True)
class _Slot:
    """Validated values needed from one model server slot."""

    slot_id: object
    processing: bool
    written: float | None
    speed: float | None
    prompt_tokens: float | None
    reused: float | None
    prompt_ms: float | None


class _NotFound(Exception):
    """Internal signal for an HTTP 404 response."""


def _model_result(
    state: str | None,
    output_per_s: float | None,
    input_per_s: float | None,
    program: str | None,
) -> dict[str, object]:
    """Build the public model-speed result with its optional program."""
    return {
        "state": state,
        "output_per_s": output_per_s,
        "input_per_s": input_per_s,
        "program": program,
    }


def _written_tokens(item: dict[str, object]) -> float | None:
    """Read generated tokens or the llama-server next_token equivalent."""
    generated = _number(item.get("generated"))
    if generated is not None:
        return generated
    next_token = item.get("next_token")
    if isinstance(next_token, list):
        if not next_token:
            return None
        next_token = next_token[0]
    if not isinstance(next_token, dict):
        return None
    return _number(next_token.get("n_decoded"))


def _parse_slot(item: dict[str, object]) -> _Slot:
    """Extract one slot without rejecting unrelated missing fields."""
    return _Slot(
        slot_id=item.get("id"),
        processing=item.get("is_processing") is True,
        written=_written_tokens(item),
        speed=_number(item.get("tok_s")),
        prompt_tokens=_number(item.get("prompt_tokens")),
        reused=_number(item.get("reused")),
        prompt_ms=_number(item.get("prompt_ms")),
    )


def _read_json(
    url: str,
    path: str,
    opener: Callable[..., object] | None,
    *,
    raise_not_found: bool = False,
) -> object | None:
    """Fetch and decode one bounded JSON response."""
    try:
        request = urllib.request.Request(f"{url}{path}", method="GET")
        open_request = _get_opener(opener)
        response = cast(Any, open_request(request, timeout=1.0))
    except urllib.error.HTTPError as exc:
        _close_http_error(exc)
        if exc.code == 404 and raise_not_found:
            raise _NotFound from None
        return None
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError):
        return None

    try:
        status = getattr(response, "status", None)
        if status is None:
            getcode = getattr(response, "getcode", None)
            status = getcode() if getcode is not None else 200
        if raise_not_found and status == 404:
            raise _NotFound
        _check_response_status(response)
        body = _read_body(response)
        return json.loads(body.decode("utf-8"))
    except (BotError, OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, RecursionError):
        return None
    finally:
        with suppress(OSError, http.client.HTTPException):
            _close_response(response)


def _read_slots(
    url: str,
    opener: Callable[..., object] | None,
    *,
    raise_not_found: bool = False,
) -> list[_Slot] | None:
    """Fetch and validate one bounded GET /slots response."""
    data = _read_json(url, "/slots", opener, raise_not_found=raise_not_found)
    if data is None:
        return None
    if not isinstance(data, list) or not data or any(not isinstance(item, dict) for item in data):
        return None
    return [_parse_slot(item) for item in cast(list[dict[str, object]], data)]


def _slots_program(url: str, opener: Callable[..., object] | None) -> str | None:
    """Identify Basalt or llama-server from one models response."""
    data = _read_json(url, "/v1/models", opener)
    if not isinstance(data, dict):
        return None
    items = data.get("data")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        return None
    models = cast(list[dict[str, object]], items)
    if any(item.get("owned_by") == "basalt" for item in models):
        return "Basalt"
    return "llama-server"


def _ollama_speed(url: str, opener: Callable[..., object] | None) -> dict[str, object]:
    """Read Ollama version and loaded-model state without inventing rates."""
    version_data = _read_json(url, "/api/version", opener)
    version = version_data.get("version") if isinstance(version_data, dict) else None
    if not isinstance(version, str) or not version:
        return _model_result(None, None, None, None)

    ps_data = _read_json(url, "/api/ps", opener)
    models = ps_data.get("models") if isinstance(ps_data, dict) else None
    if not isinstance(models, list):
        return _model_result(None, None, None, "Ollama")
    if not models:
        return _model_result("idle", 0.0, None, "Ollama")
    return _model_result("loaded", None, None, "Ollama")


def _is_writing(slot: _Slot) -> bool:
    """Return whether a processing slot has written at least one token."""
    return slot.processing and slot.written is not None and slot.written > 0


def _state(slots: list[_Slot]) -> str:
    """Summarize the first read without changing it after fallback reads."""
    if any(_is_writing(slot) for slot in slots):
        return "writing"
    if any(slot.processing for slot in slots):
        return "reading"
    return "idle"


def _input_rate(slots: list[_Slot]) -> float | None:
    """Calculate current prompt reading speed from eligible writing slots."""
    token_total = 0.0
    seconds_total = 0.0
    for slot in slots:
        if not _is_writing(slot):
            continue
        if slot.prompt_tokens is None or slot.reused is None or slot.prompt_ms is None:
            continue
        if slot.prompt_ms <= 0 or slot.prompt_tokens <= slot.reused:
            continue
        token_total += slot.prompt_tokens - slot.reused
        seconds_total += slot.prompt_ms / 1000.0
    if seconds_total <= 0:
        return None
    return token_total / seconds_total


def _fallback_rates(first_slots: list[_Slot], second_slots: list[_Slot], elapsed: float) -> list[float]:
    """Calculate usable token-increment rates for slots missing tok_s."""
    rates: list[float] = []
    for first in first_slots:
        if first.slot_id is None or first.written is None:
            continue
        second = next((slot for slot in second_slots if slot.slot_id == first.slot_id), None)
        if second is None or not _is_writing(second) or second.written is None:
            continue
        increment = second.written - first.written
        if increment < 0:
            continue
        rates.append(increment / elapsed)
    return rates


def _sum_rates(rates: list[float]) -> float | None:
    """Return a sum only when at least one rate was computed."""
    return sum(rates) if rates else None


def _output_rate(
    url: str,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    opener: Callable[..., object] | None,
    writing_slots: list[_Slot],
) -> float | None:
    """Combine direct tok_s values with one optional fallback read."""
    rates = [slot.speed for slot in writing_slots if slot.speed is not None]
    missing = [slot for slot in writing_slots if slot.speed is None]
    if missing:
        first_time = clock()
        sleep(0.5)
        second_slots = _read_slots(url, opener)
        if second_slots is not None:
            elapsed = clock() - first_time
            if math.isfinite(elapsed) and elapsed > 0:
                rates.extend(_fallback_rates(missing, second_slots, elapsed))
    return _sum_rates(rates)


def _unavailable() -> dict[str, object]:
    """Return the safe public shape for an unavailable model server."""
    return _model_result(None, None, None, None)


def read_model_speed(
    url: str,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    opener: Callable[..., object] | None = None,
) -> dict[str, object] | None:
    """Read current model state and token rates without retaining results."""
    if not url:
        return None
    try:
        slots = _read_slots(url, opener, raise_not_found=True)
    except _NotFound:
        return _ollama_speed(url, opener)
    if slots is None:
        return _unavailable()

    state = _state(slots)
    writing_slots = [slot for slot in slots if _is_writing(slot)]
    if writing_slots:
        output_rate = _output_rate(url, sleep, clock, opener, writing_slots)
        input_rate = _input_rate(writing_slots)
    else:
        output_rate = 0.0
        input_rate = None
    program = _slots_program(url, opener)
    return _model_result(state, output_rate, input_rate, program)
