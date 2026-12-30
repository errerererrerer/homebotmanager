"""Read CPU, memory and GPU usage without exposing local error details."""

import csv
import math
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .status import CommandRunner

_EnergySample = tuple[int, int | None]


@dataclass(frozen=True)
class _CpuSample:
    """Counter totals for the aggregate CPU row and individual cores."""

    total: int | None
    idle: int
    cores: dict[int, tuple[int, int]]


def _cpu_row(parts: list[str]) -> tuple[int, int] | None:
    """Parse one stat row into its total and idle plus iowait counters."""
    if len(parts) < 5:
        return None
    try:
        values = [int(value) for value in parts[1:]]
    except ValueError:
        return None
    iowait = values[4] if len(values) > 4 else 0
    return sum(values), values[3] + iowait


def _read_cpu_sample(path: Path) -> _CpuSample | None:
    """Read one stat snapshot, returning None when it cannot be decoded."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    total: int | None = None
    idle = 0
    cores: dict[int, tuple[int, int]] = {}
    for parts in (line.split() for line in lines):
        row = _cpu_row(parts)
        if row is None:
            continue
        name = parts[0]
        if name == "cpu":
            total, idle = row
        elif name.startswith("cpu") and name[3:].isascii() and name[3:].isdigit():
            cores[int(name[3:])] = row
    return _CpuSample(total=total, idle=idle, cores=cores)


def _counters_percent(first: tuple[int, int], second: tuple[int, int]) -> int:
    """Calculate whole-percent busy time between two counter snapshots."""
    total_delta = second[0] - first[0]
    idle_delta = second[1] - first[1]
    if total_delta <= 0:
        return 0
    return round((total_delta - idle_delta) * 100 / total_delta)


def _read_energy(powercap_dir: Path) -> _EnergySample | None:
    """Read one energy counter and its range when that range is available."""
    directory = powercap_dir / "intel-rapl:0"
    try:
        energy_uj = int((directory / "energy_uj").read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError, ValueError):
        return None
    try:
        max_range_uj = int((directory / "max_energy_range_uj").read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError, ValueError):
        max_range_uj = None
    return energy_uj, max_range_uj


def _read_watts(first: _EnergySample | None, second: _EnergySample | None, elapsed: float) -> float | None:
    """Convert an energy delta to watts, including a wrapped counter."""
    if first is None or second is None or elapsed <= 0:
        return None
    if second[0] >= first[0]:
        delta = second[0] - first[0]
    else:
        max_range = first[1] if first[1] is not None else second[1]
        if max_range is None or max_range <= 0:
            return None
        delta = max_range - first[0] + second[0]
        if delta < 0:
            return None
    return delta / elapsed / 1_000_000


def read_cpu(
    proc_dir: Path,
    powercap_dir: Path,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> dict[str, object]:
    """Sample total CPU, numeric core order and package power over half a second."""
    started = clock()
    first_cpu = _read_cpu_sample(proc_dir / "stat")
    first_energy = _read_energy(powercap_dir)
    sleep(0.5)
    second_cpu = _read_cpu_sample(proc_dir / "stat")
    second_energy = _read_energy(powercap_dir)
    elapsed = clock() - started

    percent: int | None = None
    cores: list[int] = []
    if first_cpu is not None and second_cpu is not None:
        common_cores = sorted(first_cpu.cores.keys() & second_cpu.cores.keys())
        cores = [_counters_percent(first_cpu.cores[core], second_cpu.cores[core]) for core in common_cores]
        if first_cpu.total is not None and second_cpu.total is not None:
            percent = _counters_percent(
                (first_cpu.total, first_cpu.idle),
                (second_cpu.total, second_cpu.idle),
            )
    return {"percent": percent, "cores": cores, "watts": _read_watts(first_energy, second_energy, elapsed)}


def _read_hwmon_temperature(directory: Path, sensor_name: str) -> float | None:
    """Read a package temperature from one coretemp or k10temp directory."""
    try:
        label_files = sorted(directory.glob("temp*_label"))
    except OSError:
        return None
    for label_file in label_files:
        match = re.fullmatch(r"temp(\d+)_label", label_file.name)
        if match is None:
            continue
        try:
            label = label_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        matches = label.startswith("Package id") if sensor_name == "coretemp" else label == "Tctl"
        if not matches:
            continue
        input_file = label_file.with_name(f"temp{match.group(1)}_input")
        try:
            millidegrees = int(input_file.read_text(encoding="utf-8").strip())
        except (OSError, UnicodeError, ValueError):
            continue
        if 0 <= millidegrees <= 150_000:
            return millidegrees / 1000
    return None


def read_cpu_temperature(hwmon_dir: Path) -> float | None:
    """Read a coretemp package or k10temp Tctl temperature in degrees Celsius."""
    try:
        directories = sorted(hwmon_dir.glob("hwmon*"))
    except OSError:
        return None
    candidates: dict[str, list[Path]] = {"coretemp": [], "k10temp": []}
    for directory in directories:
        try:
            name = (directory / "name").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        if name in candidates:
            candidates[name].append(directory)
    for name in ("coretemp", "k10temp"):
        for directory in candidates[name]:
            temperature = _read_hwmon_temperature(directory, name)
            if temperature is not None:
                return temperature
    return None


def read_memory(proc_dir: Path) -> dict[str, int] | None:
    """Calculate used and total memory in MiB from MemTotal and MemAvailable."""
    try:
        text = (proc_dir / "meminfo").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    total = re.search(r"^MemTotal:\s+(\d+) kB$", text, re.MULTILINE)
    available = re.search(r"^MemAvailable:\s+(\d+) kB$", text, re.MULTILINE)
    if total is None or available is None:
        return None
    total_kb, available_kb = int(total.group(1)), int(available.group(1))
    if available_kb > total_kb:
        return None
    return {"used_mb": (total_kb - available_kb) // 1024, "total_mb": total_kb // 1024}


def _gpu_number(value: str) -> float | None:
    """Parse one finite GPU number, mapping N/A and invalid values to None."""
    if value in {"", "[N/A]", "N/A"}:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def read_gpu(runner: CommandRunner) -> dict[str, object] | None:
    """Read the first GPU with a bounded nvidia-smi command and safe null fields."""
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
        fields = next(csv.reader(result.stdout.splitlines()), None)
    except csv.Error:
        return None
    if fields is None:
        return None
    fields = [field.strip() for field in fields]
    if len(fields) != 7:
        return None
    name = fields[0] if fields[0] not in {"", "[N/A]"} else None
    return {
        "name": name,
        "percent": _gpu_number(fields[1]),
        "memory_used_mb": _gpu_number(fields[2]),
        "memory_total_mb": _gpu_number(fields[3]),
        "watts": _gpu_number(fields[4]),
        "limit_watts": _gpu_number(fields[5]),
        "temperature_c": _gpu_number(fields[6]),
    }
