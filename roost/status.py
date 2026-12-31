"""Collect safe model-service, bot-mode and dispatcher status values."""

import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from .bots import BotRegistry, BotStatus
from .config import ModelConfig, Settings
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


def queue_held(bots_dir: Path) -> bool:
    """Return whether the planner dispatch queue hold marker exists."""
    return (bots_dir / "planner-dispatch.hold").exists()


def group_running(runner: CommandRunner, timeout: float = 5.0) -> bool | None:
    """Return the dispatcher state, or None when pgrep cannot determine it."""
    try:
        result = runner(
            ["pgrep", "-f", r"^(/usr)?(/bin/)?bash [^ ]*run-group[^ ]*\.sh"],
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
    settings: Settings, registry: BotRegistry, runner: CommandRunner, clock: Callable[[], float] | None = None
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
            bots = registry.statuses()
            group_state = group_running(runner) if settings.approvals else None
            plan_progress = progress_reader.read(group_state, request_time=request_time) if settings.approvals else None
            return {
                "request_time": request_time,
                "mode": current_mode(services, bots, models=model_configs),
                "services": services,
                "models": [
                    {"id": model.id, "label": model.label, "state": services.get(model.service, "unknown")}
                    for model in model_configs
                ],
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
