"""Pure ASGI middleware for bounding HTTP request bodies."""

import re

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 1024 * 1024


def _content_length(scope: Scope, max_bytes: int) -> int | None:
    """Return Content-Length, using max_bytes + 1 for oversized values."""
    value = Headers(scope=scope).get("content-length")
    if value is None:
        return None
    if re.fullmatch(r"[0-9]+", value) is None:
        return None
    digits = value.lstrip("0") or "0"
    limit = str(max_bytes)
    if len(digits) > len(limit) or (len(digits) == len(limit) and digits > limit):
        return max_bytes + 1
    return int(digits)


async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
    """Send the required JSON response without reading more input."""
    response = JSONResponse({"detail": "payload too large"}, status_code=413, headers={"Connection": "close"})
    await response(scope, receive, send)


class BodyLimitMiddleware:
    """Validate body chunks before replaying them to the downstream app."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        """Store the wrapped app and the inclusive body-size limit."""
        self._app = app
        self.max_bytes = max_bytes

    @property
    def app(self) -> ASGIApp:
        """Return the wrapped ASGI application."""
        return self._app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Limit HTTP bodies, reject websockets and pass lifespan through."""
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope, self.max_bytes)
        if declared is not None and declared > self.max_bytes:
            await _reject(scope, receive, send)
            return

        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if size + len(chunk) > self.max_bytes:
                await _reject(scope, receive, send)
                return
            messages.append(message)
            size += len(chunk)
            if not message.get("more_body", False):
                break

        pending = iter(messages)

        async def receive_body() -> Message:
            """Replay a validated message or delegate to the original receive."""
            try:
                return next(pending)
            except StopIteration:
                return await receive()

        await self.app(scope, receive_body, send)
