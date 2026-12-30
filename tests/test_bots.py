"""Tests for the closed bot registry and its cached configuration."""

import errno
import io
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import Request

import pytest

from homebotmanager.bots import Bot, BotRegistry, BotStatus
from homebotmanager.config import DEFAULT_BOTS, BotConfig


def test_default_bots_contain_exactly_the_five_names_and_ports() -> None:
    """The default configuration exposes the five approved names and ports."""
    assert [bot.name for bot in DEFAULT_BOTS] == [
        "bot-planner",
        "bot-coder",
        "bot-reviewer",
        "bot-admin",
        "bot-assistant",
    ]
    assert [bot.port for bot in DEFAULT_BOTS] == [8645, 8642, 8644, 8646, 8647]


def test_get_returns_the_configured_bot_and_none_for_unknown_names(tmp_path: Path) -> None:
    """Lookup returns the same bot configuration and rejects unknown names."""
    (tmp_path / "bot-planner.env").write_text("API_SERVER_KEY=secret\n", encoding="utf-8")
    registry = BotRegistry(tmp_path, opener=Mock())

    assert registry.get("bot-planner") == Bot(name="bot-planner", port=8645, api_key="secret")
    assert registry.get("unknown") is None


def test_missing_files_and_keys_are_unresponsive_without_requests(tmp_path: Path) -> None:
    """Missing key files and missing API_SERVER_KEY values do not prevent startup."""
    (tmp_path / "bot-planner.env").write_text("OTHER=value\n", encoding="utf-8")
    opener = Mock()
    registry = BotRegistry(tmp_path, opener=opener)

    assert registry.statuses() == [BotStatus(name=bot.name, state="unresponsive", tasks=None) for bot in DEFAULT_BOTS]
    opener.assert_not_called()


def test_api_key_is_not_included_in_representations(tmp_path: Path) -> None:
    """A loaded API key is hidden from registry and bot representations."""
    secret = "test-secret-value"
    (tmp_path / "bot-planner.env").write_text(f"API_SERVER_KEY={secret}\n", encoding="utf-8")
    registry = BotRegistry(tmp_path, opener=Mock())
    bot = registry.get("bot-planner")

    assert bot is not None
    assert secret not in repr(registry)
    assert secret not in repr(bot)


class FakeResponse:
    """Minimal urllib response double with a status and byte payload."""

    def __init__(self, payload: bytes, status: int | None = 200) -> None:
        """Store a response payload and HTTP status."""
        self.payload = payload
        self.status = status
        self.closed = False

    def read(self) -> bytes:
        """Return the complete response body."""
        return self.payload

    def getcode(self) -> int:
        """Return a legacy status when the response has no status value."""
        if self.status is None:
            return 200
        return self.status

    def close(self) -> None:
        """Record that the response was closed."""
        self.closed = True


def _registry_with_key(tmp_path: Path, opener: Callable[..., object]) -> BotRegistry:
    """Build a registry with one planner key and an injected transport."""
    (tmp_path / "bot-planner.env").write_text("API_SERVER_KEY=secret\n", encoding="utf-8")
    return BotRegistry(tmp_path, opener=opener)


def test_running_status_uses_cached_key_and_health_endpoint(tmp_path: Path) -> None:
    """A valid health response uses the startup key and returns its task count."""
    secret = "planner-secret"
    (tmp_path / "bot-planner.env").write_text(f"API_SERVER_KEY={secret}\n", encoding="utf-8")
    requests: list[Request] = []
    responses: list[FakeResponse] = []

    def open_health(request: Request, timeout: float) -> FakeResponse:
        """Capture one health request and return two active agents."""
        requests.append(request)
        assert timeout == 5.0
        response = FakeResponse(b'{"active_agents": 2}')
        responses.append(response)
        return response

    registry = BotRegistry(tmp_path, opener=open_health)
    (tmp_path / "bot-planner.env").write_text("API_SERVER_KEY=changed\n", encoding="utf-8")

    statuses = registry.statuses()

    assert statuses[0] == BotStatus(name="bot-planner", state="running", tasks=2)
    assert len(requests) == 1
    request = requests[0]
    assert request.full_url == "http://127.0.0.1:8645/health/detailed"
    assert request.get_method() == "GET"
    assert request.get_header("Authorization") == f"Bearer {secret}"
    assert responses[0].closed is True


@pytest.mark.parametrize(("payload", "tasks"), [(b'{"active_agents": 0}', 0), (b'{"active_agents": 9}', 9)])
def test_running_status_accepts_zero_and_positive_task_counts(tmp_path: Path, payload: bytes, tasks: int) -> None:
    """Zero and positive integer active_agents values are running states."""
    registry = _registry_with_key(tmp_path, Mock(return_value=FakeResponse(payload)))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="running", tasks=tasks)


@pytest.mark.parametrize(
    "payload",
    [
        b'{"active_agents": -1}',
        b'{"active_agents": 1.5}',
        b'{"active_agents": true}',
        b'{"active_agents": "2"}',
        b"{}",
        b"[]",
        b"not json",
        b"\xff",
    ],
)
def test_invalid_health_payloads_are_unresponsive(tmp_path: Path, payload: bytes) -> None:
    """Negative, non-integer, missing and malformed health data are safe failures."""
    registry = _registry_with_key(tmp_path, Mock(return_value=FakeResponse(payload)))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="unresponsive", tasks=None)


@pytest.mark.parametrize("status", [401, 302, 500])
def test_non_success_http_status_is_unresponsive(tmp_path: Path, status: int) -> None:
    """HTTP errors and redirects never produce a running state."""
    response = FakeResponse(b'{"active_agents": 4}', status=status)
    registry = _registry_with_key(tmp_path, Mock(return_value=response))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="unresponsive", tasks=None)
    assert response.closed is True


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(errno.ECONNREFUSED, "refused"),
        urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED, "refused")),
        urllib.error.URLError(OSError(errno.ECONNREFUSED, "refused")),
    ],
)
def test_connection_refused_is_stopped(tmp_path: Path, error: Exception) -> None:
    """Direct and urllib-wrapped refusal errors map to stopped."""
    registry = _registry_with_key(tmp_path, Mock(side_effect=error))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="stopped", tasks=None)


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("timed out"),
        urllib.error.URLError("timed out"),
        urllib.error.HTTPError("http://127.0.0.1:8645/health/detailed", 401, "Unauthorized", {}, None),
    ],
)
def test_timeouts_and_http_errors_are_unresponsive(tmp_path: Path, error: Exception) -> None:
    """Timeouts and HTTP error exceptions never leak into responses."""
    registry = _registry_with_key(tmp_path, Mock(side_effect=error))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="unresponsive", tasks=None)


def test_http_error_closes_exception_and_response_body(tmp_path: Path) -> None:
    """HTTP errors close both the exception and its open response body."""
    body = io.BytesIO(b"Unauthorized")
    error = urllib.error.HTTPError("http://127.0.0.1:8645/health/detailed", 401, "Unauthorized", {}, body)
    registry = _registry_with_key(tmp_path, Mock(side_effect=error))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="unresponsive", tasks=None)
    assert error.closed is True
    assert body.closed is True


def test_legacy_getcode_response_is_accepted(tmp_path: Path) -> None:
    """Responses exposing only getcode() still provide a valid health state."""
    response = FakeResponse(b'{"active_agents": 1}', status=None)
    registry = _registry_with_key(tmp_path, Mock(return_value=response))

    assert registry.statuses()[0] == BotStatus(name="bot-planner", state="running", tasks=1)


def test_default_opener_disables_proxy_and_redirects(tmp_path: Path) -> None:
    """The default transport has no proxy and rejects redirect requests."""
    with patch("homebotmanager.bots.urllib.request.build_opener") as build:
        build.return_value.open = Mock()
        BotRegistry(tmp_path)

    proxy, redirect = build.call_args.args
    assert isinstance(proxy, urllib.request.ProxyHandler)
    assert proxy.proxies == {}
    assert isinstance(redirect, urllib.request.HTTPRedirectHandler)
    assert redirect.redirect_request() is None


def test_all_five_health_requests_run_in_parallel_with_five_second_timeout(tmp_path: Path) -> None:
    """All bots are queried concurrently and every request receives the 5 s limit."""
    for bot in DEFAULT_BOTS:
        (tmp_path / f"{bot.name}.env").write_text(f"API_SERVER_KEY={bot.name}-secret\n", encoding="utf-8")
    barrier = threading.Barrier(len(DEFAULT_BOTS))
    timeouts: list[float] = []

    def open_health(_request: Request, timeout: float) -> FakeResponse:
        """Wait for the other requests before returning a health payload."""
        timeouts.append(timeout)
        barrier.wait(timeout=1)
        return FakeResponse(b'{"active_agents": 1}')

    registry = BotRegistry(tmp_path, opener=open_health)

    statuses = registry.statuses()

    assert [status.state for status in statuses] == ["running"] * len(DEFAULT_BOTS)
    assert [status.tasks for status in statuses] == [1] * len(DEFAULT_BOTS)
    assert len(timeouts) == len(DEFAULT_BOTS)
    assert set(timeouts) == {5.0}


def test_key_is_not_in_statuses_or_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A loaded API key is absent from public statuses and log output."""
    secret = "planner-secret"
    (tmp_path / "bot-planner.env").write_text(f"API_SERVER_KEY={secret}\n", encoding="utf-8")
    registry = BotRegistry(tmp_path, opener=Mock(return_value=FakeResponse(b'{"active_agents": 1}')))

    statuses = registry.statuses()

    assert secret not in repr(statuses)
    assert secret not in caplog.text


def test_registry_uses_custom_bots_in_list_order(tmp_path: Path) -> None:
    """The registry queries only supplied bots and preserves their list order."""
    bots = (
        BotConfig(name="bot-alpha", port=8651, label="Alpha"),
        BotConfig(name="bot-beta", port=8652, label="Beta"),
    )
    (tmp_path / "bot-alpha.env").write_text("API_SERVER_KEY=alpha-secret\n", encoding="utf-8")
    (tmp_path / "bot-beta.env").write_text("API_SERVER_KEY=beta-secret\n", encoding="utf-8")
    opener = Mock(
        side_effect=[
            FakeResponse(b'{"active_agents": 1}'),
            FakeResponse(b'{"active_agents": 1}'),
        ]
    )
    registry = BotRegistry(tmp_path, opener=opener, bots=bots)

    statuses = registry.statuses()

    assert statuses == [
        BotStatus(name="bot-alpha", state="running", tasks=1),
        BotStatus(name="bot-beta", state="running", tasks=1),
    ]
    assert opener.call_count == 2
    assert sorted(call.args[0].full_url for call in opener.call_args_list) == [
        "http://127.0.0.1:8651/health/detailed",
        "http://127.0.0.1:8652/health/detailed",
    ]
    assert registry.get("unknown") is None
