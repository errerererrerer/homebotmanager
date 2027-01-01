"""Tests for the pure ASGI request-body limit middleware."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from roost.app import create_app
from roost.config import Settings
from roost.limits import MAX_BODY_BYTES, BodyLimitMiddleware, RequestLimiter


def _request(body: bytes, more_body: bool = False) -> Message:
    return {"type": "http.request", "body": body, "more_body": more_body}


def _http_scope(content_length: str | None = None) -> Scope:
    headers = [] if content_length is None else [(b"content-length", content_length.encode("ascii"))]
    return {"type": "http", "headers": headers}


async def _invoke(middleware: BodyLimitMiddleware, scope: Scope, messages: list[Message]) -> tuple[list[Message], int]:
    """Run middleware with scripted ASGI input and captured output."""
    receive = AsyncMock(side_effect=messages)
    sent: list[Message] = []
    send = AsyncMock(side_effect=sent.append)
    await middleware(scope, receive, send)
    return sent, receive.await_count


async def _echo_app(_scope: Scope, receive: Receive, send: Send) -> None:
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body", False):
            break
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


def _assert_413(sent: list[Message]) -> None:
    assert sent[0]["status"] == 413
    assert (b"connection", b"close") in sent[0]["headers"]
    assert sent[1]["body"] == b'{"detail":"payload too large"}'


def test_exact_limit_passes_through() -> None:
    """A body of exactly one MiB reaches the application unchanged."""
    payload = b"x" * MAX_BODY_BYTES
    middleware = BodyLimitMiddleware(_echo_app)

    sent, calls = asyncio.run(_invoke(middleware, _http_scope(), [_request(payload)]))

    assert (calls, sent[0]["status"], sent[1]["body"]) == (1, 200, payload)


@pytest.mark.parametrize(
    ("content_length", "max_bytes", "messages", "expected_calls"),
    [
        ("200000000", 10, [], 0),
        ("9" * 5000, 10, [_request(b"x")], 0),
        (None, MAX_BODY_BYTES, [_request(b"x" * (MAX_BODY_BYTES + 1))], 1),
        (None, 5, [_request(b"ab", True), _request(b"cde", True), _request(b"f"), _request(b"ignored")], 3),
        ("invalid", 3, [_request(b"ab", True), _request(b"cd")], 2),
        ("-1", 3, [_request(b"ab", True), _request(b"cd")], 2),
        ("1", 3, [_request(b"ab", True), _request(b"cd")], 2),
    ],
)
def test_oversize_bodies_are_rejected_without_reading_past_overflow(
    content_length: str | None, max_bytes: int, messages: list[Message], expected_calls: int
) -> None:
    """Declared and streamed oversized bodies stop at the first violation."""
    app = AsyncMock()
    middleware = BodyLimitMiddleware(app, max_bytes=max_bytes)

    sent, calls = asyncio.run(_invoke(middleware, _http_scope(content_length), messages))

    assert calls == expected_calls
    app.assert_not_awaited()
    _assert_413(sent)


@pytest.mark.parametrize("content_length", ["1_0", "+10"])
def test_invalid_content_length_uses_streamed_body_count(content_length: str) -> None:
    """Invalid Content-Length values fall back to counting streamed chunks."""
    messages = [_request(b"ab", True), _request(b"c")]
    middleware = BodyLimitMiddleware(_echo_app, max_bytes=5)

    sent, calls = asyncio.run(_invoke(middleware, _http_scope(content_length), messages))

    assert (calls, sent[0]["status"], sent[1]["body"]) == (2, 200, b"abc")


def test_valid_body_is_replayed_then_original_receive_is_used() -> None:
    """The app gets identical chunks and later calls reach the original receive."""
    messages = [_request(b"ab", True), _request(b"cd"), {"type": "http.disconnect"}]
    received: list[Message] = []

    async def app(_scope: Scope, receive: Receive, send: Send) -> None:
        """Consume three messages to verify replay and fallback."""
        for _ in range(3):
            received.append(await receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = BodyLimitMiddleware(app, max_bytes=10)
    sent, calls = asyncio.run(_invoke(middleware, _http_scope(), messages))

    assert (received, calls, sent[0]["status"]) == (messages, 3, 204)


def test_disconnect_during_body_skips_app() -> None:
    """A disconnect before the complete body prevents app invocation."""
    app = AsyncMock()
    middleware = BodyLimitMiddleware(app)
    messages = [_request(b"ab", True), {"type": "http.disconnect"}]

    sent, calls = asyncio.run(_invoke(middleware, _http_scope(), messages))

    assert (sent, calls) == ([], 2)
    app.assert_not_awaited()


def test_websocket_is_rejected() -> None:
    """Websocket connections are closed with policy violation."""
    app = AsyncMock()
    middleware = BodyLimitMiddleware(app)

    sent, calls = asyncio.run(_invoke(middleware, {"type": "websocket"}, []))

    assert (sent, calls) == ([{"type": "websocket.close", "code": 1008}], 0)
    app.assert_not_awaited()


def test_lifespan_passes_through() -> None:
    """Lifespan messages and responses are not intercepted."""

    async def app(_scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a lifespan startup message through unchanged."""
        assert await receive() == {"type": "lifespan.startup"}
        await send({"type": "lifespan.startup.complete"})

    middleware = BodyLimitMiddleware(app)
    sent, calls = asyncio.run(_invoke(middleware, {"type": "lifespan"}, [{"type": "lifespan.startup"}]))

    assert (sent, calls) == ([{"type": "lifespan.startup.complete"}], 1)


def test_create_app_enforces_limit_before_routing(tmp_path: Path) -> None:
    """The application installs the limit before routing and other checks."""
    settings = Settings(host="127.0.0.1", port=8650, bots_dir=tmp_path / "bots", state_dir=tmp_path / "state")
    with TestClient(create_app(settings)) as client:
        response = client.post("/missing", content=b"x" * (MAX_BODY_BYTES + 1))

    assert response.status_code == 413
    assert response.json() == {"detail": "payload too large"}
    assert response.headers["connection"] == "close"


def test_default_limit_accepts_600_requests_and_expires_at_60_seconds() -> None:
    """The default window accepts 600 requests and reopens at its boundary."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(clock=clock)

    assert [limiter.check("phone-a") for _ in range(600)] == [None] * 600
    assert limiter.check("phone-a") == 60
    clock.return_value = 60.0
    assert limiter.check("phone-a") is None


def test_rejected_requests_do_not_extend_a_full_window() -> None:
    """Rejected requests leave the oldest accepted timestamp unchanged."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=2, clock=clock)

    assert [limiter.check("phone-a") for _ in range(4)] == [None, None, 60, 60]
    clock.return_value = 10.0
    assert limiter.check("phone-a") == 50


def test_retry_after_rounds_up_and_devices_have_independent_windows() -> None:
    """Retry values round up, expire exactly at 60 seconds and stay per phone."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=1, clock=clock)

    assert limiter.check("phone-a") is None
    clock.return_value = 10.0
    assert limiter.check("phone-a") == 50
    clock.return_value = 20.0
    assert limiter.check("phone-a") == 40
    assert limiter.check("phone-b") is None
    clock.return_value = 59.5
    assert limiter.check("phone-a") == 1
    clock.return_value = 60.0
    assert limiter.check("phone-a") is None
