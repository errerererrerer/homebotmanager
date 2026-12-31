"""Tests for SQL response statistics used by the usage endpoint."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import call, patch

import pytest

from roost.response_stats import ResponseStore
from roost.response_summary import ResponseStatsReader, ResponseSummary
from roost.tokens import day_start

_NOW = 1700000000.0


def _request(
    store: ResponseStore,
    started: float,
    tokens: int | None,
    writing: float | None,
    **changes: object,
) -> None:
    """Save one request and optionally assign it to a response."""
    row = {
        "started": started,
        "ended": started + 1.0,
        "output_tokens": tokens,
        "writing_seconds": writing,
        "ttft_s": changes.get("ttft", 1.0),
    }
    assert store.add_requests([row])
    bot = changes.get("bot")
    if bot is not None:
        turn_id = changes.get("turn_id")
        assert isinstance(bot, str)
        assert isinstance(turn_id, int) and not isinstance(turn_id, bool)
        saved = next(row for row in store.read_requests() if row["started"] == started)
        key = saved["dedup_key"]
        assert isinstance(key, int) and not isinstance(key, bool)
        assert store.assign(key, bot, turn_id)


def _turn(store: ResponseStore, **changes: object) -> None:
    """Save one response measurement."""
    row: dict[str, object] = {
        "bot": "bot-coder",
        "turn_id": 7,
        "conversation_id": "conversation-1",
        "started": _NOW - 20.0,
        "ended": _NOW - 10.0,
        "request_count": 1,
    }
    row.update(changes)
    assert store.add_turns([row])


def test_weighted_speed_includes_unassigned_questions(tmp_path: Path) -> None:
    """Global speed is token-weighted and excludes unassigned questions only from bots."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    _turn(store, request_count=2)
    _request(store, _NOW - 20.0, 100, 2.0, bot="bot-coder", turn_id=7, ttft=1.0)
    _request(store, _NOW - 19.0, 300, 4.0, bot="bot-coder", turn_id=7, ttft=2.0)
    _request(store, _NOW - 18.0, 600, 4.0, ttft=3.0)

    result = ResponseSummary(store, bots=("bot-coder",), clock=lambda: _NOW).read(now=_NOW)

    assert result is not None
    assert result["all_time"]["output_tokens"] == 1000
    assert result["all_time"]["response_count"] == 1
    assert result["all_time"]["tok_s"] == 100.0
    assert result["all_time"]["ttft_s"] == 2.0
    assert result["all_time"]["response_s"] == 10.0
    assert result["all_time"]["since"] == _NOW - 20.0
    assert result["all_time"]["complete"] is False
    assert result["today"]["complete"] is False
    assert result["all_time"]["bots"] == [
        {"bot": "bot-coder", "output_tokens": 400, "response_count": 1, "tokens_per_response": 400.0}
    ]
    assert result["max_7d"] == 150.0


def test_periods_include_exact_midnight_and_use_configured_bot_order(tmp_path: Path) -> None:
    """Calendar periods include their local midnight and retain configured bot order."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    now = 1700002800.0
    _request(store, now, 100, 1.0)
    _request(store, now - 1.0, 200, 1.0)
    _request(store, now - 10.0, 50, 1.0)
    _turn(store, bot="bot-admin", turn_id=9, started=now, ended=now + 10.0)
    _turn(store, bot="bot-coder", turn_id=7, started=now, ended=now + 10.0)
    summary = ResponseSummary(store, bots=("bot-coder", "bot-admin"), clock=lambda: now)

    with patch("roost.response_summary.day_start", side_effect=[now, now - 6 * 86400, now - 29 * 86400]) as starts:
        result = summary.read(now=now)

    assert result is not None
    assert result["today"]["output_tokens"] == 100
    assert result["today"]["complete"] is True
    assert result["week"]["output_tokens"] == 350
    assert result["month"]["output_tokens"] == 350
    assert [row["bot"] for row in result["today"]["bots"]] == ["bot-coder", "bot-admin"]
    assert starts.call_args_list == [call(now), call(now, days_back=6), call(now, days_back=29)]


def test_periods_use_real_local_midnight_across_dst(tmp_path: Path) -> None:
    """Real calendar boundaries include local midnight and the Warsaw DST offset change."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    now = 1793016000.0
    today = 1792969200.0
    week = 1792447200.0
    _request(store, today, 100, 1.0)
    _request(store, today - 1.0, 200, 1.0)
    _request(store, week, 300, 1.0)
    _request(store, week - 1.0, 400, 1.0)
    summary = ResponseSummary(store, bots=(), clock=lambda: now)

    try:
        with patch.dict(os.environ, {"TZ": "Europe/Warsaw"}):
            time.tzset()
            assert day_start(now) == today
            assert day_start(now, days_back=6) == week
            result = summary.read(now=now)
            assert result is not None
            assert result["today"]["output_tokens"] == 100
            assert result["week"]["output_tokens"] == 600
            assert result["month"]["output_tokens"] == 1000
    finally:
        time.tzset()


def test_responses_without_tokens_keep_counts_but_null_averages(tmp_path: Path) -> None:
    """A response without token measurements still contributes its count and duration."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    _turn(store)
    _request(store, _NOW - 20.0, None, None, bot="bot-coder", turn_id=7)

    result = ResponseSummary(store, bots=("bot-coder",), clock=lambda: _NOW).read(now=_NOW)

    assert result is not None
    period = result["all_time"]
    assert period["response_count"] == 1
    assert period["output_tokens"] is None
    assert period["tokens_per_response"] is None
    assert period["tokens_per_conversation"] is None
    assert period["response_s"] == 10.0
    assert period["since"] is None
    assert period["complete"] is False
    assert period["bots"] == [
        {"bot": "bot-coder", "output_tokens": None, "response_count": 1, "tokens_per_response": None}
    ]


def test_hourly_gap_and_short_fast_question(tmp_path: Path) -> None:
    """An empty current hour stays null and a sub-100-token question cannot set max_7d."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    now = 1700002800.0
    _request(store, now - 3600.0, 50, 0.5)

    result = ResponseSummary(store, bots=(), clock=lambda: now).read(now=now)

    assert result is not None
    assert result["max_7d"] is None
    assert len(result["hourly"]) == 24
    assert result["hourly"][-2] == {"hour_start": int(now - 3600), "tok_s": 100.0}
    assert result["hourly"][-1] == {"hour_start": int(now), "tok_s": None}


def test_general_and_all_time_caches_expire_independently(tmp_path: Path) -> None:
    """General data is cached for 15 seconds while all_time remains cached for 300 seconds."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    summary = ResponseSummary(store, bots=(), clock=lambda: _NOW)
    with patch("roost.response_summary.sqlite3.connect", wraps=sqlite3.connect) as connect:
        first = summary.read(now=_NOW)
        assert first is not None
        assert first["all_time"]["output_tokens"] is None
        assert connect.call_count == 1
        _request(store, _NOW - 1.0, 100, 1.0)
        connect.reset_mock()
        cached = summary.read(now=_NOW + 1.0)
        assert cached is not None
        assert cached["today"]["output_tokens"] is None
        assert cached["all_time"]["output_tokens"] is None
        assert connect.call_count == 0

    at_fifteen = summary.read(now=_NOW + 15.0)
    assert at_fifteen["today"]["output_tokens"] == 100
    assert at_fifteen["all_time"]["output_tokens"] is None
    at_three_hundred = summary.read(now=_NOW + 300.0)
    assert at_three_hundred["all_time"]["output_tokens"] == 100


def test_all_time_refreshes_on_general_cache_hit(tmp_path: Path) -> None:
    """The five-minute all_time cache expires even during the general cache."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    _request(store, _NOW - 1.0, 100, 1.0)
    summary = ResponseSummary(store, bots=(), clock=lambda: _NOW)
    with patch("roost.response_summary.sqlite3.connect", wraps=sqlite3.connect) as connect:
        first = summary.read(now=_NOW)
        assert first is not None
        assert first["all_time"]["output_tokens"] == 100
        assert connect.call_count == 1
        _request(store, _NOW - 2.0, 200, 1.0)
        connect.reset_mock()
        at_299 = summary.read(now=_NOW + 299.0)
        assert at_299 is not None
        assert at_299["all_time"]["output_tokens"] == 100
        assert at_299["today"]["output_tokens"] == 300
        assert connect.call_count == 1
        _request(store, _NOW - 3.0, 400, 1.0)
        connect.reset_mock()
        at_304 = summary.read(now=_NOW + 304.0)
        assert at_304 is not None
        assert at_304["all_time"]["output_tokens"] == 700
        assert at_304["today"]["output_tokens"] == 300
        assert connect.call_count == 1


def test_missing_or_corrupt_store_returns_null(tmp_path: Path) -> None:
    """Missing and malformed databases do not create files or leak read failures."""
    missing = ResponseSummary(ResponseStore(tmp_path / "missing"), bots=(), clock=lambda: _NOW)
    assert missing.read(now=_NOW) is None
    assert not (tmp_path / "missing" / "response-stats.db").exists()

    database = tmp_path / "response-stats.db"
    database.write_bytes(b"not a sqlite database")
    corrupt = ResponseSummary(ResponseStore(tmp_path), bots=(), clock=lambda: _NOW)
    assert corrupt.read(now=_NOW) is None
    assert database.read_bytes() == b"not a sqlite database"


def test_rolling_windows_use_weighted_rates(tmp_path: Path) -> None:
    """Rolling windows use all qualifying questions and the seven-day maximum uses individual rates."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    now = 1700002800.0
    _request(store, now - 10.0, 100, 1.0)
    _request(store, now - 90000.0, 600, 4.0)

    result = ResponseSummary(store, bots=(), clock=lambda: now).read(now=now)

    assert result is not None
    assert result["last_hour"] == 100.0
    assert result["last_24h"] == 100.0
    assert result["last_7d"] == 140.0
    assert result["max_7d"] == 150.0


def test_token_averages_use_qualifying_responses_and_conversations(tmp_path: Path) -> None:
    """Token averages count only responses with tokens and distinct their conversations."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    _turn(store, turn_id=7, conversation_id="conversation-1")
    _turn(store, turn_id=8, conversation_id="conversation-2")
    _turn(store, turn_id=9, conversation_id="conversation-3")
    _request(store, _NOW - 20.0, 100, 1.0, bot="bot-coder", turn_id=7)
    _request(store, _NOW - 19.0, 300, 1.0, bot="bot-coder", turn_id=8)
    _request(store, _NOW - 18.0, None, None, bot="bot-coder", turn_id=9)

    result = ResponseSummary(store, bots=("bot-coder",), clock=lambda: _NOW).read(now=_NOW)

    assert result is not None
    period = result["all_time"]
    assert period["response_count"] == 3
    assert period["tokens_per_response"] == 200.0
    assert period["tokens_per_conversation"] == 200.0
    assert period["bots"] == [
        {"bot": "bot-coder", "output_tokens": 400, "response_count": 3, "tokens_per_response": 200.0}
    ]


def test_conversations_are_scoped_to_bot(tmp_path: Path) -> None:
    """The same conversation identifier in two bots counts as two conversations."""
    store = ResponseStore(tmp_path)
    assert store.add_requests([])
    _turn(store, bot="bot-coder", turn_id=7, conversation_id="shared")
    _turn(store, bot="bot-admin", turn_id=7, conversation_id="shared")
    _request(store, _NOW - 20.0, 100, 1.0, bot="bot-coder", turn_id=7)
    _request(store, _NOW - 19.0, 300, 1.0, bot="bot-admin", turn_id=7)

    result = ResponseSummary(store, bots=("bot-coder", "bot-admin"), clock=lambda: _NOW).read(now=_NOW)

    assert result is not None
    period = result["all_time"]
    assert period["response_count"] == 2
    assert period["tokens_per_response"] == 200.0
    assert period["tokens_per_conversation"] == 200.0


def test_response_reader_keeps_only_duration_for_an_incomplete_question(tmp_path: Path) -> None:
    """One unmeasured assistant question nulls token sums but keeps response duration."""
    store = ResponseStore(tmp_path / "state")
    assert store.add_requests([])
    _turn(store, request_count=2, last_message_id=9)
    _request(store, _NOW - 20.0, 100, 2.0, bot="bot-coder", turn_id=7)
    _request(store, _NOW - 19.0, None, None, bot="bot-coder", turn_id=7)
    reader = ResponseStatsReader(tmp_path / "bots", store, lambda: None)

    result = reader.chat("bot-coder", "conversation-1", _NOW - 30.0)

    assert result == {"output_tokens": None, "tok_s": None, "response_s": 10.0}


def test_response_reader_selects_latest_root_session_response(tmp_path: Path) -> None:
    """Chat statistics choose the newest completed root-session response after task start."""
    store = ResponseStore(tmp_path / "state")
    assert store.add_requests([])
    _turn(store, conversation_id="root", started=_NOW - 100.0, ended=_NOW - 40.0, last_message_id=8)
    _turn(store, turn_id=8, conversation_id="root", request_count=2, last_message_id=9)
    _request(store, _NOW - 90.0, 999, 9.0, bot="bot-coder", turn_id=7)
    _request(store, _NOW - 20.0, 100, 2.0, bot="bot-coder", turn_id=8)
    _request(store, _NOW - 19.0, 300, 4.0, bot="bot-coder", turn_id=8)
    database = tmp_path / "bots" / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT)")
        connection.executemany("INSERT INTO sessions VALUES (?, ?)", [("root", None), ("child", "root")])
        connection.commit()
    reader = ResponseStatsReader(tmp_path / "bots", store, lambda: None)

    result = reader.chat("bot-coder", "child", _NOW - 50.0)

    assert result == {"output_tokens": 400, "tok_s": 400 / 6, "response_s": 10.0}


@pytest.mark.parametrize("ended_delta", [-1.0, 0.0], ids=["before", "equal"])
def test_response_reader_excludes_earlier_response_at_or_before_task_start(tmp_path: Path, ended_delta: float) -> None:
    """An earlier response at or before task start is not combined with the newer response."""
    store = ResponseStore(tmp_path / "state")
    assert store.add_requests([])
    task_started = _NOW
    response_started = task_started - 10.0
    response_ended = task_started + ended_delta
    _turn(store, conversation_id="conversation-1", started=response_started, ended=response_ended)
    _request(store, response_started, 100, 2.0, bot="bot-coder", turn_id=7)
    reader = ResponseStatsReader(tmp_path / "bots", store, lambda: None)

    older_expected = {"output_tokens": 100, "tok_s": 50.0, "response_s": response_ended - response_started}
    assert reader.chat("bot-coder", "conversation-1", response_started - 1.0) == older_expected

    newer_started = task_started + 1.0
    newer_ended = task_started + 5.0
    _turn(store, turn_id=8, conversation_id="conversation-1", started=newer_started, ended=newer_ended)
    _request(store, newer_started, 300, 4.0, bot="bot-coder", turn_id=8)
    expected = {"output_tokens": 300, "tok_s": 75.0, "response_s": newer_ended - newer_started}
    assert reader.chat("bot-coder", "conversation-1", task_started) == expected


def test_response_reader_batches_message_stats_by_bot_and_message(tmp_path: Path) -> None:
    """One page query scopes every turn by bot and requested message ID."""
    store = ResponseStore(tmp_path / "state")
    assert store.add_requests([])
    _turn(store, turn_id=7, started=_NOW - 20.0, ended=_NOW - 10.0, last_message_id=9)
    _turn(store, turn_id=8, started=_NOW - 30.0, ended=_NOW - 20.0, last_message_id=10)
    _turn(store, bot="bot-assistant", last_message_id=9)
    _request(store, _NOW - 20.0, 100, 2.0, bot="bot-coder", turn_id=7)
    _request(store, _NOW - 30.0, 300, 4.0, bot="bot-coder", turn_id=8)
    _request(store, _NOW - 19.0, 999, 9.0, bot="bot-assistant", turn_id=7)
    reader = ResponseStatsReader(tmp_path / "bots", store, lambda: None)

    with patch("roost.response_summary.sqlite3.connect", wraps=sqlite3.connect) as connect:
        result = reader.messages("bot-coder", [9, 10])

    assert result == {
        9: {"output_tokens": 100, "tok_s": 50.0, "response_s": 10.0},
        10: {"output_tokens": 300, "tok_s": 75.0, "response_s": 10.0},
    }
    assert connect.call_count == 1
