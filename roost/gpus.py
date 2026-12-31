"""Read NVIDIA and AMD cards with bounded commands and safe fallback values."""

import csv
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .amd import read_amd_cards
from .drm import card_dirs, empty_card
from .status import CommandRunner


@dataclass(frozen=True)
class GpuReadings:
    """The legacy first NVIDIA card and every NVIDIA and AMD card."""

    first_nvidia: dict[str, object] | None
    cards: list[dict[str, object]]


def _gpu_number(value: str) -> float | None:
    """Parse one finite GPU number, mapping N/A and invalid values to None."""
    if value in {"", "[N/A]", "N/A", "[Not Supported]"}:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_card(fields: list[str]) -> dict[str, object] | None:
    """Parse one seven-field CSV row, or return None for a malformed row."""
    if len(fields) != 7:
        return None
    name = fields[0] if fields[0] not in {"", "[N/A]", "N/A", "[Not Supported]"} else None
    return {
        "name": name,
        "percent": _gpu_number(fields[1]),
        "memory_used_mb": _gpu_number(fields[2]),
        "memory_total_mb": _gpu_number(fields[3]),
        "watts": _gpu_number(fields[4]),
        "limit_watts": _gpu_number(fields[5]),
        "temperature_c": _gpu_number(fields[6]),
    }


def _read_rows(runner: CommandRunner) -> list[list[str]] | None:
    """Run nvidia-smi once and return stripped CSV rows or a failure marker."""
    try:
        result = runner(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,power.draw,power.limit,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        return [[field.strip() for field in row] for row in csv.reader(result.stdout.splitlines())]
    except csv.Error:
        return None


def read_gpu(runner: CommandRunner) -> dict[str, object] | None:
    """Read the first GPU with a bounded nvidia-smi command and safe null fields."""
    rows = _read_rows(runner)
    if not rows:
        return None
    return _parse_card(rows[0])


def read_gpus(runner: CommandRunner, drm_dir: Path) -> GpuReadings:
    """Read NVIDIA and AMD cards independently, with AMD cards appended last."""
    rows = _read_rows(runner)
    if rows is None:
        first_nvidia = None
        nvidia_cards = [empty_card() for _ in card_dirs(drm_dir, "0x10de")]
    else:
        parsed = [_parse_card(row) for row in rows]
        first_nvidia = parsed[0] if parsed else None
        nvidia_cards = [card if card is not None else empty_card() for card in parsed]
    try:
        amd_cards = read_amd_cards(drm_dir)
    except (OSError, ValueError):
        amd_cards = []
    return GpuReadings(first_nvidia=first_nvidia, cards=nvidia_cards + amd_cards)
