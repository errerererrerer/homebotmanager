"""Tests for safe planner order progress reading."""

import json
import os
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from roost.approvals import MAX_FILE_BYTES, _read_file
from roost.plan_progress import PlanProgressReader

ORDER_ID = "20261231-040000"
OLD_ID = "20261231-010000"
NEW_ID = "20261231-050000"
OLD_WAITING = "20261231-010000"
NEW_WAITING = "20261231-020000"
PLAN_NAME = "plan-x.md"
GROUPS = ("35a", "35b", "35c")
DEEP_JSON = b'{"plan":"plan-x.md","groups":["35a"],"extra":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}"
NULL_DETAILS = {
    "step": None,
    "round": None,
    "elapsed_seconds": None,
    "started": None,
    "ended": None,
    "duration_seconds": None,
}
VALID_PROGRESS = {"step": None, "round": 0, "started": None, "ended": None}
RUNNING_DETAILS = {
    "step": "review",
    "round": 2,
    "elapsed_seconds": 720,
    "started": 280,
    "ended": None,
    "duration_seconds": 720,
}
FUTURE_DETAILS = RUNNING_DETAILS | {"started": 1100, "elapsed_seconds": 0, "duration_seconds": 0}
RUNNING_CASE = ("running", None, ("done", "running", "waiting"), ["done", "running", "waiting"])
INTERRUPTED_CASE = ("stopped", None, ("done", "running", "waiting"), ["done", "stopped", "stopped"])
DONE_CASE = ("done", None, ("done", "done", "done"), ["done", "done", "done"])
LOST_CASE = ("stopped", None, ("done", "done", "done"), ["done", "done", "done"])


def _write_order(
    tmp_path: Path,
    order_id: str = ORDER_ID,
    status: str = "running: worker\n",
    groups: tuple[str, ...] = GROUPS,
    progress_states: tuple[str, ...] | None = None,
) -> Path:
    """Create one queue order and a plan with exact group titles."""
    queue = tmp_path / "bots" / "bot-planner" / "queue"
    plans = queue.parent / "plans"
    queue.mkdir(parents=True, exist_ok=True)
    plans.mkdir(parents=True, exist_ok=True)
    (queue / f"{order_id}.json").write_text(json.dumps({"plan": PLAN_NAME, "groups": list(groups)}), encoding="utf-8")
    (queue / f"{order_id}.status").write_text(status, encoding="utf-8")
    if progress_states is not None:
        progress = _progress(groups, progress_states)
        (queue / f"{order_id}.progress").write_text(json.dumps(progress), encoding="utf-8")
    plan_text = "\n".join(f"## Group {group} — Title {group}" for group in groups)
    (plans / PLAN_NAME).write_text(plan_text, encoding="utf-8")
    return queue


def _progress(groups: tuple[str, ...], states: tuple[str, ...]) -> dict[str, object]:
    """Build a valid progress snapshot with nullable timestamps."""
    return {
        "plan": PLAN_NAME,
        "updated": 1000,
        "groups": [{"id": group, "state": state, **VALID_PROGRESS} for group, state in zip(groups, states)],
    }


def _order(result: dict[str, object]) -> dict[str, object]:
    """Return the public order after checking its object shape."""
    order = result["order"]
    assert isinstance(order, dict)
    return order


def test_running_order_returns_exact_group_progress(tmp_path: Path) -> None:
    """A running order exposes titles, states and the running group's elapsed time."""
    queue = _write_order(tmp_path)
    progress = _progress(GROUPS, ("done", "running", "waiting"))
    progress["groups"][0]["ended"] = 900
    progress["groups"][1].update({"step": "review", "round": 2, "started": 280})
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")
    reader = PlanProgressReader(tmp_path / "bots", clock=lambda: 1000.0)

    expected = {
        "order": {
            "id": ORDER_ID,
            "plan": PLAN_NAME,
            "name": None,
            "started": 1798689600,
            "state": "running",
            "groups": [
                {"id": "35a", "title": "Title 35a", "state": "done", **NULL_DETAILS, "ended": 900},
                {"id": "35b", "title": "Title 35b", "state": "running", **RUNNING_DETAILS},
                {"id": "35c", "title": "Title 35c", "state": "waiting", **NULL_DETAILS},
            ],
        },
        "waiting": [],
    }
    assert reader.read(None) == expected


def test_plan_name_and_order_started_are_exposed(tmp_path: Path) -> None:
    """A valid first plan line supplies the display name and the id supplies UTC start."""
    queue = _write_order(tmp_path)
    plan = queue.parent / "plans" / PLAN_NAME
    plan.write_text("# Plan: Quarterly report\n" + plan.read_text(encoding="utf-8"), encoding="utf-8")

    order = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))

    assert order["name"] == "Quarterly report"
    assert order["started"] == 1798689600


def test_legacy_plan_keeps_names_and_titles_without_a_plan_line(tmp_path: Path) -> None:
    """An old plan keeps its legacy fields while its optional name is null."""
    _write_order(tmp_path)

    order = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))

    assert order["name"] is None
    assert order["started"] == 1798689600
    assert order["plan"] == PLAN_NAME
    assert [group["title"] for group in order["groups"]] == ["Title 35a", "Title 35b", "Title 35c"]


@pytest.mark.parametrize(("prefix", "suffix"), [("# Plan: \n", ""), ("", "\n# Plan: Later\n")])
def test_plan_name_requires_a_nonempty_first_line(tmp_path: Path, prefix: str, suffix: str) -> None:
    """Only a nonempty first-line plan title supplies the optional name."""
    queue = _write_order(tmp_path)
    plan = queue.parent / "plans" / PLAN_NAME
    plan.write_text(prefix + plan.read_text(encoding="utf-8") + suffix, encoding="utf-8")

    order = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))

    assert order["name"] is None


def test_waiting_order_exposes_plan_name_and_started(tmp_path: Path) -> None:
    """Waiting entries use the same validated plan name and UTC id timestamp."""
    queue = _write_order(tmp_path, status="waiting: approval\n")
    plan = queue.parent / "plans" / PLAN_NAME
    plan.write_text("# Plan: Quarterly report\n" + plan.read_text(encoding="utf-8"), encoding="utf-8")

    result = PlanProgressReader(tmp_path / "bots").read(None, request_time=1000)

    assert result["waiting"] == [
        {
            "id": ORDER_ID,
            "plan": PLAN_NAME,
            "name": "Quarterly report",
            "started": 1798689600,
            "reason": "approval",
        }
    ]


def test_order_started_is_utc_in_process_timezone(tmp_path: Path) -> None:
    """The id timestamp is UTC even when the process uses another timezone."""
    _write_order(tmp_path, order_id="20260102-030405", status="waiting: approval\n")
    previous_tz = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "Europe/Warsaw"
        time.tzset()
        result = PlanProgressReader(tmp_path / "bots").read(None, request_time=1000)
        assert result["waiting"][0]["started"] == 1767323045
    finally:
        if previous_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous_tz
        time.tzset()


@pytest.mark.parametrize("order_id", ["20261313-040000", "20260230-040000"])
def test_invalid_order_id_has_null_started_and_ignores_mtime(tmp_path: Path, order_id: str) -> None:
    """Invalid calendar ids never fall back to file modification times."""
    queue = _write_order(tmp_path, order_id=order_id, status="waiting: approval\n")
    for suffix in ("json", "status"):
        os.utime(queue / f"{order_id}.{suffix}", (1, 1))

    result = PlanProgressReader(tmp_path / "bots").read(None, request_time=1000)

    assert result["waiting"] == [
        {"id": order_id, "plan": PLAN_NAME, "name": None, "started": None, "reason": "approval"}
    ]


def test_future_started_time_is_clamped_to_zero(tmp_path: Path) -> None:
    """A future start time never produces a negative elapsed duration."""
    queue = _write_order(tmp_path)
    progress = _progress(GROUPS, ("done", "running", "waiting"))
    progress["groups"][1].update({"step": "review", "round": 2, "started": 1100})
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")
    order = _order(PlanProgressReader(tmp_path / "bots", clock=lambda: 1000.0).read(None))
    assert order["groups"][1] == {"id": "35b", "title": "Title 35b", "state": "running", **FUTURE_DETAILS}


@pytest.mark.parametrize(
    "case",
    [
        ("done", 100, 700, None, 600),
        ("rejected", 100, 700, None, 600),
        ("stopped", 100, None, 250, 150),
        ("done", 100, None, None, None),
        ("waiting", 100, 700, 250, None),
        ("done", 100, 50, 250, 0),
        ("done", 100, None, 50, 0),
        ("done", None, 700, 250, None),
    ],
)
def test_finished_group_duration_uses_fixed_timestamps(
    tmp_path: Path, case: tuple[str, int | None, int | None, int | None, int | None]
) -> None:
    """Finished groups use ended or updated once and never use the request clock."""
    state, started, ended, updated, expected = case
    states = (state, "done", "done")
    queue = _write_order(tmp_path, progress_states=states)
    progress = _progress(GROUPS, states)
    progress["updated"] = updated
    progress["groups"][0].update({"started": started, "ended": ended})
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")

    group = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))["groups"][0]

    assert group["started"] == started
    assert group["ended"] == ended
    assert group["duration_seconds"] == expected
    assert group["elapsed_seconds"] is None


def test_running_group_uses_request_time_for_both_durations(tmp_path: Path) -> None:
    """Running elapsed and duration values share the supplied request timestamp."""
    states = ("done", "running", "waiting")
    queue = _write_order(tmp_path, progress_states=states)
    progress = _progress(GROUPS, states)
    progress["groups"][1].update({"step": "review", "round": 2, "started": 1704067200})
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")

    group = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1704070800))["groups"][1]

    assert group["elapsed_seconds"] == 3600
    assert group["duration_seconds"] == 3600


def test_finished_group_without_ended_or_updated_has_null_duration(tmp_path: Path) -> None:
    """Missing fixed timestamps never turn into a growing duration."""
    states = ("done", "done", "done")
    queue = _write_order(tmp_path, progress_states=states)
    progress = _progress(GROUPS, states)
    del progress["updated"]
    progress["groups"][0]["started"] = 100
    del progress["groups"][0]["ended"]
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")

    group = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))["groups"][0]

    assert group["state"] == "done"
    assert group["duration_seconds"] is None


@pytest.mark.parametrize("updated", ["bad", -1, True, 1.5])
def test_invalid_updated_preserves_states_and_nulls_duration(tmp_path: Path, updated: object) -> None:
    """An invalid update time does not erase otherwise valid legacy group state."""
    states = ("done", "done", "done")
    queue = _write_order(tmp_path, progress_states=states)
    progress = _progress(GROUPS, states)
    progress["updated"] = updated
    progress["groups"][0]["started"] = 100
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")

    group = _order(PlanProgressReader(tmp_path / "bots").read(None, request_time=1000))["groups"][0]

    assert group["state"] == "done"
    assert group["started"] == 100
    assert group["duration_seconds"] is None
    assert group["elapsed_seconds"] is None


@pytest.mark.parametrize(
    ("status", "group_running", "expected"),
    [
        ("waiting: approval\n", None, (None, "approval", None, None)),
        ("waiting: another reason\n", None, (None, "queue", None, None)),
        ("rejected: denied\n", None, (None, None, None, None)),
        ("running: worker\n", None, RUNNING_CASE),
        ("running: worker\n", True, RUNNING_CASE),
        ("running: worker\n", False, INTERRUPTED_CASE),
        ("checking: report\n", None, DONE_CASE),
        ("done\n", None, DONE_CASE),
        ("lost: connection\n", None, LOST_CASE),
    ],
)
def test_status_prefixes_select_the_expected_display(
    tmp_path: Path, status: str, group_running: bool | None, expected: tuple[object, ...]
) -> None:
    """Every planner status prefix has its planned display and result state."""
    order_state, waiting_reason, progress_states, public_states = expected
    _write_order(tmp_path, status=status, progress_states=progress_states)

    result = PlanProgressReader(tmp_path / "bots").read(group_running)

    if waiting_reason is not None:
        assert result == {
            "order": None,
            "waiting": [
                {
                    "id": ORDER_ID,
                    "plan": PLAN_NAME,
                    "name": None,
                    "started": 1798689600,
                    "reason": waiting_reason,
                }
            ],
        }
    elif order_state is None:
        assert result == {"order": None, "waiting": []}
    else:
        order = _order(result)
        assert (order["id"], order["state"]) == (ORDER_ID, order_state)
        assert [group["state"] for group in order["groups"]] == public_states


def test_waiting_orders_are_oldest_first_and_never_the_order(tmp_path: Path) -> None:
    """Waiting entries are sorted by id while the running order stays separate."""
    _write_order(tmp_path, order_id=OLD_WAITING, status="waiting: approval\n")
    _write_order(tmp_path, order_id=NEW_WAITING, status="waiting: queue\n")
    _write_order(tmp_path, order_id=NEW_ID, status="done\n")
    _write_order(tmp_path, order_id=ORDER_ID, status="running: worker\n")

    result = PlanProgressReader(tmp_path / "bots").read(None)

    assert _order(result)["id"] == ORDER_ID
    assert result["waiting"] == [
        {
            "id": OLD_WAITING,
            "plan": PLAN_NAME,
            "name": None,
            "started": 1798678800,
            "reason": "approval",
        },
        {
            "id": NEW_WAITING,
            "plan": PLAN_NAME,
            "name": None,
            "started": 1798682400,
            "reason": "queue",
        },
    ]


def test_done_with_rejected_group_is_rejected_and_running_groups_stop(tmp_path: Path) -> None:
    """A rejected group determines the result and unfinished groups stop."""
    _write_order(tmp_path, status="done\n", progress_states=("done", "rejected", "running"))

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert order["state"] == "rejected"
    assert [group["state"] for group in order["groups"]] == ["done", "rejected", "stopped"]
    assert {(group["step"], group["round"], group["elapsed_seconds"]) for group in order["groups"]} == {
        (None, None, None)
    }


@pytest.mark.parametrize("with_progress", [True, False])
def test_done_result_requires_valid_progress(tmp_path: Path, with_progress: bool) -> None:
    """A done result requires valid progress; titles remain without it."""
    progress_states = ("done", "done", "done") if with_progress else None
    _write_order(tmp_path, status="done\n", progress_states=progress_states)
    _write_order(tmp_path, order_id=NEW_ID, status="rejected: denied\n")

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert order["id"] == ORDER_ID
    expected_state = "done" if with_progress else None
    expected_states = ["done"] * 3 if with_progress else [None] * 3
    assert order["state"] == expected_state
    assert [group["title"] for group in order["groups"]] == ["Title 35a", "Title 35b", "Title 35c"]
    assert [group["state"] for group in order["groups"]] == expected_states
    if not with_progress:
        assert [(g["started"], g["ended"], g["duration_seconds"]) for g in order["groups"]] == [(None, None, None)] * 3


@pytest.mark.parametrize(
    ("suffix", "raw"),
    [
        ("json", b"{"),
        ("json", b"[]"),
        ("json", b"\xff"),
        ("json", DEEP_JSON),
        ("json", b"x" * (MAX_FILE_BYTES + 1)),
        ("status", b"\xff"),
        ("status", b"x" * (MAX_FILE_BYTES + 1)),
    ],
)
def test_bad_queue_files_skip_only_the_new_order(tmp_path: Path, suffix: str, raw: bytes) -> None:
    """Bad JSON and status snapshots fall back to the next valid order."""
    _write_order(tmp_path, order_id=OLD_ID, status="done\n")
    queue = _write_order(tmp_path, order_id=NEW_ID, status="running: worker\n")
    (queue / f"{NEW_ID}.{suffix}").write_bytes(raw)

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert order["id"] == OLD_ID


@pytest.mark.parametrize("raw", [b"{", b"[]", b"\xff", DEEP_JSON, b"x" * (MAX_FILE_BYTES + 1)])
def test_bad_progress_nulls_all_group_states(tmp_path: Path, raw: bytes) -> None:
    """A damaged progress file leaves titles but no invented group progress."""
    queue = _write_order(tmp_path, status="done\n")
    (queue / f"{ORDER_ID}.progress").write_bytes(raw)

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert order["state"] is None
    assert [group["state"] for group in order["groups"]] == [None, None, None]
    assert [group["title"] for group in order["groups"]] == ["Title 35a", "Title 35b", "Title 35c"]
    assert [(group["started"], group["ended"], group["duration_seconds"]) for group in order["groups"]] == [
        (None, None, None)
    ] * 3


@pytest.mark.parametrize("target", ["json", "progress"])
@pytest.mark.parametrize("kind", ["symlink", "directory"])
def test_unsafe_queue_files_do_not_supply_outside_content(tmp_path: Path, target: str, kind: str) -> None:
    """Links and directories cannot supply queue data from outside."""
    _write_order(tmp_path, order_id=OLD_ID, status="done\n")
    queue = _write_order(tmp_path, order_id=NEW_ID, status="done\n")
    path = queue / f"{NEW_ID}.{target}"
    path.unlink(missing_ok=True)
    outside = tmp_path / f"outside.{target}"
    if target == "json":
        outside.write_text(json.dumps({"plan": "plan-outside.md", "groups": ["outside"]}), encoding="utf-8")
    else:
        outside.write_text(json.dumps(_progress(GROUPS, ("done", "done", "done"))), encoding="utf-8")
    if kind == "symlink":
        path.symlink_to(outside)
    else:
        path.mkdir()

    result = PlanProgressReader(tmp_path / "bots").read(None)

    if target == "json":
        assert _order(result)["id"] == OLD_ID
    else:
        order = _order(result)
        assert order["id"] == NEW_ID
        assert order["state"] is None
        assert [group["state"] for group in order["groups"]] == [None, None, None]
    assert "plan-outside.md" not in str(result)


@pytest.mark.parametrize("kind", ["missing", "bad", "symlink", "directory"])
def test_bad_plan_keeps_the_order_with_empty_titles(tmp_path: Path, kind: str) -> None:
    """A missing or unsafe plan never removes an otherwise valid order."""
    queue = _write_order(tmp_path, status="running: worker\n")
    plan = queue.parent / "plans" / PLAN_NAME
    if kind == "missing":
        plan.unlink()
    elif kind == "bad":
        plan_text = plan.read_text(encoding="utf-8")
        plan.write_text(
            "# Plan: Quarterly report\n" + plan_text.replace("## Group 35a — Title 35a", "no group header", 1),
            encoding="utf-8",
        )
    elif kind == "symlink":
        outside = tmp_path / "outside.plan"
        outside.write_text("outside secret", encoding="utf-8")
        plan.unlink()
        plan.symlink_to(outside)
    else:
        plan.unlink()
        plan.mkdir()

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert [group["title"] for group in order["groups"]] == ["", "", ""]
    assert order["name"] is None
    assert "outside secret" not in str(order)


@pytest.mark.parametrize(
    "kind",
    "plan foreign missing round round-null round-missing bool negative-start negative-end state step".split(),
)
def test_invalid_progress_shape_nulls_group_states(tmp_path: Path, kind: str) -> None:
    """Mismatched plans, groups and invalid field values disable only progress."""
    queue = _write_order(tmp_path, status="done\n")
    progress = _progress(GROUPS, ("done", "done", "done"))
    groups = progress["groups"]
    if kind == "plan":
        progress["plan"] = "plan-y.md"
    elif kind == "foreign":
        groups[1]["id"] = "99"
    elif kind == "missing":
        groups.pop()
    elif kind == "round":
        groups[0]["round"] = 6
    elif kind == "round-null":
        groups[0]["round"] = None
    elif kind == "round-missing":
        del groups[0]["round"]
    elif kind == "bool":
        groups[0]["round"] = True
    elif kind == "negative-start":
        groups[0]["started"] = -1
    elif kind == "negative-end":
        groups[0]["ended"] = -1
    elif kind == "state":
        groups[0]["state"] = "unknown"
    else:
        groups[0]["step"] = "unknown"
    (queue / f"{ORDER_ID}.progress").write_text(json.dumps(progress), encoding="utf-8")

    order = _order(PlanProgressReader(tmp_path / "bots").read(None))
    assert order["state"] is None
    assert [group["state"] for group in order["groups"]] == [None, None, None]
    assert [(group["started"], group["ended"], group["duration_seconds"]) for group in order["groups"]] == [
        (None, None, None)
    ] * 3


def test_only_twenty_newest_status_files_are_opened(tmp_path: Path) -> None:
    """Forty-five queued orders cause exactly twenty bounded status reads."""
    order_ids = [f"{index:08d}-000000" for index in range(45)]
    for order_id in order_ids:
        _write_order(tmp_path, order_id=order_id, status="done\n")
    read_file = Mock(wraps=_read_file)
    with patch("roost.plan_progress._read_file", new=read_file):
        result = PlanProgressReader(tmp_path / "bots").read(None)
    status_reads = [call.args[0] for call in read_file.call_args_list if call.args[0].suffix == ".status"]

    assert len(status_reads) == 20
    assert _order(result)["id"] == order_ids[-1]


def test_missing_queue_and_listing_error_return_empty_snapshots(tmp_path: Path) -> None:
    """An absent queue and a listing failure both produce the exact empty result."""
    reader = PlanProgressReader(tmp_path / "missing")
    expected = {"order": None, "waiting": []}

    assert reader.read(None) == expected
    with patch("roost.plan_progress.os.listdir", side_effect=OSError("listing failed")):
        assert reader.read(None) == expected
