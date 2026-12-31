"""Asynchronous bot chat jobs with per-pair exclusion and safe results."""

import secrets
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import InitVar, dataclass, field
from functools import partial
from pathlib import Path
from typing import Self

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from .config import DEFAULT_BOTS
from .bot_client import BotError, BotReply
from .audit import AuditWriter
from .conversations import (
    forget_message_job,
    load_conversation,
    load_message_job,
    save_conversation,
    save_message_job,
)
from .delivery import BotFiles, ChatFile
from .jobs import JobFailure, JobManager, _WorkerFailureContext
from .response_summary import ResponseStatsReader, _ERRORS, _has_stats
from .security import DEVICE_HEADER


@dataclass(frozen=True)
class FinishedChat:
    """One finished phone conversation, with no text for a failed answer."""

    job_id: str
    text: str | None


@dataclass
class _ChatServiceState:
    """Mutable busy markers and the five newest starts for each phone-bot pair."""

    busy: set[tuple[str, str]] = field(default_factory=set)
    recent_starts: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    response_stats: ResponseStatsReader | None = None


class ChatRequest(BaseModel):
    """Validate message boundaries, replay protection and conversation state."""

    message: str = Field(default="", max_length=8000)
    new_conversation: bool = False
    message_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    files: list[ChatFile] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def require_message_or_files(self) -> Self:
        """Require text or at least one attached file."""
        if not self.message and not self.files:
            raise ValueError("message or files required")
        return self


def _message_with_attachments(message: str, paths: list[str]) -> str:
    """Append one explicit instruction line for every delivered file."""
    attachments = "\n".join(f"[Attached file: {path}. Open it before answering.]" for path in paths)
    return f"{message}\n\n{attachments}" if message else attachments


@dataclass
class ChatService:
    """Coordinate owned chat workers and their phone-bot busy markers."""

    jobs: JobManager
    ask: Callable[[str, str, str | None], BotReply]
    state_dir: Path
    audit: AuditWriter | None = None
    bots: Collection[str] = tuple(bot.name for bot in DEFAULT_BOTS)
    response_stats: InitVar[ResponseStatsReader | None] = None
    _lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _state: _ChatServiceState = field(init=False, default_factory=_ChatServiceState)

    def __post_init__(self, response_stats: ResponseStatsReader | None) -> None:
        """Store injected dependencies and initialize per-pair busy state."""
        self.bots = frozenset(self.bots)
        self._state.response_stats = response_stats

    def _release(self, pair: tuple[str, str]) -> None:
        """Release one phone-bot marker while holding the service lock."""
        with self._lock:
            self._state.busy.discard(pair)

    def _read_message_job(self, device_id: str, bot: str, message_id: str) -> str | None:
        """Load a saved job ID and map storage failures to a safe response."""
        try:
            return load_message_job(self.state_dir, device_id, bot, message_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc

    def _write_message_job(self, device_id: str, bot: str, message_id: str, job_id: str) -> None:
        """Save a message-job mapping and map storage failures to a safe response."""
        try:
            save_message_job(self.state_dir, device_id, bot, message_id, job_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc

    def _forget_message_job(self, device_id: str, bot: str, message_id: str) -> None:
        """Best-effort mapping cleanup must not replace the original failure."""
        with _WorkerFailureContext():
            forget_message_job(self.state_dir, device_id, bot, message_id)

    def _cleanup_failed_start(self, pair: tuple[str, str], message_saved: bool, message_id: str | None) -> None:
        """Clean up a failed submission and always release its pair."""
        try:
            if message_saved and message_id is not None:
                self._forget_message_job(pair[0], pair[1], message_id)
        finally:
            self._release(pair)

    def _run(self, device_id: str, bot: str, payload: ChatRequest) -> dict[str, object]:
        """Run one conversation and always release its phone-bot marker."""
        pair = (device_id, bot)
        started_at = time.time()
        try:
            try:
                session_id = None if payload.new_conversation else load_conversation(self.state_dir, device_id, bot)
                reply = self.ask(bot, payload.message, session_id)
                save_conversation(self.state_dir, device_id, bot, reply.session_id)
            except BotError as exc:
                failure = JobFailure(exc.code)
            except OSError:
                failure = JobFailure("internal error")
            else:
                result: dict[str, object] = {"text": reply.text}
                if self._state.response_stats is not None:
                    try:
                        self._state.response_stats.collect_now()
                        stats = self._state.response_stats.chat(bot, reply.session_id, started_at)
                    except _ERRORS:
                        stats = None
                    if isinstance(stats, dict) and _has_stats(stats):
                        result["stats"] = stats
                return result
            raise failure
        finally:
            self._release(pair)

    def _deliver_files(self, device_id: str, bot: str, payload: ChatRequest, files: BotFiles | None) -> ChatRequest:
        """Deliver requested files and return the worker payload with attachment lines."""
        if not payload.files:
            return payload
        if files is None:
            raise ValueError("file delivery unavailable")
        paths = files.deliver(device_id, bot, payload.files)
        message = _message_with_attachments(payload.message, paths)
        return payload.model_copy(update={"message": message})

    def start(self, device_id: str, bot: str, payload: ChatRequest, files: BotFiles | None = None) -> str:
        """Validate a chat request, deliver files and submit one owned worker."""
        if bot not in self.bots:
            raise HTTPException(status_code=404, detail="unknown bot")
        pair = (device_id, bot)
        message_id = payload.message_id
        with self._lock:
            if message_id is not None:
                saved_job_id = self._read_message_job(device_id, bot, message_id)
                if saved_job_id is not None:
                    return saved_job_id
            if pair in self._state.busy:
                raise HTTPException(status_code=409, detail="bot is busy")
            self._state.busy.add(pair)
        submitted = False
        message_saved = False
        try:
            if self.audit is not None:
                self.audit(device_id, "chat", bot, "requested")
            worker_payload = self._deliver_files(device_id, bot, payload, files)
            worker = partial(self._run, device_id, bot, worker_payload)
            owner = f"{device_id}/{bot}"
            if message_id is None:
                job_id = self.jobs.submit(owner, worker)
            else:
                job_id = secrets.token_hex(16)
                self._write_message_job(device_id, bot, message_id, job_id)
                message_saved = True
                job_id = self.jobs.submit(owner, worker, job_id)
            submitted = True
            with self._lock:
                starts = self._state.recent_starts.setdefault(pair, [])
                starts.append(job_id)
                if len(starts) > 5:
                    starts.pop(0)
            return job_id
        finally:
            if not submitted:
                self._cleanup_failed_start(pair, message_saved, message_id)

    def result(self, device_id: str, bot: str, job_id: str) -> dict[str, object] | None:
        """Return only the public status and safe fields owned by this pair."""
        job = self.jobs.get(f"{device_id}/{bot}", job_id)
        if job is None:
            return None
        if job.status in ("waiting", "running"):
            return {"status": "waiting"}
        if job.status == "done":
            text = job.result.get("text") if job.result is not None else None
            result: dict[str, object] = {"status": "done", "text": text}
            stats = job.result.get("stats") if job.result is not None else None
            if _has_stats(stats):
                result["stats"] = stats
            return result
        detail = job.detail if job.detail is not None else "internal error"
        return {"status": "failed", "detail": detail}

    def finished(self, device_id: str) -> dict[str, list[FinishedChat]]:
        """Return this phone's finished conversations from its five newest starts per bot."""
        with self._lock:
            snapshots = {
                (device, bot): list(job_ids)
                for (device, bot), job_ids in self._state.recent_starts.items()
                if device == device_id
            }
        result: dict[str, list[FinishedChat]] = {}
        for bot in sorted(self.bots):
            job_ids = snapshots.get((device_id, bot))
            if job_ids is None:
                continue
            conversations: list[FinishedChat] = []
            for job_id in job_ids:
                job = self.jobs.get(f"{device_id}/{bot}", job_id)
                if job is None:
                    continue
                if job.status == "done":
                    text = job.result.get("text") if job.result is not None else None
                    conversations.append(FinishedChat(job_id, text if isinstance(text, str) else None))
                elif job.status == "failed":
                    conversations.append(FinishedChat(job_id, None))
            if conversations:
                result[bot] = conversations
        return result


def create_router(service: ChatService, files: BotFiles) -> APIRouter:
    """Create chat endpoints with service and file-delivery dependencies."""
    router = APIRouter()

    @router.post("/v1/chat/{bot}", status_code=202)
    def post_chat(bot: str, payload: ChatRequest, request: Request) -> dict[str, str]:
        """Start one chat job or map a pre-response I/O error to a safe 500."""
        try:
            job_id = service.start(request.headers[DEVICE_HEADER], bot, payload, files)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="unknown file") from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        return {"job_id": job_id}

    @router.get("/v1/chat/{bot}/{job_id}")
    def get_chat(bot: str, job_id: str, request: Request) -> dict[str, object]:
        """Return one owned result or the generic not-found response."""
        result = service.result(request.headers[DEVICE_HEADER], bot, job_id)
        if result is None:
            raise HTTPException(status_code=404, detail="not found")
        return result

    return router
