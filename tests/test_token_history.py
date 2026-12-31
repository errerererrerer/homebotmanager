"""Tests for persistent token totals from real SQLite databases."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from roost.token_history import HistoryTotals, TokenHistory
from roost.tokens import TokenUsage

_Session = tuple[str, float | None, int | None, int | None, int | None]


def _create_database(path: Path, sessions: list[_Session]) -> None:
    """Create a bot database with the supplied session rows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("""
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                started_at REAL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_read_tokens INTEGER
            )
            """)
        connection.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", sessions)
        connection.commit()


def test_read_sums_sessions_and_uses_earliest_start(tmp_path: Path) -> None:
    """Persistent totals include every session and the earliest start time."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [
            ("session-2", 200.0, 10, 20, 3),
            ("session-1", 100.0, 5, 7, None),
        ],
    )

    result = TokenHistory(tmp_path / "state").read(bots_dir, ["bot-coder"])

    assert result == HistoryTotals(
        since=100,
        usages=[TokenUsage("bot-coder", 15, 27, 3)],
    )


def test_repeat_read_does_not_duplicate_sessions(tmp_path: Path) -> None:
    """Reading unchanged sessions returns the same persistent totals."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    history = TokenHistory(tmp_path / "state")
    expected = HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 10, 20, 3)])

    first = history.read(bots_dir, ["bot-coder"])
    second = history.read(bots_dir, ["bot-coder"])

    assert first == expected
    assert second == expected


def test_read_keeps_maxima_after_growth_lower_counts_and_deletion(tmp_path: Path) -> None:
    """Growth adds only counter deltas while deletion and restarts keep history."""
    bots_dir = tmp_path / "bots"
    database = bots_dir / "bot-coder" / "state.db"
    _create_database(
        database,
        [
            ("session-1", 100.0, 10, 20, 3),
            ("session-2", 200.0, 4, 5, 6),
        ],
    )
    history = TokenHistory(tmp_path / "state")

    first = history.read(bots_dir, ["bot-coder"])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE sessions SET input_tokens = 15, output_tokens = 25, cache_read_tokens = 4 WHERE id = 'session-1'"
        )
        connection.execute("DELETE FROM sessions WHERE id = 'session-2'")
        connection.commit()
    second = history.read(bots_dir, ["bot-coder"])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE sessions SET input_tokens = 1, output_tokens = 2, cache_read_tokens = 1 WHERE id = 'session-1'"
        )
        connection.commit()
    third = history.read(bots_dir, ["bot-coder"])
    restarted = TokenHistory(tmp_path / "state").read(bots_dir, ["bot-coder"])

    expected = HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 19, 30, 10)])
    assert first == HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 14, 25, 9)])
    assert second == expected
    with closing(sqlite3.connect(tmp_path / "state" / "token-history.db")) as connection:
        delta = connection.execute(
            "SELECT input_tokens - 10, output_tokens - 20, cached_tokens - 3 FROM sessions WHERE id = 'session-1'"
        ).fetchone()
    assert delta == (5, 5, 1)
    assert third == expected
    assert restarted == expected


def test_unchanged_read_does_not_write_either_database(tmp_path: Path) -> None:
    """An unchanged refresh leaves both database files byte-for-byte intact."""
    bots_dir = tmp_path / "bots"
    database = bots_dir / "bot-coder" / "state.db"
    _create_database(database, [("session-1", 100.0, 10, 20, 3)])
    source_bytes = database.read_bytes()
    history = TokenHistory(tmp_path / "state")
    first = history.read(bots_dir, ["bot-coder"])
    own_database = tmp_path / "state" / "token-history.db"
    own_bytes = own_database.read_bytes()
    own_mtime = own_database.stat().st_mtime_ns

    with closing(sqlite3.connect(own_database)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM sessions").fetchone()
        second = history.read(bots_dir, ["bot-coder"])

    expected = HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 10, 20, 3)])
    assert first == expected
    assert second == expected
    assert database.read_bytes() == source_bytes
    assert own_database.read_bytes() == own_bytes
    assert own_database.stat().st_mtime_ns == own_mtime


def test_missing_bot_database_uses_saved_totals_after_first_read(tmp_path: Path) -> None:
    """A missing source is null initially and keeps saved totals after deletion."""
    bots_dir = tmp_path / "bots"
    history = TokenHistory(tmp_path / "state")

    missing = history.read(bots_dir, ["bot-coder"])
    database = bots_dir / "bot-coder" / "state.db"
    _create_database(database, [("session-1", 100.0, 10, 20, 3)])
    saved = history.read(bots_dir, ["bot-coder"])
    database.unlink()
    after_delete = history.read(bots_dir, ["bot-coder"])

    expected = HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 10, 20, 3)])
    assert missing == HistoryTotals(since=None, usages=[None])
    assert saved == expected
    assert after_delete == expected


def test_readable_empty_database_and_null_counters_produce_zeroes(tmp_path: Path) -> None:
    """A readable empty source differs from a missing source and NULL counts are zero."""
    bots_dir = tmp_path / "bots"
    _create_database(bots_dir / "bot-coder" / "state.db", [])
    _create_database(
        bots_dir / "bot-planner" / "state.db",
        [("session-1", 100.0, None, None, None)],
    )

    result = TokenHistory(tmp_path / "state").read(bots_dir, ["bot-coder", "bot-planner"])

    assert result == HistoryTotals(
        since=100,
        usages=[
            TokenUsage("bot-coder", 0, 0, 0),
            TokenUsage("bot-planner", 0, 0, 0),
        ],
    )
    empty_only = TokenHistory(tmp_path / "empty-state").read(bots_dir, ["bot-coder"])
    assert empty_only == HistoryTotals(since=None, usages=[TokenUsage("bot-coder", 0, 0, 0)])


def test_concurrent_reads_count_each_session_once(tmp_path: Path) -> None:
    """Two threads sharing one history object serialize the same session merge."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    history = TokenHistory(tmp_path / "state")
    barrier = threading.Barrier(2)

    def read_history() -> HistoryTotals:
        barrier.wait()
        return history.read(bots_dir, ["bot-coder"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(read_history) for _ in range(2)]
        results = [future.result() for future in futures]

    expected = HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 10, 20, 3)])
    assert results == [expected, expected]


def test_own_database_has_private_mode_and_expected_schema(tmp_path: Path) -> None:
    """The persistent database is private and has the planned session key."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )

    TokenHistory(tmp_path / "state").read(bots_dir, ["bot-coder"])

    database = tmp_path / "state" / "token-history.db"
    assert database.stat().st_mode & 0o777 == 0o600
    with closing(sqlite3.connect(database)) as connection:
        columns = connection.execute("PRAGMA table_info(sessions)").fetchall()
        tables = connection.execute("""
            SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            """).fetchall()
    assert [column[1] for column in columns] == [
        "bot",
        "id",
        "started_at",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
    ]
    assert [(column[1], column[5]) for column in columns if column[5]] == [("bot", 1), ("id", 2)]
    assert tables == [("sessions",)]


def test_corrupt_own_database_is_saved_as_bad_and_rebuilt(tmp_path: Path) -> None:
    """A non-operational history database error triggers same-read recovery."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    database = state_dir / "token-history.db"
    database.write_bytes(b"not a sqlite database")

    result = TokenHistory(state_dir).read(bots_dir, ["bot-coder"])

    assert result == HistoryTotals(since=100, usages=[TokenUsage("bot-coder", 10, 20, 3)])
    assert (state_dir / "token-history.db.bad").read_bytes() == b"not a sqlite database"
    assert database.exists()


def test_locked_own_database_returns_only_nulls_without_moving_it(tmp_path: Path) -> None:
    """An operational history database error preserves the file and returns nulls."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    history = TokenHistory(tmp_path / "state")
    history.read(bots_dir, ["bot-coder"])
    database = tmp_path / "state" / "token-history.db"

    with closing(sqlite3.connect(database)) as locker:
        locker.execute("BEGIN EXCLUSIVE")
        result = history.read(bots_dir, ["bot-coder"])

    assert result == HistoryTotals(since=None, usages=[None])
    assert database.exists()
    assert not (tmp_path / "state" / "token-history.db.bad").exists()


def test_own_database_os_error_returns_only_nulls(tmp_path: Path) -> None:
    """An own-database OS error returns nulls without moving the path."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    database = tmp_path / "state" / "token-history.db"
    database.mkdir(parents=True)

    result = TokenHistory(tmp_path / "state").read(bots_dir, ["bot-coder", "bot-planner"])

    assert result == HistoryTotals(since=None, usages=[None, None])
    assert database.is_dir()
    assert not (tmp_path / "state" / "token-history.db.bad").exists()


def test_read_preserves_bot_order_and_earliest_start(tmp_path: Path) -> None:
    """Totals follow the supplied bot order and use the earliest session date."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-planner" / "state.db",
        [("session-2", 300.0, 1, 2, 3)],
    )
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 200.0, 4, 5, 6)],
    )

    result = TokenHistory(tmp_path / "state").read(bots_dir, ["bot-planner", "bot-coder"])

    assert result == HistoryTotals(
        since=200,
        usages=[
            TokenUsage("bot-planner", 1, 2, 3),
            TokenUsage("bot-coder", 4, 5, 6),
        ],
    )


def test_unreadable_bot_database_keeps_saved_total(tmp_path: Path) -> None:
    """An unreadable source falls back independently while other bots keep reading."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-planner" / "state.db",
        [("session-2", 300.0, 1, 2, 3)],
    )
    database = bots_dir / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"broken")
    history = TokenHistory(tmp_path / "state")

    initial = history.read(bots_dir, ["bot-coder", "bot-planner"])
    database.unlink()
    _create_database(database, [("session-1", 100.0, 10, 20, 3)])
    saved = history.read(bots_dir, ["bot-coder", "bot-planner"])
    database.write_bytes(b"broken again")
    unreadable = history.read(bots_dir, ["bot-coder", "bot-planner"])

    planner = TokenUsage("bot-planner", 1, 2, 3)
    expected = HistoryTotals(
        since=100,
        usages=[TokenUsage("bot-coder", 10, 20, 3), planner],
    )
    assert initial == HistoryTotals(since=300, usages=[None, planner])
    assert saved == expected
    assert unreadable == expected


def test_history_rejects_invalid_bot_name(tmp_path: Path) -> None:
    """History uses the same bot-name validation as the existing token reader."""
    with pytest.raises(ValueError, match="Invalid bot name"):
        TokenHistory(tmp_path / "state").read(tmp_path / "bots", ["../bot-coder"])


def test_null_start_time_recovers_earliest_known_date(tmp_path: Path) -> None:
    """A later known start replaces NULL and a later NULL does not erase it."""
    bots_dir = tmp_path / "bots"
    database = bots_dir / "bot-coder" / "state.db"
    _create_database(database, [("session-1", None, 10, 20, 3)])
    history = TokenHistory(tmp_path / "state")

    first = history.read(bots_dir, ["bot-coder"])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("UPDATE sessions SET started_at = 100 WHERE id = 'session-1'")
        connection.commit()
    second = history.read(bots_dir, ["bot-coder"])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("UPDATE sessions SET started_at = NULL WHERE id = 'session-1'")
        connection.commit()
    third = history.read(bots_dir, ["bot-coder"])

    usage = TokenUsage("bot-coder", 10, 20, 3)
    assert first == HistoryTotals(since=None, usages=[usage])
    assert second == HistoryTotals(since=100, usages=[usage])
    assert third == second


def test_recovery_os_error_leaves_database_and_returns_nulls(tmp_path: Path) -> None:
    """A failed backup rename preserves the corrupt file and returns nulls."""
    bots_dir = tmp_path / "bots"
    _create_database(
        bots_dir / "bot-coder" / "state.db",
        [("session-1", 100.0, 10, 20, 3)],
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    database = state_dir / "token-history.db"
    database.write_bytes(b"broken")
    bad_database = state_dir / "token-history.db.bad"
    bad_database.mkdir()

    result = TokenHistory(state_dir).read(bots_dir, ["bot-coder"])

    assert result == HistoryTotals(since=None, usages=[None])
    assert database.read_bytes() == b"broken"
    assert bad_database.is_dir()
