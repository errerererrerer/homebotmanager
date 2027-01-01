"""Tests for local Ollama, Basalt and llama-server model discovery."""

import json
import threading
import urllib.request
from unittest.mock import Mock

import pytest
from test_model_speed import FakeResponse, _request_urls, _routed_opener

from roost.model_discovery import DetectedModel, _clean_url, discover_models

_URL = "http://127.0.0.1:8090"


def _json(value: object) -> bytes:
    """Encode one fake HTTP JSON response."""
    return json.dumps(value).encode("utf-8")


def test_ollama_models_use_tags_order_ps_state_and_context() -> None:
    """Ollama keeps disk order, filters capabilities and reads loaded state from ps."""
    version = FakeResponse(_json({"version": "0.40.24"}))
    tags = FakeResponse(
        _json(
            {
                "models": [
                    {"name": "loaded", "capabilities": ["completion"]},
                    {"name": "idle"},
                    {"name": "embedding", "capabilities": ["embedding"]},
                    {"name": "empty", "capabilities": []},
                    None,
                    {"name": ""},
                ]
            }
        )
    )
    ps = FakeResponse(_json({"models": [{"name": "loaded", "context_length": 4096}]}))
    responses = {
        f"{_URL}/api/version": [version],
        f"{_URL}/api/tags": [tags],
        f"{_URL}/api/ps": [ps],
    }
    opener = _routed_opener(responses)

    result = discover_models(_URL, 11434, opener)

    assert result == (
        DetectedModel("ollama/loaded", "Ollama", "loaded", _URL, True, 4096),
        DetectedModel("ollama/idle", "Ollama", "idle", _URL, False, None),
    )
    assert [entry.args[0].full_url for entry in opener.call_args_list] == [
        f"{_URL}/api/version",
        f"{_URL}/api/tags",
        f"{_URL}/api/ps",
    ]
    assert all(isinstance(entry.args[0], urllib.request.Request) for entry in opener.call_args_list)
    assert all(entry.kwargs["timeout"] == 1.0 for entry in opener.call_args_list)
    assert all(response.closed for response in (version, tags, ps))
    assert all(response.read_sizes == [1024 * 1024 + 1] for response in (version, tags, ps))


def test_v1_models_classify_each_entry_and_shorten_path_id() -> None:
    """Basalt and llama-server entries keep independent state and context fields."""
    version = FakeResponse(_json({"version": 1}))
    data = FakeResponse(
        _json(
            {
                "data": [
                    {
                        "id": "basalt-model",
                        "owned_by": "basalt",
                        "status": {"value": "loaded"},
                        "context_length": 8192,
                    },
                    {
                        "id": "basalt-idle",
                        "owned_by": "basalt",
                        "status": {"value": "unloaded"},
                        "context_length": -1,
                    },
                    {"id": "/models/path.gguf", "owned_by": "other", "meta": {"n_ctx": 32768}},
                    {"id": "plain", "meta": {}},
                    {"id": "", "owned_by": "basalt"},
                    None,
                ]
            }
        )
    )
    opener = _routed_opener({f"{_URL}/api/version": [version], f"{_URL}/v1/models": [data]})

    result = discover_models(_URL, 11434, opener)

    assert result == (
        DetectedModel("basalt/basalt-model", "Basalt", "basalt-model", _URL, True, 8192),
        DetectedModel("basalt/basalt-idle", "Basalt", "basalt-idle", _URL, False, None),
        DetectedModel("llama-server/path.gguf", "llama-server", "/models/path.gguf", _URL, True, 32768),
        DetectedModel("llama-server/plain", "llama-server", "plain", _URL, True, None),
    )
    assert [entry.args[0].full_url for entry in opener.call_args_list] == [
        f"{_URL}/api/version",
        f"{_URL}/v1/models",
    ]
    assert version.closed is True
    assert data.closed is True


def _ps_failure(kind: str) -> FakeResponse | Exception:
    """Create one failed or malformed Ollama ps response."""
    if kind == "error":
        return OSError("connection failed")
    if kind == "http":
        return FakeResponse(_json({"models": []}), status=500)
    if kind == "json":
        return FakeResponse(b"not json")
    if kind == "shape":
        return FakeResponse(_json({"models": {}}))
    return FakeResponse(_json({"models": [None]}))


@pytest.mark.parametrize("kind", ["error", "http", "json", "shape", "entry"])
def test_ollama_failed_ps_makes_loaded_unknown(kind: str) -> None:
    """Every unusable ps response produces unknown state instead of false or an exception."""
    version = FakeResponse(_json({"version": "0.40.24"}))
    tags = FakeResponse(_json({"models": [{"name": "model"}]}))
    ps = _ps_failure(kind)
    opener = _routed_opener(
        {
            f"{_URL}/api/version": [version],
            f"{_URL}/api/tags": [tags],
            f"{_URL}/api/ps": [ps],
        }
    )

    result = discover_models(_URL, 11434, opener)

    assert result == (DetectedModel("ollama/model", "Ollama", "model", _URL, None, None),)
    assert [entry.args[0].full_url for entry in opener.call_args_list] == [
        f"{_URL}/api/version",
        f"{_URL}/api/tags",
        f"{_URL}/api/ps",
    ]


def test_ollama_failed_tags_does_not_fall_back_to_v1() -> None:
    """A recognized Ollama server returns no models when tags cannot be read."""
    version = FakeResponse(_json({"version": "0.40.24"}))
    ps = FakeResponse(_json({"models": []}))
    opener = _routed_opener(
        {
            f"{_URL}/api/version": [version],
            f"{_URL}/api/tags": [OSError("tags failed")],
            f"{_URL}/api/ps": [ps],
        }
    )

    assert not discover_models(_URL, 11434, opener)
    assert [entry.args[0].full_url for entry in opener.call_args_list] == [
        f"{_URL}/api/version",
        f"{_URL}/api/tags",
        f"{_URL}/api/ps",
    ]


def test_ollama_empty_ps_marks_models_unloaded() -> None:
    """A valid empty ps list is different from a failed ps response."""
    opener = _routed_opener(
        {
            f"{_URL}/api/version": [FakeResponse(_json({"version": "0.40.24"}))],
            f"{_URL}/api/tags": [FakeResponse(_json({"models": [{"name": "model"}]}))],
            f"{_URL}/api/ps": [FakeResponse(_json({"models": []}))],
        }
    )

    assert discover_models(_URL, 11434, opener) == (
        DetectedModel("ollama/model", "Ollama", "model", _URL, False, None),
    )


def test_candidates_remove_duplicate_slash_and_roost_port() -> None:
    """A custom address is cleaned and deduplicated before the fixed candidates."""
    opener = Mock(side_effect=OSError("offline"))

    assert not discover_models(f"{_URL}/", 11434, opener)
    assert _request_urls(opener) == [f"{_URL}/api/version", f"{_URL}/v1/models"]


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8090",
        "http://localhost:8090",
        "http://user@127.0.0.1:8090",
        "http://127.0.0.1:8090?query=1",
        "http://127.0.0.1:8090#fragment",
        "http://127.0.0.1:8090/path",
        "http://127.0.0.1:not-a-port",
    ],
)
def test_invalid_model_url_is_skipped(value: str) -> None:
    """Only exact loopback HTTP base addresses become candidates."""
    opener = Mock(side_effect=OSError("offline"))

    assert _clean_url(value, 8000) is None
    assert not discover_models(value, 8000, opener)
    assert set(_request_urls(opener)) == {
        "http://127.0.0.1:8090/api/version",
        "http://127.0.0.1:8090/v1/models",
        "http://127.0.0.1:11434/api/version",
        "http://127.0.0.1:11434/v1/models",
    }
    assert opener.call_count == 4


def test_valid_model_url_with_server_port_is_skipped() -> None:
    """A valid custom address is skipped when it uses the Roost port."""
    value = "http://127.0.0.1:8090"
    opener = Mock(side_effect=OSError("offline"))

    assert _clean_url(value, 8090) is None
    assert not discover_models(value, 8090, opener)
    assert _request_urls(opener) == [
        "http://127.0.0.1:11434/api/version",
        "http://127.0.0.1:11434/v1/models",
    ]


def test_empty_model_url_still_scans_both_default_addresses() -> None:
    """An empty custom address adds no request and does not disable default scans."""
    opener = Mock(side_effect=OSError("offline"))

    assert not discover_models("", 8000, opener)
    assert set(_request_urls(opener)) == {
        "http://127.0.0.1:8090/api/version",
        "http://127.0.0.1:8090/v1/models",
        "http://127.0.0.1:11434/api/version",
        "http://127.0.0.1:11434/v1/models",
    }


def _v1_responses(url: str, data: object) -> dict[str, list[FakeResponse | Exception]]:
    """Build one invalid-version exchange with a compatible models response."""
    return {
        f"{url}/api/version": [FakeResponse(_json({"version": None}))],
        f"{url}/v1/models": [FakeResponse(_json(data))],
    }


def test_duplicate_ids_keep_first_address_and_candidate_order() -> None:
    """Parallel results are reordered by address and duplicate ids keep the first."""
    second_url = "http://127.0.0.1:11434"
    responses = {
        **_v1_responses(_URL, {"data": [{"id": "same", "meta": {"n_ctx": 100}}, {"id": "first"}]}),
        **_v1_responses(second_url, {"data": [{"id": "same", "meta": {"n_ctx": 200}}, {"id": "second"}]}),
    }
    opener = _routed_opener(responses)

    result = discover_models(_URL, 8000, opener)

    assert result == (
        DetectedModel("llama-server/same", "llama-server", "same", _URL, True, 100),
        DetectedModel("llama-server/first", "llama-server", "first", _URL, True, None),
        DetectedModel("llama-server/second", "llama-server", "second", second_url, True, None),
    )


def test_consecutive_scans_are_fresh() -> None:
    """A second scan performs new requests and can return a different model."""
    first = _v1_responses(_URL, {"data": [{"id": "first"}]})
    second = _v1_responses(_URL, {"data": [{"id": "second"}]})
    responses = {
        f"{_URL}/api/version": first[f"{_URL}/api/version"] + second[f"{_URL}/api/version"],
        f"{_URL}/v1/models": first[f"{_URL}/v1/models"] + second[f"{_URL}/v1/models"],
    }
    opener = _routed_opener(responses)

    assert discover_models(_URL, 11434, opener) == (
        DetectedModel("llama-server/first", "llama-server", "first", _URL, True, None),
    )
    assert discover_models(_URL, 11434, opener) == (
        DetectedModel("llama-server/second", "llama-server", "second", _URL, True, None),
    )
    assert opener.call_count == 4


def test_one_failed_address_does_not_hide_another() -> None:
    """Transport failures stay local to one candidate and do not escape the scan."""
    second_url = "http://127.0.0.1:11434"
    responses = {
        f"{_URL}/api/version": [OSError("offline")],
        f"{_URL}/v1/models": [OSError("offline")],
        **_v1_responses(second_url, {"data": [{"id": "available"}]}),
    }
    opener = _routed_opener(responses)

    assert discover_models(_URL, 8000, opener) == (
        DetectedModel("llama-server/available", "llama-server", "available", second_url, True, None),
    )


def test_addresses_are_probed_in_parallel() -> None:
    """Both default addresses reach the opener before either can finish."""
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    started: list[str] = []

    def open_request(request: urllib.request.Request, timeout: float) -> FakeResponse:
        assert timeout == 1.0
        if request.full_url.endswith("/api/version"):
            with lock:
                started.append(request.full_url)
            barrier.wait(timeout=2)
        raise OSError("offline")

    opener = Mock(side_effect=open_request)

    assert not discover_models("", 8000, opener)
    assert set(started) == {
        "http://127.0.0.1:8090/api/version",
        "http://127.0.0.1:11434/api/version",
    }
    assert opener.call_count == 4
