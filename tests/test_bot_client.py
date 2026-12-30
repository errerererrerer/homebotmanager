"""Tests for safe bot completion requests and response validation."""

import errno
import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from homebotmanager.bots import BotRegistry
from homebotmanager.bot_client import BotError, BotReply, ask_bot


class FakeResponse:
    """Minimal response double with a bounded read and close tracking."""

    def __init__(self, payload: bytes, session_id: str | None = "session-123", status: int | None = 200) -> None:
        """Store a payload, optional session header and HTTP status."""
        self.payload = payload
        self.headers = {} if session_id is None else {"X-Hermes-Session-Id": session_id}
        self.status = status
        self.closed = False
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        """Return at most the requested number of payload bytes."""
        self.read_sizes.append(size)
        if size < 0:
            return self.payload
        return self.payload[:size]

    def getcode(self) -> int:
        """Return the configured HTTP status or the legacy success value."""
        return 200 if self.status is None else self.status

    def close(self) -> None:
        """Mark the response as closed."""
        self.closed = True


def _registry(tmp_path: Path, key: str = "bot-secret") -> BotRegistry:
    """Create a registry with one configured coder key."""
    (tmp_path / "bot-coder.env").write_text(f"API_SERVER_KEY={key}\n", encoding="utf-8")
    return BotRegistry(tmp_path)


def test_ask_bot_sends_completion_and_returns_session(tmp_path: Path) -> None:
    """A completion uses the exact request and returns its response session."""
    response = FakeResponse(b'{"choices":[{"message":{"content":"Hello"}}]}')
    requests: list[urllib.request.Request] = []

    def open_bot(request: urllib.request.Request, timeout: float) -> FakeResponse:
        """Capture one request and return the prepared response."""
        requests.append(request)
        assert timeout == 3600.0
        return response

    reply = ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=open_bot)

    assert reply == BotReply(text="Hello", session_id="session-123")
    assert response.closed is True
    assert response.read_sizes == [1024 * 1024 + 1]
    request = requests[0]
    assert request.full_url == "http://127.0.0.1:8642/v1/chat/completions"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {
        "model": "bot-coder",
        "messages": [{"role": "user", "content": "Hello"}],
    }
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers["authorization"] == "Bearer bot-secret"
    assert "x-hermes-session-id" not in headers


def test_ask_bot_sends_a_supplied_session_header(tmp_path: Path) -> None:
    """A supplied session identifier is sent only in the request header."""
    response = FakeResponse(b'{"choices":[{"message":{"content":"Again"}}]}', "new-session")
    requests: list[urllib.request.Request] = []

    def open_bot(request: urllib.request.Request, timeout: float) -> FakeResponse:
        """Capture the request with an existing session."""
        requests.append(request)
        assert timeout == 3600.0
        return response

    reply = ask_bot(_registry(tmp_path), "bot-coder", "Again", "old-session", open_bot)

    assert reply == BotReply(text="Again", session_id="new-session")
    headers = {name.lower(): value for name, value in requests[0].header_items()}
    assert headers["x-hermes-session-id"] == "old-session"


def test_default_opener_disables_proxy_and_redirects(tmp_path: Path) -> None:
    """The default transport explicitly disables proxies and redirect following."""
    response = FakeResponse(b'{"choices":[{"message":{"content":"Hello"}}]}')
    with patch("homebotmanager.bot_client.urllib.request.build_opener") as build:
        build.return_value.open = Mock(return_value=response)
        ask_bot(_registry(tmp_path), "bot-coder", "Hello")

    proxy, redirect = build.call_args.args
    assert isinstance(proxy, urllib.request.ProxyHandler)
    assert proxy.proxies == {}
    assert redirect.redirect_request() is None
    assert response.closed is True


def test_legacy_getcode_response_is_accepted(tmp_path: Path) -> None:
    """A response exposing only the legacy status method remains usable."""
    response = FakeResponse(b'{"choices":[{"message":{"content":"Hello"}}]}', status=None)

    reply = ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=Mock(return_value=response))

    assert reply == BotReply(text="Hello", session_id="session-123")
    assert response.closed is True


@pytest.mark.parametrize(("bot_name", "key"), [("unknown", "bot-secret"), ("bot-coder", "")])
def test_unknown_bot_or_missing_key_does_not_send(tmp_path: Path, bot_name: str, key: str) -> None:
    """Unknown bots and empty keys fail safely before opening a connection."""
    opener = Mock()

    with pytest.raises(BotError) as caught:
        ask_bot(_registry(tmp_path, key), bot_name, "Hello", opener=opener)

    assert caught.value.code == "bot error"
    opener.assert_not_called()


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ConnectionRefusedError(errno.ECONNREFUSED, "refused"), "bot unreachable"),
        (urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED, "refused")), "bot unreachable"),
        (TimeoutError("timed out"), "bot timed out"),
        (urllib.error.URLError(TimeoutError("timed out")), "bot timed out"),
        (urllib.error.URLError("timed out"), "bot timed out"),
        (urllib.error.URLError(OSError(errno.ETIMEDOUT, "timeout")), "bot timed out"),
        (urllib.error.URLError("connection refused"), "bot unreachable"),
        (OSError("network failure"), "bot error"),
    ],
)
def test_transport_errors_have_safe_specific_codes(tmp_path: Path, error: Exception, code: str) -> None:
    """Connection refusal and timeout map to their public error codes."""
    with pytest.raises(BotError) as caught:
        ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=Mock(side_effect=error))

    assert caught.value.code == code
    assert str(caught.value) == code


@pytest.mark.parametrize("status", [401, 500])
def test_http_errors_are_closed_and_do_not_leak_details(tmp_path: Path, status: int) -> None:
    """HTTP failures close both exception bodies and expose no raw response."""
    body = io.BytesIO(b"raw bot failure")
    error = urllib.error.HTTPError("http://127.0.0.1:8642/v1/chat/completions", status, "raw failure", {}, body)

    with pytest.raises(BotError) as caught:
        ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=Mock(side_effect=error))

    assert caught.value.code == "bot error"
    assert caught.value.args == ("bot error",)
    assert caught.value.__context__ is None
    assert "bot-secret" not in str(caught.value)
    assert "raw bot failure" not in str(caught.value)
    assert error.closed is True
    assert body.closed is True


@pytest.mark.parametrize(
    ("payload", "session_id"),
    [
        (b"not json", "session-123"),
        (b"\xff", "session-123"),
        (b" " * (1024 * 1024 + 1), "session-123"),
        (b'{"choices":[{"message":{"content":"Hello"}}]}', None),
        (b'{"choices":[{"message":{"content":"Hello"}}]}', ""),
        (b'{"choices":[{"message":{"content":"Hello"}}]}', " "),
        (b"{}", "session-123"),
        (b"[]", "session-123"),
        (b'{"choices":[]}', "session-123"),
        (b'{"choices":[1]}', "session-123"),
        (b'{"choices":[{}]}', "session-123"),
        (b'{"choices":[{"message":{"content":1}}]}', "session-123"),
    ],
)
def test_invalid_responses_are_generic_and_closed(tmp_path: Path, payload: bytes, session_id: str | None) -> None:
    """Malformed, oversized and sessionless responses share one safe error."""
    response = FakeResponse(payload, session_id)

    with pytest.raises(BotError) as caught:
        ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=Mock(return_value=response))

    assert caught.value.code == "bot error"
    assert caught.value.__context__ is None
    assert response.closed is True


@pytest.mark.parametrize("status", [401, 500])
def test_error_status_returned_as_response_is_rejected(tmp_path: Path, status: int) -> None:
    """A non-success status is rejected even when an opener returns it."""
    response = FakeResponse(b'{"choices":[{"message":{"content":"Hello"}}]}', status=status)

    with pytest.raises(BotError) as caught:
        ask_bot(_registry(tmp_path), "bot-coder", "Hello", opener=Mock(return_value=response))

    assert caught.value.code == "bot error"
    assert response.closed is True
