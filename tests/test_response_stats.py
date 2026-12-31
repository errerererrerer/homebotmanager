"""Tests for persistent response request and turn statistics."""

import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from roost.response_stats import ResponseStore

_REQUEST_COLUMNS = ("dedup_key,started,ended,duration_s,ttft_s,output_tokens,writing_seconds,bot,turn_id").split(",")
_REQUEST_BASE = {"id": "source-request", "duration_s": 2.0, "ttft_s": 0.25, "writing_seconds": 2.0}
_ASSIGN_CASES = [
    ("valid", "bot-coder", 7, "bot-coder", 7),
    ("valid", None, None, None, None),
    ("bad", "bot-coder", 7, None, None),
    ("valid", None, "bad", None, None),
    ("valid", "bot-coder", None, None, None),
    ("valid", 123, 7, None, None),
]
_INVALID_REQUEST_CASES = [
    {"started": None},
    {"started": "bad"},
    {"output_tokens": "bad"},
    {"output_tokens": 1.5},
    {"bot": 123},
    {"turn_id": "bad"},
]
_INVALID_TURN_CASES = [
    {"turn_id": None},
    {"conversation_id": None},
    {"conversation_id": True},
    {"started": "bad"},
]


def _req(started: float = 1000.0, output_tokens: int | None = 20, **changes: object) -> dict[str, object]:
    """Build a request measurement with optional source-specific fields."""
    return _REQUEST_BASE | {"started": started, "ended": started + 2.0, "output_tokens": output_tokens} | changes


_TURN_BASE = {"bot": "bot-coder", "turn_id": 7, "conversation_id": "session-1", "started": 1000.0}
_TURN_DEFAULTS = {"ended": None, "last_message_id": None, "request_count": 1, "cursor": 10}


def _t(**changes: object) -> dict[str, object]:
    """Build an open response with a source cursor."""
    return _TURN_BASE | _TURN_DEFAULTS | changes


def _fields(row: dict[str, object], keys: str) -> list[object]:
    """Return selected row fields in a stable order."""
    return [row[key] for key in keys.split()]


@pytest.fixture(name="store")
def response_store(tmp_path: Path) -> ResponseStore:
    """Return a response store in an isolated temporary directory."""
    return ResponseStore(tmp_path)


def test_same_measurement_is_stored_once_and_source_id_is_ignored(store: ResponseStore) -> None:
    """Equal start and token measurements deduplicate despite different source ids."""
    assert store.add_requests([_req(id="first"), _req(id="second")]) is True
    rows = store.read_requests()
    assert (len(rows), _fields(rows[0], "started output_tokens")) == (1, [1000.0, 20])
    assert 0 <= rows[0]["dedup_key"] < 2**63


def test_different_start_with_same_source_id_creates_two_rows(store: ResponseStore) -> None:
    """A Basalt restart may reuse an id without merging distinct measurements."""
    store.add_requests([_req(id="same"), _req(started=1001.0, id="same")])
    rows = store.read_requests()
    assert (len(rows), [row["started"] for row in rows]) == (2, [1000.0, 1001.0])
    assert rows[0]["dedup_key"] != rows[1]["dedup_key"]


def test_writing_time_is_computed_only_from_a_positive_rate(store: ResponseStore) -> None:
    """A missing writing time uses output tokens divided by a positive decode rate."""
    requests = [
        _req(started=1000.0, output_tokens=20, writing_seconds=None, decode_tok_s=10.0),
        _req(started=1001.0, output_tokens=20, writing_seconds=None, decode_tok_s=0.0),
    ]
    store.add_requests(requests)
    rows = store.read_requests()
    assert [row["writing_seconds"] for row in rows] == [2.0, None]


def test_turn_completion_updates_one_row_and_saves_cursor(store: ResponseStore) -> None:
    """Finishing an open turn updates its row and advances the bot cursor."""
    assert store.add_turns([_t()]) is True
    assert store.add_turns([_t(ended=1005.0, last_message_id=12, request_count=2, cursor=11)]) is True
    expected = _t(ended=1005.0, last_message_id=12, request_count=2)
    expected.pop("cursor")
    assert (store.read_turns(), store.read_cursor("bot-coder")) == ([expected], 11)


def test_old_rows_reimport_without_changes(tmp_path: Path, store: ResponseStore) -> None:
    """Reimporting old requests and responses leaves the database unchanged."""
    request = _req(started=1000.0, output_tokens=10, writing_seconds=2.0)
    turn = _t(started=1000.0, ended=1010.0, last_message_id=12, request_count=1, cursor=11)
    store.add_requests([request])
    store.add_turns([turn])
    database = tmp_path / "response-stats.db"
    before_bytes = database.read_bytes()
    before_rows = (store.read_requests(), store.read_turns(), store.read_cursor("bot-coder"))
    store.add_requests([request])
    store.add_turns([turn])
    assert database.read_bytes() == before_bytes
    assert (store.read_requests(), store.read_turns(), store.read_cursor("bot-coder")) == before_rows


@pytest.mark.parametrize("case", _ASSIGN_CASES)
def test_assign_updates_only_valid_assignments(store: ResponseStore, case: tuple[object, ...]) -> None:
    """Apply valid assignments and ignore invalid keys, bots and turns."""
    key, bot, turn, want_bot, want_turn = case
    store.add_requests([_req()])
    saved_key = store.read_requests()[0]["dedup_key"]
    store.assign(saved_key if key == "valid" else key, bot, turn)
    row = store.read_requests()[0]
    assert _fields(row, "bot turn_id output_tokens") == [want_bot, want_turn, 20]


def test_schema_and_private_database_mode(tmp_path: Path, store: ResponseStore) -> None:
    """The store creates the planned tables with private database permissions."""
    database = tmp_path / "response-stats.db"
    assert store.add_requests([]) is True
    assert stat.S_IMODE(database.stat().st_mode) == 0o600
    with closing(sqlite3.connect(database)) as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        columns = connection.execute("PRAGMA table_info(requests)").fetchall()
    assert tables == [("cursors",), ("requests",), ("turns",)]
    assert [column[1] for column in columns] == _REQUEST_COLUMNS


def test_turn_token_sum_uses_covering_index(store: ResponseStore) -> None:
    """The bot and turn aggregate uses the planned covering index."""
    assert store.add_requests([]) is True
    with closing(sqlite3.connect(store.state_dir / "response-stats.db")) as connection:
        plan = connection.execute(
            """EXPLAIN QUERY PLAN SELECT SUM(output_tokens) FROM requests
            WHERE bot = ? AND turn_id = ?""",
            ("bot-coder", 7),
        ).fetchall()
    assert [row[3] for row in plan] == ["SEARCH requests USING COVERING INDEX requests_turn (bot=? AND turn_id=?)"]


def test_started_range_aggregate_uses_covering_index(store: ResponseStore) -> None:
    """The time-range aggregate uses all planned covering columns."""
    assert store.add_requests([]) is True
    with closing(sqlite3.connect(store.state_dir / "response-stats.db")) as connection:
        plan = connection.execute(
            """EXPLAIN QUERY PLAN SELECT SUM(output_tokens), SUM(writing_seconds), AVG(ttft_s)
            FROM requests WHERE started >= ? AND started <= ?""",
            (1000.0, 2000.0),
        ).fetchall()
    assert [row[3] for row in plan] == [
        "SEARCH requests USING COVERING INDEX requests_started (started>? AND started<?)"
    ]


@pytest.mark.parametrize("method", ["executescript", "commit"])
def test_connect_closes_connection_after_initialization_error(tmp_path: Path, method: str) -> None:
    """A schema or commit failure closes the connection before the error is contained."""
    connection = Mock(**{method: Mock(side_effect=sqlite3.OperationalError("schema"))})
    with patch("roost.response_stats.sqlite3.connect", return_value=connection):
        ResponseStore(tmp_path).add_requests([])
    connection.close.assert_called_once_with()


def test_corrupt_database_is_backed_up_and_rebuilt(tmp_path: Path, store: ResponseStore) -> None:
    """A malformed database is preserved as bad and replaced by a usable one."""
    database = tmp_path / "response-stats.db"
    database.write_bytes(b"not a sqlite database")
    store.add_requests([_req()])
    assert (tmp_path / "response-stats.db.bad").read_bytes() == b"not a sqlite database"
    assert len(store.read_requests()) == 1


def test_database_os_error_is_contained(store: ResponseStore) -> None:
    """A folder permission error does not escape as an exception."""
    with patch("roost.response_stats.Path.mkdir", side_effect=PermissionError("denied")):
        assert store.add_requests([_req()]) is False
        assert store.add_turns([_t()]) is False
        assert store.assign(1, "bot-coder", 7) is False
        assert store.read_requests() == []
        assert store.read_turns() == []
        assert store.read_cursor("bot-coder") is None


@pytest.mark.parametrize("changes", _INVALID_REQUEST_CASES)
def test_invalid_request_rows_are_skipped(store: ResponseStore, changes: dict[str, object]) -> None:
    """Malformed request fields do not prevent a valid row from being saved."""
    invalid = _req()
    invalid.update(changes)
    store.add_requests([invalid, _req(started=1002.0)])
    rows = store.read_requests()
    assert (len(rows), rows[0]["started"]) == (1, 1002.0)


@pytest.mark.parametrize("changes", [{"bot": ""}, *_INVALID_TURN_CASES])
def test_invalid_turn_rows_are_skipped(store: ResponseStore, changes: dict[str, object]) -> None:
    """Malformed response fields do not prevent a valid response from being saved."""
    store.add_turns([_t(**changes), _t(turn_id=8, cursor=20)])
    rows = store.read_turns()
    assert (len(rows), rows[0]["turn_id"], store.read_cursor("bot-coder")) == (1, 8, 20)


def test_locked_database_is_contained_without_backup(tmp_path: Path, store: ResponseStore) -> None:
    """A locked database is left in place and the write is dropped safely."""
    database = tmp_path / "response-stats.db"
    store.add_requests([])
    with closing(sqlite3.connect(database)) as locker:
        locker.execute("BEGIN EXCLUSIVE")
        store.add_requests([_req()])
        assert not (tmp_path / "response-stats.db.bad").exists()
    assert store.read_requests() == []


def test_failed_corrupt_backup_preserves_original(tmp_path: Path, store: ResponseStore) -> None:
    """A failed recovery does not destroy the malformed database."""
    database = tmp_path / "response-stats.db"
    database.write_bytes(b"broken")
    (tmp_path / "response-stats.db.bad").mkdir()
    store.add_requests([_req()])
    assert database.read_bytes() == b"broken"
    assert (tmp_path / "response-stats.db.bad").is_dir()


def test_constraint_error_is_contained_without_backup(tmp_path: Path, store: ResponseStore) -> None:
    """A constraint failure is contained without mistaking it for corruption."""
    database = tmp_path / "response-stats.db"
    store.add_requests([])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TRIGGER x BEFORE INSERT ON requests BEGIN SELECT RAISE(ABORT, 'x'); END")
        connection.commit()
    store.add_requests([_req()])
    assert not (tmp_path / "response-stats.db.bad").exists()
    assert store.read_requests() == []
