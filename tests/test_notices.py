"""Tests for phone notice state, order states and safe descriptions."""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import ValidationError

from test_messages import _create_database, _row

from roost.app import _invalid_request
from roost import notices as notice_api
from roost.chat import FinishedChat
from roost.messages import BotMessage, NoteStyle, NoticeMessagePage, read_notice_messages
from roost.notices import (
    Notice,
    NoticeDependencies,
    Seen,
    collect_notices,
    create_router,
    describe_order,
    read_order_states,
)
from roost.security import DEVICE_HEADER

ORDER_ID = "12345678-123456"
JOB_ID = "0123456789abcdef0123456789abcdef"


def _queue(tmp_path: Path) -> Path:
    """Create an isolated planner queue below the bots directory."""
    queue = tmp_path / "bots" / "bot-planner" / "queue"
    queue.mkdir(parents=True)
    return queue


def _write_order(queue: Path, order_id: str, status: str = "done\n") -> None:
    """Write one queue JSON file and its exact status snapshot."""
    (queue / f"{order_id}.json").write_text("{}", encoding="utf-8")
    (queue / f"{order_id}.status").write_text(status, encoding="utf-8")


def _notice_client(
    service: Mock,
    tmp_path: Path,
    sleep: Callable[[float], Awaitable[None]],
    clock: Callable[[], float],
    approvals: bool = True,
) -> TestClient:
    """Build an isolated notices application with deterministic timing."""
    dependencies = NoticeDependencies(
        service=service,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
        approvals=approvals,
        bots=("bot-coder",),
        style=NoteStyle("", ""),
        sleep=sleep,
        clock=clock,
    )
    return _client_from_dependencies(dependencies)


def _client_from_dependencies(dependencies: NoticeDependencies) -> TestClient:
    """Build a test client around fully configured notice dependencies."""
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.include_router(create_router(dependencies))
    return TestClient(app)


def _post_notices(client: TestClient, payload: dict[str, object]) -> Response:
    """Post one notice payload as the authenticated phone header."""
    return client.post("/v1/notices", json=payload, headers={DEVICE_HEADER: "phone"})


def _fake_time() -> tuple[Mock, Mock, list[float]]:
    """Create a monotonic clock whose async sleeps advance exact durations."""
    current = [0.0]
    sleeps: list[float] = []

    async def advance(seconds: float) -> None:
        """Advance the fake monotonic clock by one requested sleep."""
        sleeps.append(seconds)
        current[0] += seconds

    sleep = Mock(side_effect=advance)
    clock = Mock(side_effect=lambda: current[0])
    return sleep, clock, sleeps


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("waiting: approval\n", "waiting"),
        ("waiting: another reason\n", "other"),
        ("running: worker\n", "other"),
        ("checking: queue\n", "other"),
        ("done\n", "finished"),
        ("lost: connection\n", "lost"),
        ("rejected: denied\n", "other"),
    ],
)
def test_read_order_states_maps_real_status_prefixes(tmp_path: Path, status: str, expected: str) -> None:
    """Every real planner status prefix maps to its public state."""
    queue = _queue(tmp_path)
    _write_order(queue, ORDER_ID, status)

    assert read_order_states(tmp_path / "bots") == {ORDER_ID: expected}


def test_read_order_states_skips_missing_bad_and_linked_files(tmp_path: Path) -> None:
    """Missing status, invalid names and status symlinks do not produce orders."""
    queue = _queue(tmp_path)
    (queue / f"{ORDER_ID}.json").write_text("{}", encoding="utf-8")
    (queue / "bad-name.json").write_text("{}", encoding="utf-8")
    (queue / "bad-name.status").write_text("done\n", encoding="utf-8")
    _write_order(queue, "87654321-654321", "done\n")
    (queue / "87654321-654321.status").unlink()
    (queue / f"{ORDER_ID}.status").symlink_to("target")

    assert not read_order_states(tmp_path / "bots")


def test_read_order_states_keeps_twenty_highest_ids(tmp_path: Path) -> None:
    """Only the twenty highest fixed-width order IDs are read."""
    queue = _queue(tmp_path)
    order_ids = [f"{index:08d}-000000" for index in range(21)]
    for order_id in order_ids:
        _write_order(queue, order_id)

    assert read_order_states(tmp_path / "bots") == {order_id: "finished" for order_id in order_ids[1:]}


def test_read_order_states_returns_empty_for_missing_directory_and_listing_error(tmp_path: Path) -> None:
    """A missing queue and any directory listing OSError are safe empty states."""
    assert not read_order_states(tmp_path / "missing")
    with patch("roost.notices.os.listdir", side_effect=OSError("private listing error")):
        assert not read_order_states(tmp_path / "bots")


def test_collect_notices_initializes_without_notifications() -> None:
    """The first snapshot establishes state without replaying old entries."""
    chats = {"bot-coder": [FinishedChat("job-1", "answer")]}
    orders = {ORDER_ID: "waiting"}

    seen, notices = collect_notices(None, chats, orders, lambda _order_id, _state: "description")

    assert seen == Seen(chats={"bot-coder": "job-1"}, orders=orders)
    assert not notices


def test_collect_notices_reports_new_replies_failures_and_truncates_text() -> None:
    """New conversations produce ordered reply notices and bounded text."""
    seen = Seen(chats={"bot-coder": "old-job"}, orders={})
    chats = {
        "bot-coder": [
            FinishedChat("old-job", "old"),
            FinishedChat("job-2", "x" * 301),
            FinishedChat("job-3", None),
        ]
    }

    new_seen, notices = collect_notices(seen, chats, {}, lambda _order_id, _state: "description")

    assert notices == [
        Notice("reply", "job-2", "bot-coder", "x" * 300),
        Notice("reply_failed", "job-3", "bot-coder", ""),
    ]
    assert new_seen.chats == {"bot-coder": "job-3"}


def test_collect_notices_returns_one_reply_after_known_cursor() -> None:
    """A known cursor returns only the single conversation after it."""
    seen = Seen(chats={"bot-coder": "old-job"}, orders={})
    chats = {"bot-coder": [FinishedChat("old-job", "old"), FinishedChat("job-2", "answer")]}

    _, notices = collect_notices(seen, chats, {}, lambda _order_id, _state: "description")

    assert notices == [Notice("reply", "job-2", "bot-coder", "answer")]


def test_collect_notices_handles_unknown_previous_job_and_preserves_absent_bots() -> None:
    """An unknown cursor replays the visible list and absent bots keep their cursor."""
    seen = Seen(chats={"bot-coder": "missing", "bot-reviewer": "reviewer-job"}, orders={})
    chats = {"bot-coder": [FinishedChat("new-job", "answer")]}

    new_seen, notices = collect_notices(seen, chats, {}, lambda _order_id, _state: "description")

    assert [(notice.kind, notice.id, notice.text) for notice in notices] == [("reply", "new-job", "answer")]
    assert new_seen.chats == {"bot-coder": "new-job", "bot-reviewer": "reviewer-job"}


def test_collect_notices_has_no_notices_without_changes() -> None:
    """An unchanged snapshot returns the same state and no notices."""
    seen = Seen(chats={"bot-coder": "job-1"}, orders={ORDER_ID: "waiting"})
    chats = {"bot-coder": [FinishedChat("job-1", "answer")]}
    orders = {ORDER_ID: "waiting"}

    new_seen, notices = collect_notices(seen, chats, orders, lambda _order_id, _state: "description")

    assert new_seen == seen
    assert not notices


@pytest.mark.parametrize(
    ("before", "after", "kind"),
    [
        ("other", "waiting", "order_waiting"),
        ("waiting", "finished", "order_finished"),
        ("finished", "lost", "order_lost"),
    ],
)
def test_collect_notices_order_transitions(before: str, after: str, kind: str) -> None:
    """Actionable order state changes produce their exact public notice."""
    seen = Seen(chats={}, orders={ORDER_ID: before})

    new_seen, notices = collect_notices(seen, {}, {ORDER_ID: after}, lambda order_id, state: f"{order_id}:{state}")

    assert notices == [Notice(kind, ORDER_ID, "bot-planner", f"{ORDER_ID}:{after}")]
    assert new_seen.orders == {ORDER_ID: after}


def test_collect_notices_filters_old_unseen_ids_and_preserves_missing_orders() -> None:
    """Old unseen IDs stay silent and a temporarily missing order does not repeat."""
    seen = Seen(chats={}, orders={ORDER_ID: "waiting"})
    greater = "99999999-999999"
    lower = "00000000-000000"

    _, greater_notices = collect_notices(seen, {}, {greater: "finished"}, lambda order_id, state: f"{order_id}:{state}")
    lower_seen, lower_notices = collect_notices(
        seen, {}, {lower: "lost"}, lambda order_id, state: f"{order_id}:{state}"
    )
    without_order, missing_notices = collect_notices(seen, {}, {}, lambda _order_id, _state: "description")
    _, returning_notices = collect_notices(
        without_order, {}, {ORDER_ID: "waiting"}, lambda _order_id, _state: "description"
    )
    _, other_notices = collect_notices(seen, {}, {ORDER_ID: "other"}, lambda _order_id, _state: "description")

    assert greater_notices == [Notice("order_finished", greater, "bot-planner", f"{greater}:finished")]
    assert not lower_notices
    assert lower_seen.orders == {ORDER_ID: "waiting", lower: "lost"}
    assert not missing_notices
    assert not returning_notices
    assert not other_notices


def test_collect_notices_merges_and_limits_order_state() -> None:
    """Merged order state keeps only the twenty highest IDs."""
    previous = {f"{index:08d}-000000": "waiting" for index in range(20)}
    current = "99999999-999999"

    new_seen, notices = collect_notices(
        Seen(chats={}, orders=previous), {}, {current: "finished"}, lambda _order_id, _state: "description"
    )

    expected_ids = {f"{index:08d}-000000" for index in range(1, 20)} | {current}
    assert set(new_seen.orders) == expected_ids
    assert notices == [Notice("order_finished", current, "bot-planner", "description")]


def test_describe_order_reads_plan_report_and_lost_state(tmp_path: Path) -> None:
    """Descriptions use plan groups, the first nonempty report line and empty lost text."""
    queue = _queue(tmp_path)
    (queue / f"{ORDER_ID}.json").write_text(
        json.dumps({"plan": "plan-example.md", "groups": ["1", "4a"]}), encoding="utf-8"
    )

    assert describe_order(tmp_path / "bots", ORDER_ID, "waiting") == "plan-example.md: 1, 4a"
    assert describe_order(tmp_path / "bots", ORDER_ID, "finished") == ""
    (queue / f"{ORDER_ID}.report.md").write_bytes(b"\xff")
    assert describe_order(tmp_path / "bots", ORDER_ID, "finished") == ""
    (queue / f"{ORDER_ID}.report.md").write_text("\n \n", encoding="utf-8")
    assert describe_order(tmp_path / "bots", ORDER_ID, "finished") == ""
    (queue / f"{ORDER_ID}.report.md").write_text("\n# Report title\nsecond line\n", encoding="utf-8")
    assert describe_order(tmp_path / "bots", ORDER_ID, "finished") == "Report title"
    assert describe_order(tmp_path / "bots", ORDER_ID, "lost") == ""


def test_describe_order_rejects_order_ids_outside_queue(tmp_path: Path) -> None:
    """Relative and absolute order IDs never expose files outside the queue."""
    queue = _queue(tmp_path)
    (queue.parent / "outside.json").write_text(
        json.dumps({"plan": "secret-plan.md", "groups": ["1"]}), encoding="utf-8"
    )
    (queue.parent / "outside.report.md").write_text("secret report", encoding="utf-8")
    absolute = tmp_path / "absolute-secret"
    Path(f"{absolute}.json").write_text(json.dumps({"plan": "secret-plan.md", "groups": ["1"]}), encoding="utf-8")
    Path(f"{absolute}.report.md").write_text("secret report", encoding="utf-8")

    assert describe_order(tmp_path / "bots", "../outside", "waiting") == ""
    assert describe_order(tmp_path / "bots", "../outside", "finished") == ""
    assert describe_order(tmp_path / "bots", str(absolute), "waiting") == ""
    assert describe_order(tmp_path / "bots", str(absolute), "finished") == ""


@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b"\xff",
        json.dumps([]).encode("utf-8"),
        json.dumps({"plan": "plan-example.md", "groups": "1"}).encode("utf-8"),
        json.dumps({"plan": "plan-example.md", "groups": ["1", 4]}).encode("utf-8"),
        b'{"plan":"plan-example.md","groups":["1"],"extra":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
    ],
)
def test_describe_order_bad_json_and_types_return_empty(tmp_path: Path, content: bytes) -> None:
    """Malformed, wrongly typed, non-UTF-8 and too-deep JSON never escape."""
    queue = _queue(tmp_path)
    (queue / f"{ORDER_ID}.json").write_bytes(content)

    assert describe_order(tmp_path / "bots", ORDER_ID, "waiting") == ""


def test_describe_order_bounds_waiting_text(tmp_path: Path) -> None:
    """A waiting description is capped at two hundred characters."""
    queue = _queue(tmp_path)
    plan = "p" * 250
    (queue / f"{ORDER_ID}.json").write_text(json.dumps({"plan": plan, "groups": ["1", "4a"]}), encoding="utf-8")

    assert describe_order(tmp_path / "bots", ORDER_ID, "waiting") == f"{plan}: 1, 4a"[:200]


def test_notices_null_seen_returns_current_snapshot_without_waiting(tmp_path: Path) -> None:
    """A null cursor initializes current state immediately without notices or sleeping."""
    service = Mock()
    service.finished.return_value = {"bot-coder": [FinishedChat(JOB_ID, "answer")]}
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "old bot"), _row(2, "user", "old user", platform="tg-2")],
    )
    _write_order(_queue(tmp_path), ORDER_ID)
    sleep = AsyncMock()
    clock = Mock()

    with _notice_client(service, tmp_path, sleep, clock) as client:
        response = _post_notices(client, {"seen": None})

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {ORDER_ID: "finished"}, "messages": {"bot-coder": 2}},
        "notices": [],
    }
    sleep.assert_not_called()
    clock.assert_not_called()
    service.finished.assert_called_once_with("phone")


def test_notices_immediate_notice_and_returned_cursor_do_not_repeat(tmp_path: Path) -> None:
    """An immediate notice returns its cursor and resending that cursor is silent."""
    service = Mock()
    service.finished.return_value = {"bot-coder": [FinishedChat(JOB_ID, "answer")]}
    sleep = AsyncMock()
    clock = Mock(return_value=0.0)

    with (
        patch("roost.notices.load_phone", return_value=object()) as load_mock,
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        first = _post_notices(client, {"seen": {"chats": {}, "orders": {}}})
        second = _post_notices(client, {"seen": first.json()["seen"]})

    assert first.status_code == 200
    assert first.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {}, "messages": {}},
        "notices": [{"kind": "reply", "id": JOB_ID, "bot": "bot-coder", "text": "answer"}],
    }
    assert second.status_code == 200
    assert second.json() == {"seen": first.json()["seen"], "notices": []}
    assert load_mock.call_count == 2
    sleep.assert_not_called()


def test_notices_round_trip_bounds_chats_and_keeps_new_bot(tmp_path: Path) -> None:
    """A full cursor remains valid when a new bot is retained deterministically."""
    previous_chats = {f"bot-{index:02d}": JOB_ID for index in range(50)}
    new_job_id = "fedcba9876543210fedcba9876543210"
    service = Mock()
    service.finished.return_value = {"bot-new": [FinishedChat(new_job_id, "answer")]}
    sleep = AsyncMock()
    clock = Mock(return_value=0.0)

    with (
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        first = _post_notices(client, {"seen": {"chats": previous_chats, "orders": {}}})
        returned_seen = first.json()["seen"]
        second = _post_notices(client, {"seen": returned_seen})

    assert first.status_code == 200
    assert len(returned_seen["chats"]) == 50
    assert returned_seen["chats"]["bot-new"] == new_job_id
    assert second.status_code == 200


def test_notices_returns_notice_from_third_snapshot(tmp_path: Path) -> None:
    """The endpoint checks immediately and then every two seconds until news appears."""
    service = Mock()
    service.finished.side_effect = [
        {},
        {},
        {"bot-coder": [FinishedChat(JOB_ID, "answer")]},
    ]
    sleep, clock, sleeps = _fake_time()

    with (
        patch("roost.notices.load_phone", return_value=object()) as load_mock,
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}, "wait": 4})

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {}, "messages": {}},
        "notices": [{"kind": "reply", "id": JOB_ID, "bot": "bot-coder", "text": "answer"}],
    }
    assert sleeps == [2.0, 2.0]
    assert service.finished.call_count == 3
    load_mock.assert_called_once_with(tmp_path / "state", "phone")


def test_notices_wait_timeout_returns_current_cursor_and_no_notices(tmp_path: Path) -> None:
    """A quiet request sleeps only the remaining time and returns at its deadline."""
    service = Mock()
    service.finished.return_value = {}
    sleep, clock, sleeps = _fake_time()

    with (
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}, "wait": 3})

    assert response.status_code == 200
    assert response.json() == {"seen": {"chats": {}, "orders": {}, "messages": {}}, "notices": []}
    assert sleeps == [2.0, 1.0]
    assert service.finished.call_count == 3


@pytest.mark.parametrize(
    "payload",
    [
        {"seen": None, "wait": -1},
        {"seen": None, "wait": 111},
        {"seen": None, "wait": "1"},
        {"seen": None, "wait": True},
        {"seen": {"chats": {"bot": "bad"}, "orders": {}}},
        {"seen": {"chats": {}, "orders": {}, "messages": {"bot-coder": -1}}},
        {"seen": {"chats": {}, "orders": {}, "messages": {"bot-coder": "1"}}},
        {"seen": {"chats": {}, "orders": {"bad": "waiting"}}},
        {"seen": {"chats": {}, "orders": {ORDER_ID: "running"}}},
        {"seen": {"chats": {f"bot-{index}": JOB_ID for index in range(51)}, "orders": {}}},
        {
            "seen": {
                "chats": {},
                "orders": {f"{index:08d}-000000": "waiting" for index in range(51)},
            }
        },
        {"seen": {"chats": {"x" * 65: JOB_ID}, "orders": {}}},
        {"seen": {"chats": {"bot": JOB_ID.upper()}, "orders": {}}},
        {"seen": {"chats": {}, "orders": {}}, "extra": True},
    ],
)
def test_notices_reject_invalid_payloads(tmp_path: Path, payload: dict[str, object]) -> None:
    """Invalid wait values, cursors, bounds and extra fields use the standard 422 response."""
    service = Mock()
    sleep = AsyncMock()
    clock = Mock()

    with (
        patch("roost.notices.read_message_notices") as read_mock,
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, payload)

    assert response.status_code == 422
    assert response.json() == {"detail": "invalid request"}
    service.finished.assert_not_called()
    read_mock.assert_not_called()


def test_notices_unpaired_during_wait_returns_401_without_notices(tmp_path: Path) -> None:
    """A phone removed while waiting receives only the generic unauthorized response."""
    service = Mock()
    service.finished.side_effect = [{}, {"bot-coder": [FinishedChat(JOB_ID, "answer")]}]
    sleep, clock, sleeps = _fake_time()

    with (
        patch("roost.notices.load_phone", return_value=None),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}, "wait": 4})

    assert response.status_code == 401
    assert response.json() == {"detail": "unauthorized"}
    assert sleeps == [2.0]


@pytest.mark.parametrize("error", [OSError("io"), ValueError("bad state")])
def test_notices_load_phone_errors_return_500(tmp_path: Path, error: Exception) -> None:
    """Phone-state I/O and validation failures have one safe internal-error response."""
    service = Mock()
    service.finished.return_value = {}
    sleep, clock, _sleeps = _fake_time()

    with (
        patch("roost.notices.load_phone", side_effect=error),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}})

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}


def test_notices_disabled_approvals_skip_orders_and_return_empty_orders(tmp_path: Path) -> None:
    """Disabled approvals never read the queue and never return submitted order state."""
    service = Mock()
    service.finished.return_value = {}
    sleep, clock, _sleeps = _fake_time()

    with (
        patch("roost.notices.read_order_states") as read_mock,
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock, approvals=False) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {ORDER_ID: "waiting"}}})

    assert response.status_code == 200
    assert response.json() == {"seen": {"chats": {}, "orders": {}, "messages": {}}, "notices": []}
    read_mock.assert_not_called()


def test_notice_message_cursor_defaults() -> None:
    """Old cursor models accept a missing per-bot message map."""
    seen = Seen(chats={}, orders={})
    payload = notice_api.SeenPayload(chats={}, orders={})
    expected: dict[str, int] = {}

    assert seen.messages == expected
    assert payload.messages == expected


@pytest.mark.parametrize("message_id", [-1, 9223372036854775808, "1", True])
def test_notice_message_cursor_rejects_invalid_ids(message_id: object) -> None:
    """Message cursors are strict non-negative signed 64-bit integers."""
    with pytest.raises(ValidationError):
        notice_api.SeenPayload.model_validate({"chats": {}, "orders": {}, "messages": {"bot-coder": message_id}})


def test_notice_message_cursor_rejects_too_many_entries_and_unknown_keys() -> None:
    """The message map is bounded and the cursor model rejects extra keys."""
    too_many = {f"bot-{index}": index for index in range(51)}
    with pytest.raises(ValidationError):
        notice_api.SeenPayload.model_validate({"chats": {}, "orders": {}, "messages": too_many})
    with pytest.raises(ValidationError):
        notice_api.SeenPayload.model_validate({"chats": {}, "orders": {}, "unknown": {}})


def test_read_message_notices_initializes_without_history(tmp_path: Path) -> None:
    """The first available read saves the current cursor without replaying history."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "old bot"), _row(2, "user", "old user", platform="tg-2")],
    )

    updated, notices = notice_api.read_message_notices(tmp_path, ["bot-coder"], NoteStyle("", ""), {})

    assert updated == {"bot-coder": 2}
    assert not notices


def test_read_message_notices_selects_latest_bot_or_script(tmp_path: Path) -> None:
    """User messages advance the cursor but never replace the latest bot or script notice."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", "bot answer"),
            _row(2, "user", "telegram question", platform="tg-2"),
            _row(3, "user", "NOTE: script answer"),
            _row(4, "user", "latest user question", platform="tg-4"),
        ],
    )

    updated, notices = notice_api.read_message_notices(
        tmp_path, ["bot-coder"], NoteStyle("NOTE: ", ""), {"bot-coder": 0}
    )

    assert updated == {"bot-coder": 4}
    assert notices == [Notice("message", "3", "bot-coder", "script answer")]


def test_read_message_notices_reads_all_pages(tmp_path: Path) -> None:
    """Fifty-row pages are exhausted before one latest-message notice is emitted."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(identifier, "assistant", f"message {identifier}") for identifier in range(1, 52)],
    )
    style = NoteStyle("", "")

    with patch("roost.notices.read_notice_messages", wraps=read_notice_messages) as read_mock:
        updated, notices = notice_api.read_message_notices(tmp_path, ["bot-coder"], style, {"bot-coder": 0})

    assert updated == {"bot-coder": 51}
    assert notices == [Notice("message", "51", "bot-coder", "message 51")]
    assert read_mock.call_args_list == [
        call(tmp_path, "bot-coder", after=0, limit=50, style=style),
        call(tmp_path, "bot-coder", after=50, limit=50, style=style),
    ]


def test_read_message_notices_truncates_text_and_stringifies_id(tmp_path: Path) -> None:
    """A message notice has a string identifier and exactly three hundred characters."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(7, "assistant", "x" * 301)],
    )

    updated, notices = notice_api.read_message_notices(tmp_path, ["bot-coder"], NoteStyle("", ""), {"bot-coder": 0})

    assert updated == {"bot-coder": 7}
    assert notices == [Notice("message", "7", "bot-coder", "x" * 300)]


def test_read_message_notices_advances_without_user_or_hidden_notices(tmp_path: Path) -> None:
    """User and hidden rows move the cursor without producing a message notice."""
    _create_database(
        tmp_path / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [
            _row(1, "user", "telegram question", platform="tg-1"),
            _row(2, "user", "NOTE: [roost] hidden one"),
            _row(3, "user", "another question", platform="tg-3"),
            _row(4, "user", "NOTE: [roost] hidden two"),
        ],
    )

    updated, notices = notice_api.read_message_notices(
        tmp_path, ["bot-coder"], NoteStyle("NOTE: ", ""), {"bot-coder": 0}
    )

    assert updated == {"bot-coder": 4}
    assert not notices


def test_read_message_notices_sorts_bots_and_preserves_unavailable(tmp_path: Path) -> None:
    """Bot notices are sorted, stale keys are dropped and unavailable cursors are retained."""
    for bot in ("bot-zeta", "bot-alpha"):
        _create_database(
            tmp_path / bot / "state.db",
            [("telegram-session", "telegram")],
            [_row(1, "assistant", f"{bot} answer")],
        )
    previous = {"bot-zeta": 0, "bot-alpha": 0, "bot-missing": 7, "old-bot": 9}

    updated, notices = notice_api.read_message_notices(
        tmp_path,
        ["bot-zeta", "bot-missing", "bot-alpha", "bot-new-missing"],
        NoteStyle("", ""),
        previous,
    )

    assert updated == {"bot-alpha": 1, "bot-zeta": 1, "bot-missing": 7}
    assert notices == [
        Notice("message", "1", "bot-alpha", "bot-alpha answer"),
        Notice("message", "1", "bot-zeta", "bot-zeta answer"),
    ]


def test_read_message_notices_reset_saves_cursor_without_notice() -> None:
    """A replaced database advances to its new cursor without replaying old messages."""
    page = NoticeMessagePage(
        messages=[BotMessage(9, "bot", "old message", 100.0)],
        cursor=2,
        more=False,
        reset=True,
    )

    with patch("roost.notices.read_notice_messages", return_value=page):
        updated, notices = notice_api.read_message_notices(
            Path("bots"), ["bot-coder"], NoteStyle("", ""), {"bot-coder": 99}
        )

    assert updated == {"bot-coder": 2}
    assert not notices


def test_read_message_notices_restores_cursor_after_pagination_error() -> None:
    """A mid-pagination failure emits nothing and the next read resumes the original cursor."""
    bots_dir = Path("bots")
    style = NoteStyle("", "")
    first_page = NoticeMessagePage([BotMessage(1, "bot", "first", 100.0)], 1, True, False)
    final_page = NoticeMessagePage([BotMessage(2, "bot", "second", 100.0)], 2, False, False)

    with patch("roost.notices.read_notice_messages", side_effect=[first_page, None, final_page]) as read_mock:
        first_result = notice_api.read_message_notices(bots_dir, ["bot-coder"], style, {"bot-coder": 0})
        second_result = notice_api.read_message_notices(bots_dir, ["bot-coder"], style, first_result[0])

    assert first_result == ({"bot-coder": 0}, [])
    assert second_result == (
        {"bot-coder": 2},
        [Notice("message", "2", "bot-coder", "second")],
    )
    assert read_mock.call_args_list == [
        call(bots_dir, "bot-coder", after=0, limit=50, style=style),
        call(bots_dir, "bot-coder", after=1, limit=50, style=style),
        call(bots_dir, "bot-coder", after=0, limit=50, style=style),
    ]


def test_collect_notices_preserves_message_cursor() -> None:
    """Message cursors survive while reply and order notices keep their behavior."""
    seen = Seen(
        chats={"bot-coder": "old-job"},
        orders={ORDER_ID: "waiting"},
        messages={"bot-coder": 4},
    )
    chats = {"bot-coder": [FinishedChat("old-job", "old"), FinishedChat("new-job", "answer")]}

    new_seen, notices = collect_notices(seen, chats, {ORDER_ID: "finished"}, lambda _order_id, _state: "description")

    assert new_seen == Seen(
        chats={"bot-coder": "new-job"},
        orders={ORDER_ID: "finished"},
        messages={"bot-coder": 4},
    )
    assert notices == [
        Notice("reply", "new-job", "bot-coder", "answer"),
        Notice("order_finished", ORDER_ID, "bot-planner", "description"),
    ]


def test_notices_old_seen_initializes_messages_and_keeps_existing_notices(tmp_path: Path) -> None:
    """An old cursor initializes message positions without hiding reply or order notices."""
    service = Mock()
    service.finished.return_value = {"bot-coder": [FinishedChat(JOB_ID, "answer")]}
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "old bot message")],
    )
    _write_order(_queue(tmp_path), ORDER_ID)
    sleep = AsyncMock()
    clock = Mock(return_value=0.0)

    with (
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}})

    assert response.status_code == 200
    assert response.json() == {
        "seen": {
            "chats": {"bot-coder": JOB_ID},
            "orders": {ORDER_ID: "finished"},
            "messages": {"bot-coder": 1},
        },
        "notices": [
            {"kind": "reply", "id": JOB_ID, "bot": "bot-coder", "text": "answer"},
            {"kind": "order_finished", "id": ORDER_ID, "bot": "bot-planner", "text": ""},
        ],
    }


def test_notices_combines_message_order_and_unavailable_bot(tmp_path: Path) -> None:
    """A message, an order change and an unavailable bot cursor arrive together."""
    service = Mock()
    service.finished.return_value = {"bot-coder": [FinishedChat(JOB_ID, "answer")]}
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "old message"), _row(2, "assistant", "new message")],
    )
    _write_order(_queue(tmp_path), ORDER_ID)
    dependencies = NoticeDependencies(
        service=service,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
        approvals=True,
        bots=("bot-missing", "bot-coder"),
        style=NoteStyle("", ""),
        sleep=AsyncMock(),
        clock=Mock(return_value=0.0),
    )
    payload: dict[str, object] = {
        "seen": {
            "chats": {"bot-coder": "fedcba9876543210fedcba9876543210"},
            "orders": {ORDER_ID: "waiting"},
            "messages": {"bot-missing": 7, "bot-coder": 1},
        }
    }

    with (
        patch("roost.notices.load_phone", return_value=object()),
        _client_from_dependencies(dependencies) as client,
    ):
        response = _post_notices(client, payload)

    assert response.status_code == 200
    assert response.json() == {
        "seen": {
            "chats": {"bot-coder": JOB_ID},
            "orders": {ORDER_ID: "finished"},
            "messages": {"bot-missing": 7, "bot-coder": 2},
        },
        "notices": [
            {"kind": "reply", "id": JOB_ID, "bot": "bot-coder", "text": "answer"},
            {"kind": "order_finished", "id": ORDER_ID, "bot": "bot-planner", "text": ""},
            {"kind": "message", "id": "2", "bot": "bot-coder", "text": "new message"},
        ],
    }


def test_notices_uses_configured_bots_and_note_style(tmp_path: Path) -> None:
    """Only configured bots are read and the injected note style is preserved."""
    service = Mock()
    service.finished.return_value = {}
    style = NoteStyle("SCRIPT: ", " ASIDE")
    _create_database(
        tmp_path / "bots" / "bot-zeta" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "user", "SCRIPT: hello ASIDE")],
    )
    _create_database(
        tmp_path / "bots" / "bot-unknown" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "unknown bot message")],
    )
    dependencies = NoticeDependencies(
        service=service,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
        approvals=False,
        bots=("bot-zeta",),
        style=style,
        sleep=AsyncMock(),
        clock=Mock(return_value=0.0),
    )
    payload: dict[str, object] = {"seen": {"chats": {}, "orders": {}, "messages": {"bot-zeta": 0}}}

    with (
        patch("roost.notices.read_message_notices", wraps=notice_api.read_message_notices) as message_read,
        patch("roost.notices.read_notice_messages", wraps=read_notice_messages) as row_read,
        patch("roost.notices.load_phone", return_value=object()),
        _client_from_dependencies(dependencies) as client,
    ):
        response = _post_notices(client, payload)

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {}, "orders": {}, "messages": {"bot-zeta": 1}},
        "notices": [{"kind": "message", "id": "1", "bot": "bot-zeta", "text": "hello"}],
    }
    message_read.assert_called_once_with(tmp_path / "bots", ("bot-zeta",), style, {"bot-zeta": 0})
    row_read.assert_called_once_with(tmp_path / "bots", "bot-zeta", after=0, limit=50, style=style)


def test_notices_long_poll_waits_for_message(tmp_path: Path) -> None:
    """A quiet first check is followed by a message after the two-second sleep."""
    service = Mock()
    service.finished.return_value = {}
    style = NoteStyle("", "")
    sleep, clock, sleeps = _fake_time()
    first = ({"bot-coder": 1}, [])
    second = ({"bot-coder": 2}, [Notice("message", "2", "bot-coder", "new message")])
    payload: dict[str, object] = {
        "seen": {"chats": {}, "orders": {}},
        "wait": 4,
    }

    with (
        patch("roost.notices.read_message_notices", side_effect=[first, second]) as read_mock,
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, payload)

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {}, "orders": {}, "messages": {"bot-coder": 2}},
        "notices": [{"kind": "message", "id": "2", "bot": "bot-coder", "text": "new message"}],
    }
    assert sleeps == [2.0]
    assert read_mock.call_args_list == [
        call(tmp_path / "bots", ("bot-coder",), style, {}),
        call(tmp_path / "bots", ("bot-coder",), style, {"bot-coder": 1}),
    ]


def test_notices_long_poll_preserves_order_cursor_through_silent_other(tmp_path: Path) -> None:
    """A silent other state cannot turn a later waiting state into a new notice."""
    service = Mock()
    service.finished.return_value = {}
    sleep, clock, sleeps = _fake_time()
    initial_chats = {"bot-coder": JOB_ID}
    initial_orders = {ORDER_ID: "waiting"}
    payload: dict[str, object] = {
        "seen": {
            "chats": initial_chats,
            "orders": initial_orders,
            "messages": {"bot-coder": 0},
        },
        "wait": 4,
    }

    with (
        patch(
            "roost.notices.read_order_states",
            side_effect=[{ORDER_ID: "other"}, {ORDER_ID: "waiting"}, {ORDER_ID: "waiting"}],
        ),
        patch(
            "roost.notices.read_message_notices",
            side_effect=[({"bot-coder": 1}, []), ({"bot-coder": 2}, []), ({"bot-coder": 3}, [])],
        ),
        patch("roost.notices.collect_notices", wraps=notice_api.collect_notices) as collect,
        patch("roost.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, payload)

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": initial_chats, "orders": initial_orders, "messages": {"bot-coder": 3}},
        "notices": [],
    }
    assert [item.args[0] for item in collect.call_args_list] == [
        Seen(chats=initial_chats, orders=initial_orders, messages={"bot-coder": 0}),
        Seen(chats=initial_chats, orders=initial_orders, messages={"bot-coder": 1}),
        Seen(chats=initial_chats, orders=initial_orders, messages={"bot-coder": 2}),
    ]
    assert sleeps == [2.0, 2.0]


def test_notice_dependencies_accepts_bots_style_sleep_and_clock(tmp_path: Path) -> None:
    """Required message settings coexist with the original timing keywords."""
    service = Mock()
    sleep = AsyncMock()
    clock = Mock(return_value=0.0)
    bots = ("bot-coder",)
    style = NoteStyle("", "")

    dependencies = NoticeDependencies(
        service=service,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
        approvals=True,
        bots=bots,
        style=style,
        sleep=sleep,
        clock=clock,
    )

    assert dependencies.bots == bots
    assert dependencies.style == style
    assert dependencies.sleep is sleep
    assert dependencies.clock is clock
