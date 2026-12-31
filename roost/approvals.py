"""Safe reading of untrusted approval queues and plan summaries."""

import hashlib
import json
import logging
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from fastapi import APIRouter

LOGGER = logging.getLogger(__name__)
MAX_FILE_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 100
_ORDER_ID = re.compile(r"\d{8}-\d{6}")
_PLAN_NAME = re.compile(r"plan-[a-z0-9-]+\.md")
_GROUP_ID = re.compile(r"[A-Za-z0-9]{1,8}")
_HEADER = re.compile(
    r"^#{2,4}[ \t]+\w+[ \t]+(?P<group>[A-Za-z0-9]{1,8})(?=[ \t]|[-—–:]|$)"
    r"(?:(?:[ \t]+)?[-—–:][ \t]*|[ \t]+)?(?P<title>.*?)[ \t]*$"
)
_BOLD_DESCRIPTION = re.compile(r"^\*\*[^*\n]+:\*\*[ \t]*(?P<text>.*)$")


@dataclass(frozen=True)
class ApprovalGroup:
    """One group title extracted from a plan."""

    id: str
    title: str


@dataclass(frozen=True)
class ApprovalOrder:
    """A validated waiting order and its immutable plan snapshot."""

    id: str
    plan: str
    group_ids: tuple[str, ...]
    groups: tuple[ApprovalGroup, ...]
    summary: tuple[str, ...]
    plan_sha256: str
    plan_bytes: bytes = field(repr=False)


@contextmanager
def _regular_file(path: Path) -> Iterator[int]:
    """Open one regular file without following links or blocking on a pipe."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("approval path is not a regular file")
        yield descriptor
    finally:
        os.close(descriptor)


def _read_file(path: Path) -> bytes:
    """Read at most 1 MiB from one already validated regular file."""
    with _regular_file(path) as descriptor:
        size = os.fstat(descriptor).st_size
        chunks: list[bytes] = []
        remaining = MAX_FILE_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if size > MAX_FILE_BYTES or len(data) > MAX_FILE_BYTES:
            raise ValueError("approval file is too large")
        return data


def _regular_exists(path: Path) -> bool:
    """Check the directory entry type without reading or following its contents."""
    try:
        with _regular_file(path):
            return True
    except (OSError, ValueError):
        return False


def _description(lines: list[str], header_index: int) -> str:
    """Extract the first labelled description line before the next group header."""
    for line in lines[header_index + 1 :]:
        if _HEADER.match(line) is not None:
            break
        if not line.strip():
            continue
        match = _BOLD_DESCRIPTION.match(line)
        if match is None:
            return ""
        return match.group("text").strip()[:300]
    return ""


def _parse_plan(plan_bytes: bytes, group_ids: tuple[str, ...]) -> tuple[tuple[ApprovalGroup, ...], tuple[str, ...]]:
    """Parse group headers and descriptions without relying on language words."""
    lines = plan_bytes.decode("utf-8").splitlines()
    found: dict[str, tuple[str, str]] = {}
    for index, line in enumerate(lines):
        match = _HEADER.match(line)
        if match is None:
            continue
        group_id = match.group("group")
        if group_id not in group_ids:
            continue
        if group_id in found:
            raise ValueError("duplicate group header")
        found[group_id] = (match.group("title").strip(), _description(lines, index))
    if any(group_id not in found for group_id in group_ids):
        raise ValueError("missing group header")
    groups = tuple(ApprovalGroup(group_id, found[group_id][0]) for group_id in group_ids)
    summary = tuple(found[group_id][1] for group_id in group_ids)
    return groups, summary


def _check_json_nesting(value: object) -> None:
    """Reject excessive nesting iteratively before it can exhaust the parser stack."""
    pending: list[tuple[object, int]] = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > MAX_JSON_DEPTH:
            raise ValueError("JSON nesting is too deep")
        if isinstance(current, dict):
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            pending.extend((item, depth + 1) for item in current)


class ApprovalReader:
    """Read only valid waiting orders from the untrusted planner directories."""

    def __init__(self, bots_dir: Path) -> None:
        """Store the planner queue and plan locations below one bots directory."""
        self._queue_dir = bots_dir / "bot-planner" / "queue"
        self._plans_dir = bots_dir / "bot-planner" / "plans"

    def exists(self, order_id: str) -> bool:
        """Return whether a valid id names a regular queue file of any validity."""
        if not isinstance(order_id, str) or _ORDER_ID.fullmatch(order_id) is None:
            return False
        path = self._queue_dir / f"{order_id}.json"
        if _regular_exists(path):
            return True
        try:
            os.lstat(path)
        except OSError:
            return False
        LOGGER.warning("Skipping approval order %s: unsafe queue file", order_id)
        return False

    def _waiting(self, order_id: str) -> bool:
        """Check the status snapshot and log every unreadable or non-waiting entry."""
        try:
            status = _read_file(self._queue_dir / f"{order_id}.status").decode("utf-8")
        except (OSError, ValueError) as exc:
            LOGGER.warning("Skipping approval order %s: %s", order_id, type(exc).__name__)
            return False
        if not status.startswith("waiting: approval"):
            LOGGER.warning("Skipping approval order %s: not waiting", order_id)
            return False
        return True

    def get(self, order_id: str) -> ApprovalOrder | None:
        """Return one valid waiting order, or None for any unsafe or invalid input."""
        if not self.exists(order_id) or not self._waiting(order_id):
            return None
        queue_path = self._queue_dir / f"{order_id}.json"
        try:
            value = json.loads(_read_file(queue_path).decode("utf-8"))
            _check_json_nesting(value)
            if not isinstance(value, dict):
                raise ValueError("order must be a JSON object")
            plan = value.get("plan")
            groups = value.get("groups")
            if not isinstance(plan, str) or _PLAN_NAME.fullmatch(plan) is None:
                raise ValueError("invalid plan name")
            if not isinstance(groups, list) or not 1 <= len(groups) <= 10:
                raise ValueError("invalid group count")
            if not all(isinstance(group, str) and _GROUP_ID.fullmatch(group) is not None for group in groups):
                raise ValueError("invalid group id")
            group_ids = tuple(cast(list[str], groups))
            plan_bytes = _read_file(self._plans_dir / plan)
            parsed_groups, summary = _parse_plan(plan_bytes, group_ids)
        except (OSError, ValueError, RecursionError) as exc:
            LOGGER.warning("Skipping approval order %s: %s", order_id, type(exc).__name__)
            return None
        return ApprovalOrder(
            id=order_id,
            plan=plan,
            group_ids=group_ids,
            groups=parsed_groups,
            summary=summary,
            plan_sha256=hashlib.sha256(plan_bytes).hexdigest(),
            plan_bytes=plan_bytes,
        )

    def list(self) -> list[ApprovalOrder]:
        """List valid waiting orders in id order and skip every bad queue entry."""
        try:
            names = sorted(os.listdir(self._queue_dir))
        except FileNotFoundError:
            return []
        except OSError as exc:
            LOGGER.warning("Unable to list approval queue: %s", type(exc).__name__)
            return []
        orders: list[ApprovalOrder] = []
        for name in names:
            if not name.endswith(".json"):
                continue
            order_id = name[:-5]
            if _ORDER_ID.fullmatch(order_id) is None:
                LOGGER.warning("Skipping approval queue entry %s: invalid id", name)
                continue
            order = self.get(order_id)
            if order is not None:
                orders.append(order)
        return orders


def create_router(reader: ApprovalReader) -> APIRouter:
    """Create the read-only approvals endpoint with an injected reader."""
    router = APIRouter()

    @router.get("/v1/approvals")
    def get_approvals() -> list[dict[str, object]]:
        """Serialize only public order fields, never raw plan bytes."""
        return [
            {
                "id": order.id,
                "plan": order.plan,
                "groups": [{"id": group.id, "title": group.title} for group in order.groups],
                "summary": list(order.summary),
                "plan_sha256": order.plan_sha256,
            }
            for order in reader.list()
        ]

    return router
