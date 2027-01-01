"""Tests for NVIDIA card readings and DRM fallback discovery."""

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from roost.drm import card_dirs, empty_card
from roost.gpus import GpuReadings, read_gpu, read_gpus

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

    gpu = read_gpu(runner)
    assert gpu == {
        "name": "NVIDIA, Test",
        "percent": 95.0,
        "memory_used_mb": 1024.0,
        "memory_total_mb": 24564.0,
        "watts": 250.5,
        "limit_watts": 450.0,
        "temperature_c": 72.0,
    }
    assert gpu is not None
    assert "experimental" not in gpu
    assert runner.call_args.args == (_GPU_COMMAND,)
    devnull = subprocess.DEVNULL
    assert runner.call_args.kwargs == {"stdin": devnull, "capture_output": True, "text": True, "timeout": 5.0}

    runner = Mock(return_value=_gpu_result("Test GPU, [N/A], invalid, [N/A], [N/A], [N/A], [N/A]\n"))
    assert read_gpu(runner) == empty_card() | {"name": "Test GPU"}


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


def _drm_card(drm_dir: Path, name: str, vendor: str) -> Path:
    """Create one DRM entry with the supplied PCI vendor."""
    card = drm_dir / name
    (card / "device").mkdir(parents=True)
    (card / "device" / "vendor").write_text(vendor, encoding="utf-8")
    return card


def test_empty_card_has_all_null_fields() -> None:
    """The shared empty card contains exactly the seven public GPU fields."""
    assert empty_card() == dict.fromkeys(
        ("name", "percent", "memory_used_mb", "memory_total_mb", "watts", "limit_watts", "temperature_c"),
        None,
    )


def test_card_dirs_sorts_numbers_and_skips_connectors(tmp_path: Path) -> None:
    """DRM discovery uses numeric card order and only the requested vendor."""
    card10 = _drm_card(tmp_path, "card10", "0x10de")
    card2 = _drm_card(tmp_path, "card2", "0x10de")
    _drm_card(tmp_path, "card1-DP-1", "0x10de")
    _drm_card(tmp_path, "card0", "0x8086")

    assert card_dirs(tmp_path, "0x10de") == [card2, card10]


def test_read_gpus_returns_duplicate_cards_in_program_order(tmp_path: Path) -> None:
    """Two identical nvidia-smi rows produce two cards and one command call."""
    row = '"NVIDIA, Test", 95, 1024, 24564, 250.5, 450, 72\n'
    runner = Mock(return_value=_gpu_result(row + row))
    expected = {
        "name": "NVIDIA, Test",
        "percent": 95.0,
        "memory_used_mb": 1024.0,
        "memory_total_mb": 24564.0,
        "watts": 250.5,
        "limit_watts": 450.0,
        "temperature_c": 72.0,
    }

    readings = read_gpus(runner, tmp_path)

    assert readings == GpuReadings(first_nvidia=expected, cards=[expected, expected])
    runner.assert_called_once()


def test_read_gpus_bad_first_row_does_not_promote_second_row(tmp_path: Path) -> None:
    """A malformed first row stays null in cards and leaves first_nvidia null."""
    runner = Mock(return_value=_gpu_result("bad, row\nTest GPU, 1, 2, 3, 4, 5, 6\n"))

    readings = read_gpus(runner, tmp_path)

    assert readings.first_nvidia is None
    assert readings.cards == [
        empty_card(),
        {
            "name": "Test GPU",
            "percent": 1.0,
            "memory_used_mb": 2.0,
            "memory_total_mb": 3.0,
            "watts": 4.0,
            "limit_watts": 5.0,
            "temperature_c": 6.0,
        },
    ]


@pytest.mark.parametrize("value", ["[N/A]", "N/A", "[Not Supported]", "not-a-number"])
def test_read_gpus_nulls_only_the_invalid_number(tmp_path: Path, value: str) -> None:
    """All unsupported numeric markers null only their own field."""
    runner = Mock(return_value=_gpu_result(f"Test GPU, {value}, 1024, 2048, 250.5, 450, 72\n"))

    readings = read_gpus(runner, tmp_path)

    assert readings.cards == [
        {
            "name": "Test GPU",
            "percent": None,
            "memory_used_mb": 1024.0,
            "memory_total_mb": 2048.0,
            "watts": 250.5,
            "limit_watts": 450.0,
            "temperature_c": 72.0,
        }
    ]


@pytest.mark.parametrize("failure", [FileNotFoundError(), subprocess.TimeoutExpired(cmd=["nvidia-smi"], timeout=5.0)])
def test_read_gpus_falls_back_to_nvidia_drm_cards(tmp_path: Path, failure: Exception) -> None:
    """Missing programs and timeouts create one null card per NVIDIA DRM card."""
    drm_dir = tmp_path / "drm"
    _drm_card(drm_dir, "card0", "0x10de")

    readings = read_gpus(Mock(side_effect=failure), drm_dir)

    assert readings == GpuReadings(first_nvidia=None, cards=[empty_card()])


def test_read_gpus_falls_back_on_nonzero_exit(tmp_path: Path) -> None:
    """A nonzero nvidia-smi exit also uses the NVIDIA DRM fallback."""
    drm_dir = tmp_path / "drm"
    _drm_card(drm_dir, "card0", "0x10de")
    runner = Mock(return_value=_gpu_result("", returncode=9))

    readings = read_gpus(runner, drm_dir)

    assert readings == GpuReadings(first_nvidia=None, cards=[empty_card()])
    runner.assert_called_once()


def test_read_gpus_ignores_other_vendors_and_connectors(tmp_path: Path) -> None:
    """Intel cards, connector names and missing vendor files do not create cards."""
    drm_dir = tmp_path / "drm"
    _drm_card(drm_dir, "card0", "0x8086")
    _drm_card(drm_dir, "card1-DP-1", "0x10de")
    (drm_dir / "card2" / "device").mkdir(parents=True)

    readings = read_gpus(Mock(side_effect=FileNotFoundError()), drm_dir)

    assert readings == GpuReadings(first_nvidia=None, cards=[])


def test_read_gpus_without_drm_directory_has_empty_cards(tmp_path: Path) -> None:
    """A missing DRM root produces an empty list after command failure."""
    readings = read_gpus(Mock(side_effect=FileNotFoundError()), tmp_path / "missing")

    assert readings == GpuReadings(first_nvidia=None, cards=[])


def test_read_gpus_treats_not_supported_name_as_missing(tmp_path: Path) -> None:
    """The name marker has the same missing-value meaning as numeric markers."""
    runner = Mock(return_value=_gpu_result("[Not Supported], 1, 2, 3, 4, 5, 6\n"))

    readings = read_gpus(runner, tmp_path)

    assert readings.cards[0]["name"] is None
    assert readings.cards[0]["percent"] == 1.0


def _add_amd_card(drm_dir: Path) -> dict[str, object]:
    """Add one AMD card with a product name and busy percentage."""
    card = _drm_card(drm_dir, "card0", "0x1002")
    (card / "device" / "product_name").write_text("AMD Test", encoding="utf-8")
    (card / "device" / "gpu_busy_percent").write_text("73", encoding="utf-8")
    return empty_card() | {"name": "AMD Test", "percent": 73.0, "experimental": True}


def _nvidia_card() -> dict[str, object]:
    """Return the exact card represented by the standard NVIDIA CSV row."""
    return empty_card() | {
        "name": "NVIDIA Test",
        "percent": 95.0,
        "memory_used_mb": 1024.0,
        "memory_total_mb": 24564.0,
        "watts": 250.5,
        "limit_watts": 450.0,
        "temperature_c": 72.0,
    }


def test_read_gpus_appends_amd_cards_after_nvidia(tmp_path: Path) -> None:
    """The public card list contains NVIDIA cards first and AMD cards second."""
    amd_card = _add_amd_card(tmp_path)
    row = "NVIDIA Test, 95, 1024, 24564, 250.5, 450, 72\n"
    nvidia_card = _nvidia_card()

    readings = read_gpus(Mock(return_value=_gpu_result(row)), tmp_path)

    assert readings == GpuReadings(first_nvidia=nvidia_card, cards=[nvidia_card, amd_card])
    assert readings.cards[1]["experimental"] is True
    assert "experimental" not in readings.cards[0]
    assert readings.first_nvidia is not None
    assert "experimental" not in readings.first_nvidia


def test_read_gpus_missing_nvidia_program_keeps_amd_cards(tmp_path: Path) -> None:
    """A missing nvidia-smi program does not hide an AMD card."""
    amd_card = _add_amd_card(tmp_path)

    readings = read_gpus(Mock(side_effect=FileNotFoundError()), tmp_path)

    assert readings == GpuReadings(first_nvidia=None, cards=[amd_card])


def test_read_gpus_amd_failure_keeps_nvidia_cards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An AMD read failure does not hide a valid NVIDIA reading."""
    monkeypatch.setattr("roost.gpus.read_amd_cards", Mock(side_effect=OSError("AMD read failed")))
    row = "NVIDIA Test, 95, 1024, 24564, 250.5, 450, 72\n"
    nvidia_card = _nvidia_card()

    readings = read_gpus(Mock(return_value=_gpu_result(row)), tmp_path)

    assert readings == GpuReadings(first_nvidia=nvidia_card, cards=[nvidia_card])
