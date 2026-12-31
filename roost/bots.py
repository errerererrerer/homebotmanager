"""Closed bot registry with cached keys and health-state values."""

import errno
import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from .config import DEFAULT_BOTS, BotConfig


@dataclass(frozen=True)
class BotStatus:
    """Health state and optional task count for one bot."""

    name: str
    state: str
    tasks: int | None


@dataclass(frozen=True)
class Bot:
    """One bot endpoint with its API key excluded from representations."""

    name: str
    port: int
    api_key: str = field(repr=False)


def _read_api_key(path: Path) -> str:
    """Read API_SERVER_KEY once, returning an empty key on any read failure."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return ""
    for line in lines:
        name, separator, value = line.partition("=")
        if separator and name.strip() == "API_SERVER_KEY":
            return value.strip()
    return ""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects instead of following them to another endpoint."""

    def redirect_request(self, *_args: object) -> None:
        """Return no redirect request so urllib raises an HTTP error."""
        return None


def _default_opener() -> Callable[..., object]:
    """Build an opener without proxies or automatic redirects."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    return cast(Callable[..., object], opener.open)


def _is_connection_refused(exc: Exception) -> bool:
    """Recognize direct and urllib-wrapped connection refusal errors."""
    if isinstance(exc, ConnectionRefusedError):
        return True
    if not isinstance(exc, urllib.error.URLError):
        return False
    reason = exc.reason
    if isinstance(reason, ConnectionRefusedError):
        return True
    return isinstance(reason, OSError) and reason.errno == errno.ECONNREFUSED


def _response_status(response: Any) -> int:
    """Return an urllib response status from status or getcode()."""
    status = getattr(response, "status", None)
    if status is None:
        status = response.getcode()
    return int(status)


def _unresponsive(bot: Bot) -> BotStatus:
    """Return the safe state used for missing keys and invalid responses."""
    return BotStatus(name=bot.name, state="unresponsive", tasks=None)


def _status_from_data(bot: Bot, data: object) -> BotStatus:
    """Map a decoded health payload to running or unresponsive state."""
    if not isinstance(data, dict):
        return _unresponsive(bot)
    tasks = data.get("active_agents")
    if not isinstance(tasks, int) or isinstance(tasks, bool) or tasks < 0:
        return _unresponsive(bot)
    return BotStatus(name=bot.name, state="running", tasks=tasks)


class BotRegistry:
    """Load bot keys at startup and query all health endpoints concurrently."""

    def __init__(
        self,
        bots_dir: Path,
        timeout: float = 5.0,
        opener: Callable[..., object] | None = None,
        bots: tuple[BotConfig, ...] = DEFAULT_BOTS,
    ) -> None:
        """Create the closed registry and read each bot key only once."""
        self._timeout = timeout
        self._opener = _default_opener() if opener is None else opener
        self._bots = {
            bot.name: Bot(
                name=bot.name,
                port=bot.port,
                api_key=_read_api_key(Path(bots_dir) / f"{bot.name}.env"),
            )
            for bot in bots
        }

    def get(self, name: str) -> Bot | None:
        """Return a configured bot by name, or None for an unknown name."""
        return self._bots.get(name)

    def _check_bot(self, bot: Bot) -> BotStatus:
        """Query one bot and map its response to a safe public status."""
        if not bot.api_key:
            return _unresponsive(bot)
        request = urllib.request.Request(
            f"http://127.0.0.1:{bot.port}/health/detailed",
            headers={"Authorization": f"Bearer {bot.api_key}"},
            method="GET",
        )
        data: object = None
        try:
            response = cast(Any, self._opener(request, timeout=self._timeout))
            try:
                if _response_status(response) != 200:
                    return _unresponsive(bot)
                data = json.loads(response.read())
            finally:
                close = getattr(response, "close", None)
                if close is not None:
                    close()
        except urllib.error.HTTPError as exc:
            try:
                return _unresponsive(bot)
            finally:
                try:
                    exc.close()
                finally:
                    if exc.fp is not None:
                        exc.fp.close()
        except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException) as exc:
            if _is_connection_refused(exc):
                return BotStatus(name=bot.name, state="stopped", tasks=None)
            return _unresponsive(bot)
        return _status_from_data(bot, data)

    def statuses(self) -> list[BotStatus]:
        """Return health states in registry order using parallel requests."""
        with ThreadPoolExecutor(max_workers=len(self._bots)) as executor:
            futures = [executor.submit(self._check_bot, bot) for bot in self._bots.values()]
            return [future.result() for future in futures]
