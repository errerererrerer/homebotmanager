"""Collect safe model-service, bot-mode and dispatcher status values."""

import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query

from .bots import BotRegistry, BotStatus
from .config import ModelConfig, Settings
from .bot_model import used_detected_model
from .model_discovery import DetectedModel, discover_models
from .plan_progress import PlanProgressReader

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


def _service_state(result: subprocess.CompletedProcess[str]) -> str:
    """Map one systemctl result to a public service state."""
    output = result.stdout.strip()
    if result.returncode == 0 and output == "active":
        return "active"
    if result.returncode in (1, 3) or output == "inactive":
        return "inactive"
    return "unknown"


def _query_service(runner: CommandRunner, name: str, timeout: float) -> str:
    """Query one user service and convert its timeout to unknown."""
    try:
        result = runner(
            ["systemctl", "--user", "is-active", name],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "unknown"
    return _service_state(result)


def service_states(
    runner: CommandRunner,
    models: tuple[ModelConfig, ...],
    timeout: float = 5.0,
) -> dict[str, str]:
    """Return service states, querying each configured service only once."""
    names = tuple(dict.fromkeys(model.service for model in models))
    return {name: _query_service(runner, name, timeout) for name in names}


def current_mode(
    services: dict[str, str],
    bots: list[BotStatus],
    models: tuple[ModelConfig, ...],
) -> str:
    """Select the first model whose service and bot requirements are ready."""
    states = {bot.name: bot.state for bot in bots}
    for model in models:
        running = all(states.get(name) == "running" for name in model.running_bots)
        stopped = all(states.get(name) == "stopped" for name in model.stopped_bots)
        if services.get(model.service) == "active" and running and stopped:
            return model.id
    return "mixed"


def _detected_entry(model: DetectedModel) -> dict[str, object]:
    """Serialize one detected model without its private address or context."""
    label = PurePosixPath(model.name).name if model.name.startswith("/") else model.name
    state = {True: "active", False: "inactive"}.get(model.loaded, "unknown")
    return {"id": model.id, "label": label, "state": state, "program": model.program, "loaded": model.loaded}


def _matching_detected(config: ModelConfig, detected: tuple[DetectedModel, ...]) -> DetectedModel | None:
    """Find the first Basalt or llama-server entry named by a configured model."""
    if not config.model:
        return None
    return next(
        (model for model in detected if model.program in ("Basalt", "llama-server") and model.name == config.model),
        None,
    )


def _model_entries(
    model_configs: tuple[ModelConfig, ...],
    services: dict[str, str],
    detected: tuple[DetectedModel, ...],
) -> tuple[list[dict[str, object]], tuple[DetectedModel, ...]]:
    """Combine configured and detected entries and return unlinked candidates."""
    entries: list[dict[str, object]] = []
    linked_ids: set[str] = set()
    for config in model_configs:
        match = _matching_detected(config, detected)
        entry: dict[str, object] = {
            "id": config.id,
            "label": config.label,
            "state": services.get(config.service, "unknown"),
            "program": None,
            "loaded": None,
        }
        if match is not None:
            entry.update(program=match.program, loaded=match.loaded)
            linked_ids.add(match.id)
        entries.append(entry)
    remaining = tuple(model for model in detected if model.id not in linked_ids)
    entries.extend(_detected_entry(model) for model in remaining)
    return entries, remaining


def _mode_with_detected(
    settings: Settings,
    bots: list[BotStatus],
    services: dict[str, str],
    remaining: tuple[DetectedModel, ...],
) -> str:
    """Use a confirmed unlinked detected model without changing legacy mode rules."""
    mode = current_mode(services, bots, models=settings.models)
    if not remaining:
        return mode
    used = used_detected_model(settings.bots_dir, settings.bots, remaining)
    return used.id if used is not None else mode


def queue_held(bots_dir: Path) -> bool:
    """Return whether the planner dispatch queue hold marker exists."""
    return (bots_dir / "planner-dispatch.hold").exists()


def _ere_literal(text: str) -> str:
    """Escape POSIX ERE metacharacters without escaping literal spaces."""
    special = ".^$*+?()[]{}|\\"
    return "".join(f"\\{char}" if char in special else char for char in text)


def _group_pattern(bots_dir: Path) -> str:
    """Build one ERE for the configured workflow script and its resolved alias."""
    workflow = bots_dir / "workflow"
    scripts = tuple(dict.fromkeys((workflow / "run-group.sh", workflow.resolve() / "run-group.sh")))
    alternatives = "|".join(_ere_literal(str(script)) for script in scripts)
    return rf"^(bash|/bin/bash|/usr/bin/bash) ({alternatives})( |$)"


def group_running(runner: CommandRunner, bots_dir: Path, timeout: float = 5.0) -> bool | None:
    """Return the dispatcher state, or None when pgrep cannot determine it."""
    try:
        result = runner(
            ["pgrep", "-f", _group_pattern(bots_dir)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


def create_router(
    settings: Settings,
    registry: BotRegistry,
    runner: CommandRunner,
    clock: Callable[[], float] | None = None,
    opener: Callable[..., object] | None = None,
) -> APIRouter:
    """Create the signed-by-middleware status router with injected dependencies."""
    router = APIRouter()
    model_configs = settings.models
    bot_labels = {bot.name: bot.label for bot in settings.bots}
    progress_reader = (
        PlanProgressReader(settings.bots_dir, clock=clock)
        if clock is not None
        else PlanProgressReader(settings.bots_dir)
    )

    @router.get("/v1/status/history")
    def get_status_history(
        before: str | None = Query(default=None, pattern=r"\d{8}-\d{6}"),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> dict[str, object]:
        """Return a page of finished orders without reading the current status."""
        if not settings.approvals:
            return {"orders": [], "next_before": None, "more": False}
        try:
            return progress_reader.history(before=before, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid request") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc

    @router.get("/v1/status")
    def get_status() -> dict[str, object]:
        """Return the complete safe server status or a generic I/O error."""
        try:
            request_time = int(time.time() if clock is None else clock())
            services = service_states(runner, models=model_configs)
            with ThreadPoolExecutor(max_workers=2) as executor:
                bots_future = executor.submit(registry.statuses)
                detected_future = executor.submit(discover_models, settings.model_url, settings.port, opener)
                bots = bots_future.result()
                detected = ()
                with suppress(Exception):
                    detected = detected_future.result()
            group_state = group_running(runner, settings.bots_dir) if settings.approvals else None
            plan_progress = progress_reader.read(group_state, request_time=request_time) if settings.approvals else None
            entries, remaining = _model_entries(model_configs, services, detected)
            return {
                "request_time": request_time,
                "mode": _mode_with_detected(settings, bots, services, remaining),
                "services": services,
                "models": entries,
                "bots": [
                    {
                        "name": bot.name,
                        "state": bot.state,
                        "tasks": bot.tasks,
                        "label": bot_labels.get(bot.name, bot.name),
                    }
                    for bot in bots
                ],
                "queue_held": queue_held(settings.bots_dir) if settings.approvals else False,
                "group_running": group_state,
                "plan_progress": plan_progress,
                "approvals": settings.approvals,
                "photos": settings.photos,
            }
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc

    return router
