"""Tests for safe CPU, memory and GPU hardware readers."""

import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from homebotmanager.hardware import read_cpu, read_cpu_temperature, read_gpu, read_memory


def _write_stat(path: Path, rows: dict[str, tuple[int, int, int, int]]) -> None:
    """Write /proc/stat-style rows with user, system, idle and iowait counters."""
    lines = [
        f"{name} {user} 0 {system} {idle} {iowait} 0 0 0 0 0" for name, (user, system, idle, iowait) in rows.items()
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _dirs(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create isolated proc and powercap directories and return the energy path."""
    proc_dir = tmp_path / "proc"
    energy = tmp_path / "powercap" / "intel-rapl:0" / "energy_uj"
    proc_dir.mkdir()
    energy.parent.mkdir(parents=True)
    return proc_dir, energy.parent.parent, energy


def _write_hwmon(
    hwmon_dir: Path,
    directory: str,
    name: str,
    labels: dict[int, str],
    values: dict[int, str],
) -> Path:
    """Create one hwmon sensor with numbered labels and input values."""
    sensor = hwmon_dir / directory
    sensor.mkdir(parents=True)
    (sensor / "name").write_text(name, encoding="utf-8")
    for number, label in labels.items():
        (sensor / f"temp{number}_label").write_text(label, encoding="utf-8")
        (sensor / f"temp{number}_input").write_text(values[number], encoding="utf-8")
    return sensor


def _cpu_rows(second: bool = False) -> dict[str, tuple[int, int, int, int]]:
    """Return two deterministic samples with differently loaded cores."""
    if not second:
        return dict.fromkeys(("cpu", "cpu0", "cpu1", "cpu2", "cpu10"), (0, 0, 100, 0))
    return {
        "cpu": (25, 25, 140, 10),
        "cpu10": (37, 38, 125, 0),
        "cpu2": (12, 13, 175, 0),
        "cpu0": (25, 25, 150, 0),
    }


def test_read_cpu_calculates_sorted_cores_and_power(tmp_path: Path) -> None:
    """CPU percentages exclude idle and iowait, sort core IDs and omit one-sample threads."""
    proc_dir, powercap_dir, energy = _dirs(tmp_path)
    stat = proc_dir / "stat"
    _write_stat(stat, _cpu_rows())
    energy.write_text("500000\n", encoding="utf-8")
    (energy.parent / "max_energy_range_uj").write_text("1000000\n", encoding="utf-8")

    def advance(_seconds: float) -> None:
        _write_stat(stat, _cpu_rows(second=True))
        energy.write_text("1000000\n", encoding="utf-8")

    sleep = Mock(side_effect=advance)
    clock = Mock(side_effect=[10.0, 10.5])

    result = read_cpu(proc_dir, powercap_dir, sleep, clock)

    assert result == {"percent": 50, "cores": [50, 25, 75], "watts": 1.0}
    sleep.assert_called_once_with(0.5)
    assert clock.call_count == 2


def test_read_cpu_handles_energy_counter_wraparound(tmp_path: Path) -> None:
    """An energy counter wrap uses the configured maximum range."""
    proc_dir, powercap_dir, energy = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    energy.write_text("900000\n", encoding="utf-8")
    (energy.parent / "max_energy_range_uj").write_text("1000000\n", encoding="utf-8")

    def advance(_seconds: float) -> None:
        energy.write_text("100000\n", encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(side_effect=advance), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": 0.4}


def test_read_cpu_without_stat_keeps_power_and_empty_cores(tmp_path: Path) -> None:
    """A missing stat file nulls only total CPU and leaves no core rows."""
    proc_dir, powercap_dir, energy = _dirs(tmp_path)
    energy.write_text("500000\n", encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": None, "cores": [], "watts": 0.0}


def test_read_cpu_without_energy_permission_keeps_percentages(tmp_path: Path) -> None:
    """An energy permission error nulls only watts without hiding CPU data."""
    proc_dir, powercap_dir, energy = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    energy.write_text("500000\n", encoding="utf-8")
    original_read_text = Path.read_text

    def deny_energy(path: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if path == energy:
            raise PermissionError("private energy detail")
        return original_read_text(path, encoding=encoding, errors=errors)

    with patch.object(Path, "read_text", new=deny_energy):
        result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None}


def test_read_memory_calculates_used_and_total_mb(tmp_path: Path) -> None:
    """Memory usage is total minus available, with both values converted from kB."""
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir()
    (proc_dir / "meminfo").write_text(
        "MemTotal:       16384000 kB\nMemFree:         1024000 kB\nMemAvailable:    4096000 kB\n",
        encoding="utf-8",
    )

    assert read_memory(proc_dir) == {"used_mb": 12000, "total_mb": 16000}


@pytest.mark.parametrize("content", [None, "MemTotal: 16384000 kB\n", "MemTotal: invalid kB\nMemAvailable: 1 kB\n"])
def test_read_memory_returns_none_for_missing_or_invalid_data(tmp_path: Path, content: str | None) -> None:
    """Missing files and incomplete or invalid meminfo data have no memory result."""
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir()
    if content is not None:
        (proc_dir / "meminfo").write_text(content, encoding="utf-8")

    assert read_memory(proc_dir) is None


_GPU_COMMAND = [
    "nvidia-smi",
    "--query-gpu=name,utilization.gpu,memory.used,memory.total,power.draw,power.limit,temperature.gpu",
    "--format=csv,noheader,nounits",
]


def _gpu_result(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Build one completed nvidia-smi result."""
    return subprocess.CompletedProcess(args=_GPU_COMMAND, returncode=returncode, stdout=stdout)


def test_read_gpu_parses_first_row_and_null_numbers() -> None:
    """The first CSV row supplies exact values and non-numeric fields become null."""
    runner = Mock(
        return_value=_gpu_result('"NVIDIA, Test", 95, 1024, 24564, 250.5, 450, 72\nOther GPU, 1, 2, 3, 4, 5, 6\n')
    )

    assert read_gpu(runner) == {
        "name": "NVIDIA, Test",
        "percent": 95.0,
        "memory_used_mb": 1024.0,
        "memory_total_mb": 24564.0,
        "watts": 250.5,
        "limit_watts": 450.0,
        "temperature_c": 72.0,
    }
    assert runner.call_args.args == (_GPU_COMMAND,)
    devnull = subprocess.DEVNULL
    assert runner.call_args.kwargs == {"stdin": devnull, "capture_output": True, "text": True, "timeout": 5.0}

    runner = Mock(return_value=_gpu_result("Test GPU, [N/A], invalid, [N/A], [N/A], [N/A], [N/A]\n"))
    assert read_gpu(runner) == {
        "name": "Test GPU",
        "percent": None,
        "memory_used_mb": None,
        "memory_total_mb": None,
        "watts": None,
        "limit_watts": None,
        "temperature_c": None,
    }


@pytest.mark.parametrize("failure", [FileNotFoundError(), subprocess.TimeoutExpired(cmd=["nvidia-smi"], timeout=5.0)])
def test_read_gpu_returns_none_for_command_failures(failure: Exception) -> None:
    """Missing programs and timeouts produce no GPU result."""
    assert read_gpu(Mock(side_effect=failure)) is None


@pytest.mark.parametrize(
    "result",
    [
        _gpu_result("Test GPU, 1, 2, 3, 4, 5, 6\n", returncode=1),
        _gpu_result(""),
        _gpu_result("Test GPU, 1\n"),
    ],
)
def test_read_gpu_rejects_failed_or_malformed_results(result: subprocess.CompletedProcess[str]) -> None:
    """Nonzero exits and incomplete CSV output produce no GPU result."""
    assert read_gpu(Mock(return_value=result)) is None


def test_read_cpu_temperature_selects_package_label(tmp_path: Path) -> None:
    """The package label selects its own input instead of the first core label."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(
        hwmon_dir,
        "hwmon0",
        "coretemp",
        {0: "Core 0", 1: "Package id 0"},
        {0: "1000", 1: "37000"},
    )

    assert read_cpu_temperature(hwmon_dir) == 37.0


def test_read_cpu_temperature_reads_k10temp_tctl(tmp_path: Path) -> None:
    """AMD k10temp sensors expose their package temperature through Tctl."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(hwmon_dir, "hwmon0", "k10temp", {1: "Tctl"}, {1: "45500"})

    assert read_cpu_temperature(hwmon_dir) == 45.5


def test_read_cpu_temperature_prefers_coretemp_over_k10temp(tmp_path: Path) -> None:
    """Intel package temperature wins even when the AMD directory sorts first."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(hwmon_dir, "hwmon0", "k10temp", {1: "Tctl"}, {1: "1000"})
    _write_hwmon(hwmon_dir, "hwmon1", "coretemp", {1: "Package id 0"}, {1: "61500"})

    assert read_cpu_temperature(hwmon_dir) == 61.5


def test_read_cpu_temperature_skips_unreadable_other_sensor(tmp_path: Path) -> None:
    """A sensor without a readable name does not hide a later valid sensor."""
    hwmon_dir = tmp_path / "hwmon"
    other = _write_hwmon(hwmon_dir, "hwmon0", "nvme", {1: "Composite"}, {1: "1000"})
    (other / "name").unlink()
    _write_hwmon(hwmon_dir, "hwmon1", "coretemp", {1: "Package id 0"}, {1: "42000"})

    assert read_cpu_temperature(hwmon_dir) == 42.0


def test_read_cpu_temperature_skips_other_sensor(tmp_path: Path) -> None:
    """A readable non-CPU sensor does not hide a later package sensor."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(hwmon_dir, "hwmon0", "nvme", {1: "Composite"}, {1: "1000"})
    _write_hwmon(hwmon_dir, "hwmon1", "coretemp", {1: "Package id 0"}, {1: "42000"})

    assert read_cpu_temperature(hwmon_dir) == 42.0


def test_read_cpu_temperature_returns_none_without_directory(tmp_path: Path) -> None:
    """A missing hwmon root has no temperature reading."""
    assert read_cpu_temperature(tmp_path / "missing") is None


def test_read_cpu_temperature_returns_none_without_matching_label(tmp_path: Path) -> None:
    """A coretemp core label is not a package temperature label."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Core 0"}, {1: "37000"})
    (sensor / "tempX_label").write_text("Package id 0", encoding="utf-8")

    assert read_cpu_temperature(hwmon_dir) is None


def test_read_cpu_temperature_returns_none_without_input(tmp_path: Path) -> None:
    """A matching label without its input file has no temperature reading."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Package id 0"}, {1: "37000"})
    (sensor / "temp1_input").unlink()

    assert read_cpu_temperature(hwmon_dir) is None


@pytest.mark.parametrize("value", ["not-a-number", "150001", "-1"])
def test_read_cpu_temperature_rejects_invalid_values(tmp_path: Path, value: str) -> None:
    """Non-integer and out-of-range millidegree values produce null."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Package id 0"}, {1: value})

    assert read_cpu_temperature(hwmon_dir) is None


def test_read_cpu_temperature_ignores_invalid_utf8_sensor_name(tmp_path: Path) -> None:
    """An undecodable sensor name is skipped without exposing an error."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Package id 0"}, {1: "37000"})
    (sensor / "name").write_bytes(b"\xff")

    assert read_cpu_temperature(hwmon_dir) is None


def test_read_cpu_temperature_ignores_invalid_utf8_label(tmp_path: Path) -> None:
    """An undecodable label is skipped without exposing an error."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Package id 0"}, {1: "37000"})
    (sensor / "temp1_label").write_bytes(b"\xff")

    assert read_cpu_temperature(hwmon_dir) is None


def test_read_cpu_temperature_handles_label_scan_error(tmp_path: Path) -> None:
    """A label-directory scan failure produces a safe null result."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "coretemp", {1: "Package id 0"}, {1: "37000"})
    original_glob = Path.glob

    def fail_label_scan(path: Path, pattern: str) -> object:
        if path == sensor and pattern == "temp*_label":
            raise PermissionError("private label detail")
        return original_glob(path, pattern)

    with patch.object(Path, "glob", new=fail_label_scan):
        assert read_cpu_temperature(hwmon_dir) is None


def test_read_cpu_temperature_handles_root_scan_error(tmp_path: Path) -> None:
    """A root-directory scan failure produces a safe null result."""
    with patch.object(Path, "glob", side_effect=OSError("private root detail")):
        assert read_cpu_temperature(tmp_path) is None
