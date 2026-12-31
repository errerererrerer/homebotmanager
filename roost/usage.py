"""Aggregate token and hardware usage for the signed usage endpoint."""

import math
import sqlite3
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from fastapi import APIRouter

from .config import DEFAULT_BOTS
from .hardware import read_cpu, read_cpu_temperature, read_memory
from .gpus import GpuReadings, read_gpus
from .model_speed import read_model_speed
from .plug import read_plug
from .response_summary import ResponseSummary
from .status import CommandRunner
from .token_history import TokenHistory
from .tokens import TokenUsage, all_tokens, day_start

_RESPONSE_STATS_ERRORS = (OSError, sqlite3.Error, ArithmeticError, LookupError, ValueError, TypeError, RuntimeError)


@dataclass(frozen=True)
class _UsageDependenciesBase:
    """Injected directories, command runner, clock and sleep function."""

    bots_dir: Path
    proc_dir: Path
    powercap_dir: Path
    runner: CommandRunner
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    plug_file: Path | None = None


@dataclass(frozen=True)
class UsageDependencies(_UsageDependenciesBase):
    """Usage dependencies with the configured bot names."""

    bots: tuple[str, ...] = tuple(bot.name for bot in DEFAULT_BOTS)
    model_url: str = ""
    token_history: TokenHistory | None = None
    response_stats: ResponseSummary | None = None


def _token_row(bot: str, usage: TokenUsage | None) -> dict[str, object]:
    """Map one bot total to the public usage shape."""
    values = (usage.input_tokens, usage.output_tokens, usage.cached_tokens) if usage is not None else (None, None, None)
    return {"bot": bot, "input": values[0], "output": values[1], "cached": values[2]}


def _token_table(bots_dir: Path, since: float, bots: tuple[str, ...]) -> list[dict[str, object]]:
    """Read one token window, using null rows when the registry cannot be read."""
    try:
        usages = all_tokens(bots_dir, since, bots)
    except (OSError, ValueError, sqlite3.Error):
        usages = None
    if usages is None:
        usages = [None] * len(bots)
    return [_token_row(bot, usage) for bot, usage in zip(bots, usages, strict=True)]


def _all_time_table(
    token_history: TokenHistory | None,
    bots_dir: Path,
    bots: tuple[str, ...],
) -> tuple[list[dict[str, object]] | None, int | None]:
    """Read cumulative totals or return safe null rows when history fails."""
    if token_history is None:
        return None, None
    try:
        history = token_history.read(bots_dir, bots)
        rows = [_token_row(bot, usage) for bot, usage in zip(bots, history.usages, strict=True)]
    except (OSError, ValueError, sqlite3.Error):
        return [_token_row(bot, None) for bot in bots], None
    return rows, history.since


def _safe_read(reader: Callable[[], object]) -> object:
    """Isolate expected read failures without returning their details."""
    try:
        return reader()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _read_response_stats(reader: ResponseSummary | None) -> dict[str, object] | None:
    """Return optional response statistics without exposing store failures."""
    if reader is None:
        return None
    try:
        return reader.read()
    except _RESPONSE_STATS_ERRORS:
        return None


def _read_uptime(proc_dir: Path) -> int | None:
    """Read valid non-negative uptime seconds, truncating fractional seconds."""
    try:
        fields = (proc_dir / "uptime").read_text(encoding="utf-8").split()
        if not fields:
            return None
        seconds = float(fields[0])
    except (OSError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return int(seconds)


def collect_usage(dependencies: UsageDependencies) -> dict[str, object]:
    """Collect all token windows and current hardware usage."""
    now = dependencies.clock()
    all_time, all_time_since = _all_time_table(dependencies.token_history, dependencies.bots_dir, dependencies.bots)
    gpu_readings = _safe_read(partial(read_gpus, dependencies.runner, dependencies.powercap_dir.parent / "drm"))
    if isinstance(gpu_readings, GpuReadings):
        first_nvidia = gpu_readings.first_nvidia
        gpus = gpu_readings.cards
    else:
        first_nvidia = None
        gpus = None
    return {
        "tokens": {
            "today": _token_table(dependencies.bots_dir, day_start(now), dependencies.bots),
            "week": _token_table(dependencies.bots_dir, day_start(now, days_back=6), dependencies.bots),
            "month": _token_table(dependencies.bots_dir, day_start(now, days_back=29), dependencies.bots),
            "all_time": all_time,
            "all_time_since": all_time_since,
        },
        "cpu": _safe_read(
            partial(
                read_cpu,
                dependencies.proc_dir,
                dependencies.powercap_dir,
                dependencies.sleep,
                dependencies.clock,
            )
        ),
        "memory": _safe_read(partial(read_memory, dependencies.proc_dir)),
        "gpu": first_nvidia,
        "gpus": gpus,
        "plug": (
            read_plug(dependencies.plug_file, dependencies.clock()) if dependencies.plug_file is not None else None
        ),
        "cpu_temperature_c": _safe_read(partial(read_cpu_temperature, dependencies.powercap_dir.parent / "hwmon")),
        "model_speed": read_model_speed(dependencies.model_url, dependencies.sleep, time.monotonic),
        "uptime_seconds": _read_uptime(dependencies.proc_dir),
        "response_stats": _read_response_stats(dependencies.response_stats),
    }


def create_router(dependencies: UsageDependencies) -> APIRouter:
    """Create the usage router; global middleware enforces device signatures."""
    router = APIRouter()

    @router.get("/v1/usage")
    def get_usage() -> dict[str, object]:
        """Return safe usage values without exposing local paths."""
        return collect_usage(dependencies)

    return router
