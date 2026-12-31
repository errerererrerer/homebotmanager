"""Tests for model token rates read from the model server slots endpoint."""

import errno
import io
import json
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

import pytest

from roost.model_speed import read_model_speed

_URL = "http://127.0.0.1:8090"
_NULL_SPEED = {"state": None, "output_per_s": None, "input_per_s": None, "program": None}


class FakeResponse:
    """Minimal response double with bounded reads and close tracking."""

    def __init__(self, payload: bytes, status: int = 200) -> None:
        """Store a payload and HTTP status."""
        self.payload = payload
        self.status = status
        self.closed = False
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        """Return at most the requested number of payload bytes."""
        self.read_sizes.append(size)
        return self.payload[:size] if size >= 0 else self.payload

    def getcode(self) -> int:
        """Return the configured HTTP status."""
        return self.status

    def close(self) -> None:
        """Mark the response as closed."""
        self.closed = True


def _payload(*slots: dict[str, object]) -> bytes:
    """Encode slot objects as one JSON response body."""
    return json.dumps(list(slots)).encode("utf-8")


def _json_payload(value: object) -> bytes:
    """Encode one JSON value for a non-slot endpoint."""
    return json.dumps(value).encode("utf-8")


def _routed_opener(responses: dict[str, list[FakeResponse | Exception]]) -> Mock:
    """Serve queued responses for exact request URLs."""

    def open_request(request: urllib.request.Request, timeout: float) -> FakeResponse:
        if timeout != 1.0:
            raise AssertionError("Unexpected request timeout")
        queue = responses.get(request.full_url)
        if not queue:
            raise AssertionError(f"Unexpected URL: {request.full_url}")
        response = queue.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    return Mock(side_effect=open_request)


def _slots_opener(responses: list[FakeResponse | Exception], models: FakeResponse | Exception | None = None) -> Mock:
    """Serve slot responses and a valid models response by default."""
    if models is None:
        models = FakeResponse(_json_payload({"data": []}))
    return _routed_opener({f"{_URL}/slots": responses, f"{_URL}/v1/models": [models]})


def _not_found() -> urllib.error.HTTPError:
    """Create a closed-on-read HTTP 404 for the slots endpoint."""
    return urllib.error.HTTPError(f"{_URL}/slots", 404, "not found", {}, io.BytesIO(b"not found"))


def _request_urls(opener: Mock) -> list[str]:
    """Return requested URLs in their exact call order."""
    return [entry.args[0].full_url for entry in opener.call_args_list]


def test_empty_url_does_not_send_a_request() -> None:
    """An empty model address disables all model server activity."""
    opener = Mock()
    sleep = Mock()
    clock = Mock()

    assert read_model_speed("", sleep, clock, opener) is None
    opener.assert_not_called()
    sleep.assert_not_called()
    clock.assert_not_called()


@pytest.mark.parametrize(
    ("processing", "generated", "state"),
    [(False, 0, "idle"), (True, 0, "reading")],
)
def test_nonwriting_slots_return_zero_output(processing: bool, generated: int, state: str) -> None:
    """Idle and reading states have zero output and no input rate."""
    response = FakeResponse(_payload({"id": "0", "is_processing": processing, "generated": generated}))

    result = read_model_speed(_URL, Mock(), Mock(), _slots_opener([response]))

    assert result == {"state": state, "output_per_s": 0.0, "input_per_s": None, "program": "llama-server"}
    assert response.closed is True


def test_writing_slot_returns_direct_output_and_input_rates() -> None:
    """A writing slot exposes tok_s and its current prompt reading rate."""
    response = FakeResponse(
        _payload(
            {
                "id": "0",
                "is_processing": True,
                "tok_s": 86.5,
                "generated": 336,
                "prompt_tokens": 13525,
                "reused": 0,
                "prompt_ms": 4508.0,
            }
        )
    )
    opener = _slots_opener([response])

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "writing",
        "output_per_s": 86.5,
        "input_per_s": pytest.approx(13525 / 4.508),
        "program": "llama-server",
    }
    request = opener.call_args_list[0].args[0]
    assert request.full_url == f"{_URL}/slots"
    assert request.get_method() == "GET"
    assert opener.call_args_list[0].kwargs["timeout"] == 1.0
    assert opener.call_args_list[1].args[0].full_url == f"{_URL}/v1/models"
    assert response.read_sizes == [1024 * 1024 + 1]
    assert response.closed is True


def test_two_writing_slots_sum_direct_output_rates() -> None:
    """Direct output rates from all writing slots are added together."""
    response = FakeResponse(
        _payload(
            {"id": "0", "is_processing": True, "generated": 10, "tok_s": 10.0},
            {"id": "1", "is_processing": True, "generated": 20, "tok_s": 20.5},
        )
    )

    result = read_model_speed(_URL, Mock(), Mock(), _slots_opener([response]))

    assert result == {"state": "writing", "output_per_s": 30.5, "input_per_s": None, "program": "llama-server"}


@pytest.mark.parametrize("generated", [True, -1, float("nan")])
def test_invalid_generated_uses_next_token(generated: object) -> None:
    """An invalid generated number is treated as a missing field."""
    response = FakeResponse(
        _payload(
            {
                "id": "0",
                "is_processing": True,
                "generated": generated,
                "next_token": {"n_decoded": 5},
                "tok_s": 2.5,
            }
        )
    )

    result = read_model_speed(_URL, Mock(), Mock(), _slots_opener([response]))

    assert result == {"state": "writing", "output_per_s": 2.5, "input_per_s": None, "program": "llama-server"}


@pytest.mark.parametrize(
    ("prompt_tokens", "reused", "prompt_ms"),
    [(100, 0, 0), (100, 100, 4508), (100, 110, 4508), (100, 0, True)],
)
def test_input_rate_requires_valid_positive_prompt_values(
    prompt_tokens: object, reused: object, prompt_ms: object
) -> None:
    """Invalid or nonpositive prompt measurements produce a null input rate."""
    response = FakeResponse(
        _payload(
            {
                "id": "0",
                "is_processing": True,
                "generated": 1,
                "tok_s": 10.0,
                "prompt_tokens": prompt_tokens,
                "reused": reused,
                "prompt_ms": prompt_ms,
            }
        )
    )

    result = read_model_speed(_URL, Mock(), Mock(), _slots_opener([response]))

    assert result == {"state": "writing", "output_per_s": 10.0, "input_per_s": None, "program": "llama-server"}


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b"\xff",
        b'{"slots":[]}',
        b"[]",
        b"[1]",
        b" " * (1024 * 1024 + 1),
    ],
)
def test_invalid_payload_returns_null_fields(payload: bytes) -> None:
    """Malformed, wrong-shaped, empty and oversized bodies fail safely."""
    response = FakeResponse(payload)
    opener = _slots_opener([response])

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == _NULL_SPEED
    opener.assert_called_once()
    assert response.read_sizes == [1024 * 1024 + 1]
    assert response.closed is True


def test_non_200_response_returns_null_fields() -> None:
    """A normal response object with an error status is rejected."""
    response = FakeResponse(_payload(), status=500)
    opener = _slots_opener([response])

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == _NULL_SPEED
    opener.assert_called_once()
    assert not response.read_sizes
    assert response.closed is True


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(errno.ECONNREFUSED, "refused"),
        TimeoutError("timed out"),
        OSError("private network detail"),
    ],
)
def test_transport_errors_return_null_fields(error: Exception) -> None:
    """Connection and timeout failures do not escape or leak details."""
    opener = Mock(side_effect=error)

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == _NULL_SPEED
    opener.assert_called_once()
    assert "private" not in str(result)


def test_http_error_returns_null_fields_and_closes_the_body() -> None:
    """An HTTP error and its body are closed without exposing the error."""
    body = io.BytesIO(b"private failure")
    error = urllib.error.HTTPError(_URL, 500, "private failure", {}, body)
    opener = Mock(side_effect=error)

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == _NULL_SPEED
    opener.assert_called_once()
    assert error.closed is True
    assert body.closed is True
    assert "private" not in str(result)


@pytest.mark.parametrize(
    ("first_next", "second_next"),
    [
        ({"n_decoded": 100}, {"n_decoded": 140}),
        ([{"n_decoded": 100}], [{"n_decoded": 140}]),
    ],
)
def test_next_token_fallback_uses_two_reads(first_next: object, second_next: object) -> None:
    """A missing tok_s is calculated from next_token increments for the same id."""
    first = {"id": "0", "is_processing": True, "next_token": first_next}
    second = {"id": "0", "is_processing": True, "next_token": second_next}
    opener = _slots_opener([FakeResponse(_payload(first)), FakeResponse(_payload(second))])
    sleep = Mock()
    clock = Mock(side_effect=[10.0, 10.5])

    result = read_model_speed(_URL, sleep, clock, opener)

    assert result == {"state": "writing", "output_per_s": 80.0, "input_per_s": None, "program": "llama-server"}
    sleep.assert_called_once_with(0.5)
    assert clock.call_count == 2
    assert opener.call_count == 3


@pytest.mark.parametrize("tok_s", [float("nan"), True])
def test_invalid_tok_s_uses_the_second_read(tok_s: object) -> None:
    """NaN and boolean tok_s values are missing and trigger fallback measurement."""
    first = {"id": "0", "is_processing": True, "generated": 100, "tok_s": tok_s}
    second = {"id": "0", "is_processing": True, "generated": 140}
    opener = _slots_opener([FakeResponse(_payload(first)), FakeResponse(_payload(second))])

    result = read_model_speed(_URL, Mock(), Mock(side_effect=[10.0, 10.5]), opener)

    assert result == {"state": "writing", "output_per_s": 80.0, "input_per_s": None, "program": "llama-server"}


def test_failed_second_read_keeps_first_state_and_null_output() -> None:
    """A failed fallback read does not change the state from the first read."""
    first = {"id": "0", "is_processing": True, "generated": 100}
    opener = _slots_opener([FakeResponse(_payload(first)), OSError("private network detail")])

    result = read_model_speed(_URL, Mock(), Mock(return_value=10.0), opener)

    assert result == {"state": "writing", "output_per_s": None, "input_per_s": None, "program": "llama-server"}
    assert "private" not in str(result)


@pytest.mark.parametrize(
    "second_slots",
    [
        [{"id": "other", "is_processing": True, "generated": 140}],
        [{"id": "0", "is_processing": False, "generated": 140}],
        [{"id": "0", "is_processing": True, "generated": 90}],
    ],
)
def test_unusable_second_slot_is_skipped(second_slots: list[dict[str, object]]) -> None:
    """A disappeared, stopped or decreasing slot cannot provide a fallback speed."""
    first = {"id": "0", "is_processing": True, "generated": 100}
    opener = _slots_opener([FakeResponse(_payload(first)), FakeResponse(_payload(*second_slots))])

    result = read_model_speed(_URL, Mock(), Mock(side_effect=[10.0, 10.5]), opener)

    assert result == {"state": "writing", "output_per_s": None, "input_per_s": None, "program": "llama-server"}


def test_nonincreasing_clock_skips_fallback_speed() -> None:
    """A fallback rate requires a positive elapsed monotonic time."""
    first = {"id": "0", "is_processing": True, "generated": 100}
    second = {"id": "0", "is_processing": True, "generated": 140}
    opener = _slots_opener([FakeResponse(_payload(first)), FakeResponse(_payload(second))])

    result = read_model_speed(_URL, Mock(), Mock(side_effect=[10.0, 10.0]), opener)

    assert result == {"state": "writing", "output_per_s": None, "input_per_s": None, "program": "llama-server"}


def test_direct_speed_survives_a_failed_fallback_read() -> None:
    """A valid direct rate remains usable when another writer cannot be measured."""
    first = _payload(
        {"id": "0", "is_processing": True, "generated": 1, "tok_s": 5.0},
        {"id": "1", "is_processing": True, "generated": 100},
    )
    opener = _slots_opener([FakeResponse(first), OSError("second read failed")])

    result = read_model_speed(_URL, Mock(), Mock(return_value=10.0), opener)

    assert result == {"state": "writing", "output_per_s": 5.0, "input_per_s": None, "program": "llama-server"}


def test_default_opener_disables_proxy_and_redirects() -> None:
    """The default model request uses the same safe transport as bot requests."""
    response = FakeResponse(_payload({"id": "0", "is_processing": False}))
    with patch("roost.bot_client.urllib.request.build_opener") as build:
        build.return_value.open = _slots_opener([response])
        result = read_model_speed(_URL, Mock(), Mock())

    proxy, redirect = build.call_args.args
    assert isinstance(proxy, urllib.request.ProxyHandler)
    assert proxy.proxies == {}
    assert redirect.redirect_request() is None
    assert result == {"state": "idle", "output_per_s": 0.0, "input_per_s": None, "program": "llama-server"}


def test_response_without_status_uses_getcode() -> None:
    """A response without a status attribute still uses its getcode method."""
    response = FakeResponse(_payload({"id": "0", "is_processing": False}))
    del response.status
    response.getcode = Mock(return_value=200)
    opener = _slots_opener([response])

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {"state": "idle", "output_per_s": 0.0, "input_per_s": None, "program": "llama-server"}
    assert response.closed is True


def test_basalt_program_is_detected_from_models_response() -> None:
    """A basalt-owned model entry identifies the Basalt server."""
    slots_response = FakeResponse(_payload({"id": "0", "is_processing": False}))
    models_response = FakeResponse(_json_payload({"data": [{"owned_by": "basalt"}]}))
    opener = _slots_opener([slots_response], models_response)

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "idle",
        "output_per_s": 0.0,
        "input_per_s": None,
        "program": "Basalt",
    }
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/v1/models"]
    assert slots_response.closed is True
    assert models_response.closed is True


def test_llama_server_program_is_detected_from_models_response() -> None:
    """A valid non-Basalt models response identifies llama-server."""
    slots_response = FakeResponse(_payload({"id": "0", "is_processing": False}))
    models_response = FakeResponse(_json_payload({"data": [{"owned_by": "llama"}]}))
    opener = _slots_opener([slots_response], models_response)

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "idle",
        "output_per_s": 0.0,
        "input_per_s": None,
        "program": "llama-server",
    }
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/v1/models"]


def test_models_error_keeps_speed_and_null_program() -> None:
    """A models endpoint failure does not discard a valid slot speed."""
    slots_response = FakeResponse(_payload({"id": "0", "is_processing": True, "generated": 1, "tok_s": 12.5}))
    opener = _slots_opener([slots_response], OSError("private models failure"))

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "writing",
        "output_per_s": 12.5,
        "input_per_s": None,
        "program": None,
    }
    assert "private" not in str(result)
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/v1/models"]


@pytest.mark.parametrize(
    "payload",
    [b"not json", b'{"data":{}}', b'{"data":[1]}', b" " * (1024 * 1024 + 1)],
)
def test_invalid_models_response_keeps_speed_and_null_program(payload: bytes) -> None:
    """Malformed, wrong-shaped and oversized models responses are not programs."""
    slots_response = FakeResponse(_payload({"id": "0", "is_processing": False}))
    models_response = FakeResponse(payload)
    opener = _slots_opener([slots_response], models_response)

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "idle",
        "output_per_s": 0.0,
        "input_per_s": None,
        "program": None,
    }
    assert models_response.read_sizes == [1024 * 1024 + 1]
    assert models_response.closed is True


@pytest.mark.parametrize("normal_response", [False, True])
def test_ollama_empty_models_returns_idle_without_speed(normal_response: bool) -> None:
    """An Ollama slots 404 and empty model list produce idle with zero output."""
    slots_failure = FakeResponse(b"", status=404) if normal_response else _not_found()
    version_response = FakeResponse(_json_payload({"version": "0.40.24"}))
    ps_response = FakeResponse(_json_payload({"models": []}))
    opener = _routed_opener(
        {
            f"{_URL}/slots": [slots_failure],
            f"{_URL}/api/version": [version_response],
            f"{_URL}/api/ps": [ps_response],
        }
    )

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "idle",
        "output_per_s": 0.0,
        "input_per_s": None,
        "program": "Ollama",
    }
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/api/version", f"{_URL}/api/ps"]
    assert slots_failure.closed is True
    assert version_response.closed is True
    assert ps_response.closed is True


def test_ollama_loaded_models_do_not_invent_speeds() -> None:
    """A nonempty Ollama model list is loaded and has no reported rates."""
    version_response = FakeResponse(_json_payload({"version": "0.40.24"}))
    ps_response = FakeResponse(_json_payload({"models": [{"name": "example"}]}))
    opener = _routed_opener(
        {
            f"{_URL}/slots": [_not_found()],
            f"{_URL}/api/version": [version_response],
            f"{_URL}/api/ps": [ps_response],
        }
    )

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": "loaded",
        "output_per_s": None,
        "input_per_s": None,
        "program": "Ollama",
    }
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/api/version", f"{_URL}/api/ps"]
    assert version_response.closed is True
    assert ps_response.closed is True


def test_ollama_ps_error_keeps_program_but_clears_state_and_speeds() -> None:
    """A recognized Ollama server with a failed ps request has no invented state."""
    version_response = FakeResponse(_json_payload({"version": "0.40.24"}))
    opener = _routed_opener(
        {
            f"{_URL}/slots": [_not_found()],
            f"{_URL}/api/version": [version_response],
            f"{_URL}/api/ps": [OSError("private ps failure")],
        }
    )

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": None,
        "output_per_s": None,
        "input_per_s": None,
        "program": "Ollama",
    }
    assert "private" not in str(result)
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/api/version", f"{_URL}/api/ps"]


@pytest.mark.parametrize("payload", [b"not json", b'{"version":7}', b"{}", b'{"version":""}'])
def test_invalid_ollama_version_does_not_request_ps(payload: bytes) -> None:
    """A missing or invalid version cannot identify Ollama or trigger ps."""
    version_response = FakeResponse(payload)
    opener = _routed_opener(
        {
            f"{_URL}/slots": [_not_found()],
            f"{_URL}/api/version": [version_response],
        }
    )

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == _NULL_SPEED
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/api/version"]
    assert version_response.closed is True


@pytest.mark.parametrize("payload", [b"not json", b"{}", b'{"models":{}}'])
def test_invalid_ollama_ps_clears_state_and_speeds(payload: bytes) -> None:
    """An invalid ps response keeps Ollama identification but no state or rates."""
    version_response = FakeResponse(_json_payload({"version": "0.40.24"}))
    ps_response = FakeResponse(payload)
    opener = _routed_opener(
        {
            f"{_URL}/slots": [_not_found()],
            f"{_URL}/api/version": [version_response],
            f"{_URL}/api/ps": [ps_response],
        }
    )

    result = read_model_speed(_URL, Mock(), Mock(), opener)

    assert result == {
        "state": None,
        "output_per_s": None,
        "input_per_s": None,
        "program": "Ollama",
    }
    assert _request_urls(opener) == [f"{_URL}/slots", f"{_URL}/api/version", f"{_URL}/api/ps"]
    assert ps_response.closed is True


def test_program_is_not_cached_between_reads() -> None:
    """The same address is recognized again when its program changes."""
    opener = _routed_opener(
        {
            f"{_URL}/slots": [
                FakeResponse(_payload({"id": "0", "is_processing": False})),
                _not_found(),
            ],
            f"{_URL}/v1/models": [FakeResponse(_json_payload({"data": [{"owned_by": "basalt"}]}))],
            f"{_URL}/api/version": [FakeResponse(_json_payload({"version": "0.40.24"}))],
            f"{_URL}/api/ps": [FakeResponse(_json_payload({"models": []}))],
        }
    )

    first = read_model_speed(_URL, Mock(), Mock(), opener)
    second = read_model_speed(_URL, Mock(), Mock(), opener)

    assert first == {"state": "idle", "output_per_s": 0.0, "input_per_s": None, "program": "Basalt"}
    assert second == {"state": "idle", "output_per_s": 0.0, "input_per_s": None, "program": "Ollama"}
    assert _request_urls(opener) == [
        f"{_URL}/slots",
        f"{_URL}/v1/models",
        f"{_URL}/slots",
        f"{_URL}/api/version",
        f"{_URL}/api/ps",
    ]
