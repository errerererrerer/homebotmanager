"""Read-only SQL summaries of persisted model response statistics."""

import math
import sqlite3
import time
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from .response_sources import _session_roots
from .response_stats import ResponseStore, _float, _integer
from .tokens import _open_bot_database, day_start

_PERIODS = (("today", 0), ("week", 6), ("month", 29))
_SECONDS = {"last_hour": 3600.0, "last_24h": 86400.0, "last_7d": 604800.0}
_ERRORS = (sqlite3.Error, OSError, ArithmeticError, LookupError, ValueError, TypeError, RuntimeError)


def _has_stats(stats: object) -> bool:
    """Return whether a stats mapping contains at least one public number."""
    return isinstance(stats, dict) and any(
        stats.get(key) is not None for key in ("output_tokens", "tok_s", "response_s")
    )


_SINCE_QUERY = "SELECT MIN(started) AS since FROM requests WHERE output_tokens IS NOT NULL"


def _open_connection(store: ResponseStore) -> sqlite3.Connection:
    """Open the existing statistics database read-only, never initializing it."""
    database = store.state_dir / "response-stats.db"
    if not database.is_file():
        raise sqlite3.OperationalError("response statistics are unavailable")
    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)
    connection.row_factory = sqlite3.Row
    return connection


def _where(column: str, start: float | None, end: float | None, extra: str = "") -> tuple[str, tuple[float, ...]]:
    """Build a bounded SQL predicate from internal column names."""
    clauses = [extra] if extra else []
    parameters: list[float] = []
    if start is not None:
        clauses.append(f"{column} >= ?")
        parameters.append(start)
    if end is not None:
        clauses.append(f"{column} <= ?")
        parameters.append(end)
    predicate = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return predicate, tuple(parameters)


def _ratio(numerator: object, denominator: object) -> float | None:
    """Divide two SQL aggregates only when both values are usable."""
    top, bottom = _float(numerator), _float(denominator)
    if top is None or bottom is None or bottom <= 0:
        return None
    value = top / bottom
    return value if math.isfinite(value) else None


_AGGREGATE_TURN = """
    SELECT t.last_message_id, t.turn_id, t.started, t.ended, t.request_count,
    COUNT(r.dedup_key) AS assigned,
    SUM(r.output_tokens) AS output_tokens,
    SUM(CASE WHEN r.output_tokens IS NOT NULL AND r.writing_seconds > 0 THEN r.output_tokens END) AS speed_tokens,
    SUM(CASE WHEN r.output_tokens IS NOT NULL AND r.writing_seconds > 0 THEN r.writing_seconds END) AS speed_seconds,
    SUM(CASE WHEN r.dedup_key IS NOT NULL AND (
        r.output_tokens IS NULL OR r.output_tokens < 0 OR r.writing_seconds IS NULL OR r.writing_seconds <= 0
    ) THEN 1 ELSE 0 END) AS incomplete
    FROM turns t LEFT JOIN requests r ON r.bot = t.bot AND r.turn_id = t.turn_id
"""


def _response_stats(row: sqlite3.Row) -> dict[str, object] | None:
    """Convert one aggregated response without hiding incomplete token sums."""
    started, ended = _float(row["started"]), _float(row["ended"])
    if started is None or ended is None:
        return None
    response_s = ended - started
    if not math.isfinite(response_s) or response_s < 0:
        return None
    expected = _integer(row["request_count"])
    complete = expected is not None and _integer(row["assigned"]) == expected and _integer(row["incomplete"]) == 0
    output_tokens = _integer(row["output_tokens"]) if complete else None
    tok_s = _ratio(row["speed_tokens"], row["speed_seconds"]) if complete else None
    return {"output_tokens": output_tokens, "tok_s": tok_s, "response_s": response_s}


def _root_conversation(bots_dir: Path, bot: str, session_id: str) -> str:
    """Resolve a session to its root without exposing source rows."""
    try:
        with closing(_open_bot_database(bots_dir, bot)) as connection:
            roots = _session_roots(connection)
    except (OSError, sqlite3.Error):
        return session_id
    return roots.get(session_id, session_id)


@dataclass
class ResponseSummary:
    """Calculate and briefly cache usage statistics from one response store."""

    store: ResponseStore
    bots: tuple[str, ...] = ()
    clock: Callable[[], float] = time.time
    _cache: dict[str, object] | None = field(default=None, init=False, repr=False)
    _cache_time: float = field(default=0.0, init=False, repr=False)
    _all_time_cache: dict[str, object] | None = field(default=None, init=False, repr=False)
    _all_time_time: float = field(default=0.0, init=False, repr=False)

    def _connect(self) -> sqlite3.Connection:
        """Open the existing database read-only, never initializing it."""
        return _open_connection(self.store)

    def _request_stats(self, connection: sqlite3.Connection, start: float | None, end: float | None) -> sqlite3.Row:
        """Aggregate request tokens, waiting time and writing speed in SQL."""
        predicate, parameters = _where("started", start, end)
        return connection.execute(
            f"""SELECT SUM(output_tokens) AS output_tokens, AVG(ttft_s) AS ttft_s,
            SUM(CASE WHEN output_tokens IS NOT NULL AND writing_seconds > 0 THEN output_tokens END) AS speed_tokens,
            SUM(CASE WHEN output_tokens IS NOT NULL AND writing_seconds > 0 THEN writing_seconds END) AS speed_seconds
            FROM requests{predicate}""",
            parameters,
        ).fetchone()

    def _bots(self, connection: sqlite3.Connection, start: float | None, end: float | None) -> list[dict[str, object]]:
        """Return configured bots with completed responses in configured order."""
        predicate, parameters = _where("t.started", start, end, "t.ended IS NOT NULL")
        rows = connection.execute(
            f"""SELECT t.bot, COUNT(DISTINCT t.turn_id) AS response_count,
            SUM(r.output_tokens) AS output_tokens,
            COUNT(DISTINCT CASE WHEN r.output_tokens IS NOT NULL THEN t.turn_id END) AS token_responses
            FROM turns t LEFT JOIN requests r ON r.bot = t.bot AND r.turn_id = t.turn_id{predicate}
            GROUP BY t.bot""",
            parameters,
        ).fetchall()
        by_bot = {row["bot"]: row for row in rows}
        result: list[dict[str, object]] = []
        for bot in self.bots:
            row = by_bot.get(bot)
            if row is None:
                continue
            result.append(
                {
                    "bot": bot,
                    "output_tokens": row["output_tokens"],
                    "response_count": int(row["response_count"]),
                    "tokens_per_response": _ratio(row["output_tokens"], row["token_responses"]),
                }
            )
        return result

    def _conversation_count(self, connection: sqlite3.Connection, start: float | None, end: float | None) -> int:
        """Count distinct bot and conversation pairs with token measurements."""
        predicate, parameters = _where(
            "t.started",
            start,
            end,
            "t.ended IS NOT NULL AND r.output_tokens IS NOT NULL AND t.conversation_id IS NOT NULL",
        )
        row = connection.execute(
            f"""SELECT COUNT(*) AS conversations FROM (
                SELECT DISTINCT t.bot, t.conversation_id
                FROM turns t JOIN requests r ON r.bot = t.bot AND r.turn_id = t.turn_id{predicate}
            )""",
            parameters,
        ).fetchone()
        return int(row["conversations"])

    def _period(
        self,
        connection: sqlite3.Connection,
        start: float | None,
        end: float | None,
        since: float | None,
    ) -> dict[str, object]:
        """Aggregate one period, including responses and their conversations."""
        requests = self._request_stats(connection, start, end)
        predicate, parameters = _where("t.started", start, end, "t.ended IS NOT NULL")
        turns = connection.execute(
            f"SELECT COUNT(*) AS response_count, AVG(t.ended - t.started) AS response_s FROM turns t{predicate}",
            parameters,
        ).fetchone()
        token_predicate, token_parameters = _where("t.started", start, end, "t.ended IS NOT NULL")
        tokens = connection.execute(
            f"""SELECT SUM(r.output_tokens) AS output_tokens,
            COUNT(DISTINCT CASE WHEN r.output_tokens IS NOT NULL THEN t.bot || ':' || t.turn_id END) AS responses
            FROM turns t JOIN requests r ON r.bot = t.bot AND r.turn_id = t.turn_id{token_predicate}""",
            token_parameters,
        ).fetchone()
        conversations = self._conversation_count(connection, start, end)
        response_count = int(turns["response_count"])
        complete = start is not None and since is not None and since <= start
        return {
            "output_tokens": requests["output_tokens"],
            "response_count": response_count,
            "tokens_per_response": _ratio(tokens["output_tokens"], tokens["responses"]),
            "tokens_per_conversation": _ratio(tokens["output_tokens"], conversations),
            "tok_s": _ratio(requests["speed_tokens"], requests["speed_seconds"]),
            "ttft_s": _float(requests["ttft_s"]),
            "response_s": _float(turns["response_s"]),
            "since": since,
            "complete": complete,
            "bots": self._bots(connection, start, end),
        }

    def _rate(self, connection: sqlite3.Connection, start: float, end: float) -> float | None:
        """Return one rolling token-weighted writing speed."""
        requests = self._request_stats(connection, start, end)
        return _ratio(requests["speed_tokens"], requests["speed_seconds"])

    def _max_rate(self, connection: sqlite3.Connection, start: float, end: float) -> float | None:
        """Return the fastest qualifying question from the last seven days."""
        predicate, parameters = _where("started", start, end)
        row = connection.execute(
            f"""SELECT MAX(CASE WHEN output_tokens >= 100 AND writing_seconds > 0
            THEN output_tokens * 1.0 / writing_seconds END) AS maximum FROM requests{predicate}""",
            parameters,
        ).fetchone()
        return _float(row["maximum"])

    def _hourly(self, connection: sqlite3.Connection, now: float) -> list[dict[str, object]]:
        """Return 24 chronological hour buckets with null for missing measurements."""
        current_hour = int(now // 3600) * 3600
        oldest = current_hour - 23 * 3600
        predicate, parameters = _where("started", float(oldest), now)
        rows = connection.execute(
            f"""SELECT CAST(started / 3600 AS INTEGER) * 3600 AS hour_start,
            SUM(CASE WHEN output_tokens IS NOT NULL AND writing_seconds > 0 THEN output_tokens END) AS tokens,
            SUM(CASE WHEN output_tokens IS NOT NULL AND writing_seconds > 0 THEN writing_seconds END) AS seconds
            FROM requests{predicate} GROUP BY hour_start""",
            parameters,
        ).fetchall()
        by_hour = {int(row["hour_start"]): _ratio(row["tokens"], row["seconds"]) for row in rows}
        return [{"hour_start": hour, "tok_s": by_hour.get(hour)} for hour in range(oldest, current_hour + 1, 3600)]

    def read(self, now: float | None = None) -> dict[str, object] | None:
        """Return a cached summary, or null when the store cannot be read."""
        current = self.clock() if now is None else now
        cached = self._cache
        general_fresh = cached is not None and current - self._cache_time < 15.0
        all_time_fresh = self._all_time_cache is not None and current - self._all_time_time < 300.0
        if general_fresh and all_time_fresh:
            return cached
        try:
            with closing(self._connect()) as connection:
                since = _float(connection.execute(_SINCE_QUERY).fetchone()["since"])
                if general_fresh:
                    all_time = self._period(connection, None, None, since)
                    self._all_time_cache = all_time
                    self._all_time_time = current
                    result = dict(cached)
                    result["all_time"] = all_time
                    self._cache = result
                    return result
                periods: dict[str, object] = {}
                for name, days_back in _PERIODS:
                    start = day_start(current, days_back=days_back) if days_back else day_start(current)
                    periods[name] = self._period(connection, start, current, since)
                if all_time_fresh:
                    all_time = self._all_time_cache
                else:
                    all_time = self._period(connection, None, None, since)
                    self._all_time_cache = all_time
                    self._all_time_time = current
                result = dict(periods)
                result["all_time"] = all_time
                for name, seconds in _SECONDS.items():
                    result[name] = self._rate(connection, current - seconds, current)
                result["max_7d"] = self._max_rate(connection, current - _SECONDS["last_7d"], current)
                result["hourly"] = self._hourly(connection, current)
        except _ERRORS:
            return None
        self._cache = result
        self._cache_time = current
        return result


class ResponseStatsReader:
    """Read one response or a page of response statistics from the collector store."""

    def __init__(self, bots_dir: Path, store: ResponseStore, collect_now: Callable[[], None]) -> None:
        """Store read-only source locations and the collector refresh callback."""
        self.bots_dir = bots_dir
        self.store = store
        self._collect_now = collect_now

    def collect_now(self) -> None:
        """Run one collector cycle for a caller that needs fresh measurements."""
        self._collect_now()

    def chat(self, bot: str, session_id: str, started_at: float) -> dict[str, object] | None:
        """Return the latest completed response for one session after a task start."""
        started = _float(started_at)
        if started is None or not session_id:
            return None
        try:
            conversation = _root_conversation(self.bots_dir, bot, session_id)
            with closing(_open_connection(self.store)) as connection:
                row = connection.execute(
                    f"""{_AGGREGATE_TURN}
                    WHERE t.bot = ? AND t.conversation_id = ? AND t.ended IS NOT NULL AND t.ended > ?
                    GROUP BY t.last_message_id, t.turn_id, t.started, t.ended, t.request_count
                    ORDER BY t.ended DESC, t.turn_id DESC LIMIT 1""",
                    (bot, conversation, started),
                ).fetchone()
                return _response_stats(row) if row is not None else None
        except _ERRORS:
            return None

    def messages(self, bot: str, message_ids: Collection[int]) -> dict[int, dict[str, object]]:
        """Return statistics for all requested bot messages with one SQL query."""
        identifiers = sorted({identifier for value in message_ids if (identifier := _integer(value)) is not None})
        if not identifiers:
            return {}
        placeholders = ",".join("?" for _ in identifiers)
        try:
            with closing(_open_connection(self.store)) as connection:
                rows = connection.execute(
                    f"""{_AGGREGATE_TURN}
                    WHERE t.bot = ? AND t.last_message_id IN ({placeholders}) AND t.ended IS NOT NULL
                    GROUP BY t.last_message_id, t.turn_id, t.started, t.ended, t.request_count
                    ORDER BY t.last_message_id""",
                    (bot, *identifiers),
                ).fetchall()
                result: dict[int, dict[str, object]] = {}
                for row in rows:
                    message_id = _integer(row["last_message_id"])
                    stats = _response_stats(row)
                    if message_id is not None and stats is not None:
                        result[message_id] = stats
                return result
        except _ERRORS:
            return {}
