"""Tests for AMD GPU discovery and sysfs readings."""

from pathlib import Path

import pytest

from roost.amd import read_amd_cards
from roost.drm import empty_card


def _amd_device(drm_dir: Path, name: str = "card0", vendor: str = "0x1002") -> Path:
    """Create one AMD PCI device with stable device and revision identifiers."""
    device = drm_dir / name / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text(vendor, encoding="utf-8")
    (device / "device").write_text("0x744c", encoding="utf-8")
    (device / "revision").write_text("0xc8", encoding="utf-8")
    return device


def _full_measurements(device: Path, power_file: str) -> None:
    """Write all measurement files, using the requested power input name."""
    values = {
        "gpu_busy_percent": "73\n",
        "mem_info_vram_used": "8589934592\n",
        "mem_info_vram_total": "1073741824\n",
    }
    for filename, contents in values.items():
        (device / filename).write_text(contents, encoding="utf-8")
    hwmon = device / "hwmon" / "hwmon0"
    hwmon.mkdir(parents=True)
    (hwmon / "temp1_input").write_text("72000\n", encoding="utf-8")
    (hwmon / power_file).write_text("250500000\n", encoding="utf-8")
    (hwmon / "power1_cap").write_text("450000000\n", encoding="utf-8")


def _full_card(name: str = "AMD Test") -> dict[str, object]:
    """Return the exact public card expected from the full sysfs fixture."""
    return {
        "name": name,
        "percent": 73.0,
        "memory_used_mb": 8192.0,
        "memory_total_mb": 1024.0,
        "watts": 250.5,
        "limit_watts": 450.0,
        "temperature_c": 72.0,
        "experimental": True,
    }


@pytest.mark.parametrize("power_file", ["power1_average", "power1_input"])
def test_read_amd_cards_converts_all_measurements(tmp_path: Path, power_file: str) -> None:
    """Bytes, millidegrees and microwatts become the public GPU units."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("AMD Test\n", encoding="utf-8")
    _full_measurements(device, power_file)

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == [_full_card()]


def test_product_name_has_priority_over_ids_file(tmp_path: Path) -> None:
    """A nonempty product_name wins over a matching ids row."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("Server GPU\n", encoding="utf-8")
    ids_file = tmp_path / "amdgpu.ids"
    ids_file.write_text("744C,\tC8,\tIDS GPU\n", encoding="utf-8")

    cards = read_amd_cards(tmp_path, ids_file)

    assert cards[0]["name"] == "Server GPU"


def test_ids_file_matches_case_and_optional_prefixes(tmp_path: Path) -> None:
    """Ids rows ignore case, 0x prefixes, comments and malformed lines."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("  \n", encoding="utf-8")
    (device / "device").write_text("0X744C\n", encoding="utf-8")
    (device / "revision").write_text("0XC8\n", encoding="utf-8")
    ids_file = tmp_path / "amdgpu.ids"
    ids_file.write_text(
        "# comment\nnot a row\n744C,C8\n0x744c,\t0xc8,\tAMD Radeon RX 7900 XTX\n",
        encoding="utf-8",
    )

    cards = read_amd_cards(tmp_path, ids_file)

    assert cards[0]["name"] == "AMD Radeon RX 7900 XTX"


def test_name_falls_back_to_device_number(tmp_path: Path) -> None:
    """Without a product name or ids match, the device number is shown."""
    _amd_device(tmp_path)

    cards = read_amd_cards(tmp_path, tmp_path / "missing.ids")

    assert cards[0]["name"] == "AMD GPU 744c"


def test_name_without_device_number_is_generic(tmp_path: Path) -> None:
    """A missing device identifier produces the generic AMD name."""
    device = _amd_device(tmp_path)
    (device / "device").unlink()

    cards = read_amd_cards(tmp_path, tmp_path / "missing.ids")

    assert cards[0]["name"] == "AMD GPU"


@pytest.mark.parametrize(
    ("relative_path", "field", "power_file"),
    [
        ("gpu_busy_percent", "percent", "power1_average"),
        ("mem_info_vram_used", "memory_used_mb", "power1_average"),
        ("mem_info_vram_total", "memory_total_mb", "power1_average"),
        ("hwmon/hwmon0/temp1_input", "temperature_c", "power1_average"),
        ("hwmon/hwmon0/power1_average", "watts", "power1_average"),
        ("hwmon/hwmon0/power1_input", "watts", "power1_input"),
        ("hwmon/hwmon0/power1_cap", "limit_watts", "power1_average"),
    ],
)
@pytest.mark.parametrize("bad_contents", [None, "not-a-number"])
def test_bad_measurement_nulls_only_its_field(
    tmp_path: Path, relative_path: str, field: str, power_file: str, bad_contents: str | None
) -> None:
    """A missing or malformed measurement does not hide any other value."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("AMD Test", encoding="utf-8")
    _full_measurements(device, power_file)
    measurement = device / relative_path
    if bad_contents is None:
        measurement.unlink()
    else:
        measurement.write_text(bad_contents, encoding="utf-8")
    expected = _full_card()
    expected[field] = None

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == [expected]


def test_missing_hwmon_keeps_device_measurements(tmp_path: Path) -> None:
    """Without hwmon, only temperature and power fields are null."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("AMD Test", encoding="utf-8")
    (device / "gpu_busy_percent").write_text("73", encoding="utf-8")
    (device / "mem_info_vram_used").write_text("8589934592", encoding="utf-8")
    (device / "mem_info_vram_total").write_text("1073741824", encoding="utf-8")
    expected = _full_card() | {"watts": None, "limit_watts": None, "temperature_c": None}

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == [expected]


def test_card_without_measurements_remains_on_list(tmp_path: Path) -> None:
    """A card with only identity data is still returned with null measurements."""
    device = _amd_device(tmp_path)
    (device / "product_name").write_text("Empty GPU", encoding="utf-8")
    expected = empty_card() | {"name": "Empty GPU", "experimental": True}

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == [expected]


def test_read_amd_cards_sorts_numbers_and_filters_other_entries(tmp_path: Path) -> None:
    """Numeric card order is preserved and connectors and Intel cards are skipped."""
    card10 = _amd_device(tmp_path, "card10")
    (card10 / "product_name").write_text("Card ten", encoding="utf-8")
    card2 = _amd_device(tmp_path, "card2")
    (card2 / "product_name").write_text("Card two", encoding="utf-8")
    _amd_device(tmp_path, "card1-DP-1")
    _amd_device(tmp_path, "card0", vendor="0x8086")
    expected = [
        empty_card() | {"name": "Card two", "experimental": True},
        empty_card() | {"name": "Card ten", "experimental": True},
    ]

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == expected


def test_read_amd_cards_keeps_duplicate_cards(tmp_path: Path) -> None:
    """Two identical AMD devices produce two independent card entries."""
    for name in ("card2", "card10"):
        device = _amd_device(tmp_path, name)
        (device / "product_name").write_text("Same GPU", encoding="utf-8")
    expected = empty_card() | {"name": "Same GPU", "experimental": True}

    assert read_amd_cards(tmp_path, tmp_path / "missing.ids") == [expected, expected]


def test_read_amd_cards_missing_drm_directory_is_empty(tmp_path: Path) -> None:
    """A missing DRM root produces an empty card list without an exception."""
    assert read_amd_cards(tmp_path / "missing", tmp_path / "missing.ids") == []
