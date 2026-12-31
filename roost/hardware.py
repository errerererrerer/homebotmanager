"""Read CPU and memory usage without exposing local error details."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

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


def _cpuinfo_entries(text: str) -> list[dict[str, str]]:
    """Split cpuinfo into entries delimited by blank lines or processor fields."""
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        key, separator, value = line.partition(":")
        if not separator:
            continue
        key = key.strip()
        if key == "processor" and current:
            entries.append(current)
            current = {}
        current[key] = value.strip()
    if current:
        entries.append(current)
    return entries


def _parse_cpuinfo(text: str) -> tuple[str | None, int | None]:
    """Extract the first processor name and the number of distinct physical cores."""
    entries = _cpuinfo_entries(text)
    name = next((entry["model name"] for entry in entries if entry.get("model name")), None)
    cores: set[tuple[str | None, str]] = set()
    for entry in entries:
        core_id = entry.get("core id")
        if not core_id:
            return name, None
        physical_id = entry.get("physical id") or None
        cores.add((physical_id, core_id))
    return name, len(cores) if cores else None


def _read_cpu_info(path: Path) -> tuple[str | None, int | None]:
    """Read cpuinfo without letting a missing or invalid file hide CPU usage."""
    try:
        return _parse_cpuinfo(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return None, None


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
    name, core_count = _read_cpu_info(proc_dir / "cpuinfo")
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
    return {
        "percent": percent,
        "cores": cores,
        "watts": _read_watts(first_energy, second_energy, elapsed),
        "name": name,
        "core_count": core_count,
    }


def _read_millidegrees(path: Path) -> float | None:
    """Read a bounded millidegree temperature from one input file."""
    try:
        millidegrees = int(path.read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError, ValueError):
        return None
    if 0 <= millidegrees <= 150_000:
        return millidegrees / 1000
    return None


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
        temperature = _read_millidegrees(input_file)
        if temperature is not None:
            return temperature
    if sensor_name == "k10temp":
        return _read_millidegrees(directory / "temp1_input")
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
