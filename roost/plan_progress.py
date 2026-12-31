"""Read planner order progress without changing queue files."""

import calendar
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NamedTuple, cast

from .approvals import _GROUP_ID, _ORDER_ID, _PLAN_NAME, _check_json_nesting, _parse_plan, _read_file

StatusKind = Literal["waiting", "running", "finished"]
WaitingReason = Literal["approval", "queue"]
_VALID_STATES = {"waiting", "running", "done", "rejected", "stopped"}
_VALID_STEPS = {"planner", "coder", "gates", "review", "push"}


class _Status(NamedTuple):
    """Classified status snapshot for one queue identifier."""

    kind: StatusKind
    reason: WaitingReason = "queue"
    interrupted: bool = False
    lost: bool = False


class _OrderSpec(NamedTuple):
    """Validated queue JSON fields needed to build a public order."""

    plan: str
    group_ids: tuple[str, ...]


class _ProgressGroup(NamedTuple):
    """Validated progress fields for one group."""

    state: str
    step: str | None
    round: int
    started: int | None
    ended: int | None


class _ProgressSnapshot(NamedTuple):
    """Validated progress groups and their optional update timestamp."""

    updated: int | None
    groups: tuple[_ProgressGroup, ...]


def _classify_status(status: str, group_running: bool | None) -> _Status | None:
    """Map a recognized status prefix to its display category."""
    if status.startswith("waiting: "):
        reason = "approval" if status.startswith("waiting: approval") else "queue"
        return _Status("waiting", reason)
    if status.startswith("rejected: "):
        return None
    if status.startswith("running: "):
        interrupted = group_running is False
        return _Status("finished" if interrupted else "running", interrupted=interrupted)
    if status.startswith("checking: ") or status == "done":
        return _Status("finished")
    if status.startswith("lost: "):
        return _Status("finished", lost=True)
    return None


def _parse_order_spec(value: object) -> _OrderSpec | None:
    """Validate queue JSON without trusting any of its field types."""
    if not isinstance(value, dict):
        return None
    plan = value.get("plan")
    if not isinstance(plan, str) or _PLAN_NAME.fullmatch(plan) is None:
        return None
    groups = value.get("groups")
    if not isinstance(groups, list) or not 1 <= len(groups) <= 10:
        return None
    if not all(isinstance(group, str) and _GROUP_ID.fullmatch(group) is not None for group in groups):
        return None
    if len(set(groups)) != len(groups):
        return None
    return _OrderSpec(plan, tuple(cast(list[str], groups)))


def _order_started(order_id: str) -> int | None:
    """Decode the UTC epoch start encoded in one queue identifier."""
    try:
        return calendar.timegm(time.strptime(order_id, "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return None


def _is_nullable_int(value: object) -> bool:
    """Accept null or a non-boolean nonnegative integer."""
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


def _is_valid_round(value: object) -> bool:
    """Accept only a non-boolean integer from zero through five."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 5


def _parse_progress_group(value: object, expected_id: str) -> _ProgressGroup | None:
    """Validate one progress entry and reject booleans as numbers."""
    if not isinstance(value, dict):
        return None
    if value.get("id") != expected_id:
        return None
    state, step = value.get("state"), value.get("step")
    if not isinstance(state, str) or state not in _VALID_STATES:
        return None
    if step is not None and (not isinstance(step, str) or step not in _VALID_STEPS):
        return None
    round_number, started, ended = value.get("round"), value.get("started"), value.get("ended")
    if not _is_valid_round(round_number) or not _is_nullable_int(started) or not _is_nullable_int(ended):
        return None
    return _ProgressGroup(state, step, cast(int, round_number), started, ended)


def _parse_progress(value: object, spec: _OrderSpec) -> _ProgressSnapshot | None:
    """Require matching plan and groups while retaining an optional update time."""
    if not isinstance(value, dict) or value.get("plan") != spec.plan:
        return None
    groups = value.get("groups")
    if not isinstance(groups, list) or len(groups) != len(spec.group_ids):
        return None
    updated_value = value.get("updated")
    updated = cast(int | None, updated_value) if _is_nullable_int(updated_value) else None
    parsed: list[_ProgressGroup] = []
    for group, expected_id in zip(groups, spec.group_ids):
        progress_group = _parse_progress_group(group, expected_id)
        if progress_group is None:
            return None
        parsed.append(progress_group)
    return _ProgressSnapshot(updated, tuple(parsed))


def _read_json(path: Path) -> object:
    """Read one bounded JSON value with the shared nesting check."""
    value = json.loads(_read_file(path).decode("utf-8"))
    _check_json_nesting(value)
    return value


def _group_timing(
    progress_group: _ProgressGroup,
    state: str,
    running_group: bool,
    request_time: int,
    updated: int | None,
) -> tuple[int | None, int | None]:
    """Return running elapsed time and a fixed or running duration."""
    started = progress_group.started
    ended = progress_group.ended
    if running_group and started is not None:
        elapsed = max(0, request_time - started)
        return elapsed, elapsed
    if state in {"done", "rejected", "stopped"} and started is not None:
        if ended is not None:
            return None, max(0, ended - started)
        if updated is not None:
            return None, max(0, updated - started)
    return None, None


def _public_group(
    group_id: str,
    title: str,
    state: object,
    details: tuple[object, ...] = (None, None, None, None, None, None),
) -> dict[str, object]:
    """Build one public group with nullable progress and duration fields."""
    step, round_number, elapsed, started, ended, duration = details
    return {
        "id": group_id,
        "title": title,
        "state": state,
        "step": step,
        "round": round_number,
        "elapsed_seconds": elapsed,
        "started": started,
        "ended": ended,
        "duration_seconds": duration,
    }


@dataclass
class PlanProgressReader:
    """Read a bounded, read-only snapshot of planner queue progress."""

    bots_dir: Path
    clock: Callable[[], float] = time.time

    def __post_init__(self) -> None:
        """Derive planner paths from the injected bots directory."""
        self._queue_dir = self.bots_dir / "bot-planner" / "queue"
        self._plans_dir = self.bots_dir / "bot-planner" / "plans"

    def _candidate_ids(self) -> list[str]:
        """List the queue once and retain the twenty newest valid JSON ids."""
        try:
            names = os.listdir(self._queue_dir)
        except OSError:
            return []
        order_ids = (
            name[:-5] for name in names if name.endswith(".json") and _ORDER_ID.fullmatch(name[:-5]) is not None
        )
        return sorted(order_ids, reverse=True)[:20]

    def _read_status(self, order_id: str, group_running: bool | None) -> _Status | None:
        """Read and classify one status, suppressing all file and decoding errors."""
        try:
            status = _read_file(self._queue_dir / f"{order_id}.status").decode("utf-8").rstrip("\r\n")
        except (OSError, ValueError):
            return None
        return _classify_status(status, group_running)

    def _read_spec(self, order_id: str) -> _OrderSpec | None:
        """Read one queue JSON object, returning None for any unsafe input."""
        try:
            return _parse_order_spec(_read_json(self._queue_dir / f"{order_id}.json"))
        except (OSError, ValueError, RecursionError, TypeError):
            return None

    def _select_order(self, statuses: list[tuple[str, _Status]]) -> tuple[str, _Status, _OrderSpec] | None:
        """Select the newest valid running order, then the newest finished one."""
        ordered = [item for item in statuses if item[1].kind == "running"]
        ordered += [item for item in statuses if item[1].kind == "finished"]
        for order_id, status in ordered:
            spec = self._read_spec(order_id)
            if spec is not None:
                return order_id, status, spec
        return None

    def _read_titles(self, spec: _OrderSpec) -> tuple[str, ...]:
        """Read plan titles, retaining the order with empty titles on failure."""
        try:
            parsed, _ = _parse_plan(_read_file(self._plans_dir / spec.plan), spec.group_ids)
        except (OSError, ValueError, RecursionError, TypeError):
            return tuple("" for _ in spec.group_ids)
        return tuple(group.title for group in parsed)

    def _read_plan_name(self, spec: _OrderSpec) -> str | None:
        """Read a valid plan's optional name from its first line only."""
        try:
            content = _read_file(self._plans_dir / spec.plan)
            _parse_plan(content, spec.group_ids)
            lines = content.decode("utf-8").splitlines()
        except (OSError, ValueError, RecursionError, TypeError):
            return None
        if not lines:
            return None
        prefix = "# Plan: "
        first_line = lines[0]
        if not first_line.startswith(prefix):
            return None
        name = first_line[len(prefix) :]
        return name if name.strip() else None

    def _read_progress(self, order_id: str, spec: _OrderSpec) -> _ProgressSnapshot | None:
        """Read valid progress for the selected order, or None for fallback groups."""
        try:
            return _parse_progress(_read_json(self._queue_dir / f"{order_id}.progress"), spec)
        except (OSError, ValueError, RecursionError, TypeError):
            return None

    @staticmethod
    def _build_groups(
        spec: _OrderSpec,
        titles: tuple[str, ...],
        progress: _ProgressSnapshot | None,
        running: bool,
        request_time: int,
    ) -> list[dict[str, object]]:
        """Build public groups and apply finished-order state transitions."""
        if progress is None:
            return [_public_group(group_id, title, None) for group_id, title in zip(spec.group_ids, titles)]
        groups: list[dict[str, object]] = []
        for group_id, title, progress_group in zip(spec.group_ids, titles, progress.groups):
            state = progress_group.state
            running_group = running and state == "running"
            if not running and state in {"running", "waiting"}:
                state = "stopped"
            elapsed, duration = _group_timing(progress_group, state, running_group, request_time, progress.updated)
            details = (
                progress_group.step if running_group else None,
                progress_group.round if running_group else None,
                elapsed,
                progress_group.started,
                progress_group.ended,
                duration,
            )
            groups.append(_public_group(group_id, title, state, details))
        return groups

    @staticmethod
    def _finished_state(status: _Status, progress: _ProgressSnapshot | None, states: list[object]) -> str | None:
        """Derive a finished order result without treating done as success."""
        if progress is not None and "rejected" in states:
            return "rejected"
        if status.lost or status.interrupted:
            return "stopped"
        if progress is None:
            return None
        if "stopped" in states:
            return "stopped"
        return "done" if all(state == "done" for state in states) else None

    def _build_order(self, selected: tuple[str, _Status, _OrderSpec], request_time: int) -> dict[str, object]:
        """Build one public order from its validated queue and plan snapshots."""
        order_id, status, spec = selected
        titles = self._read_titles(spec)
        progress = self._read_progress(order_id, spec)
        running = status.kind == "running"
        groups = self._build_groups(spec, titles, progress, running, request_time)
        state = "running" if running else self._finished_state(status, progress, [group["state"] for group in groups])
        return {
            "id": order_id,
            "plan": spec.plan,
            "name": self._read_plan_name(spec),
            "started": _order_started(order_id),
            "state": state,
            "groups": groups,
        }

    def read(self, group_running: bool | None, request_time: int | None = None) -> dict[str, object]:
        """Return one displayed order and waiting orders from a fresh snapshot."""
        if request_time is None:
            request_time = int(self.clock())
        statuses: list[tuple[str, _Status]] = []
        waiting: list[dict[str, object]] = []
        for order_id in self._candidate_ids():
            status = self._read_status(order_id, group_running)
            if status is None:
                continue
            statuses.append((order_id, status))
            if status.kind == "waiting":
                spec = self._read_spec(order_id)
                if spec is not None:
                    waiting.append(
                        {
                            "id": order_id,
                            "plan": spec.plan,
                            "name": self._read_plan_name(spec),
                            "started": _order_started(order_id),
                            "reason": status.reason,
                        }
                    )
        selected = self._select_order(statuses)
        order = self._build_order(selected, request_time) if selected is not None else None
        waiting.sort(key=lambda item: item["id"])
        return {"order": order, "waiting": waiting}
