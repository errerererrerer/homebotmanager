"""Tests for safe systemd user service unit creation."""

import stat
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from roost.__main__ import main
from roost.config import Settings
from roost.service_unit import create_service_unit, render_service_unit


def _settings(tmp_path: Path) -> Settings:
    """Build valid settings for CLI tests."""
    return Settings(
        port=8650,
        host="127.0.0.1",
        state_dir=tmp_path / "state",
        bots_dir=tmp_path / "bots",
        models=(),
    )


def test_render_service_unit_contains_required_directives() -> None:
    """The unit runs the current Python with the requested config and package directory."""
    config = Path("/tmp/roost.toml")
    package_dir = Path("/opt/roost/roost")

    text = render_service_unit(config, package_dir)

    assert text.startswith("[Unit]\nDescription=Roost server\nAfter=network.target\n")
    assert "[Service]\nType=simple\n" in text
    assert f'ExecStart="{sys.executable}" -m roost serve --config "{config}"\n' in text
    assert f"WorkingDirectory={package_dir.parent}\n" in text
    assert "Restart=on-failure\n" in text
    assert "KillMode=process\n" in text
    assert "UMask=0077\n" in text
    assert "NoNewPrivileges=yes\n" in text
    assert text.endswith("[Install]\nWantedBy=default.target\n")


def test_render_service_unit_escapes_systemd_characters() -> None:
    """ExecStart stays quoted while WorkingDirectory escapes only percent signs."""
    config = Path('/tmp/a b%$"file.toml')
    package_dir = Path('/tmp/work dir%\\$"$/roost')

    text = render_service_unit(config, package_dir)

    escaped_config = "/tmp/a b%%$$" + '\\"' + "file.toml"
    expected_working = '/tmp/work dir%%\\$"$'
    assert f'--config "{escaped_config}"' in text
    assert f"WorkingDirectory={expected_working}\n" in text


@pytest.mark.parametrize("path_kind", ["config", "package"])
@pytest.mark.parametrize("line_break", ["\n", "\r"])
def test_render_service_unit_rejects_line_breaks(tmp_path: Path, path_kind: str, line_break: str) -> None:
    """Both service paths reject newlines and carriage returns."""
    config = tmp_path / "config.toml"
    package_dir = tmp_path / "package" / "roost"
    if path_kind == "config":
        config = tmp_path / f"config{line_break}.toml"
    else:
        package_dir = tmp_path / f"package{line_break}" / "roost"

    with pytest.raises(ValueError, match="line break"):
        render_service_unit(config, package_dir)


@pytest.mark.parametrize("line_break", ["\n", "\r"])
def test_create_service_unit_rejects_line_break_without_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line_break: str
) -> None:
    """An invalid config path fails before creating the service file."""
    monkeypatch.setenv("HOME", str(tmp_path))
    service_path = tmp_path / ".config" / "systemd" / "user" / "roost.service"

    with pytest.raises(ValueError, match="line break"):
        create_service_unit(tmp_path / f"config{line_break}.toml")

    assert not service_path.exists()


def test_create_service_unit_writes_private_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The default user unit is created atomically with private permissions."""
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "config dir" / "roost.toml"

    path = create_service_unit(config)

    assert path == tmp_path / ".config" / "systemd" / "user" / "roost.service"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert f'--config "{config}"' in path.read_text(encoding="utf-8")


def test_create_service_unit_preserves_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An existing unit is never replaced."""
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".config" / "systemd" / "user" / "roost.service"
    path.parent.mkdir(parents=True)
    path.write_text("original\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        create_service_unit(tmp_path / "roost.toml")

    assert path.read_text(encoding="utf-8") == "original\n"


def test_service_cli_prints_only_reload_and_enable_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The service command only prints the two manual systemctl next steps."""
    settings = _settings(tmp_path)
    service_path = tmp_path / "roost.service"
    with (
        patch("roost.__main__.load_settings", return_value=settings),
        patch("roost.__main__.create_service_unit", return_value=service_path),
    ):
        result = main(["service", "--config", str(tmp_path / "roost.toml")])

    captured = capsys.readouterr()
    assert result == 0
    assert captured.out == "systemctl --user daemon-reload\nsystemctl --user enable --now roost\n"
    assert captured.err == ""


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileExistsError(), "Service file already exists\n"),
        (OSError(), "Service error: cannot create service file\n"),
    ],
)
def test_service_cli_reports_creation_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], error: Exception, message: str
) -> None:
    """Existing files and write errors return one without printing next commands."""
    with (
        patch("roost.__main__.load_settings", return_value=_settings(tmp_path)),
        patch("roost.__main__.create_service_unit", side_effect=error),
    ):
        result = main(["service", "--config", str(tmp_path / "roost.toml")])

    captured = capsys.readouterr()
    assert result == 1
    assert captured.out == ""
    assert captured.err == message
