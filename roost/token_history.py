"""Persistent token totals that survive session removal and restarts."""

import os
import sqlite3
import threading
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from .tokens import TokenUsage, _open_bot_database


@dataclass(frozen=True)
class HistoryTotals:
    """Cumulative token totals in the supplied bot order."""

    since: int | None
    usages: list[TokenUsage | None]


@dataclass
class TokenHistory:
    """Store the highest token counters for every bot session."""

    state_dir: Path
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def _database(self) -> Path:
        """Return the persistent database path."""
        return self.state_dir / "token-history.db"

    @property
    def _bad_database(self) -> Path:
        """Return the corrupt database backup path."""
        return self.state_dir / "token-history.db.bad"

    def read(self, bots_dir: Path, bots: Collection[str]) -> HistoryTotals:
        """Merge current bot sessions into the persistent history."""
        with self._lock:
            try:
                return self._read(bots_dir, bots)
            except (sqlite3.OperationalError, OSError):
                return self._unavailable(bots)
            except sqlite3.DatabaseError:
                try:
                    self._database.replace(self._bad_database)
                    return self._read(bots_dir, bots)
                except (sqlite3.DatabaseError, OSError):
                    return self._unavailable(bots)

    def _read(self, bots_dir: Path, bots: Collection[str]) -> HistoryTotals:
        """Read and update history while the instance lock is held."""
        with closing(self._connect()) as connection:
            self._initialize(connection)
            readable = self._merge(connection, bots_dir, bots)
            return self._totals(connection, bots, readable)

    @staticmethod
    def _unavailable(bots: Collection[str]) -> HistoryTotals:
        """Return no totals when the persistent database is unavailable."""
        return HistoryTotals(since=None, usages=[None] * len(bots))

    def _connect(self) -> sqlite3.Connection:
        """Open the persistent database with private permissions."""
        self._database.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self._database, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if (os.fstat(descriptor).st_mode & 0o777) != 0o600:
                os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        return sqlite3.connect(self._database, timeout=0.2)

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        """Create the history schema only when it is missing."""
        row = connection.execute("""
            SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'
            """).fetchone()
        if row is None:
            connection.execute("""
                CREATE TABLE sessions (
                    bot TEXT,
                    id TEXT,
                    started_at REAL,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    cached_tokens INTEGER,
                    PRIMARY KEY (bot, id)
                )
                """)
            connection.commit()

    @staticmethod
    def _read_source(bots_dir: Path, bot: str) -> list[tuple[str, float | None, int, int, int]]:
        """Read one bot database without modifying it."""
        with closing(_open_bot_database(bots_dir, bot)) as source:
            return source.execute("""
                SELECT
                    id,
                    started_at,
                    COALESCE(input_tokens, 0),
                    COALESCE(output_tokens, 0),
                    COALESCE(cache_read_tokens, 0)
                FROM sessions
                """).fetchall()

    @staticmethod
    def _merge_row(
        saved: tuple[float | None, int, int, int],
        incoming: tuple[float | None, int, int, int],
    ) -> tuple[float | None, int, int, int]:
        """Keep the earliest start and the highest value of each counter."""
        if saved[0] is None:
            started_at = incoming[0]
        elif incoming[0] is None:
            started_at = saved[0]
        else:
            started_at = min(saved[0], incoming[0])
        return (
            started_at,
            max(saved[1], incoming[1]),
            max(saved[2], incoming[2]),
            max(saved[3], incoming[3]),
        )

    def _merge(self, connection: sqlite3.Connection, bots_dir: Path, bots: Collection[str]) -> dict[str, bool]:
        """Write only new sessions and rows whose merged values changed."""
        existing = {(row[0], row[1]): (row[2], row[3], row[4], row[5]) for row in connection.execute("""
                SELECT bot, id, started_at, input_tokens, output_tokens, cached_tokens FROM sessions
                """)}
        readable = {}
        with connection:
            for bot in bots:
                try:
                    rows = self._read_source(bots_dir, bot)
                except (sqlite3.Error, OSError):
                    readable[bot] = False
                    continue
                readable[bot] = True
                for row in rows:
                    self._merge_session(connection, existing, bot, row)
        return readable

    def _merge_session(
        self,
        connection: sqlite3.Connection,
        existing: dict[tuple[str, str], tuple[float | None, int, int, int]],
        bot: str,
        row: tuple[str, float | None, int, int, int],
    ) -> None:
        """Merge one source row into the persistent transaction."""
        session_id, started_at, input_tokens, output_tokens, cached_tokens = row
        key = (bot, str(session_id))
        incoming = (started_at, input_tokens, output_tokens, cached_tokens)
        current = existing.get(key)
        if current is None:
            connection.execute(
                """
                INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)
                """,
                (bot, str(session_id), *incoming),
            )
            existing[key] = incoming
            return
        merged = self._merge_row(current, incoming)
        if merged != current:
            connection.execute(
                """
                UPDATE sessions SET
                    started_at = ?, input_tokens = ?, output_tokens = ?, cached_tokens = ?
                WHERE bot = ? AND id = ?
                """,
                (*merged, bot, str(session_id)),
            )
            existing[key] = merged

    @staticmethod
    def _totals(connection: sqlite3.Connection, bots: Collection[str], readable: dict[str, bool]) -> HistoryTotals:
        """Sum persistent rows and find the earliest supplied session."""
        usages = []
        starts = []
        for bot in bots:
            row = connection.execute(
                """
                SELECT
                    COUNT(*),
                    COALESCE(SUM(input_tokens), 0),
                    COALESCE(SUM(output_tokens), 0),
                    COALESCE(SUM(cached_tokens), 0),
                    MIN(started_at)
                FROM sessions
                WHERE bot = ?
                """,
                (bot,),
            ).fetchone()
            if row[0] or readable[bot]:
                usages.append(TokenUsage(bot, int(row[1]), int(row[2]), int(row[3])))
            else:
                usages.append(None)
            if row[4] is not None:
                starts.append(row[4])
        return HistoryTotals(since=int(min(starts)) if starts else None, usages=usages)
