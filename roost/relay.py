"""Persistent, ordered delivery of app replies to Telegram."""

import json
import logging
import math
import os
import secrets
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .messages import APP_NOTE_MARKER, NOTE_INTRO
from .bot_client import BotReply
from .status import CommandRunner
from .store import _atomic_write_json
from .telegram import SendResult, split_text

_LOGGER = logging.getLogger(__name__)
_MAX_AGE = 24 * 60 * 60
_QUESTION_LIMIT = 200
_NOTE_QUESTION_LIMIT = 700
_NOTE_ANSWER_LIMIT = 2300


@dataclass(frozen=True)
class _Entry:
    """One validated outbox record and its durable delivery position."""

    path: Path
    bot: str
    question: str
    answer: str
    created_at: float
    next_part: int


def _truncate(text: str, limit: int) -> str:
    """Shorten text to a limit, including an ellipsis when needed."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _telegram_text(question: str, answer: str) -> str:
    """Build the phone-question header followed by the complete answer."""
    lines = question.splitlines()
    first_line = lines[0] if lines else ""
    return f"📱 {_truncate(first_line, _QUESTION_LIMIT)}\n\n{answer}"


def _note_text(question: str, answer: str) -> str:
    """Build a bounded note for the conversation script."""
    return (
        f"{APP_NOTE_MARKER} {NOTE_INTRO}\n"
        f"Question: {_truncate(question, _NOTE_QUESTION_LIMIT)}\n"
        f"Answer: {_truncate(answer, _NOTE_ANSWER_LIMIT)}"
    )


def relayed_ask(
    ask: Callable[[str, str, str | None], BotReply],
    add: Callable[[str, str, str], None],
) -> Callable[[str, str, str | None], BotReply]:
    """Wrap a chat request so successful nonblank replies enter the outbox."""

    def wrapped(bot: str, message: str, session_id: str | None = None) -> BotReply:
        """Return the original reply while making queue failures best effort."""
        reply = ask(bot, message, session_id)
        if reply.text.strip():
            try:
                add(bot, message, reply.text)
            except OSError as exc:
                _LOGGER.warning("Telegram reply queue failed: %s", type(exc).__name__)
        return reply

    return wrapped


def conversation_note(bots_dir: Path, runner: CommandRunner) -> Callable[[str, str], None]:
    """Return a callback that sends one bounded note to the workflow script."""
    script_path = bots_dir / "workflow" / "chat.py"

    def note(bot: str, text: str) -> None:
        """Run the isolated note command only for a regular script file."""
        try:
            if not stat.S_ISREG(script_path.lstat().st_mode):
                return
        except OSError:
            return

        runner(
            ["/usr/bin/python3", "-I", str(script_path), "note", bot],
            input=text,
            env={**os.environ, "CHAT_WAIT": "60"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=200,
            check=False,
            shell=False,
        )

    return note


def _read_entry(path: Path) -> _Entry:
    """Read and validate one outbox JSON object."""
    with path.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError("Outbox entry must be an object")
    bot = data.get("bot")
    question = data.get("question")
    answer = data.get("answer")
    created_at = data.get("created_at")
    next_part = data.get("next_part")
    if not all(isinstance(value, str) for value in (bot, question, answer)):
        raise ValueError("Outbox entry has invalid text fields")
    if isinstance(created_at, bool) or not isinstance(created_at, (int, float)):
        raise ValueError("Outbox entry has an invalid creation time")
    if isinstance(next_part, bool) or not isinstance(next_part, int) or next_part < 0:
        raise ValueError("Outbox entry has an invalid part position")
    created_at = float(created_at)
    if not math.isfinite(created_at):
        raise ValueError("Outbox entry has an invalid creation time")
    return _Entry(path, bot, question, answer, created_at, next_part)


def _write_entry(path: Path, entry: _Entry) -> None:
    """Atomically persist all fields, including the current part position."""
    _atomic_write_json(
        path,
        {
            "bot": entry.bot,
            "question": entry.question,
            "answer": entry.answer,
            "created_at": entry.created_at,
            "next_part": entry.next_part,
        },
    )


class TelegramRelay:
    """Store app replies and deliver them in order through Telegram."""

    def __init__(
        self,
        state_dir: Path,
        send: Callable[[str, str], SendResult],
        note: Callable[[str, str], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Store dependencies without creating the outbox or using the network."""
        self._outbox = Path(state_dir) / "telegram-outbox"
        self._send = send
        self._note = note
        self._clock = clock
        self._wake = threading.Event()
        self._thread_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def _prepare_outbox(self) -> None:
        """Create the private queue directory with explicit permissions."""
        self._outbox.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._outbox.chmod(0o700)

    def _paths(self) -> list[Path]:
        """Return queued JSON files in filename timestamp order."""
        if not self._outbox.exists():
            return []
        return sorted(self._outbox.glob("*.json"), key=lambda path: path.name)

    def _next_timestamp(self, now: float) -> int:
        """Allocate a timestamp that cannot reverse existing queued entries."""
        timestamp = int(now * 1000)
        for path in self._paths():
            prefix = path.name.split("-", 1)[0]
            if prefix.isdigit():
                timestamp = max(timestamp, int(prefix) + 1)
        return timestamp

    def _discard(self, path: Path, reason: str) -> bool:
        """Remove an unwanted entry and report whether it was removed."""
        _LOGGER.warning("Discarding Telegram outbox entry: %s", reason)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.warning("Could not remove Telegram outbox entry: %s", type(exc).__name__)
            return False
        return True

    def _notify(self, entry: _Entry) -> None:
        """Send the conversation note without retrying script failures."""
        try:
            self._note(entry.bot, _note_text(entry.question, entry.answer))
        except (OSError, subprocess.SubprocessError) as exc:
            _LOGGER.warning("Telegram note failed: %s", type(exc).__name__)

    def _deliver_file(self, path: Path) -> bool:
        """Deliver one file, returning False when it must remain queued."""
        try:
            entry = _read_entry(path)
        except (OSError, UnicodeError, ValueError, TypeError, OverflowError) as exc:
            _LOGGER.warning("Unreadable Telegram outbox entry: %s", type(exc).__name__)
            return self._discard(path, "unreadable")
        if self._clock() - entry.created_at > _MAX_AGE:
            return self._discard(path, "expired")
        parts = split_text(_telegram_text(entry.question, entry.answer))
        while entry.next_part < len(parts):
            result = self._send(entry.bot, parts[entry.next_part])
            if result is SendResult.RETRY:
                return False
            if result is not SendResult.SENT:
                return self._discard(path, "refused")
            entry = replace(entry, next_part=entry.next_part + 1)
            _write_entry(path, entry)
        path.unlink(missing_ok=True)
        self._notify(entry)
        return True

    def add(self, bot: str, question: str, answer: str) -> None:
        """Atomically append one reply and wake the delivery thread."""
        now = float(self._clock())
        self._prepare_outbox()
        timestamp = self._next_timestamp(now)
        path = self._outbox / f"{timestamp:013d}-{secrets.token_hex(4)}.json"
        entry = _Entry(path, bot, question, answer, now, 0)
        _write_entry(path, entry)
        self._wake.set()

    def deliver(self) -> bool:
        """Drain available entries, stopping at the first retryable failure."""
        try:
            for path in self._paths():
                if not self._deliver_file(path):
                    return False
            return not self._paths()
        except OSError as exc:
            _LOGGER.warning("Telegram relay pass failed: %s", type(exc).__name__)
            return False

    def run_forever(self) -> None:
        """Deliver immediately, then wait for wakeups or exponential retries."""
        delay = 5.0
        while True:
            self._wake.clear()
            try:
                empty = self.deliver()
            except OSError as exc:
                _LOGGER.warning("Telegram relay pass failed: %s", type(exc).__name__)
                empty = False
            if empty:
                delay = 5.0
                self._wake.wait()
            else:
                self._wake.wait(delay)
                delay = min(delay * 2, 300.0)

    def start(self) -> None:
        """Start at most one daemon thread for the persistent worker loop."""
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self.run_forever, daemon=True)
            self._thread.start()
