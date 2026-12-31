"""Tests for incremental background response collection."""

import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from test_response_sources import _create_bot_database, _message, _request as _base_request

from roost.config import BotConfig, Settings
from roost.response_collector import ResponseCollector
from roost.response_sources import BotRows, read_bot_rows
from roost.response_stats import ResponseStore

Env = tuple[ResponseStore, ResponseCollector]


def _settings(tmp_path: Path, *names: str) -> Settings:
    bots = tuple(BotConfig(name=name, port=8700 + index, label=name) for index, name in enumerate(names))
    return Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", bots=bots)


def _request() -> dict[str, object]:
    return dict(_base_request(), started=100.0, ended=102.0)


def _source(bot: str, rows: list[dict[str, object]]) -> BotRows:
    normalized = [dict(row, finish_reason=row.get("finish_reason") or "stop") for row in rows]
    return BotRows(normalized, bot, {"root": "root"})


def _fail_first(real, calls):
    def _write(rows):
        calls.append(1)
        return False if len(calls) == 1 else real(rows)

    return _write


def _patch_cycle(monkeypatch, read_rows, model=None, clock=None):
    monkeypatch.setattr("roost.response_collector.read_model_requests", model or Mock(return_value=[_request()]))
    monkeypatch.setattr("roost.response_collector.read_bot_rows", read_rows)
    monkeypatch.setattr("roost.response_collector.time.time", clock or Mock(return_value=102.0))


def _bot_database(settings: Settings, bot: str, content: bytes = b"one"):
    path = settings.bots_dir / bot / "state.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _real_bot_database(settings: Settings, bot: str, rows: list[dict[str, object]]):
    path = settings.bots_dir / bot / "state.db"
    if not path.exists():
        _create_bot_database(path)
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute("DELETE FROM messages")
            connection.executemany(
                "INSERT INTO messages (id,session_id,role,timestamp,finish_reason,message_uid) VALUES (?,?,?,?,?,?)",
                ((*row.values(), f"uid-{row['id']}") for row in rows),
            )


@pytest.fixture(name="settings")
def settings_fixture(tmp_path: Path) -> Settings:
    """Return settings with one isolated bot."""
    return _settings(tmp_path, "bot-coder")


@pytest.fixture(name="env")
def env_fixture(settings: Settings) -> Env:
    """Return an isolated store and collector."""
    store = ResponseStore(settings.state_dir)
    _real_bot_database(settings, "bot-coder", [])
    return store, ResponseCollector(settings, store)


def test_retry_then_identical_cycles_write_once(settings: Settings, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Failed writes are retried, then an unchanged cycle writes nothing."""
    store, collector = env
    rows = _source("bot-coder", [_message(1, "user", 100.0), _message(2, "assistant", 102.0)])
    request_calls: list[int] = []
    turn_calls: list[int] = []
    read_rows = Mock(return_value=rows)
    monkeypatch.setattr(store, "add_requests", Mock(side_effect=_fail_first(store.add_requests, request_calls)))
    monkeypatch.setattr(store, "add_turns", Mock(side_effect=_fail_first(store.add_turns, turn_calls)))
    _patch_cycle(monkeypatch, read_rows)
    collector.collect_now()
    assert (store.read_requests(), store.read_turns(), store.read_cursor("bot-coder")) == ([], [], None)
    collector.collect_now()
    database = settings.state_dir / "response-stats.db"
    before = database.read_bytes()
    collector.collect_now()
    assert (len(request_calls), len(turn_calls), read_rows.call_count) == (2, 2, 2)
    assert read_rows.call_args.args[2:] == (0, 2000)
    request = store.read_requests()[0]
    turn = store.read_turns()[0]
    assert [request[key] for key in ("started", "output_tokens", "bot", "turn_id")] == [100.0, 20, "bot-coder", 1]
    assert (turn["turn_id"], turn["ended"], turn["request_count"]) == (1, 102.0, 1)
    assert (store.read_cursor("bot-coder"), database.read_bytes()) == (2, before)


@pytest.mark.parametrize(("finish", "expected_turns"), [("stop", [(1, 102.0, 1)]), ("tool_calls", [])])
def test_bot_row_arriving_later_assigns_previous_request(settings, env, finish, expected_turns, monkeypatch):
    """A request remains pending until a matching row arrives, including an open response."""
    store, collector = env
    rows: list[dict[str, object]] = []

    def _read_source(*_args):
        return _source("bot-coder", rows)

    read_rows = Mock(side_effect=_read_source)
    _patch_cycle(monkeypatch, read_rows)
    collector.collect_now()
    assert store.read_requests()[0]["bot"] is None
    rows.extend([_message(1, "user", 100.0), _message(2, "assistant", 102.0, finish)])
    _bot_database(settings, "bot-coder", b"second")
    collector.collect_now()
    assert (store.read_requests()[0]["bot"], store.read_requests()[0]["turn_id"]) == ("bot-coder", 1)
    assert [(row["turn_id"], row["ended"], row["request_count"]) for row in store.read_turns()] == expected_turns
    assert read_rows.call_count == 2


def test_chunk_cursor_and_restart(settings: Settings, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A full chunk continues unchanged and a restart reads an open response completely."""
    store, collector = env
    rows = [_message(identifier, "assistant", 103.0, session=f"other-{identifier}") for identifier in range(1, 2001)]
    rows[:4] = [
        _message(1, "user", 100.0),
        _message(2, "assistant", 102.0),
        _message(3, "user", 103.0),
        _message(4, "assistant", 104.0, "tool_calls"),
    ]
    rows.append(_message(2001, "assistant", 105.0))
    _real_bot_database(settings, "bot-coder", rows)
    read_rows = Mock(wraps=read_bot_rows)
    _patch_cycle(monkeypatch, read_rows, model=Mock(return_value=[]))
    collector.collect_now()
    ResponseCollector(settings, store).collect_now()
    collector.collect_now()
    collector.collect_now()
    calls = [call.args[2:] for call in read_rows.call_args_list]
    assert calls == [(0, 2000), (2, 2000), (2000, 2000)]
    expected = [(1, 1, 102.0), (3, 2, 105.0)]
    assert [(row["turn_id"], row["request_count"], row["ended"]) for row in store.read_turns()] == expected
    assert store.read_cursor("bot-coder") == 2001


def test_source_errors_are_isolated_and_next_cycle_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Source failures stay isolated and do not disable later cycles."""
    settings = _settings(tmp_path, "bot-a", "bot-b")
    store = ResponseStore(settings.state_dir)
    collector = ResponseCollector(settings, store)
    _bot_database(settings, "bot-a", b"not a sqlite database")
    _real_bot_database(settings, "bot-b", [_message(1, "user", 100.0), _message(2, "assistant", 102.0)])
    read_model = Mock(side_effect=[KeyError("boom"), []])
    _patch_cycle(monkeypatch, Mock(wraps=read_bot_rows), model=read_model)
    collector.collect_now()
    collector.collect_now()
    assert read_model.call_count == 2
    assert [(row["bot"], row["turn_id"]) for row in store.read_turns()] == [("bot-b", 1)]


def test_assignment_state_expires_after_one_hour(settings: Settings, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Expired known and assigned keys allow a new collection of the same request."""
    store, collector = env
    first_rows = _source(
        "bot-coder",
        [
            _message(1, "user", 100.0),
            _message(2, "assistant", 102.0),
            _message(3, "assistant", -100.0, "tool_calls"),
            dict(_message(4, "user", 100.0), session_id="child"),
            dict(_message(5, "assistant", 100.0, "tool_calls"), session_id="child"),
        ],
    )
    second_rows = _source("bot-coder", [_message(6, "user", 86500.0), _message(7, "assistant", 86501.0)])
    add_requests = Mock(wraps=store.add_requests)
    assign = Mock(wraps=store.assign)
    monkeypatch.setattr(store, "add_requests", add_requests)
    monkeypatch.setattr(store, "assign", assign)
    requests = [[_request()], [dict(_request(), ended=86501.0)]]
    times = [102.0, 86501.0]
    read_rows = Mock(side_effect=[first_rows, second_rows])
    _patch_cycle(monkeypatch, read_rows, model=Mock(side_effect=requests), clock=Mock(side_effect=times))
    collector.collect_now()
    cached = collector._source.rows_by_bot["bot-coder"]
    assert [(row["id"], row["turn_id"]) for row in cached] == [(2, 1), (5, 4)]
    _bot_database(settings, "bot-coder", b"second")
    collector.collect_now()
    assert add_requests.call_count == assign.call_count == 2
    assert (store.read_requests()[0]["bot"], store.read_requests()[0]["turn_id"]) == ("bot-coder", 6)
    assert [(row["turn_id"], row["request_count"]) for row in store.read_turns()] == [(1, 1), (6, 1)]


@pytest.mark.parametrize(("full", "expected_wait"), [(False, 10.0), (True, 0.2)])
def test_daemon_thread_and_stop_wake(env, monkeypatch, full, expected_wait):
    """Stop wakes the periodic wait, including the short wait after a full chunk."""
    _, collector = env
    wake = collector.wake
    rows = _source(
        "bot-coder",
        [_message(identifier, "assistant", 100.0) for identifier in range(1, 2001 if full else 1)],
    )
    waits: list[float] = []
    waiting = threading.Event()
    release = threading.Event()
    real_wait = wake.wait

    def _wait(timeout):
        waits.append(timeout)
        waiting.set()
        if full:
            release.wait(1)
            return True
        return real_wait(timeout)

    _patch_cycle(monkeypatch, Mock(return_value=rows), model=Mock(return_value=[]))
    with patch.object(wake, "wait", side_effect=_wait):
        collector.start()
        assert waiting.wait(1)
        thread = next(item for item in threading.enumerate() if item.name == "response-collector")
        assert thread.daemon is True
        if full:
            release.set()
        started = time.monotonic()
        collector.stop()
        assert time.monotonic() - started < 0.5
    assert (waits, thread.is_alive()) == ([expected_wait], False)


def test_collect_now_returns_after_lock_timeout(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A synchronous collection does not wait indefinitely for a running cycle."""
    collector = ResponseCollector(settings)
    entered = threading.Event()
    release = threading.Event()

    def _blocking_model(*_args, **_kwargs):
        entered.set()
        release.wait(1)
        return []

    _patch_cycle(monkeypatch, Mock(return_value=[]), model=Mock(side_effect=_blocking_model))
    worker = threading.Thread(target=collector.collect_now)
    worker.start()
    assert entered.wait(1)
    try:
        started = time.monotonic()
        collector.collect_now(timeout=0.05)
        elapsed = time.monotonic() - started
    finally:
        release.set()
        worker.join(1)
    assert (elapsed < 0.5, worker.is_alive()) == (True, False)
