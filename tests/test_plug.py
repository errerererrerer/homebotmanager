"""Tests for reading whole-computer power measurements from a plug file."""

from pathlib import Path

import pytest

from homebotmanager.plug import read_plug

_NOW = 1798286400.0


def test_read_plug_returns_current_watts_and_ignores_other_fields(tmp_path: Path) -> None:
    """A current UTF-8 JSON object returns only its numeric watt value."""
    path = tmp_path / "plug.json"
    path.write_text('{"watts": 183.4, "time": 1798286400, "source": "meter"}', encoding="utf-8")

    assert read_plug(path, _NOW) == {"watts": 183.4}


def test_read_plug_accepts_zero_watts(tmp_path: Path) -> None:
    """Zero is a valid non-negative power measurement."""
    path = tmp_path / "plug.json"
    path.write_text('{"watts": 0, "time": 1798286400}', encoding="utf-8")

    assert read_plug(path, _NOW) == {"watts": 0.0}


@pytest.mark.parametrize(
    ("measured_at", "expected"),
    [
        (_NOW - 60, 183.4),
        (_NOW - 61, None),
        (_NOW + 60, 183.4),
        (_NOW + 61, None),
    ],
)
def test_read_plug_applies_the_inclusive_freshness_window(
    tmp_path: Path, measured_at: float, expected: float | None
) -> None:
    """Exactly 60 seconds is current; older and future readings are stale."""
    path = tmp_path / "plug.json"
    path.write_text(f'{{"watts": 183.4, "time": {measured_at}}}', encoding="utf-8")

    assert read_plug(path, _NOW) == {"watts": expected}


def test_read_plug_returns_none_for_a_missing_file(tmp_path: Path) -> None:
    """A missing measurement file has no plug result."""
    assert read_plug(tmp_path / "missing.json", _NOW) is None


def test_read_plug_returns_none_for_a_directory(tmp_path: Path) -> None:
    """A directory cannot be read as a measurement file."""
    path = tmp_path / "plug.json"
    path.mkdir()

    assert read_plug(path, _NOW) is None


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"time": 1798286400}',
        '{"watts": 183.4}',
        '{"watts": "183.4", "time": 1798286400}',
        '{"watts": true, "time": 1798286400}',
        '{"watts": false, "time": 1798286400}',
        '{"watts": -1, "time": 1798286400}',
        '{"watts": NaN, "time": 1798286400}',
        '{"watts": Infinity, "time": 1798286400}',
        '{"watts": 183.4, "time": null}',
        '{"watts": 183.4, "time": true}',
        '{"watts": 183.4, "time": -1}',
        '{"watts": 183.4, "time": NaN}',
        '{"watts": 183.4, "time": Infinity}',
    ],
)
def test_read_plug_rejects_invalid_json_values(tmp_path: Path, content: str) -> None:
    """Malformed objects and missing, non-numeric or non-finite values return None."""
    path = tmp_path / "plug.json"
    path.write_text(content, encoding="utf-8")

    assert read_plug(path, _NOW) is None


def test_read_plug_rejects_non_utf8_bytes(tmp_path: Path) -> None:
    """Invalid UTF-8 input is ignored without exposing a read error."""
    path = tmp_path / "plug.json"
    path.write_bytes(b"\xff")

    assert read_plug(path, _NOW) is None


def test_read_plug_returns_none_for_excessively_nested_json(tmp_path: Path) -> None:
    """Excessively nested JSON is ignored without exposing a recursion error."""
    path = tmp_path / "plug.json"
    nested = "[" * 100_000 + "0" + "]" * 100_000
    path.write_text(
        f'{{"watts": 183.4, "time": 1798286400, "nested": {nested}}}',
        encoding="utf-8",
    )

    assert read_plug(path, _NOW) is None


def test_read_plug_rejects_numbers_that_cannot_be_converted_to_float(tmp_path: Path) -> None:
    """An excessively large JSON integer is not a usable float measurement."""
    path = tmp_path / "plug.json"
    huge_integer = "1" + "0" * 400
    path.write_text(f'{{"watts": {huge_integer}, "time": 1798286400}}', encoding="utf-8")

    assert read_plug(path, _NOW) is None
