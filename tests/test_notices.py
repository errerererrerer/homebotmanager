"""Tests for phone notice state, order states and safe descriptions."""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import Response

from homebotmanager.app import _invalid_request
from homebotmanager.chat import FinishedChat
from homebotmanager.notices import (
    Notice,
    NoticeDependencies,
    Seen,
    collect_notices,
    create_router,
    describe_order,
    read_order_states,
)
from homebotmanager.security import DEVICE_HEADER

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
        sleep=sleep,
        clock=clock,
    )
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
    with patch("homebotmanager.notices.os.listdir", side_effect=OSError("private listing error")):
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
    _write_order(_queue(tmp_path), ORDER_ID)
    sleep = AsyncMock()
    clock = Mock()

    with _notice_client(service, tmp_path, sleep, clock) as client:
        response = _post_notices(client, {"seen": None})

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {ORDER_ID: "finished"}},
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
        patch("homebotmanager.notices.load_phone", return_value=object()) as load_mock,
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        first = _post_notices(client, {"seen": {"chats": {}, "orders": {}}})
        second = _post_notices(client, {"seen": first.json()["seen"]})

    assert first.status_code == 200
    assert first.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {}},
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
        patch("homebotmanager.notices.load_phone", return_value=object()),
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
        patch("homebotmanager.notices.load_phone", return_value=object()) as load_mock,
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}, "wait": 4})

    assert response.status_code == 200
    assert response.json() == {
        "seen": {"chats": {"bot-coder": JOB_ID}, "orders": {}},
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
        patch("homebotmanager.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {}}, "wait": 3})

    assert response.status_code == 200
    assert response.json() == {"seen": {"chats": {}, "orders": {}}, "notices": []}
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

    with _notice_client(service, tmp_path, sleep, clock) as client:
        response = _post_notices(client, payload)

    assert response.status_code == 422
    assert response.json() == {"detail": "invalid request"}
    service.finished.assert_not_called()


def test_notices_unpaired_during_wait_returns_401_without_notices(tmp_path: Path) -> None:
    """A phone removed while waiting receives only the generic unauthorized response."""
    service = Mock()
    service.finished.side_effect = [{}, {"bot-coder": [FinishedChat(JOB_ID, "answer")]}]
    sleep, clock, sleeps = _fake_time()

    with (
        patch("homebotmanager.notices.load_phone", return_value=None),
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
        patch("homebotmanager.notices.load_phone", side_effect=error),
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
        patch("homebotmanager.notices.read_order_states") as read_mock,
        patch("homebotmanager.notices.load_phone", return_value=object()),
        _notice_client(service, tmp_path, sleep, clock, approvals=False) as client,
    ):
        response = _post_notices(client, {"seen": {"chats": {}, "orders": {ORDER_ID: "waiting"}}})

    assert response.status_code == 200
    assert response.json() == {"seen": {"chats": {}, "orders": {}}, "notices": []}
    read_mock.assert_not_called()
