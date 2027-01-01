"""Resolve and execute safe switches between locally detected models."""

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from http.client import HTTPException
from typing import Any, cast

from .bot_client import BotError, _check_response_status, _close_http_error, _close_response, _get_opener, _read_body
from .bot_model import used_detected_model
from .bot_settings import prepare_bot_settings, render_bot_settings, save_bot_settings
from .bots import BotRegistry
from .config import ModelConfig, Settings
from .jobs import JobFailure
from .model_discovery import DetectedModel, discover_models
from .status import CommandRunner, group_running, service_states


@dataclass(frozen=True)
class SwitchPlan:
    """Describe either a configured script or one detected model target."""

    command: tuple[str, ...] | None
    target: DetectedModel | None
    previous: DetectedModel | None


@dataclass
class ModelSwitchService:
    """Resolve model identifiers and coordinate model-server operations."""

    settings: Settings
    registry: BotRegistry
    runner: CommandRunner
    opener: Callable[..., object] | None = None
    clock: Callable[[], float] | None = None
    sleep: Callable[[float], None] | None = None

    def __post_init__(self) -> None:
        """Build the safe transport and deterministic time functions."""
        self.opener = _get_opener(self.opener)
        self.clock = time.monotonic if self.clock is None else self.clock
        self.sleep = time.sleep if self.sleep is None else self.sleep

    def _scan(self) -> tuple[DetectedModel, ...]:
        return discover_models(self.settings.model_url, self.settings.port, self.opener)

    def _post(self, url: str, payload: Mapping[str, object], timeout: float, detail: str) -> bytes:
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            response = cast(Any, self.opener(request, timeout=timeout))
            try:
                _check_response_status(response)
                return _read_body(response)
            finally:
                with suppress(OSError, HTTPException):
                    _close_response(response)
        except urllib.error.HTTPError as exc:
            with suppress(OSError, HTTPException):
                _close_http_error(exc)
        except (OSError, HTTPException, ValueError, TypeError, AttributeError, BotError, RecursionError, RuntimeError):
            pass
        raise JobFailure(detail) from None

    def _scan_for(self, detail: str) -> tuple[DetectedModel, ...]:
        try:
            return self._scan()
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError, BotError, HTTPException):
            raise JobFailure(detail) from None

    def _wait(self, model: DetectedModel, loaded: bool | None, timeout: float, detail: str) -> DetectedModel:
        started = self.clock()
        while True:
            current = next((item for item in self._scan_for(detail) if item.id == model.id), None)
            known = current is not None and (current.loaded is not None if loaded is None else current.loaded is loaded)
            if known or (current is None and loaded is False):
                return current if current is not None else replace(model, loaded=False)
            if self.clock() - started >= timeout:
                raise JobFailure(detail)
            self.sleep(1.0)

    def _check_bots(self) -> None:
        try:
            statuses = self.registry.statuses()
            grouped = group_running(self.runner, self.settings.bots_dir) if self.settings.approvals else None
        except (OSError, RuntimeError, ValueError):
            raise JobFailure("bots busy") from None
        busy = any(
            status.state == "unresponsive" or (status.state == "running" and (status.tasks or 0) > 0)
            for status in statuses
        )
        if grouped is True:
            raise JobFailure("order running")
        if busy:
            raise JobFailure("bots busy")

    def _prepare(self, target: DetectedModel) -> tuple:
        try:
            items = prepare_bot_settings(self.settings.bots_dir, self.settings.bots)
        except (ValueError, OSError, RuntimeError):
            raise JobFailure("bot settings not supported") from None
        if target.context_length is not None and target.context_length < 64000:
            raise JobFailure("context too small")
        return items

    def resolve(self, mode: str, models: tuple[ModelConfig, ...]) -> SwitchPlan:
        """Resolve a detected id or a configured script from a fresh scan."""
        detected = self._scan()
        previous = used_detected_model(self.settings.bots_dir, self.settings.bots, detected)
        target = next((model for model in detected if model.id == mode), None)
        if target is not None:
            return SwitchPlan(command=None, target=target, previous=previous)
        config = next((model for model in models if model.id == mode), None)
        if config is None:
            raise ValueError("invalid mode")
        if config.model and service_states(self.runner, models).get(config.service) == "active":
            name = config.model
            target = next((m for m in detected if m.program in ("Basalt", "llama-server") and m.name == name), None)
            if target is not None:
                return SwitchPlan(command=None, target=target, previous=previous)
        return SwitchPlan(command=config.command, target=None, previous=previous)

    def _change(self, model: DetectedModel, loading: bool) -> None:
        if model.program not in ("Basalt", "Ollama"):
            return
        ollama = model.program == "Ollama"
        path = "/api/generate" if ollama else "/v1/" + ("load" if loading else "unload")
        extra = {"stream": False} if loading else {"keep_alive": 0}
        payload = {"model": model.name, **extra} if ollama else {"model": model.name}
        detail = "load failed" if loading else "unload failed"
        self._post(model.url + path, payload, 600.0 if loading else 60.0, detail)

    def _load(self, model: DetectedModel) -> DetectedModel:
        self._change(model, True)
        return self._wait(model, True, 600.0, "load failed")

    def _unload_previous(self, previous: DetectedModel) -> None:
        if previous.program not in ("Basalt", "Ollama"):
            return
        self._change(previous, False)
        self._wait(previous, False, 60.0, "unload failed")

    def _resolve_fresh_state(self, fresh: DetectedModel | None) -> DetectedModel | None:
        if fresh is not None and fresh.loaded is None:
            return self._wait(fresh, None, 600.0, "load failed")
        return fresh

    def _test(self, target: DetectedModel) -> None:
        payload = {"model": target.name, "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 400}
        body = self._post(target.url + "/v1/chat/completions", payload, 120.0, "test failed")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            raise JobFailure("test failed") from None
        if not isinstance(data, dict) or not isinstance(data.get("choices"), list) or not data["choices"]:
            raise JobFailure("test failed")

    def _recover(self, target: DetectedModel, previous: DetectedModel | None, loaded_by_switch: bool) -> str:
        restored = True
        if loaded_by_switch and target.program in ("Basalt", "Ollama"):
            try:
                self._unload_previous(target)
            except JobFailure:
                restored = False
        if previous is not None and previous.program in ("Basalt", "Ollama"):
            try:
                self._load(previous)
            except JobFailure:
                restored = False
        return "previous model restored" if restored else "previous model not restored"

    def run(self, plan: SwitchPlan) -> None:
        """Execute one resolved plan with safe failure and recovery semantics."""
        if plan.command is not None:
            previous = plan.previous
            with suppress(JobFailure):
                if previous is not None and previous.program == "Ollama":
                    self._unload_previous(previous)
            return
        target = plan.target
        if target is None:
            raise ValueError("invalid mode")
        self._check_bots()
        items = self._prepare(target)
        moved, loaded_by_switch = False, False
        previous, current, recovery_previous = plan.previous, target, None
        try:
            if (
                previous is not None
                and previous.loaded is True
                and previous.id != target.id
                and previous.program in ("Basalt", "Ollama")
            ):
                moved = True
                recovery_previous = previous
                self._unload_previous(previous)
            current = self._wait(target, None, 60.0, "load failed") if target.loaded is None else target
            if current.loaded is False:
                moved = True
                loaded_by_switch = True
                current = self._load(current)
            detected = self._scan_for("context too small")
            fresh = self._resolve_fresh_state(next((item for item in detected if item.id == target.id), None))
            if fresh is not None and fresh.loaded is False:
                moved = True
                loaded_by_switch = True
                current = fresh = self._load(fresh)
            if fresh is None or fresh.context_length is None or fresh.context_length < 64000:
                raise JobFailure("context too small")
            if fresh.loaded is not True:
                raise JobFailure("load failed")
            self._test(fresh)
            self._check_bots()
            try:
                rendered = render_bot_settings(items, target.name, target.url + "/v1", fresh.context_length)
            except (ValueError, OSError, RuntimeError):
                raise JobFailure("bot settings not supported") from None
            try:
                save_bot_settings(rendered, self.settings.state_dir)
            except (OSError, RuntimeError):
                raise JobFailure("bot settings not saved") from None
        except JobFailure as exc:
            reason = self._recover(current, recovery_previous, loaded_by_switch) if moved else None
            raise JobFailure(exc.detail, reason) from None
