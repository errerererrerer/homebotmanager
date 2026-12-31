"""Telegram message text splitting and sending."""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection
from enum import Enum, auto
from pathlib import Path
from typing import Any, cast

from .bot_client import _close_http_error, _close_response, _get_opener
from .config import DEFAULT_BOTS

_ENV_NAMES = {"TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USERS"}


def _utf16_width(character: str) -> int:
    """Return the number of UTF-16 code units used by one character."""
    return 2 if ord(character) > 0xFFFF else 1


def _part_end(text: str, limit: int) -> int:
    """Find a character-safe split point within the UTF-16 limit."""
    units = 0
    end = 0
    last_line_end = 0
    for index, character in enumerate(text):
        width = _utf16_width(character)
        if units + width > limit:
            break
        units += width
        end = index + 1
        if character == "\n":
            last_line_end = end
    if end == 0:
        raise ValueError("limit is too small for a character")
    if end < len(text) and last_line_end:
        return last_line_end
    return end


def split_text(text: str, limit: int = 4000) -> list[str]:
    """Split text without exceeding Telegram's UTF-16 part limit."""
    if limit <= 0:
        raise ValueError("limit must be positive")
    parts: list[str] = []
    remaining = text
    while remaining:
        end = _part_end(remaining, limit)
        part = remaining[:end]
        remaining = remaining[end:]
        if part.strip():
            parts.append(part)
    return parts


class SendResult(Enum):
    """Public delivery outcomes for one Telegram request."""

    SENT = auto()
    RETRY = auto()
    REFUSED = auto()


def _read_env(path: Path) -> dict[str, str]:
    """Read Telegram settings, returning no values after a read failure."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    values: dict[str, str] = {}
    for line in lines:
        name, separator, value = line.partition("=")
        key = name.strip()
        if separator and key in _ENV_NAMES:
            values[key] = value.strip()
    return values


def _first_user(value: str) -> str:
    """Return the first comma, semicolon or whitespace separated user id."""
    entries = value.replace(",", " ").replace(";", " ").split()
    return entries[0] if entries else ""


def _make_request(token: str, chat_id: str, text: str) -> urllib.request.Request:
    """Build one authenticated Telegram sendMessage request."""
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    encoded_token = urllib.parse.quote(token, safe=":_-")
    return urllib.request.Request(
        f"https://api.telegram.org/bot{encoded_token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )


def _response_status(response: Any) -> int:
    """Read a urllib response status from either supported interface."""
    status = getattr(response, "status", None)
    if status is None:
        status = response.getcode()
    return int(status)


def _status_result(status: int) -> SendResult:
    """Map a non-success HTTP status to its public delivery outcome."""
    if status == 429 or 500 <= status <= 599:
        return SendResult.RETRY
    return SendResult.REFUSED


def _response_result(response: Any) -> SendResult:
    """Validate one Telegram response without retaining its contents."""
    status = _response_status(response)
    if status != 200:
        return _status_result(status)
    data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or "ok" not in data:
        return SendResult.RETRY
    if data["ok"] is True:
        return SendResult.SENT
    return SendResult.REFUSED


class TelegramSender:
    """Send text through a bot's current Telegram credentials."""

    def __init__(
        self,
        bots_dir: Path,
        opener: Callable[..., object] | None = None,
        bots: Collection[str] = tuple(bot.name for bot in DEFAULT_BOTS),
    ) -> None:
        """Store the bots directory, allowed names and the shared safe transport."""
        self._bots_dir = Path(bots_dir)
        self._opener = _get_opener(opener)
        self._bots = frozenset(bots)

    def __repr__(self) -> str:
        """Return a representation that cannot contain credentials or URLs."""
        return "TelegramSender()"

    def send(self, bot: str, text: str) -> SendResult:
        """Send one message and return only a sanitized public outcome."""
        if bot not in self._bots:
            return SendResult.REFUSED
        values = _read_env(self._bots_dir / f"{bot}.env")
        token = values.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = _first_user(values.get("TELEGRAM_ALLOWED_USERS", ""))
        if not token or not chat_id:
            return SendResult.REFUSED
        try:
            request = _make_request(token, chat_id, text)
            response = cast(Any, self._opener(request, timeout=30.0))
            try:
                return _response_result(response)
            finally:
                _close_response(response)
        except urllib.error.HTTPError as exc:
            _close_http_error(exc)
            return _status_result(exc.code)
        except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, RecursionError):
            return SendResult.RETRY
