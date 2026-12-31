"""Discover DRM card directories and create safe GPU field mappings."""

import re
from pathlib import Path


def empty_card() -> dict[str, object]:
    """Return a fresh card with every measurement and name set to null."""
    return {
        "name": None,
        "percent": None,
        "memory_used_mb": None,
        "memory_total_mb": None,
        "watts": None,
        "limit_watts": None,
        "temperature_c": None,
    }


def card_dirs(drm_dir: Path, vendor: str) -> list[Path]:
    """Return numeric card directories for one PCI vendor in numeric order."""
    try:
        entries = list(drm_dir.iterdir())
    except OSError:
        return []
    cards: list[tuple[int, str, Path]] = []
    for entry in entries:
        match = re.fullmatch(r"card(\d+)", entry.name)
        if match is None:
            continue
        try:
            if not entry.is_dir():
                continue
            actual_vendor = (entry / "device" / "vendor").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        if actual_vendor.lower() == vendor.lower():
            cards.append((int(match.group(1)), entry.name, entry))
    return [path for _, _, path in sorted(cards)]
