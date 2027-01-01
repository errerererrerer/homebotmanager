"""Incremental background collection of model response statistics."""

from http.client import HTTPException
import sqlite3
import threading
import time
from collections.abc import Mapping
from types import SimpleNamespace
from pathlib import Path

from .bot_paths import bot_database
from .config import Settings
from .response_sources import BotRows, build_turns, match_requests, read_bot_rows, read_model_requests
from .response_stats import ResponseStore, _dedup_key, _float, _integer

Row = dict[str, object]
OpenTurns = dict[tuple[str, str], Row]
_SOURCE_ERRORS = (OSError, sqlite3.Error, HTTPException)
_DATA_ERRORS = (ArithmeticError, LookupError, ValueError, TypeError, AttributeError, RuntimeError)
_ERRORS = _SOURCE_ERRORS + _DATA_ERRORS
_ROW_LIMIT = 2000
_ASSIGN, _CACHE = 60.0, 120.0
_KEYS, _OPEN_MAX = 3600.0, 86400.0


def _request_key(row: Mapping[str, object]) -> int | None:
    started, tokens = _float(row.get("started")), _integer(row.get("output_tokens"))
    if started is None or tokens is None:
        return None
    return _dedup_key(started, tokens)


def _last_id(rows: list[Row]) -> int | None:
    identifiers = [identifier for row in rows if (identifier := _integer(row.get("id"))) is not None]
    return max(identifiers) if identifiers else None


def _file_signature(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_mtime_ns, info.st_size


def _safe_cursor(bot: str, open_turns: OpenTurns, last_id: int) -> int:
    starts = [
        identifier
        for (name, _), turn in open_turns.items()
        if name == bot and (identifier := _integer(turn.get("turn_id"))) is not None
    ]
    return max(0, min(starts) - 1) if starts else last_id


def _assistant_turn_ids(rows: list[Row], bot: str, open_turns: OpenTurns) -> dict[int, int]:
    current = {key: _integer(turn.get("turn_id")) for key, turn in open_turns.items()}
    result: dict[int, int] = {}
    for row in rows:
        identifier, session, role = _integer(row.get("id")), row.get("session_id"), row.get("role")
        if identifier is None or not isinstance(session, str) or not session or role not in {"user", "assistant"}:
            continue
        key = (bot, session)
        if role == "user":
            current[key] = identifier
            continue
        turn_id = current.get(key)
        if turn_id is not None:
            result[identifier] = turn_id
        if row.get("finish_reason") != "tool_calls":
            current.pop(key, None)
    return result


class ResponseCollector:
    """Collect model and bot response measurements without blocking requests."""

    def __init__(self, settings: Settings, store: ResponseStore | None = None) -> None:
        """Prepare collector state without opening sources or starting a thread."""
        self.settings = settings
        self.store = ResponseStore(settings.state_dir) if store is None else store
        self._cycle_condition = threading.Condition()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._source = SimpleNamespace(cursors={}, signatures={}, open_turns={}, rows_by_bot={}, full=set())
        self._request = SimpleNamespace(pending={}, known={}, assigned={}, cycling=False)

    @property
    def wake(self) -> threading.Event:
        """Return the event used to wake periodic collection."""
        return self._wake

    def _remember_model(self, rows: list[Row], now: float) -> None:
        new: dict[int, Row] = {}
        for row in rows:
            key = _request_key(row)
            if key is None or key in self._request.known or key in new:
                continue
            new[key] = row
        if not new or not self.store.add_requests(list(new.values())):
            return
        for key, row in new.items():
            self._request.known[key] = now
            item = dict(row)
            item["dedup_key"] = key
            self._request.pending[key] = item

    def _collect_model(self, now: float) -> None:
        try:
            rows = read_model_requests(self.settings.model_url, timeout=1.0)
            self._remember_model(rows, now)
        except _ERRORS:
            pass

    def _prune(self, now: float) -> None:
        self._request.known = {k: v for k, v in self._request.known.items() if now - v <= _KEYS}
        self._request.assigned = {k: v for k, v in self._request.assigned.items() if now - v <= _KEYS}
        for bot, rows in list(self._source.rows_by_bot.items()):
            recent = [row for row in rows if (ts := _float(row.get("timestamp"))) is not None and now - ts <= _CACHE]
            if recent:
                self._source.rows_by_bot[bot] = recent
            else:
                del self._source.rows_by_bot[bot]
        for key, turn in list(self._source.open_turns.items()):
            started = _float(turn.get("started"))
            if started is None or now - started > _OPEN_MAX:
                del self._source.open_turns[key]

    def _cache_rows(self, bot: str, rows: list[Row], turn_ids: dict[int, int], now: float) -> None:
        cached = [
            dict(row, bot=bot, turn_id=turn_ids[identifier])
            for row in rows
            if row.get("role") == "assistant"
            and (identifier := _integer(row.get("id"))) is not None
            and identifier in turn_ids
            and (timestamp := _float(row.get("timestamp"))) is not None
            and now - timestamp <= _CACHE
        ]
        self._source.rows_by_bot.setdefault(bot, []).extend(cached)

    def _assign_pending(self, now: float) -> None:
        for key, row in list(self._request.pending.items()):
            ended = _float(row.get("ended"))
            if key in self._request.assigned or ended is None or ended < now - _ASSIGN:
                del self._request.pending[key]
        if not self._request.pending or not any(self._source.rows_by_bot.values()):
            return
        try:
            matched = match_requests(list(self._request.pending.values()), self._source.rows_by_bot)
        except _ERRORS:
            return
        for row in matched:
            key = _integer(row.get("dedup_key"))
            bot = row.get("bot")
            turn_id = _integer(row.get("turn_id"))
            valid = key is not None and isinstance(bot, str) and turn_id is not None
            try:
                if not valid or not self.store.assign(key, bot, turn_id):
                    continue
            except _ERRORS:
                continue
            self._request.assigned[key] = now
            del self._request.pending[key]

    def _collect_bot(self, bot: str, now: float) -> None:
        try:
            database = bot_database(self.settings.bots_dir, bot)
            signature = (_file_signature(database), _file_signature(database.with_name("state.db-wal")))
            continuing = bot in self._source.full
            if not continuing and bot in self._source.signatures and self._source.signatures[bot] == signature:
                return
            if bot not in self._source.cursors:
                saved = self.store.read_cursor(bot)
                self._source.cursors[bot] = saved if saved is not None else 0
            rows = read_bot_rows(self.settings.bots_dir, bot, self._source.cursors[bot], _ROW_LIMIT)
            if not rows:
                self._source.signatures[bot] = signature
                self._source.full.discard(bot)
                return
            source = rows if isinstance(rows, BotRows) else BotRows(rows, bot, {})
            open_turns = {key: dict(value) for key, value in self._source.open_turns.items()}
            turn_ids = _assistant_turn_ids(rows, bot, open_turns)
            completed = build_turns(source, open_turns)
            last_id = _last_id(rows)
            if last_id is None:
                return
            if completed:
                cursor = _safe_cursor(bot, open_turns, last_id)
                for turn in completed:
                    turn["cursor"] = cursor
                if not self.store.add_turns(completed):
                    return
            self._source.open_turns = open_turns
            self._source.cursors[bot] = last_id
            self._source.signatures[bot] = signature
            self._source.full = self._source.full | {bot} if len(rows) == _ROW_LIMIT else self._source.full - {bot}
            self._cache_rows(bot, rows, turn_ids, now)
        except _ERRORS:
            return

    def _cycle(self) -> None:
        now = time.time()
        self._prune(now)
        self._collect_model(now)
        for bot in self.settings.bots:
            self._collect_bot(bot.name, now)
        self._assign_pending(now)

    def _run(self) -> None:
        while not self._wake.is_set():
            self.collect_now(timeout=0.0)
            self._wake.wait(0.2 if self._source.full else 10.0)

    def start(self) -> None:
        """Start one daemon collector thread when it is not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._wake.clear()
        self._thread = threading.Thread(target=self._run, name="response-collector", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Wake the periodic wait and bound shutdown waiting to two seconds."""
        self._wake.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return
        thread.join(timeout=2.0)

    def collect_now(self, timeout: float = 1.0) -> None:
        """Run one cycle synchronously, waiting briefly for an active cycle."""
        started = False
        try:
            with self._cycle_condition:
                if not self._cycle_condition.wait_for(lambda: not self._request.cycling, timeout=max(0.0, timeout)):
                    return
                self._request.cycling = True
                started = True
            self._cycle()
        except _ERRORS:
            return
        finally:
            if started:
                with self._cycle_condition:
                    self._request.cycling = False
                    self._cycle_condition.notify_all()
