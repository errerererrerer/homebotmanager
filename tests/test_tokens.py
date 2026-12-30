"""Tests for read-only token totals from bot session databases."""

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from homebotmanager.tokens import TokenUsage, all_tokens, bot_tokens, day_start

_Session = tuple[float, int | None, int | None, int | None]


@contextmanager
def _local_timezone(name: str) -> Iterator[None]:
    """Set a process timezone and restore its previous value afterwards."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def _create_database(path: Path, sessions: list[_Session]) -> None:
    """Create a real bot database with the supplied session rows."""
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("""
            CREATE TABLE sessions (
                started_at REAL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_read_tokens INTEGER
            )
            """)
        connection.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)", sessions)
        connection.commit()


def test_bot_tokens_sums_sessions_from_inclusive_since(tmp_path: Path) -> None:
    """The aggregate includes the boundary and treats NULL token counts as zero."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [
            (99.0, 100, 100, 100),
            (100.0, 10, 20, None),
            (101.0, None, 5, 7),
            (102.0, None, None, None),
        ],
    )

    assert bot_tokens(tmp_path, "bot-coder", 100.0) == TokenUsage(
        bot="bot-coder",
        input_tokens=10,
        output_tokens=25,
        cached_tokens=7,
    )


def test_bot_tokens_returns_zero_for_empty_sessions(tmp_path: Path) -> None:
    """A sessions table without matching rows has zero totals."""
    _create_database(tmp_path / "bot-coder" / "state.db", [])

    assert bot_tokens(tmp_path, "bot-coder", 100.0) == TokenUsage("bot-coder", 0, 0, 0)


def test_bot_tokens_returns_none_for_missing_file(tmp_path: Path) -> None:
    """A bot without a state database has no token usage."""
    assert bot_tokens(tmp_path, "bot-coder", 100.0) is None


@pytest.mark.parametrize("bot", ["", ".", "..", "../bot-coder", "bot/coder", "bot\\coder", "bot\0coder"])
def test_bot_tokens_rejects_invalid_bot_names(tmp_path: Path, bot: str) -> None:
    """Invalid names cannot select a database outside the bots directory."""
    with pytest.raises(ValueError, match="Invalid bot name"):
        bot_tokens(tmp_path, bot, 100.0)


def test_bot_tokens_returns_none_for_invalid_database(tmp_path: Path) -> None:
    """A file that SQLite cannot read is not a token database."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"not a sqlite database")

    assert bot_tokens(tmp_path, "bot-coder", 100.0) is None


def test_bot_tokens_returns_none_without_sessions_table(tmp_path: Path) -> None:
    """A database without the sessions table has no token usage."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE other (value INTEGER)")
        connection.commit()

    assert bot_tokens(tmp_path, "bot-coder", 100.0) is None


def test_bot_tokens_does_not_modify_database(tmp_path: Path) -> None:
    """Reading token totals leaves the database bytes unchanged."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [(100.0, 1, 2, 3)])
    before = database.read_bytes()

    assert bot_tokens(tmp_path, "bot-coder", 100.0) == TokenUsage("bot-coder", 1, 2, 3)
    assert database.read_bytes() == before


def test_all_tokens_preserves_registry_order_and_failures(tmp_path: Path) -> None:
    """All five registry bots appear in order, with None for missing databases."""
    _create_database(tmp_path / "bot-planner" / "state.db", [(100.0, 1, 2, 3)])
    _create_database(tmp_path / "bot-reviewer" / "state.db", [(100.0, 4, 5, 6)])

    assert all_tokens(tmp_path, 100.0) == [
        TokenUsage("bot-planner", 1, 2, 3),
        None,
        TokenUsage("bot-reviewer", 4, 5, 6),
        None,
        None,
    ]


def test_all_tokens_preserves_supplied_order_and_missing_databases(tmp_path: Path) -> None:
    """Supplied names retain their order and a missing database produces None."""
    _create_database(tmp_path / "custom-two" / "state.db", [(100.0, 7, 8, 9)])

    assert all_tokens(tmp_path, 100.0, bots=("custom-two", "custom-one")) == [
        TokenUsage("custom-two", 7, 8, 9),
        None,
    ]


def test_day_start_uses_local_midnight_for_today_and_six_days_back() -> None:
    """Local midnight is returned for the current day and six days earlier."""
    with _local_timezone("Europe/Warsaw"):
        assert day_start(1798286400.0) == 1798239600.0
        assert day_start(1798286400.0, days_back=6) == 1797721200.0


def test_day_start_resolves_the_offset_at_the_target_date() -> None:
    """Spring and autumn DST transitions use the target date's local offset."""
    with _local_timezone("Europe/Warsaw"):
        assert day_start(1774872000.0, days_back=1) == 1774738800.0
        assert day_start(1793016000.0, days_back=1) == 1792879200.0
