"""Tests for the one-command installer using isolated fake commands."""

from dataclasses import dataclass
import os
from pathlib import Path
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
    cp "$FAKE_VENV_PYTHON" .venv/bin/python
    chmod +x .venv/bin/python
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
if [ "$1" = "-m" ] && [ "$2" = "homebotmanager" ]; then
    case "$3" in
        init)
            if [ "$FAKE_INIT_STATUS" -ne 0 ]; then
                exit "$FAKE_INIT_STATUS"
            fi
            mkdir -p "$HOME/.config/homebotmanager"
            printf 'port = 8650\\n' > "$HOME/.config/homebotmanager/homebotmanager.toml"
            ;;
        service)
            mkdir -p "$HOME/.config/systemd/user"
            printf '[Unit]\\n' > "$HOME/.config/systemd/user/homebotmanager.service"
            ;;
        check)
            ;;
    esac
fi
exit 0
"""

PIP_COMMAND = "venv-python|-m|pip|install|--quiet|--disable-pip-version-check|--upgrade|."
DAEMON_COMMAND = "systemctl|--user|daemon-reload"
ENABLE_COMMAND = "systemctl|--user|enable|--quiet|homebotmanager"
RESTART_COMMAND = "systemctl|--user|restart|homebotmanager"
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


def _make_harness(tmp_path: Path) -> InstallHarness:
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
    _write_executable(fake_venv, FAKE_VENV_PYTHON)
    _write_executable(bin_dir / "python3", FAKE_PYTHON3)
    _write_executable(bin_dir / "systemctl", _fake_command("systemctl", "0"))
    _write_executable(bin_dir / "tailscale", _fake_command("tailscale", '"$FAKE_TAILSCALE_STATUS"'))

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(home),
            "CALL_LOG": str(log),
            "FAKE_VENV_PYTHON": str(fake_venv),
            "FAKE_PYTHON_VERSION_STATUS": "0",
            "FAKE_INIT_STATUS": "0",
            "FAKE_TAILSCALE_STATUS": "0",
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
    """Return installation commands, excluding version and venv setup."""
    prefixes = (
        "venv-python|-m|pip|",
        "venv-python|-m|homebotmanager|",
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
    config = harness.home / ".config" / "homebotmanager" / "homebotmanager.toml"
    unit = harness.home / ".config" / "systemd" / "user" / "homebotmanager.service"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 0
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|homebotmanager|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|homebotmanager|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|homebotmanager|check|--config|{config}",
    ]
    assert config.read_text(encoding="utf-8") == "port = 8650\n"
    assert unit.read_text(encoding="utf-8") == "[Unit]\n"


def test_second_install_preserves_settings_and_skips_initialization(tmp_path: Path) -> None:
    """A second run updates the service without replacing saved settings."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "homebotmanager" / "homebotmanager.toml"
    first = _run_install(harness, bots_dir)
    assert first.returncode == 0
    config.write_text("port = 8650\n# preserved\n", encoding="utf-8")
    harness.log.write_text("", encoding="utf-8")

    second = _run_install(harness, bots_dir)

    assert second.returncode == 0
    assert _commands(harness.log) == [
        PIP_COMMAND,
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|homebotmanager|check|--config|{config}",
    ]
    assert config.read_text(encoding="utf-8") == "port = 8650\n# preserved\n"


def test_init_failure_stops_before_systemctl(tmp_path: Path) -> None:
    """An initialization error prevents all service commands."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    harness.env["FAKE_INIT_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 1
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|homebotmanager|init|--bots-dir|{bots_dir}",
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
    """Tailscale failure leaves a sudo instruction and does not stop installation."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "bots with space"
    config = harness.home / ".config" / "homebotmanager" / "homebotmanager.toml"
    harness.env["FAKE_TAILSCALE_STATUS"] = "1"

    result = _run_install(harness, bots_dir)

    assert result.returncode == 0
    assert (
        "Tailscale was not set up. Run this yourself: sudo tailscale serve --bg --tcp 8650 " "tcp://127.0.0.1:8650"
    ) in result.stdout
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|homebotmanager|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|homebotmanager|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_COMMAND,
        f"venv-python|-m|homebotmanager|check|--config|{config}",
    ]
