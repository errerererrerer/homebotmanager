"""Read AMD GPU cards from amdgpu sysfs files."""

import math
from pathlib import Path

from .drm import card_dirs, empty_card

_MIB = 1024 * 1024
_MICRO = 1_000_000


def _read_text(path: Path) -> str | None:
    """Read and strip one sysfs text file without leaking read failures."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def _read_number(path: Path) -> float | None:
    """Read one finite numeric sysfs value or return null."""
    text = _read_text(path)
    if text is None:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _scaled_number(path: Path, divisor: float) -> float | None:
    """Read a numeric file and convert it to the public unit."""
    value = _read_number(path)
    return value / divisor if value is not None else None


def _identifier(value: str | None) -> str | None:
    """Normalize a hexadecimal device or revision identifier."""
    if value is None:
        return None
    normalized = value.strip().lower().removeprefix("0x")
    if not normalized or not all(character in "0123456789abcdef" for character in normalized):
        return None
    return normalized


def _ids_name(ids_file: Path, device: str | None, revision: str | None) -> str | None:
    """Find an exact device and revision row in the amdgpu ids file."""
    device_id = _identifier(device)
    revision_id = _identifier(revision)
    if device_id is None or revision_id is None:
        return None
    try:
        lines = ids_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if len(fields) != 3 or not all(fields):
            continue
        if _identifier(fields[0]) == device_id and _identifier(fields[1]) == revision_id:
            return fields[2]
    return None


def _card_name(device: Path, ids_file: Path) -> str:
    """Choose the product name, ids name, or a safe device fallback."""
    product_name = _read_text(device / "product_name")
    if product_name:
        return product_name
    device_id = _read_text(device / "device")
    ids_name = _ids_name(ids_file, device_id, _read_text(device / "revision"))
    if ids_name:
        return ids_name
    normalized_device = _identifier(device_id)
    return f"AMD GPU {normalized_device}" if normalized_device else "AMD GPU"


def _first_hwmon(device: Path) -> Path | None:
    """Return the first available hwmon directory for one PCI device."""
    try:
        directories = sorted((device / "hwmon").glob("hwmon*"))
    except OSError:
        return None
    for directory in directories:
        try:
            if directory.is_dir():
                return directory
        except OSError:
            continue
    return None


def _read_card(device: Path, ids_file: Path) -> dict[str, object]:
    """Read one AMD card while keeping each failed field independent."""
    card = empty_card()
    card["experimental"] = True
    card["name"] = _card_name(device, ids_file)
    card["percent"] = _read_number(device / "gpu_busy_percent")
    card["memory_used_mb"] = _scaled_number(device / "mem_info_vram_used", _MIB)
    card["memory_total_mb"] = _scaled_number(device / "mem_info_vram_total", _MIB)
    hwmon = _first_hwmon(device)
    if hwmon is not None:
        card["temperature_c"] = _scaled_number(hwmon / "temp1_input", 1000)
        average = _read_number(hwmon / "power1_average")
        power = average if average is not None else _read_number(hwmon / "power1_input")
        card["watts"] = power / _MICRO if power is not None else None
        card["limit_watts"] = _scaled_number(hwmon / "power1_cap", _MICRO)
    return card


def read_amd_cards(drm_dir: Path, ids_file: Path = Path("/usr/share/libdrm/amdgpu.ids")) -> list[dict[str, object]]:
    """Return every AMD DRM card in numeric order with safe null fields."""
    return [_read_card(path / "device", ids_file) for path in card_dirs(drm_dir, "0x1002")]
