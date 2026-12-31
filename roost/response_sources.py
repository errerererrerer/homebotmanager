"""Read model request measurements and bot response source rows."""

import http.client
import json
import math
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from contextlib import closing, suppress
from pathlib import Path
from typing import Any, cast

from .bot_client import (
    BotError,
    _check_response_status,
    _close_http_error,
    _close_response,
    _get_opener,
    _read_body,
)
from .response_stats import _float
from .tokens import _open_bot_database

Row = dict[str, object]


class BotRows(list[Row]):
    """Message rows with source metadata kept outside the planned columns."""

    def __init__(self, rows: list[Row], bot: str, session_roots: dict[str, str]) -> None:
        super().__init__(rows)
        self.bot = bot
        self.session_roots = session_roots


_BOT_ROWS_SQL = """
    SELECT m.id, m.session_id, m.role, m.timestamp, m.finish_reason FROM messages AS m
    WHERE m.role IN ('user', 'assistant') AND m.id > ? AND m._compressed_summary = 0 AND NOT EXISTS (
        SELECT 1 FROM messages AS older
        WHERE older.session_id = m.session_id AND older.message_uid = m.message_uid AND older.id < m.id
    )
    ORDER BY m.id ASC LIMIT ?
"""


def _number(value: object) -> float | None:
    """Return a finite JSON number, rejecting booleans and numeric strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return _float(value)


def _integer(value: object) -> int | None:
    """Return an integral JSON number without accepting booleans."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _parse_request(item: object) -> Row | None:
    """Convert one metrics entry, returning None for an unusable entry."""
    if not isinstance(item, dict):
        return None
    started = _number(item.get("time"))
    duration = _number(item.get("duration_s"))
    tokens = _integer(item.get("output_tokens"))
    rate = _number(item.get("decode_tok_s"))
    ttft = _number(item.get("ttft_s"))
    if started is None or duration is None or duration < 0 or tokens is None or tokens < 0:
        return None
    if (item.get("ttft_s") is not None and ttft is None) or (item.get("decode_tok_s") is not None and rate is None):
        return None
    try:
        ended = started + duration
        writing = tokens / rate if rate is not None and rate > 0 else None
    except OverflowError:
        return None
    if not math.isfinite(ended) or (writing is not None and not math.isfinite(writing)):
        return None
    return {
        "started": started,
        "ended": ended,
        "duration_s": duration,
        "ttft_s": ttft,
        "output_tokens": tokens,
        "writing_seconds": writing,
    }


def _parse_metrics(body: bytes) -> list[Row]:
    """Decode a bounded metrics body and skip invalid request entries."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
        return []
    rows: list[Row] = []
    for item in data["requests"][:12]:
        parsed = _parse_request(item)
        if parsed is not None:
            rows.append(parsed)
    return rows


def read_model_requests(model_url: str, timeout: float = 1.0) -> list[Row]:
    """Read Basalt request metrics without following redirects or accepting Prometheus text."""
    if not model_url:
        return []
    request = urllib.request.Request(f"{model_url.rstrip('/')}/metrics", method="GET")
    response: Any = None
    try:
        open_request = _get_opener(None)
        response = cast(Any, open_request(request, timeout=timeout))
        _check_response_status(response)
        body = _read_body(response)
        return _parse_metrics(body)
    except urllib.error.HTTPError as exc:
        with suppress(OSError, http.client.HTTPException):
            _close_http_error(exc)
        return []
    except (BotError, OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, OverflowError):
        return []
    finally:
        if response is not None:
            with suppress(OSError, http.client.HTTPException):
                _close_response(response)


def _root_session(session: str, parents: Mapping[str, str]) -> str:
    """Follow session parents for at most twenty steps."""
    current = session
    for _ in range(20):
        parent = parents.get(current)
        if parent is None:
            break
        current = parent
    return current


def _session_roots(connection: sqlite3.Connection) -> dict[str, str]:
    """Read session ancestry without making it a required message column."""
    try:
        raw = connection.execute("SELECT id, parent_session_id FROM sessions").fetchall()
    except sqlite3.Error:
        return {}
    parents = {str(row[0]): str(row[1]) for row in raw if row[0] is not None and row[1] is not None}
    return {str(row[0]): _root_session(str(row[0]), parents) for row in raw if row[0] is not None}


def read_bot_rows(bots_dir: Path, bot: str, after_id: int = 0, limit: int = 2000) -> BotRows:
    """Read filtered message rows through the shared read-only database opener."""
    limit = min(max(limit, 0), 2000)
    try:
        with closing(_open_bot_database(bots_dir, bot)) as connection:
            connection.row_factory = sqlite3.Row
            raw = connection.execute(_BOT_ROWS_SQL, (after_id, limit)).fetchall()
            roots = _session_roots(connection)
    except (OSError, sqlite3.Error):
        return BotRows([], bot, {})
    columns = ("id", "session_id", "role", "timestamp", "finish_reason")
    rows = [{column: row[column] for column in columns} for row in raw]
    return BotRows(rows, bot, roots)


def _text(value: object) -> str | None:
    """Return a nonempty text value from a source row."""
    return value if isinstance(value, str) and value else None


def _new_turn(identifier: int, timestamp: float, bot: str, conversation: str) -> Row:
    """Create the mutable state of one response started by a user row."""
    turn: Row = {
        "turn_id": identifier,
        "conversation_id": conversation,
        "started": timestamp,
        "ended": None,
        "last_message_id": None,
        "request_count": 0,
    }
    if bot:
        turn["bot"] = bot
    return turn


def build_turns(
    rows: Iterable[Mapping[str, object]],
    open_turns: dict[tuple[str, str], Row],
) -> list[Row]:
    """Group user/assistant rows into responses and retain unfinished sessions."""
    items = list(rows)
    roots = getattr(rows, "session_roots", {})
    source_bot = getattr(rows, "bot", "")

    completed: list[Row] = []
    for row in items:
        identifier = _integer(row.get("id"))
        session = _text(row.get("session_id"))
        timestamp = _number(row.get("timestamp"))
        role = row.get("role")
        if identifier is None or session is None or timestamp is None or role not in {"user", "assistant"}:
            continue
        bot = _text(row.get("bot")) or source_bot
        key = (bot, session)
        if role == "user":
            previous = open_turns.get(key)
            if previous is not None:
                completed.append(dict(previous))
                del open_turns[key]
            open_turns[key] = _new_turn(identifier, timestamp, bot, roots.get(session, session))
            continue
        turn = open_turns.get(key)
        if turn is None:
            continue
        turn["request_count"] = cast(int, turn["request_count"]) + 1
        if row.get("finish_reason") != "tool_calls":
            turn["ended"] = timestamp
            turn["last_message_id"] = identifier
            completed.append(dict(turn))
            del open_turns[key]
    return completed


def _turn_assignments(rows: Iterable[Mapping[str, object]]) -> dict[int, int]:
    """Map assistant message ids to the user id that started their response."""
    current: dict[str, int] = {}
    assignments: dict[int, int] = {}
    for row in rows:
        identifier = _integer(row.get("id"))
        session = _text(row.get("session_id"))
        role = row.get("role")
        if identifier is None or session is None:
            continue
        if role == "user":
            current[session] = identifier
        elif role == "assistant":
            turn_id = _integer(row.get("turn_id"))
            if turn_id is None:
                turn_id = current.get(session)
            if turn_id is not None:
                assignments[identifier] = turn_id
            if row.get("finish_reason") != "tool_calls":
                current.pop(session, None)
    return assignments


def _candidate_rows(
    request: Mapping[str, object],
    sources: Mapping[str, list[Mapping[str, object]]],
    turn_ids: Mapping[str, Mapping[int, int]],
) -> dict[tuple[str, int], int | None]:
    """Find assistant rows in one request's inclusive time window."""
    ended = _number(request.get("ended"))
    if ended is None:
        return {}
    candidates: dict[tuple[str, int], int | None] = {}
    for bot, rows in sources.items():
        for row in rows:
            identifier = _integer(row.get("id"))
            timestamp = _number(row.get("timestamp"))
            if row.get("role") != "assistant" or identifier is None or timestamp is None:
                continue
            if ended - 0.2 <= timestamp <= ended + 1.0:
                candidates[(bot, identifier)] = turn_ids.get(bot, {}).get(identifier)
    return candidates


def match_requests(
    requests: Iterable[Mapping[str, object]],
    rows_by_bot: Mapping[str, Iterable[Mapping[str, object]]],
) -> list[Row]:
    """Assign only one-to-one request/assistant-row matches and leave ambiguity empty."""
    sources = {bot: list(rows) for bot, rows in rows_by_bot.items()}
    turn_ids = {bot: _turn_assignments(rows) for bot, rows in sources.items()}
    request_rows = list(requests)
    candidates = [_candidate_rows(request, sources, turn_ids) for request in request_rows]
    usage: dict[tuple[str, int], int] = {}
    for rows in candidates:
        for key in rows:
            usage[key] = usage.get(key, 0) + 1

    matched: list[Row] = []
    for request, rows in zip(request_rows, candidates):
        item = dict(request)
        key = next(iter(rows)) if len(rows) == 1 else None
        if key is not None and usage[key] == 1 and rows[key] is not None:
            bot, _ = key
            item["bot"] = bot
            item["turn_id"] = rows[key]
        else:
            item["bot"] = None
            item["turn_id"] = None
        matched.append(item)
    return matched
