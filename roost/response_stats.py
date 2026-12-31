"""Persistent request and response statistics."""

import hashlib
import math
import os
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

_DEDUP_MASK = (1 << 63) - 1
_T = TypeVar("_T")


def _dedup_key(started: float, output_tokens: int | None) -> int:
    """Return a stable 63-bit key without using the source request id."""
    started_ms, token_part = int(round(started * 1000)), "" if output_tokens is None else str(output_tokens)
    digest = hashlib.sha256(f"{started_ms}:{token_part}".encode("ascii")).digest()
    return int.from_bytes(digest[:8], "big") & _DEDUP_MASK


def _float(value: object) -> float | None:
    """Convert a finite numeric value, rejecting booleans and invalid data."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _integer(value: object) -> int | None:
    """Convert an integer without accepting booleans or fractional numbers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _request_values(row: Mapping[str, object]) -> tuple[object, ...] | None:
    """Normalize one request row, returning None for an unusable row."""
    started = _float(row.get("started"))
    raw_tokens = row.get("output_tokens")
    tokens = _integer(raw_tokens)
    bot = row.get("bot")
    turn_id = _integer(row.get("turn_id"))
    invalid = (
        raw_tokens is not None and tokens is None,
        bot is not None and not isinstance(bot, str),
        row.get("turn_id") is not None and turn_id is None,
    )
    if started is None or any(invalid):
        return None
    writing_seconds = _float(row.get("writing_seconds"))
    decode_rate = _float(row.get("decode_tok_s"))
    if writing_seconds is None and decode_rate is not None and decode_rate > 0 and tokens is not None:
        writing_seconds = tokens / decode_rate
    ended = _float(row.get("ended"))
    duration = _float(row.get("duration_s"))
    ttft = _float(row.get("ttft_s"))
    return _dedup_key(started, tokens), started, ended, duration, ttft, tokens, writing_seconds, bot or None, turn_id


def _turn_values(row: Mapping[str, object]) -> tuple[object, ...] | None:
    """Normalize one response row and its optional source cursor."""
    bot = row.get("bot")
    turn_id = _integer(row.get("turn_id"))
    conversation_id = row.get("conversation_id")
    started = _float(row.get("started"))
    if not isinstance(bot, str) or not bot or turn_id is None or conversation_id is None or started is None:
        return None
    if not isinstance(conversation_id, (str, int)) or isinstance(conversation_id, bool):
        return None
    last_message_id = _integer(row.get("last_message_id"))
    request_count = _integer(row.get("request_count"))
    cursor = _integer(row.get("cursor", row.get("last_id")))
    ended = _float(row.get("ended"))
    return bot, turn_id, str(conversation_id), started, ended, last_message_id, request_count, cursor


_UPDATE_REQUEST_SQL = "UPDATE requests SET bot = ?, turn_id = ? WHERE dedup_key = ?"
_INSERT_REQUEST_SQL = """INSERT OR IGNORE INTO requests (dedup_key, started, ended, duration_s, ttft_s,
    output_tokens, writing_seconds, bot, turn_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"""
_UPSERT_TURN_SQL = """INSERT INTO turns (bot,turn_id,conversation_id,started,ended,last_message_id,request_count)
    VALUES (?,?,?,?,?,?,?) ON CONFLICT(bot,turn_id) DO UPDATE SET conversation_id=excluded.conversation_id,
    started=excluded.started,ended=COALESCE(excluded.ended,turns.ended),
    last_message_id=COALESCE(excluded.last_message_id,turns.last_message_id),
    request_count=COALESCE(excluded.request_count,turns.request_count)
    WHERE excluded.conversation_id IS NOT turns.conversation_id OR excluded.started IS NOT turns.started
    OR COALESCE(excluded.ended,turns.ended) IS NOT turns.ended
    OR COALESCE(excluded.last_message_id,turns.last_message_id) IS NOT turns.last_message_id
    OR COALESCE(excluded.request_count,turns.request_count) IS NOT turns.request_count"""
_UPSERT_CURSOR_SQL = """INSERT INTO cursors (bot,last_id) VALUES (?,?) ON CONFLICT(bot) DO UPDATE SET last_id=CASE
    WHEN cursors.last_id IS NULL OR excluded.last_id>cursors.last_id THEN excluded.last_id ELSE cursors.last_id END"""


_SCHEMA = """CREATE TABLE IF NOT EXISTS requests(dedup_key INTEGER PRIMARY KEY,started REAL,ended REAL,duration_s
    REAL,ttft_s REAL,output_tokens INTEGER,writing_seconds REAL,bot TEXT,turn_id INTEGER); CREATE TABLE IF NOT EXISTS
    turns(bot TEXT NOT NULL,turn_id INTEGER NOT NULL,conversation_id TEXT, started REAL,ended REAL,last_message_id
    INTEGER,request_count INTEGER,PRIMARY KEY(bot,turn_id)); CREATE TABLE IF NOT EXISTS cursors(bot TEXT PRIMARY KEY,
    last_id INTEGER); CREATE INDEX IF NOT EXISTS requests_started ON requests(started, output_tokens, writing_seconds,
    ttft_s); CREATE INDEX IF NOT EXISTS requests_turn ON requests(bot, turn_id, output_tokens);
    CREATE INDEX IF NOT EXISTS turns_started ON turns(started);"""


@dataclass
class ResponseStore:
    """Store request measurements, responses and cursors."""

    state_dir: Path
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def _connect(self) -> sqlite3.Connection:
        """Open the database with private permissions and row names."""
        database = self.state_dir / "response-stats.db"
        database.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(database, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        connection = sqlite3.connect(database, timeout=0.2)
        try:
            connection.row_factory = sqlite3.Row
            connection.executescript(_SCHEMA)
            connection.commit()
        except sqlite3.Error:
            connection.close()
            raise
        return connection

    def _run(self, operation: Callable[[sqlite3.Connection], _T]) -> _T | None:
        """Run one locked operation and contain database and filesystem failures."""
        with self._lock:
            try:
                with closing(self._connect()) as connection:
                    with connection:
                        return operation(connection)
            except (sqlite3.OperationalError, sqlite3.IntegrityError, OSError):
                return None
            except sqlite3.DatabaseError:
                return self._recover(operation)

    def _recover(self, operation: Callable[[sqlite3.Connection], _T]) -> _T | None:
        """Move a corrupt database aside and retry the operation once."""
        try:
            database = self.state_dir / "response-stats.db"
            database.replace(database.with_name(database.name + ".bad"))
            with closing(self._connect()) as connection:
                with connection:
                    return operation(connection)
        except (sqlite3.DatabaseError, OSError):
            return None

    def add_requests(self, rows: Iterable[Mapping[str, object]]) -> bool:
        """Insert new request measurements and report whether the write succeeded."""
        values = [value for row in rows if (value := _request_values(row)) is not None]

        def write(connection: sqlite3.Connection) -> bool:
            connection.executemany(_INSERT_REQUEST_SQL, values)
            return True

        return self._run(write) is True

    def add_turns(self, rows: Iterable[Mapping[str, object]]) -> bool:
        """Insert or complete responses, save cursors and report write success."""
        values = [value for row in rows if (value := _turn_values(row)) is not None]

        def write(connection: sqlite3.Connection) -> bool:
            connection.executemany(_UPSERT_TURN_SQL, (value[:7] for value in values))
            connection.executemany(_UPSERT_CURSOR_SQL, ((v[0], v[7]) for v in values if v[7] is not None))
            return True

        return self._run(write) is True

    def assign(self, dedup_key: int, bot: str | None, turn_id: int | None) -> bool:
        """Assign one request to a bot response and report write success."""
        key = _integer(dedup_key)
        response_turn = _integer(turn_id)
        if key is None or (bot is not None and not isinstance(bot, str)):
            return False
        if turn_id is not None and response_turn is None:
            return False
        if bot is not None and response_turn is None:
            return False

        def write(connection: sqlite3.Connection) -> bool:
            connection.execute(_UPDATE_REQUEST_SQL, (bot or None, response_turn, key))
            return True

        return self._run(write) is True

    def _read_rows(self, query: str) -> list[dict[str, object]]:
        """Read rows as dictionaries, returning an empty list when unavailable."""
        return self._run(lambda connection: [dict(row) for row in connection.execute(query)]) or []

    def read_requests(self) -> list[dict[str, object]]:
        """Return detailed request measurements in chronological order."""
        return self._read_rows("SELECT * FROM requests ORDER BY started, dedup_key")

    def read_turns(self) -> list[dict[str, object]]:
        """Return response rows in bot and turn order."""
        return self._read_rows("SELECT * FROM turns ORDER BY bot, turn_id")

    def read_cursor(self, bot: str) -> int | None:
        """Return the last source row saved for one bot."""
        row = self._run(lambda c: c.execute("SELECT last_id FROM cursors WHERE bot = ?", (bot,)).fetchone())
        return _integer(row["last_id"]) if row is not None else None
