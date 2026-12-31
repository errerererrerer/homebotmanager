"""Pure phone notice snapshots and safe planner-queue descriptions."""

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from .approvals import _check_json_nesting, _read_file
from .chat import ChatService, FinishedChat
from .messages import NoteStyle, read_notice_messages
from .security import DEVICE_HEADER
from .store import load_phone

_ORDER_ID = re.compile(r"[0-9]{8}-[0-9]{6}")


@dataclass(frozen=True)
class Seen:
    """Last known chat cursor and order state for one phone."""

    chats: dict[str, str]
    orders: dict[str, str]
    messages: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Notice:
    """One public change for a phone."""

    kind: str
    id: str
    bot: str
    text: str


ChatKey = Annotated[str, Field(max_length=64)]
MessageId = Annotated[StrictInt, Field(ge=0, le=9223372036854775807)]
JobId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
OrderKey = Annotated[str, Field(pattern=r"^[0-9]{8}-[0-9]{6}$")]
OrderState = Literal["waiting", "finished", "lost", "other"]


class SeenPayload(BaseModel):
    """Validate a bounded notice cursor received from a phone."""

    model_config = ConfigDict(extra="forbid")

    chats: dict[ChatKey, JobId] = Field(max_length=50)
    orders: dict[OrderKey, OrderState] = Field(max_length=50)
    messages: dict[ChatKey, MessageId] = Field(default_factory=dict, max_length=50)


class NoticeRequest(BaseModel):
    """Validate one long-poll request without coercing its wait value."""

    model_config = ConfigDict(extra="forbid")

    seen: SeenPayload | None
    wait: StrictInt = Field(default=0, ge=0, le=110)


@dataclass(frozen=True)
class _NoticeDependenciesBase:
    """Store the original chat, storage and approval dependencies."""

    service: ChatService
    bots_dir: Path
    state_dir: Path
    approvals: bool


@dataclass(frozen=True)
class NoticeDependencies(_NoticeDependenciesBase):
    """Inject chat, storage, approval, message and deterministic timing dependencies."""

    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    bots: Collection[str] = field(kw_only=True)
    style: NoteStyle = field(kw_only=True)


def _state_from_status(status: str) -> str:
    """Map a planner status prefix to the public notice state."""
    if status.startswith("waiting: approval"):
        return "waiting"
    if status.startswith("done"):
        return "finished"
    if status.startswith("lost"):
        return "lost"
    return "other"


def _limit_orders(orders: dict[str, str]) -> dict[str, str]:
    """Retain the twenty highest order IDs in stable ascending order."""
    selected = sorted(orders, reverse=True)[:20]
    return {order_id: orders[order_id] for order_id in sorted(selected)}


def read_order_states(bots_dir: Path) -> dict[str, str]:
    """Read safe status snapshots for the twenty newest queued order IDs."""
    queue = bots_dir / "bot-planner" / "queue"
    try:
        names = os.listdir(queue)
    except OSError:
        return {}
    order_ids = sorted(
        (name[:-5] for name in names if name.endswith(".json") and _ORDER_ID.fullmatch(name[:-5])),
        reverse=True,
    )[:20]
    states: dict[str, str] = {}
    for order_id in sorted(order_ids):
        try:
            status = _read_file(queue / f"{order_id}.status").decode("utf-8")
        except (OSError, ValueError):
            continue
        states[order_id] = _state_from_status(status)
    return states


def _update_chats(previous: dict[str, str], chats: dict[str, list[FinishedChat]]) -> dict[str, str]:
    """Keep old cursors, advance visible bots and retain at most fifty deterministically."""
    updated = dict(previous)
    active = set()
    for bot, conversations in chats.items():
        if conversations:
            updated[bot] = conversations[-1].job_id
            active.add(bot)
    if len(updated) > 50:
        prioritized = sorted(active) + sorted(set(updated) - active)
        selected = prioritized[:50]
        updated = {bot: updated[bot] for bot in sorted(selected)}
    return updated


def _chat_notices(previous: dict[str, str], chats: dict[str, list[FinishedChat]]) -> list[Notice]:
    """Return conversations after each known cursor, or all after an unknown cursor."""
    notices: list[Notice] = []
    for bot in sorted(chats):
        conversations = chats[bot]
        job_ids = [conversation.job_id for conversation in conversations]
        previous_job_id = previous.get(bot)
        if previous_job_id is None or previous_job_id not in job_ids:
            new_conversations = conversations
        else:
            new_conversations = conversations[job_ids.index(previous_job_id) + 1 :]
        for conversation in new_conversations:
            if conversation.text is None:
                notices.append(Notice("reply_failed", conversation.job_id, bot, ""))
            else:
                notices.append(Notice("reply", conversation.job_id, bot, conversation.text[:300]))
    return notices


def read_message_notices(
    bots_dir: Path, bots: Collection[str], style: NoteStyle, previous: dict[str, int]
) -> tuple[dict[str, int], list[Notice]]:
    """Read bounded message cursors and at most one new notice per bot."""
    updated: dict[str, int] = {}
    notices: list[Notice] = []
    for bot in sorted(bots):
        if bot not in previous:
            page = read_notice_messages(bots_dir, bot, after=None, limit=50, style=style)
            if page is not None:
                updated[bot] = page.cursor
        else:
            cursor = previous[bot]
            updated[bot] = cursor
            latest: Notice | None = None
            while True:
                page = read_notice_messages(bots_dir, bot, after=cursor, limit=50, style=style)
                if page is None:
                    break
                if page.reset:
                    updated[bot] = page.cursor
                    break
                cursor = page.cursor
                for message in page.messages:
                    if message.author in {"bot", "script"}:
                        latest = Notice("message", str(message.message_id), bot, message.text[:300])
                if not page.more:
                    updated[bot] = cursor
                    if latest is not None:
                        notices.append(latest)
                    break
    return updated, notices


def _order_notices(
    previous: dict[str, str], orders: dict[str, str], describe: Callable[[str, str], str]
) -> list[Notice]:
    """Return changed actionable orders while suppressing old unseen IDs."""
    notices: list[Notice] = []
    minimum = min(previous) if previous else None
    for order_id in sorted(orders):
        state = orders[order_id]
        if state not in {"waiting", "finished", "lost"}:
            continue
        previous_state = previous.get(order_id)
        if previous_state == state:
            continue
        if previous_state is None and minimum is not None and order_id <= minimum:
            continue
        notices.append(Notice(f"order_{state}", order_id, "bot-planner", describe(order_id, state)))
    return notices


def collect_notices(
    seen: Seen | None,
    chats: dict[str, list[FinishedChat]],
    orders: dict[str, str],
    describe: Callable[[str, str], str],
) -> tuple[Seen, list[Notice]]:
    """Compute new notices without reading files or changing state."""
    if seen is None:
        return Seen(_update_chats({}, chats), _limit_orders(orders)), []
    notices = _chat_notices(seen.chats, chats) + _order_notices(seen.orders, orders, describe)
    updated_orders = dict(seen.orders)
    updated_orders.update(orders)
    return Seen(_update_chats(seen.chats, chats), _limit_orders(updated_orders), dict(seen.messages)), notices


def _waiting_description(queue: Path, order_id: str) -> str:
    """Build a bounded waiting summary from one validated queue JSON object."""
    try:
        value = json.loads(_read_file(queue / f"{order_id}.json").decode("utf-8"))
        _check_json_nesting(value)
    except (OSError, ValueError, RecursionError):
        return ""
    if not isinstance(value, dict):
        return ""
    plan = value.get("plan")
    groups = value.get("groups")
    if not isinstance(plan, str) or not isinstance(groups, list):
        return ""
    if not all(isinstance(group, str) for group in groups):
        return ""
    return f"{plan}: {', '.join(groups)}"[:200]


def _report_description(queue: Path, order_id: str) -> str:
    """Return the first nonempty report line without leading hashes or spaces."""
    try:
        lines = _read_file(queue / f"{order_id}.report.md").decode("utf-8").splitlines()
    except (OSError, ValueError):
        return ""
    for line in lines:
        if line.strip():
            return line.lstrip("# ")[:200]
    return ""


def describe_order(bots_dir: Path, order_id: str, state: str) -> str:
    """Describe one order state without exposing file or parser errors."""
    if _ORDER_ID.fullmatch(order_id) is None:
        return ""
    queue = bots_dir / "bot-planner" / "queue"
    if state == "waiting":
        return _waiting_description(queue, order_id)
    if state == "finished":
        return _report_description(queue, order_id)
    return ""


def _snapshot(dependencies: NoticeDependencies, device_id: str, seen: Seen | None) -> tuple[Seen, list[Notice]]:
    """Read one consistent notice snapshot in the caller's worker thread."""
    chats = dependencies.service.finished(device_id)
    orders = read_order_states(dependencies.bots_dir) if dependencies.approvals else {}
    describe = partial(describe_order, dependencies.bots_dir)
    previous_messages = seen.messages if seen is not None else {}
    message_cursors, message_notices = read_message_notices(
        dependencies.bots_dir, dependencies.bots, dependencies.style, previous_messages
    )
    updated, notices = collect_notices(seen, chats, orders, describe)
    return Seen(updated.chats, updated.orders, message_cursors), notices + message_notices


def _response(seen: Seen, notices: list[Notice]) -> dict[str, object]:
    """Serialize a cursor and its notices using only public wire fields."""
    return {
        "seen": {"chats": seen.chats, "orders": seen.orders, "messages": seen.messages},
        "notices": [
            {"kind": notice.kind, "id": notice.id, "bot": notice.bot, "text": notice.text} for notice in notices
        ],
    }


def create_router(dependencies: NoticeDependencies) -> APIRouter:
    """Create the signed long-poll endpoint with injected dependencies."""
    router = APIRouter()

    @router.post("/v1/notices")
    async def post_notices(request: Request, payload: NoticeRequest) -> dict[str, object]:
        """Return current notices without blocking the event-loop thread."""
        device_id = request.headers[DEVICE_HEADER]
        seen = None
        if payload.seen is not None:
            seen = Seen(
                chats=dict(payload.seen.chats),
                orders=dict(payload.seen.orders) if dependencies.approvals else {},
                messages=dict(payload.seen.messages),
            )
        if seen is None:
            updated, notices = await run_in_threadpool(_snapshot, dependencies, device_id, seen)
            return _response(updated, notices)

        deadline = dependencies.clock() + payload.wait
        while True:
            updated, notices = await run_in_threadpool(_snapshot, dependencies, device_id, seen)
            if notices:
                break
            seen = Seen(seen.chats, seen.orders, updated.messages)
            now = dependencies.clock()
            if now >= deadline:
                break
            await dependencies.sleep(min(2.0, deadline - now))

        try:
            phone = await run_in_threadpool(load_phone, dependencies.state_dir, device_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        if phone is None:
            raise HTTPException(status_code=401, detail="unauthorized")
        return _response(updated, notices)

    return router
