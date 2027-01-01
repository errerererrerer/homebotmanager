"""Tests for secret-free settings and environment checks."""

import json
import os
import subprocess
from pathlib import Path
from subprocess import DEVNULL
from unittest.mock import Mock, patch

import pytest

from roost.bots import BotStatus
from roost.config import BotConfig, ModelConfig, Settings
from roost.doctor import _tailscale_line, check_settings
from roost.__main__ import main


def _settings(
    tmp_path: Path,
    bots_dir: Path | None = None,
    state_dir: Path | None = None,
    models: tuple[ModelConfig, ...] | None = (),
) -> Settings:
    """Build valid settings with one bot and no default model scripts."""
    return Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=bots_dir if bots_dir is not None else tmp_path / "bots",
        state_dir=state_dir if state_dir is not None else tmp_path / "state",
        bots=(BotConfig(name="bot-one", port=8645, label="One"),),
        models=models,
    )


def _registry(*states: str) -> Mock:
    """Return a registry mock with the requested health states."""
    registry = Mock()
    registry.statuses.return_value = [
        BotStatus(name=f"bot-{index}", state=state, tasks=None) for index, state in enumerate(states, start=1)
    ]
    return registry


def _completed(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Build one tailscale subprocess result."""
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout)


def _tailscale_result(
    dns_name: str = "pc.example.ts.net.", returncode: int = 0, backend_state: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Build one tailscale JSON result with an optional backend state."""
    payload: dict[str, object] = {"Self": {"DNSName": dns_name}}
    if backend_state is not None:
        payload["BackendState"] = backend_state
    return subprocess.CompletedProcess(args=["tailscale"], returncode=returncode, stdout=json.dumps(payload))


def test_check_settings_reports_healthy_environment(tmp_path: Path) -> None:
    """Healthy directories, bots, models and Tailscale produce OK lines and an address."""
    bots_dir = tmp_path / "bots"
    state_dir = tmp_path / "state"
    bots_dir.mkdir()
    state_dir.mkdir()
    (bots_dir / "bot-one.env").write_text("API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n", encoding="utf-8")
    executable = tmp_path / "switch.sh"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    model = ModelConfig(id="test", label="Test", service="test.service", command=(str(executable),))
    settings = _settings(tmp_path, bots_dir=bots_dir, state_dir=state_dir, models=(model,))
    runner = Mock(return_value=_tailscale_result())
    lines = check_settings(settings, runner, registry=_registry("running"))
    assert lines == [
        f"OK Bots directory: {bots_dir}",
        f"OK State directory: {state_dir}",
        "OK Bot bot-1: running",
        "OK Model test: executable",
        "OK Tailscale address: http://pc.example.ts.net:8650",
    ]
    assert "secret" not in "\n".join(lines)
    assert runner.call_args.args[0] == ["tailscale", "status", "--json"]
    assert runner.call_args.kwargs == {"stdin": DEVNULL, "capture_output": True, "text": True, "timeout": 5.0}


def test_check_settings_warns_for_stopped_and_unresponsive_bots(tmp_path: Path) -> None:
    """Stopped and unresponsive bots are warnings without failing the check."""
    (tmp_path / "bots").mkdir()
    (tmp_path / "state").mkdir()
    runner = Mock(return_value=_tailscale_result())
    lines = check_settings(_settings(tmp_path), runner, registry=_registry("stopped", "unresponsive"))
    assert lines[2:4] == [
        "WARN Bot bot-1: stopped; check that the bot service is running",
        "WARN Bot bot-2: unresponsive; check the bot API key and endpoint",
    ]
    assert not any(line.startswith("FAIL") for line in lines)


def test_check_settings_warns_for_missing_bot_key(tmp_path: Path) -> None:
    """A missing bot key gives file-specific advice without exposing file contents."""
    bots_dir = tmp_path / "bots"
    state_dir = tmp_path / "state"
    bots_dir.mkdir()
    state_dir.mkdir()
    secret = "do-not-expose"
    (bots_dir / "bot-one.env").write_text(
        f"API_SERVER_KEY=\nAPI_SERVER_PORT=8645\nPRIVATE_VALUE={secret}\n", encoding="utf-8"
    )
    settings = _settings(tmp_path, bots_dir=bots_dir, state_dir=state_dir)
    runner = Mock(return_value=_tailscale_result())

    lines = check_settings(settings, runner)

    env_path = bots_dir / "bot-one.env"
    assert lines == [
        f"OK Bots directory: {bots_dir}",
        f"OK State directory: {state_dir}",
        f"WARN Bot bot-one: API_SERVER_KEY is missing; set API_SERVER_KEY in {env_path}",
        "OK Tailscale address: http://pc.example.ts.net:8650",
    ]
    assert secret not in "\n".join(lines)


@pytest.mark.parametrize("case", ["missing-bots", "non-executable"])
def test_check_settings_fails_missing_bots_directory_and_model_executable(tmp_path: Path, case: str) -> None:
    """Missing directories and non-executable model commands are failures."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    executable = tmp_path / "switch.sh"
    if case == "non-executable":
        executable.write_text("#!/bin/sh\n", encoding="utf-8")
        executable.chmod(0o644)
    model = ModelConfig(id="test", label="Test", service="test.service", command=(str(executable),))
    if case != "missing-bots":
        (tmp_path / "bots").mkdir()
    settings = _settings(tmp_path, state_dir=state_dir, models=(model,))
    runner = Mock(return_value=_tailscale_result())
    lines = check_settings(settings, runner, registry=_registry("running"))
    if case == "missing-bots":
        assert lines[0] == f"FAIL Bots directory: {tmp_path / 'bots'} does not exist"
    assert lines[3] == "FAIL Model test: command is not executable"
    assert any(line.startswith("FAIL") for line in lines)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("missing", "OK State directory: {state_dir}"),
        ("unwritable", "FAIL State directory: {state_dir} is not writable or creatable"),
        ("write-only", "FAIL State directory: {state_dir} is not writable or creatable"),
        ("dangling", "FAIL State directory: {state_dir} is not writable or creatable"),
    ],
)
def test_check_settings_state_directory(tmp_path, case, expected) -> None:
    """State checks do not create missing paths and reject unsafe existing paths."""
    (tmp_path / "bots").mkdir()
    state_dir = tmp_path / case / "state"
    if case == "unwritable":
        state_dir.mkdir(parents=True)
    elif case == "write-only":
        state_dir.parent.mkdir()
    elif case == "dangling":
        state_dir.parent.symlink_to(tmp_path / "missing")
    runner = Mock(return_value=_tailscale_result())
    if case == "missing":
        lines = check_settings(_settings(tmp_path, state_dir=state_dir), runner, registry=_registry("running"))
    else:
        with patch(
            "roost.doctor.os.access",
            side_effect=lambda _path, mode: case != "unwritable" and mode == os.W_OK,
        ):
            lines = check_settings(_settings(tmp_path, state_dir=state_dir), runner, registry=_registry("running"))
    assert lines[1] == expected.format(state_dir=state_dir)
    if case == "missing":
        assert not state_dir.exists()
        assert not state_dir.parent.exists()


@pytest.mark.parametrize(
    ("result", "failure", "expected"),
    [
        (None, FileNotFoundError(), "WARN Tailscale: not installed; install it, then run sudo tailscale up"),
        (
            None,
            subprocess.TimeoutExpired(cmd=["tailscale"], timeout=5.0),
            "WARN Tailscale: install and enable Tailscale, then run tailscale status",
        ),
        (None, OSError("status failed"), "WARN Tailscale: install and enable Tailscale, then run tailscale status"),
        (
            None,
            subprocess.SubprocessError("status failed"),
            "WARN Tailscale: install and enable Tailscale, then run tailscale status",
        ),
        (_completed("", 1), None, "WARN Tailscale: install and enable Tailscale, then run tailscale status"),
        (_completed("not json"), None, "WARN Tailscale: install and enable Tailscale, then run tailscale status"),
        (_completed("null"), None, "WARN Tailscale: install and enable Tailscale, then run tailscale status"),
        (_completed('{"Self": {}}'), None, "WARN Tailscale: install and enable Tailscale, then run tailscale status"),
        (
            _completed('{"Self": "missing"}'),
            None,
            "WARN Tailscale: install and enable Tailscale, then run tailscale status",
        ),
        (
            _completed('{"Self": {"DNSName": "pc.example.com"}}'),
            None,
            "WARN Tailscale: install and enable Tailscale, then run tailscale status",
        ),
        (
            _tailscale_result(returncode=1, backend_state="Running"),
            None,
            "WARN Tailscale: install and enable Tailscale, then run tailscale status",
        ),
    ],
)
def test_check_settings_warns_for_unsuccessful_tailscale(tmp_path, result, failure, expected) -> None:
    """Failed, unavailable and malformed Tailscale responses produce a safe warning."""
    (tmp_path / "bots").mkdir()
    (tmp_path / "state").mkdir()
    runner = Mock(return_value=result, side_effect=failure)
    lines = check_settings(_settings(tmp_path), runner, registry=_registry("running"))
    assert lines[-1] == expected
    assert runner.call_count == 1


@pytest.mark.parametrize(
    ("backend_state", "returncode", "expected"),
    [
        ("NeedsLogin", 0, "WARN Tailscale: not signed in; run sudo tailscale up"),
        ("NeedsLogin", 1, "WARN Tailscale: not signed in; run sudo tailscale up"),
        ("NoState", 0, "WARN Tailscale: not signed in; run sudo tailscale up"),
        ("NoState", 1, "WARN Tailscale: not signed in; run sudo tailscale up"),
        ("Stopped", 0, "WARN Tailscale: turned off; run sudo tailscale up"),
        ("Stopped", 1, "WARN Tailscale: turned off; run sudo tailscale up"),
    ],
)
def test_tailscale_line_recognizes_backend_state(
    tmp_path: Path, backend_state: str, returncode: int, expected: str
) -> None:
    """Recognized states take precedence over exit status and address validation."""
    runner = Mock(return_value=_tailscale_result(returncode=returncode, backend_state=backend_state))

    line = _tailscale_line(_settings(tmp_path), runner)

    assert line == expected
    assert runner.call_count == 1
    runner.assert_called_once_with(
        ["tailscale", "status", "--json"],
        stdin=DEVNULL,
        capture_output=True,
        text=True,
        timeout=5.0,
    )


def test_tailscale_line_keeps_running_address(tmp_path: Path) -> None:
    """A running backend with a valid DNS name keeps the address line."""
    runner = Mock(return_value=_tailscale_result(backend_state="Running"))

    line = _tailscale_line(_settings(tmp_path), runner)

    assert line == "OK Tailscale address: http://pc.example.ts.net:8650"
    assert runner.call_count == 1


@pytest.mark.parametrize(
    ("lines", "expected", "error"),
    [
        (["OK Bots directory: ready"], 0, None),
        (["WARN Tailscale: install and enable Tailscale"], 0, None),
        (["OK Bots directory: ready", "FAIL Model test: command is not executable"], 1, None),
        (None, 1, ValueError("invalid")),
    ],
)
def test_check_cli_prints_lines_and_uses_fail_exit_status(tmp_path, capsys, lines, expected, error) -> None:
    """The check command prints diagnostics and returns the documented status."""
    with (
        patch("roost.__main__.load_settings", return_value=_settings(tmp_path), side_effect=error),
        patch("roost.__main__.check_settings", return_value=lines),
    ):
        result = main(["check", "--config", str(tmp_path / "roost.toml")])

    captured = capsys.readouterr()
    expected_output = (
        f"FAIL Configuration: {error}\n" if error is not None else "".join(f"{line}\n" for line in lines or [])
    )
    assert result == expected
    assert captured.out == expected_output
    assert captured.err == ""


@pytest.mark.parametrize("config_value", ["roost.toml", "~/roost.toml"])
def test_check_cli_normalizes_config_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config_value: str,
) -> None:
    """The CLI makes relative and home config paths absolute before loading."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    with (
        patch("roost.__main__.load_settings", return_value=_settings(tmp_path)) as load,
        patch("roost.__main__.check_settings", return_value=["OK Bots directory: ready"]),
    ):
        result = main(["check", "--config", config_value])

    captured = capsys.readouterr()
    assert result == 0
    assert captured.out == "OK Bots directory: ready\n"
    assert captured.err == ""
    load.assert_called_once_with(tmp_path / "roost.toml")
