"""Read-only Telegram message pages from bot session databases."""

import re
import sqlite3
import time
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from .bot_paths import bot_database
from .commits import mentioned_commit
from .config import DEFAULT_BOTS, RepoConfig
from .response_summary import ResponseStatsReader, _ERRORS, _has_stats

APP_NOTE_MARKER = "[roost]"
NOTE_INTRO = "The user wrote this in the phone app, and the answer is also visible in Telegram."
# Notes saved by earlier versions start with another marker word.
_SAVED_NOTE = re.compile(r"\[\w+\] " + re.escape(NOTE_INTRO))
_MAX_SCRIPT_LENGTH = 20000


@dataclass(frozen=True)
class NoteStyle:
    """Prefix and bot-only aside used for script messages."""

    prefix: str
    aside: str


@dataclass(frozen=True)
class BotMessage:
    """One public message in a conversation page."""

    message_id: int
    author: str
    text: str
    time: float
    stats: dict[str, object] | None = None


@dataclass(frozen=True)
class MessagePage:
    """A page of public messages and its remote pagination state."""

    messages: list[BotMessage]
    last_id: int
    more: bool


@dataclass(frozen=True)
class NoticeMessagePage:
    """A page of public messages and its notification cursor state."""

    messages: list[BotMessage]
    cursor: int
    more: bool
    reset: bool


_Row = tuple[int, str, str, float, str | None]
_SELECT = """
    SELECT m.id, m.role, m.content, m.timestamp, m.platform_message_id
    FROM messages AS m
    JOIN sessions AS s ON m.session_id = s.id
    WHERE s.source = 'telegram'
      AND m.role IN ('user', 'assistant')
      AND TRIM(m.content) <> ''
      AND m._compressed_summary = 0
      AND NOT EXISTS (
          SELECT 1
          FROM messages AS older
          WHERE older.session_id = m.session_id
            AND older.message_uid = m.message_uid
            AND older.id < m.id
      )
"""


def _validate_bot(bot: str) -> None:
    """Reject names that could select a path outside the bots directory."""
    if not bot or bot in {".", ".."} or any(separator in bot for separator in ("/", "\\", "\0")):
        raise ValueError("Invalid bot name")


def _sequence(connection: sqlite3.Connection) -> int:
    """Return the last allocated message ID, or zero for a new database."""
    row = connection.execute("SELECT seq FROM sqlite_sequence WHERE name = 'messages'").fetchone()
    return int(row[0]) if row is not None and row[0] is not None else 0


def _fetch_rows(connection: sqlite3.Connection, after: int | None, limit: int) -> tuple[list[_Row], int | None, bool]:
    """Fetch one page and report whether numeric pagination is active."""
    working_after = after if after is not None and after <= _sequence(connection) else None
    if working_after is None:
        rows = connection.execute(f"{_SELECT} ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
        rows.reverse()
        return rows, None, False
    rows = connection.execute(f"{_SELECT} AND m.id > ? ORDER BY m.id ASC LIMIT ?", (working_after, limit)).fetchall()
    return rows, working_after, len(rows) == limit


def _script_text(content: str, style: NoteStyle) -> str | None:
    """Clean one script row, returning None for internal or hidden notes."""
    if not style.prefix or not content.startswith(style.prefix):
        return None
    text = content[len(style.prefix) :]
    if style.aside:
        aside_at = text.rfind(style.aside)
        if aside_at >= 0:
            text = text[:aside_at]
    if text.startswith(APP_NOTE_MARKER) or _SAVED_NOTE.match(text):
        return None
    if len(text) > _MAX_SCRIPT_LENGTH:
        text = text[: _MAX_SCRIPT_LENGTH - 1] + "…"
    return text


def _public_message(row: _Row, style: NoteStyle) -> BotMessage | None:
    """Convert one SQL row to a public message or hide an internal entry."""
    message_id, role, content, timestamp, platform_id = row
    if role == "assistant":
        author = "bot"
        text = content
    elif platform_id is not None:
        author = "user"
        text = content
    else:
        author = "script"
        cleaned = _script_text(content, style)
        if cleaned is None:
            return None
        text = cleaned
    return BotMessage(message_id, author, text, float(timestamp))


def _attach_stats(bot: str, messages: list[BotMessage], response_stats: ResponseStatsReader) -> list[BotMessage]:
    """Attach response numbers and refresh only a fresh bot message with none."""
    bot_messages = [message for message in messages if message.author == "bot"]
    if not bot_messages:
        return messages
    identifiers = tuple(message.message_id for message in bot_messages)
    try:
        stats = response_stats.messages(bot, identifiers)
        if not isinstance(stats, dict):
            stats = {}
        newest = max(bot_messages, key=lambda message: message.message_id)
        if time.time() - newest.time < 30 and not _has_stats(stats.get(newest.message_id)):
            response_stats.collect_now()
            stats = response_stats.messages(bot, identifiers)
            if not isinstance(stats, dict):
                stats = {}
    except _ERRORS:
        return messages
    result: list[BotMessage] = []
    for message in messages:
        message_stats = stats.get(message.message_id) if message.author == "bot" else None
        if isinstance(message_stats, dict) and _has_stats(message_stats):
            result.append(replace(message, stats=message_stats))
        else:
            result.append(message)
    return result


def _open_database(database: Path) -> sqlite3.Connection:
    """Open one bot database for read-only queries."""
    uri = f"{database.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=2.0)


def _validate_message_schema(connection: sqlite3.Connection) -> None:
    """Validate the message query without fetching any history."""
    connection.execute(f"{_SELECT} LIMIT 0").fetchall()


def read_messages(bots_dir: Path, bot: str, after: int | None, limit: int, style: NoteStyle) -> MessagePage | None:
    """Read one read-only page of Telegram messages, or None on SQLite errors."""
    _validate_bot(bot)
    database = bot_database(bots_dir, bot)
    try:
        with closing(_open_database(database)) as connection:
            rows, working_after, more = _fetch_rows(connection, after, limit)
    except (OSError, sqlite3.Error):
        return None
    last_id = rows[-1][0] if rows else (working_after if working_after is not None else 0)
    messages = [message for row in rows if (message := _public_message(row, style)) is not None]
    return MessagePage(messages=messages, last_id=last_id, more=more)


def read_notice_messages(
    bots_dir: Path, bot: str, after: int | None, limit: int, style: NoteStyle
) -> NoticeMessagePage | None:
    """Read one message page for a notification cursor."""
    _validate_bot(bot)
    database = bot_database(bots_dir, bot)
    try:
        with closing(_open_database(database)) as connection:
            _validate_message_schema(connection)
            sequence = _sequence(connection)
            if after is None:
                return NoticeMessagePage(messages=[], cursor=sequence, more=False, reset=False)
            if after > sequence:
                return NoticeMessagePage(messages=[], cursor=sequence, more=False, reset=True)
            rows, _, more = _fetch_rows(connection, after, limit)
            last_row = rows[-1][0] if rows else after
            cursor = max(last_row, sequence) if not more else last_row
            messages = [message for row in rows if (message := _public_message(row, style)) is not None]
            return NoticeMessagePage(messages=messages, cursor=cursor, more=more, reset=False)
    except (OSError, sqlite3.Error):
        return None


def _message_result(message: BotMessage, repos: Collection[RepoConfig]) -> dict[str, object]:
    """Serialize one message, with stats only for bots and a commit only for scripts."""
    result: dict[str, object] = {
        "id": message.message_id,
        "author": message.author,
        "text": message.text,
        "time": int(message.time),
    }
    if message.author == "bot" and _has_stats(message.stats):
        result["stats"] = message.stats
    commit = mentioned_commit(message.text, message.time, repos) if message.author == "script" else None
    if commit is not None:
        result["commit"] = commit
    return result


def create_router(
    bots_dir: Path,
    style: NoteStyle,
    bots: Collection[str] = tuple(bot.name for bot in DEFAULT_BOTS),
    response_stats: ResponseStatsReader | None = None,
    repos: Collection[RepoConfig] = (),
) -> APIRouter:
    """Create the signed Telegram message endpoint."""
    allowed_bots = frozenset(bots)
    router = APIRouter()

    @router.get("/v1/messages/{bot}")
    def get_messages(
        bot: str,
        after: int | None = Query(default=None, ge=0),
        limit: int = Query(default=30, ge=1, le=50),
    ) -> dict[str, object]:
        """Return one public page or a sanitized HTTP error."""
        if bot not in allowed_bots:
            raise HTTPException(status_code=404, detail="unknown bot")
        page = read_messages(bots_dir, bot, after, limit, style)
        if page is None:
            raise HTTPException(status_code=503, detail="unavailable")
        if response_stats is not None:
            page = replace(page, messages=_attach_stats(bot, page.messages, response_stats))
        return {
            "messages": [_message_result(message, repos) for message in page.messages],
            "last_id": page.last_id,
            "more": page.more,
        }

    return router
