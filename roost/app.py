"""Minimal FastAPI application and uvicorn startup for roost."""

import logging
import secrets
import subprocess
import time
from collections import deque
from collections.abc import Callable
from functools import partial
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import store
from .approvals import ApprovalReader, create_router as create_approvals_router
from .audit import write_audit
from .bot_client import ask_bot
from .bots import BotRegistry
from .chat import ChatService, create_router as create_chat_router
from .commits import create_router as create_commits_router
from .config import Settings
from .decisions import create_decision_router
from .delivery import BotFiles
from .files import PhoneFiles, create_router as create_files_router
from .limits import BodyLimitMiddleware, RequestLimiter
from .jobs import JobManager
from .mode import ModeSwitcher, create_router as create_mode_router
from .model_switch import ModelSwitchService
from .messages import NoteStyle, create_router as create_messages_router
from .notices import NoticeDependencies, create_router as create_notices_router
from .pairing import register_phone
from .relay import TelegramRelay, conversation_note, relayed_ask
from .response_collector import ResponseCollector
from .response_summary import ResponseStatsReader, ResponseSummary
from .security import DEVICE_HEADER, AuthenticationError, verify_request
from .status import create_router as create_status_router
from .store import Phone
from .telegram import TelegramSender
from .token_history import TokenHistory
from .usage import UsageDependencies, create_router as create_usage_router

LOGGER = logging.getLogger(__name__)


class PairRequest(BaseModel):
    """Public fields accepted by the phone pairing endpoint."""

    code: str
    name: str = Field(min_length=1, max_length=40)
    device_key: str
    approval_key: str


async def _invalid_request(_request: Request, _exc: Exception) -> JSONResponse:
    """Return a static validation response without echoing submitted values."""
    return JSONResponse(status_code=422, content={"detail": "invalid request"})


def _is_pair_request(scope: Scope) -> bool:
    """Return whether a request is the sole signature-exempt pairing route."""
    return scope["method"] == "POST" and scope["path"] == "/v1/pair"


class AuthenticationMiddleware:
    """Authenticate HTTP requests after the outer body-limit middleware."""

    def __init__(self, app: ASGIApp, settings: Settings, request_limit: int = 600) -> None:
        """Store settings and create one limiter for this application lifetime."""
        self._app = app
        self.settings = settings
        self._limiter = RequestLimiter(limit=request_limit)
        self._warned: set[str] = set()

    @property
    def app(self) -> ASGIApp:
        """Return the downstream ASGI application."""
        return self._app

    def _check_rate_limit(self, device_id: str) -> int | None:
        """Return a retry delay and log only the first denial in each series."""
        retry_after = self._limiter.check(device_id)
        if retry_after is None:
            self._warned.discard(device_id)
            return None
        if device_id not in self._warned:
            LOGGER.warning("Request rate limit exceeded")
            self._warned.add(device_id)
        return retry_after

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Verify signatures and replay the already-limited request body."""
        if scope["type"] != "http" or _is_pair_request(scope):
            await self.app(scope, receive, send)
            return

        messages: list[Message] = []
        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            messages.append(message)
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break

        request = Request(scope, receive=receive)
        request.state.body = b"".join(chunks)
        try:
            verify_request(request, self.settings)
        except AuthenticationError as exc:
            LOGGER.warning("Request rejected: %s", exc)
            response = JSONResponse({"detail": "unauthorized"}, status_code=401)
            await response(scope, receive, send)
            return
        except OSError:
            LOGGER.warning("State I/O error while handling request")
            response = JSONResponse({"detail": "internal error"}, status_code=500)
            await response(scope, receive, send)
            return

        device_id = request.headers.get(DEVICE_HEADER)
        if device_id is not None:
            retry_after = self._check_rate_limit(device_id)
            if retry_after is not None:
                response = JSONResponse(
                    {"detail": "too many requests"},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
                await response(scope, receive, send)
                return

        pending = deque(messages)

        async def receive_body() -> Message:
            """Replay the limited messages before delegating to the original receive."""
            if pending:
                return pending.popleft()
            return await receive()

        await self.app(scope, receive_body, send)


def create_app(
    settings: Settings,
    request_limit: int = 600,
    opener: Callable[..., object] | None = None,
) -> FastAPI:
    """Create an application with documentation endpoints disabled."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.store = store
    app.state.files = PhoneFiles(settings.state_dir)
    bot_files = BotFiles(app.state.files, settings.bots_dir, settings.bot_home)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    registry = BotRegistry(settings.bots_dir, bots=settings.bots)
    bot_names = tuple(bot.name for bot in settings.bots)
    app.state.response_collector = ResponseCollector(settings)
    response_stats = ResponseStatsReader(
        settings.bots_dir,
        app.state.response_collector.store,
        app.state.response_collector.collect_now,
    )
    app.include_router(create_status_router(settings, registry, subprocess.run, opener=opener))
    app.include_router(create_files_router(app.state.files))
    app.include_router(create_commits_router(settings.repos))
    usage = UsageDependencies(
        settings.bots_dir,
        Path("/proc"),
        Path("/sys/class/powercap"),
        subprocess.run,
        plug_file=settings.state_dir / "plug.json",
        bots=bot_names,
        model_url=settings.model_url,
        token_history=TokenHistory(settings.state_dir),
        response_stats=ResponseSummary(app.state.response_collector.store, bot_names),
    )
    app.include_router(create_usage_router(usage))
    jobs = JobManager()
    audit = partial(write_audit, settings.state_dir)
    app.include_router(
        create_mode_router(
            ModeSwitcher(
                jobs,
                settings.state_dir,
                subprocess.run,
                audit,
                switch_service=ModelSwitchService(settings, registry, subprocess.run, opener=opener),
            ),
            models=settings.models,
        )
    )
    relay = TelegramRelay(
        settings.state_dir,
        TelegramSender(settings.bots_dir, bots=bot_names).send,
        conversation_note(settings.bots_dir, subprocess.run),
    )
    app.state.relay = relay
    chat_service = ChatService(
        jobs,
        relayed_ask(partial(ask_bot, registry), relay.add),
        settings.state_dir,
        audit,
        bots=bot_names,
        response_stats=response_stats,
    )
    app.include_router(create_chat_router(chat_service, bot_files))
    app.include_router(
        create_notices_router(
            NoticeDependencies(
                service=chat_service,
                bots_dir=settings.bots_dir,
                state_dir=settings.state_dir,
                approvals=settings.approvals,
                bots=bot_names,
                style=NoteStyle(settings.note_prefix, settings.note_aside),
            )
        )
    )
    app.include_router(
        create_messages_router(
            settings.bots_dir,
            NoteStyle(settings.note_prefix, settings.note_aside),
            bots=bot_names,
            response_stats=response_stats,
            repos=settings.repos,
        )
    )
    approval_reader = ApprovalReader(settings.bots_dir)
    if settings.approvals:
        app.include_router(create_approvals_router(approval_reader))
        app.include_router(create_decision_router(approval_reader, settings.state_dir, audit))

    @app.post("/v1/pair")
    def pair(payload: PairRequest) -> dict[str, str]:
        """Pair a phone with a valid one-time code and public keys."""
        phone = Phone(
            device_id=secrets.token_hex(16),
            device_key=payload.device_key,
            approval_key=payload.approval_key,
            name=payload.name,
        )
        try:
            paired = register_phone(settings.state_dir, payload.code, phone, int(time.time()))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid request") from exc
        if not paired:
            raise HTTPException(status_code=403, detail="forbidden")
        try:
            audit(phone.device_id, "pair", phone.device_id, "paired")
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        return {"device_id": phone.device_id}

    app.add_middleware(AuthenticationMiddleware, settings=settings, request_limit=request_limit)
    app.add_middleware(BodyLimitMiddleware)
    return app


def serve(settings: Settings) -> None:
    """Start the relay, response collector and uvicorn with validated settings."""
    app = create_app(settings)
    app.state.relay.start()
    app.state.files.clean(time.time())
    collector = app.state.response_collector
    collector.start()
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, timeout_graceful_shutdown=5)
    finally:
        collector.stop()
