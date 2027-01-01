"""Tests for the one-command installer using isolated fake commands."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = ROOT / "install.sh"

FAKE_PYTHON3 = """#!/bin/sh
{
    printf 'python3'
    for arg in "$@"; do
        printf '|%s' "$arg"
    done
    printf '\\n'
} >> "$CALL_LOG"
if [ "$1" = "-c" ]; then
    exit "$FAKE_PYTHON_VERSION_STATUS"
fi
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
    mkdir -p .venv/bin
    if [ "$FAKE_VENV_STATUS" -ne 0 ]; then
        cp "$FAKE_BROKEN_VENV_PYTHON" .venv/bin/python
    else
        cp "$FAKE_VENV_PYTHON" .venv/bin/python
    fi
    chmod +x .venv/bin/python
    exit "$FAKE_VENV_STATUS"
fi
exit 0
"""

FAKE_VENV_PYTHON = """#!/bin/sh
{
    printf 'venv-python'
    for arg in "$@"; do
        printf '|%s' "$arg"
    done
    printf '\\n'
} >> "$CALL_LOG"
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
    exit 0
fi
if [ "$1" = "-m" ] && [ "$2" = "roost" ]; then
    case "$3" in
        init)
            if [ "$FAKE_INIT_STATUS" -ne 0 ]; then
                exit "$FAKE_INIT_STATUS"
            fi
            mkdir -p "$HOME/.config/roost"
            printf 'port = 8650\\n' > "$HOME/.config/roost/roost.toml"
            ;;
        service)
            mkdir -p "$HOME/.config/systemd/user"
            printf '[Unit]\\n' > "$HOME/.config/systemd/user/roost.service"
            ;;
        check)
            ;;
    esac
fi
exit 0
"""

FAKE_BROKEN_VENV_PYTHON = """#!/bin/sh
{
    printf 'venv-python'
    for arg in "$@"; do
        printf '|%s' "$arg"
    done
    printf '\\n'
} >> "$CALL_LOG"
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
    exit 1
fi
exit 0
"""

FAKE_TAILSCALE = """#!/bin/sh
{
    printf 'tailscale'
    for arg in "$@"; do
        printf '|%s' "$arg"
    done
    printf '\\n'
} >> "$CALL_LOG"
if [ "$1" = "status" ]; then
    exit "$FAKE_TAILSCALE_STATUS"
fi
if [ "$1" = "serve" ]; then
    exit "$FAKE_TAILSCALE_SERVE_STATUS"
fi
exit 0
"""

PIP_VERSION_COMMAND = "venv-python|-m|pip|--version"
PIP_COMMAND = "venv-python|-m|pip|install|--quiet|--disable-pip-version-check|--upgrade|."
DAEMON_COMMAND = "systemctl|--user|daemon-reload"
ENABLE_COMMAND = "systemctl|--user|enable|--quiet|roost"
RESTART_COMMAND = "systemctl|--user|restart|roost"
TAILSCALE_STATUS_COMMAND = "tailscale|status"
TAILSCALE_COMMAND = "tailscale|serve|--bg|--tcp|8650|tcp://127.0.0.1:8650"


@dataclass
class InstallHarness:
    """Isolated paths and environment for one installer test."""

    script: Path
    home: Path
    log: Path
    env: dict[str, str]


def _write_executable(path: Path, text: str) -> None:
    """Write one fake executable."""
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _fake_command(name: str, status: str) -> str:
    """Build a command double that records its arguments."""
    return f"""#!/bin/sh
{{
    printf '{name}'
    for arg in "$@"; do
        printf '|%s' "$arg"
    done
    printf '\\n'
}} >> "$CALL_LOG"
exit {status}
"""


def _make_harness(tmp_path: Path, include_tailscale: bool = True) -> InstallHarness:
    """Copy the installer and create fake commands in an isolated directory."""
    root = tmp_path / "installer with space"
    root.mkdir()
    script = root / "install.sh"
    script.write_bytes(INSTALL_SCRIPT.read_bytes())
    script.chmod(0o755)
    bin_dir = root / "fake bin"
    bin_dir.mkdir()
    home = root / "home"
    home.mkdir()
    log = root / "calls.log"
    fake_venv = root / "fake venv python"
    fake_broken_venv = root / "fake broken venv python"
    _write_executable(fake_venv, FAKE_VENV_PYTHON)
    _write_executable(fake_broken_venv, FAKE_BROKEN_VENV_PYTHON)
    _write_executable(bin_dir / "python3", FAKE_PYTHON3)
    _write_executable(bin_dir / "systemctl", _fake_command("systemctl", "0"))
    if include_tailscale:
        _write_executable(bin_dir / "tailscale", FAKE_TAILSCALE)
    for tool in ("bash", "dirname", "readlink", "sed", "head", "mkdir", "cp", "chmod"):
        tool_path = shutil.which(tool)
        if tool_path is None:
            raise FileNotFoundError(tool)
        os.symlink(tool_path, bin_dir / tool)

    env = os.environ.copy()
    env.update(
        {
            "PATH": str(bin_dir),
            "HOME": str(home),
            "CALL_LOG": str(log),
            "FAKE_VENV_PYTHON": str(fake_venv),
            "FAKE_BROKEN_VENV_PYTHON": str(fake_broken_venv),
            "FAKE_PYTHON_VERSION_STATUS": "0",
            "FAKE_VENV_STATUS": "0",
            "FAKE_INIT_STATUS": "0",
            "FAKE_TAILSCALE_STATUS": "0",
            "FAKE_TAILSCALE_SERVE_STATUS": "0",
        }
    )
    return InstallHarness(script=script, home=home, log=log, env=env)


def _run_install(harness: InstallHarness, bots_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run the copied installer without interactive input."""
    return subprocess.run(
        [str(harness.script), str(bots_dir)],
        env=harness.env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def _commands(log: Path) -> list[str]:
    """Return logged installation commands, including the pip health check."""
    prefixes = (
        "venv-python|-m|pip|",
        "venv-python|-m|roost|",
        "systemctl|",
        "tailscale|",
    )
    return [line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith(prefixes)]


def test_install_script_is_executable() -> None:
    """The installer can be run directly from the repository."""
    assert os.access(INSTALL_SCRIPT, os.X_OK)


def test_first_install_runs_commands_in_order(tmp_path: Path) -> None:
    """A first run initializes settings and starts the service in order."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"
    unit = harness.home / ".config" / "systemd" / "user" / "roost.service"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 0
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
    assert "python3|-m|venv|--clear|.venv" in harness.log.read_text(encoding="utf-8")
    assert config.read_text(encoding="utf-8") == "port = 8650\n"
    assert unit.read_text(encoding="utf-8") == "[Unit]\n"


def test_second_install_preserves_settings_and_skips_initialization(tmp_path: Path) -> None:
    """A second run updates the service without replacing saved settings."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"
    first = _run_install(harness, bots_dir)
    assert first.returncode == 0
    config.write_text("port = 8650\n# preserved\n", encoding="utf-8")
    harness.log.write_text("", encoding="utf-8")

    second = _run_install(harness, bots_dir)

    assert second.returncode == 0
    assert _commands(harness.log) == [
        PIP_VERSION_COMMAND,
        PIP_COMMAND,
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
    assert "python3|-m|venv" not in harness.log.read_text(encoding="utf-8")
    assert config.read_text(encoding="utf-8") == "port = 8650\n# preserved\n"


def test_broken_venv_is_recreated_on_retry(tmp_path: Path) -> None:
    """A failed venv creation stops cleanly and a later run repairs it."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"
    harness.env["FAKE_VENV_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 1
    assert result.stderr == (
        "Error: Python could not create .venv. On Debian or Ubuntu run: "
        "sudo apt install python3-venv, then run ./install.sh again.\n"
    )
    assert harness.log.read_text(encoding="utf-8").splitlines() == [
        "python3|-c|import sys; sys.exit(sys.version_info < (3, 12))",
        "python3|-m|venv|--clear|.venv",
    ]
    assert _commands(harness.log) == []

    harness.env["FAKE_VENV_STATUS"] = "0"
    harness.log.write_text("", encoding="utf-8")

    second = _run_install(harness, bots_dir)

    assert second.returncode == 0
    raw_log = harness.log.read_text(encoding="utf-8").splitlines()
    assert "python3|-m|venv|--clear|.venv" in raw_log
    assert _commands(harness.log) == [
        PIP_VERSION_COMMAND,
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]


def test_init_failure_stops_before_systemctl(tmp_path: Path) -> None:
    """An initialization error prevents all service commands."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    harness.env["FAKE_INIT_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 1
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
    ]


def test_old_python_is_rejected_before_installation(tmp_path: Path) -> None:
    """Python older than 3.12 produces the required error and no commands."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    harness.env["FAKE_PYTHON_VERSION_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 1
    assert "Python 3.12 or newer is required" in result.stderr
    assert harness.log.read_text(encoding="utf-8").splitlines() == [
        "python3|-c|import sys; sys.exit(sys.version_info < (3, 12))"
    ]


def test_tailscale_failure_prints_sudo_command_and_continues(tmp_path: Path) -> None:
    """Tailscale serve failure leaves a sudo instruction and does not stop installation."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"
    harness.env["FAKE_TAILSCALE_SERVE_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 0
    assert (
        "Tailscale was not set up. Run this yourself: sudo tailscale serve --bg --tcp 8650 " "tcp://127.0.0.1:8650"
    ) in result.stdout
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]


def test_tailscale_status_failure_prints_sign_in_message_and_skips_serve(tmp_path: Path) -> None:
    """A failed status check skips serve and continues the installation."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"
    harness.env["FAKE_TAILSCALE_STATUS"] = "1"

    result = _run_install(harness, bots_dir)
    commands = _commands(harness.log)

    assert result.returncode == 0
    assert (
        "Tailscale is not signed in or is turned off. Run: sudo tailscale up, then run ./install.sh again."
        in result.stdout.splitlines()
    )
    assert "sudo tailscale serve" not in result.stdout
    assert commands == [
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
    assert TAILSCALE_COMMAND not in commands


def test_missing_tailscale_prints_install_message_and_continues(tmp_path: Path) -> None:
    """Missing Tailscale prints an installation instruction and skips serve."""
    harness = _make_harness(tmp_path, include_tailscale=False)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "roost" / "roost.toml"

    assert harness.env["PATH"] == str(harness.script.parent / "fake bin")
    result = _run_install(harness, bots_dir)

    assert result.returncode == 0
    assert (
        "Tailscale is not installed. Install it and sign in, then run ./install.sh again." in result.stdout.splitlines()
    )
    assert "sudo tailscale" not in result.stdout
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
