"""Tests for model metrics and read-only bot response sources."""

import io
import json
import sqlite3
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from test_model_speed import FakeResponse

from roost.response_sources import BotRows, build_turns, match_requests, read_bot_rows, read_model_requests

_URL = "http://127.0.0.1:8090"


def _metric(index: int, **changes: object) -> dict[str, object]:
    """Build one Basalt request metric."""
    return {
        "id": f"r_{index}",
        "time": 1000.0 + index * 10,
        "duration_s": 2.0,
        "ttft_s": 0.25,
        "output_tokens": 20 + index,
        "decode_tok_s": 10.0,
        "prompt_tokens": 5,
        "reused": 1,
        "finish": "stop",
    } | changes


def _metrics_payload(count: int) -> bytes:
    """Encode a metrics response containing count requests."""
    return json.dumps({"requests": [_metric(index) for index in range(count)]}).encode("utf-8")


def test_metrics_reads_twelve_requests_without_plain_accept_header() -> None:
    """Read all metrics with the exact URL, timeout and bounded body."""
    response = FakeResponse(_metrics_payload(12))
    opener = Mock(return_value=response)
    with patch("roost.response_sources._get_opener", return_value=opener):
        rows = read_model_requests(f"{_URL}/", 1.5)

    assert len(rows) == 12
    assert rows[0] == {
        "started": 1000.0,
        "ended": 1002.0,
        "duration_s": 2.0,
        "ttft_s": 0.25,
        "output_tokens": 20,
        "writing_seconds": 2.0,
    }
    request = opener.call_args.args[0]
    assert isinstance(request, urllib.request.Request)
    assert request.full_url == f"{_URL}/metrics"
    assert request.get_method() == "GET"
    assert request.get_header("Accept") is None
    assert opener.call_args.kwargs["timeout"] == 1.5
    assert response.closed is True
    assert response.read_sizes == [1024 * 1024 + 1]


def _create_bot_database(path: Path) -> None:
    """Create a source database with ancestry, duplicates and hidden rows."""
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT);
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, timestamp REAL,
                finish_reason TEXT, content TEXT, message_uid TEXT, _compressed_summary INTEGER DEFAULT 0
            );
            """)
        connection.executemany(
            "INSERT INTO sessions VALUES (?, ?)",
            [("root", None), ("child", "root")],
        )
        connection.executemany(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "root", "user", 10.0, "stop", "private", "u1", 0),
                (2, "root", "assistant", 11.0, "tool_calls", "private", "a1", 0),
                (3, "root", "assistant", 12.0, "stop", "private", "a2", 0),
                (4, "child", "user", 13.0, "stop", "private", "u2", 0),
                (5, "child", "assistant", 14.0, "stop", "private", "a3", 0),
                (6, "root", "assistant", 15.0, "stop", "private", "a2", 0),
                (7, "root", "assistant", 16.0, "stop", "private", "summary", 1),
                (8, "root", "session_meta", 17.0, None, "private", "meta", 0),
                (9, "root", "tool", 18.0, None, "private", "tool", 0),
            ],
        )
        connection.commit()


def test_bot_rows_are_read_only_filtered_and_carry_session_roots(tmp_path: Path) -> None:
    """Select only planned public columns and omit duplicates and summaries."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_bot_database(database)
    before = database.read_bytes()

    rows = read_bot_rows(tmp_path, "bot-coder", 0, 2000)

    assert rows == [
        {"id": 1, "session_id": "root", "role": "user", "timestamp": 10.0, "finish_reason": "stop"},
        {"id": 2, "session_id": "root", "role": "assistant", "timestamp": 11.0, "finish_reason": "tool_calls"},
        {"id": 3, "session_id": "root", "role": "assistant", "timestamp": 12.0, "finish_reason": "stop"},
        {"id": 4, "session_id": "child", "role": "user", "timestamp": 13.0, "finish_reason": "stop"},
        {"id": 5, "session_id": "child", "role": "assistant", "timestamp": 14.0, "finish_reason": "stop"},
    ]
    assert rows.bot == "bot-coder"
    assert rows.session_roots == {"root": "root", "child": "root"}
    assert database.read_bytes() == before
    assert [row["id"] for row in read_bot_rows(tmp_path, "bot-coder", 2, 2)] == [3, 4]


def _message(
    identifier: int,
    role: str,
    timestamp: float,
    finish_reason: str | None = None,
    session: str = "child",
) -> dict[str, object]:
    """Build one source message without content."""
    return {
        "id": identifier,
        "session_id": session,
        "role": role,
        "timestamp": timestamp,
        "finish_reason": finish_reason,
    }


def _source(rows: list[dict[str, object]]) -> BotRows:
    """Attach source metadata to manually assembled rows."""
    return BotRows(rows, "bot-coder", {"root": "root", "child": "root"})


def test_turns_group_tool_calls_and_continue_across_chunks() -> None:
    """Three model questions form one response and chunking does not change it."""
    rows = [
        _message(1, "user", 10.0),
        _message(2, "assistant", 11.0, "tool_calls"),
        _message(3, "assistant", 12.0, "tool_calls"),
        _message(4, "assistant", 14.0, "stop"),
    ]
    expected = [
        {
            "bot": "bot-coder",
            "turn_id": 1,
            "conversation_id": "root",
            "started": 10.0,
            "ended": 14.0,
            "last_message_id": 4,
            "request_count": 3,
        }
    ]

    assert build_turns(_source(rows), {}) == expected
    open_turns: dict[tuple[str, str], dict[str, object]] = {}
    first_chunk = build_turns(_source(rows[:2]), open_turns)
    assert isinstance(first_chunk, list)
    assert not first_chunk
    assert open_turns
    assert build_turns(_source(rows[2:]), open_turns) == expected
    assert not open_turns


def test_turns_ignore_orphans_and_close_interrupted_response_without_end() -> None:
    """Orphan assistant rows are ignored and a new user closes the old response."""
    rows = [
        _message(1, "assistant", 9.0, "stop"),
        _message(2, "user", 10.0),
        _message(3, "user", 20.0),
        _message(4, "assistant", 21.0, "stop"),
    ]
    open_turns: dict[tuple[str, str], dict[str, object]] = {}

    result = build_turns(_source(rows), open_turns)

    assert result == [
        {
            "bot": "bot-coder",
            "turn_id": 2,
            "conversation_id": "root",
            "started": 10.0,
            "ended": None,
            "last_message_id": None,
            "request_count": 0,
        },
        {
            "bot": "bot-coder",
            "turn_id": 3,
            "conversation_id": "root",
            "started": 20.0,
            "ended": 21.0,
            "last_message_id": 4,
            "request_count": 1,
        },
    ]
    assert not open_turns


def _request(ended: float = 100.0) -> dict[str, object]:
    """Build one model measurement for assignment tests."""
    return {"started": 90.0, "ended": ended, "output_tokens": 20}


def test_match_requests_assigns_one_unambiguous_bot_and_turn() -> None:
    """A single assistant row in the inclusive window identifies its response."""
    rows = {
        "bot-coder": [
            _message(1, "user", 90.0),
            _message(2, "assistant", 100.2, "stop"),
        ]
    }
    original = _request()

    result = match_requests([original], rows)

    assert result == [{"started": 90.0, "ended": 100.0, "output_tokens": 20, "bot": "bot-coder", "turn_id": 1}]
    assert original == {"started": 90.0, "ended": 100.0, "output_tokens": 20}


def test_match_requests_leaves_simultaneous_bots_and_shared_rows_unassigned() -> None:
    """Multiple candidate rows or multiple requests for one row do not guess."""
    simultaneous = {
        "bot-a": [_message(1, "user", 90.0), _message(2, "assistant", 100.0, "stop")],
        "bot-b": [_message(3, "user", 90.0), _message(4, "assistant", 100.1, "stop")],
    }
    assert match_requests([_request()], simultaneous)[0]["bot"] is None
    assert match_requests([_request()], simultaneous)[0]["turn_id"] is None

    one_row = {"bot-coder": [_message(1, "user", 90.0), _message(2, "assistant", 100.0, "stop")]}
    shared = match_requests([_request(), _request()], one_row)
    assert [(row["bot"], row["turn_id"]) for row in shared] == [(None, None), (None, None)]


def test_match_requests_rejects_multiple_rows_in_one_window() -> None:
    """A second candidate in the same window prevents assignment even when it is unique to one request."""
    rows = {
        "bot-coder": [
            _message(1, "user", 90.0),
            _message(2, "assistant", 100.0, "tool_calls"),
            _message(3, "assistant", 100.5, "stop"),
        ]
    }
    result = match_requests([_request(100.2), _request(99.0)], rows)
    assert [(row["bot"], row["turn_id"]) for row in result] == [(None, None), (None, None)]


def test_metrics_preserve_large_integer_token_counts() -> None:
    """Integer token counts retain every bit instead of passing through float."""
    tokens = 2**53 + 1
    response = FakeResponse(json.dumps({"requests": [_metric(0, output_tokens=tokens)]}).encode("utf-8"))
    with patch("roost.response_sources._get_opener", return_value=Mock(return_value=response)):
        rows = read_model_requests(_URL)

    assert rows[0]["output_tokens"] == tokens


def test_metrics_skip_bad_entries_and_contain_http_failures() -> None:
    """Invalid entries are skipped and every transport failure returns no rows."""
    entries = [
        _metric(0, time="bad"),
        _metric(0, time=10**4000),
        _metric(0, time=1e308, duration_s=1e308),
        _metric(0, output_tokens=10**308, decode_tok_s=1e-308),
        "bad",
        _metric(1, output_tokens=True),
        _metric(1, ttft_s="bad"),
        _metric(1, decode_tok_s="bad"),
        _metric(1),
    ]
    response = FakeResponse(json.dumps({"requests": entries}).encode("utf-8"))
    with patch("roost.response_sources._get_opener", return_value=Mock(return_value=response)):
        rows = read_model_requests(_URL)
    assert [row["started"] for row in rows] == [1010.0]
    empty = read_model_requests("")
    assert isinstance(empty, list)
    assert not empty

    failures = [
        FakeResponse(b"text"),
        FakeResponse(b"{}"),
        FakeResponse(b"x" * (1024 * 1024 + 1)),
        FakeResponse(b"{}", status=404),
        urllib.error.HTTPError(_URL, 404, "not found", {}, io.BytesIO(b"missing")),
        TimeoutError("timeout"),
    ]
    for failure in failures:
        opener = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=failure)
        with patch("roost.response_sources._get_opener", return_value=opener):
            result = read_model_requests(_URL)
        assert isinstance(result, list)
        assert not result
