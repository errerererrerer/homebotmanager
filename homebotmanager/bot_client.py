"""Safe urllib client for OpenAI-compatible bot completion endpoints."""

import errno
import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from .bots import Bot, BotRegistry, _NoRedirectHandler, _is_connection_refused

BOT_TIMEOUT_SECONDS = 3600.0
_MAX_RESPONSE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class BotReply:
    """Immutable bot text and its conversation session identifier."""

    text: str
    session_id: str


class BotError(Exception):
    """A bot failure exposing only a safe public error code."""

    def __init__(self, code: str) -> None:
        """Store the public code without private transport diagnostics."""
        super().__init__(code)
        self.code = code


def _get_opener(opener: Callable[..., object] | None) -> Callable[..., object]:
    """Return an injected opener or one without proxies and redirects."""
    if opener is not None:
        return opener
    handlers = (urllib.request.ProxyHandler({}), _NoRedirectHandler())
    return cast(Callable[..., object], urllib.request.build_opener(*handlers).open)


def _make_request(config: Bot, bot: str, message: str, session_id: str | None) -> urllib.request.Request:
    """Build one authenticated completion request with optional session context."""
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }
    if session_id is not None:
        headers["X-Hermes-Session-Id"] = session_id
    payload = json.dumps(
        {
            "model": bot,
            "messages": [{"role": "user", "content": message}],
        }
    ).encode("utf-8")
    return urllib.request.Request(
        f"http://127.0.0.1:{config.port}/v1/chat/completions",
        data=payload,
        headers=headers,
        method="POST",
    )


def _response_session_id(response: Any) -> str:
    """Return a nonempty session header or reject the response."""
    headers = getattr(response, "headers", None)
    session_id = headers.get("X-Hermes-Session-Id") if headers is not None else None
    if not isinstance(session_id, str) or not session_id.strip():
        raise BotError("bot error")
    return session_id


def _check_response_status(response: Any) -> None:
    """Reject an HTTP error returned as a normal response object."""
    status = getattr(response, "status", None)
    if status is None:
        getcode = getattr(response, "getcode", None)
        status = getcode() if getcode is not None else 200
    if status != 200:
        raise BotError("bot error")


def _read_body(response: Any) -> bytes:
    """Read one byte beyond the limit and reject oversized or non-byte bodies."""
    body = response.read(_MAX_RESPONSE_BYTES + 1)
    if not isinstance(body, bytes) or len(body) > _MAX_RESPONSE_BYTES:
        raise BotError("bot error")
    return body


def _parse_reply(body: bytes, session_id: str) -> BotReply:
    """Validate an OpenAI-compatible completion and extract its text."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        data = None
    if data is None:
        raise BotError("bot error")
    if not isinstance(data, dict):
        raise BotError("bot error")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise BotError("bot error")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise BotError("bot error")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise BotError("bot error")
    text = message.get("content")
    if not isinstance(text, str):
        raise BotError("bot error")
    return BotReply(text=text, session_id=session_id)


def _parse_response(response: Any) -> BotReply:
    """Validate status, size, session header and completion payload."""
    _check_response_status(response)
    session_id = _response_session_id(response)
    return _parse_reply(_read_body(response), session_id)


def _close_response(response: Any) -> None:
    """Close a response object when it exposes the urllib close method."""
    close = getattr(response, "close", None)
    if close is not None:
        close()


def _is_timeout(exc: Exception) -> bool:
    """Recognize direct, wrapped and errno-based timeout failures."""
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            return True
        if isinstance(reason, OSError) and reason.errno == errno.ETIMEDOUT:
            return True
        return isinstance(reason, str) and ("timed out" in reason.lower() or "timeout" in reason.lower())
    return isinstance(exc, OSError) and exc.errno == errno.ETIMEDOUT


def _is_refused(exc: Exception) -> bool:
    """Recognize direct and urllib-wrapped connection refusal failures."""
    if _is_connection_refused(exc):
        return True
    return (
        isinstance(exc, urllib.error.URLError)
        and isinstance(exc.reason, str)
        and "connection refused" in exc.reason.lower()
    )


def _transport_error(exc: Exception) -> BotError:
    """Map transport failures to safe codes without retaining their text."""
    if _is_timeout(exc):
        return BotError("bot timed out")
    if _is_refused(exc):
        return BotError("bot unreachable")
    return BotError("bot error")


def _close_http_error(error: urllib.error.HTTPError) -> None:
    """Close both an HTTP error and its possibly open response body."""
    body = getattr(error, "fp", None)
    try:
        if body is not None:
            body.close()
    finally:
        error.close()


def _send_request(open_request: Callable[..., object], request: urllib.request.Request) -> BotReply:
    """Open one request and always close the returned response."""
    response = cast(Any, open_request(request, timeout=BOT_TIMEOUT_SECONDS))
    try:
        return _parse_response(response)
    finally:
        _close_response(response)


def ask_bot(
    registry: BotRegistry,
    bot: str,
    message: str,
    session_id: str | None = None,
    opener: Callable[..., object] | None = None,
) -> BotReply:
    """Send one completion request and return only validated public fields."""
    config = registry.get(bot)
    if config is None or not config.api_key:
        raise BotError("bot error")
    request = _make_request(config, bot, message, session_id)
    failure = BotError("bot error")
    try:
        open_request = _get_opener(opener)
        reply = _send_request(open_request, request)
    except urllib.error.HTTPError as exc:
        _close_http_error(exc)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        failure = _transport_error(exc)
    else:
        return reply
    raise failure
