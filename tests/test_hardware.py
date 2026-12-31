"""Tests for safe CPU and memory hardware readers."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from roost.hardware import read_cpu, read_cpu_temperature, read_memory


def _write_stat(path: Path, rows: dict[str, tuple[int, int, int, int]]) -> None:
    """Write /proc/stat-style rows with user, system, idle and iowait counters."""
    lines = [
        f"{name} {user} 0 {system} {idle} {iowait} 0 0 0 0 0" for name, (user, system, idle, iowait) in rows.items()
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _cpuinfo_text(entries: list[dict[str, str]]) -> str:
    """Build blank-line-separated cpuinfo entries from field dictionaries."""
    return "\n\n".join("\n".join(f"{key} : {value}" for key, value in entry.items()) for entry in entries)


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

    assert result == {"percent": 50, "cores": [50, 25, 75], "watts": 1.0, "name": None, "core_count": None}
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

    assert result == {"percent": 0, "cores": [0], "watts": 0.4, "name": None, "core_count": None}


def test_read_cpu_without_stat_keeps_power_and_empty_cores(tmp_path: Path) -> None:
    """A missing stat file nulls only total CPU and leaves no core rows."""
    proc_dir, powercap_dir, energy = _dirs(tmp_path)
    energy.write_text("500000\n", encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": None, "cores": [], "watts": 0.0, "name": None, "core_count": None}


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

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": None, "core_count": None}


def test_read_cpu_reads_name_and_counts_unique_physical_cores(tmp_path: Path) -> None:
    """Twenty unique physical cores are counted across twenty-eight thread entries."""
    proc_dir, powercap_dir, _ = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    entries = [
        {
            "processor": str(index),
            "model name": "" if index == 0 else "Test CPU",
            "physical id": str(index // 14),
            "core id": str((index % 14) % 10),
        }
        for index in range(28)
    ]
    (proc_dir / "cpuinfo").write_text(_cpuinfo_text(entries), encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": "Test CPU", "core_count": 20}


def test_read_cpu_counts_core_ids_when_physical_id_is_missing(tmp_path: Path) -> None:
    """Core IDs are counted without physical IDs and duplicate threads are ignored."""
    proc_dir, powercap_dir, _ = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    entries = [
        {"processor": "0", "model name": "Test CPU", "core id": "0"},
        {"processor": "1", "core id": "1"},
        {"processor": "2", "core id": "1"},
    ]
    (proc_dir / "cpuinfo").write_text(_cpuinfo_text(entries).replace("\n\n", "\n"), encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": "Test CPU", "core_count": 2}


def test_read_cpu_without_core_id_returns_null_core_count(tmp_path: Path) -> None:
    """A missing core ID does not guess a count or hide the processor name."""
    proc_dir, powercap_dir, _ = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    (proc_dir / "cpuinfo").write_text("processor : 0\nmodel name : Test CPU\nphysical id : 0\n", encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": "Test CPU", "core_count": None}


def test_read_cpu_without_name_returns_null_name(tmp_path: Path) -> None:
    """A missing model name leaves the core count and CPU percentages intact."""
    proc_dir, powercap_dir, _ = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    (proc_dir / "cpuinfo").write_text("processor : 0\nphysical id : 0\ncore id : 0\n", encoding="utf-8")

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": None, "core_count": 1}


@pytest.mark.parametrize("content", [None, b"\xff", b"not a field"])
def test_read_cpu_returns_null_info_for_missing_or_invalid_cpuinfo(tmp_path: Path, content: bytes | None) -> None:
    """Missing, undecodable and malformed cpuinfo files null only the two new fields."""
    proc_dir, powercap_dir, _ = _dirs(tmp_path)
    _write_stat(proc_dir / "stat", {"cpu": (0, 0, 100, 0), "cpu0": (0, 0, 100, 0)})
    if content is not None:
        (proc_dir / "cpuinfo").write_bytes(content)

    result = read_cpu(proc_dir, powercap_dir, Mock(), Mock(side_effect=[0.0, 0.5]))

    assert result == {"percent": 0, "cores": [0], "watts": None, "name": None, "core_count": None}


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


def test_read_cpu_temperature_reads_k10temp_without_labels(tmp_path: Path) -> None:
    """An unlabeled k10temp temp1 input is a safe temperature fallback."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = hwmon_dir / "hwmon0"
    sensor.mkdir(parents=True)
    (sensor / "name").write_text("k10temp", encoding="utf-8")
    (sensor / "temp1_input").write_text("45500", encoding="utf-8")

    assert read_cpu_temperature(hwmon_dir) == 45.5


def test_read_cpu_temperature_prefers_k10temp_tctl_over_fallback(tmp_path: Path) -> None:
    """A labeled Tctl input wins over an unlabeled temp1 input."""
    hwmon_dir = tmp_path / "hwmon"
    sensor = _write_hwmon(hwmon_dir, "hwmon0", "k10temp", {2: "Tctl"}, {2: "45500"})
    (sensor / "temp1_input").write_text("10000", encoding="utf-8")

    assert read_cpu_temperature(hwmon_dir) == 45.5


def test_read_cpu_temperature_k10temp_without_input_returns_none(tmp_path: Path) -> None:
    """A k10temp directory without any temperature input has no reading."""
    hwmon_dir = tmp_path / "hwmon"
    _write_hwmon(hwmon_dir, "hwmon0", "k10temp", {}, {})

    assert read_cpu_temperature(hwmon_dir) is None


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
