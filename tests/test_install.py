"""Tests for the one-command installer using isolated fake commands."""

from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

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
[ "${FAKE_ECHO_COMMANDS:-0}" != "1" ] || printf '%s\\n' "$*" >&2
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
        bots)
            if [ "$FAKE_BOTS_STATUS" -ne 0 ] || [ "${5:-}" = "$FAKE_EMPTY_BOTS_DIR" ]; then
                printf 'No ready bots. Set API_SERVER_ENABLED=true and API_SERVER_KEY in the bot .env; use different API_SERVER_PORT values for multiple bots.\\n'
                exit 1
            fi
            printf 'Ready bots:\\nbot-one: 8645\\n'
            ;;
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
            "FAKE_BOTS_STATUS": "0",
            "FAKE_EMPTY_BOTS_DIR": "",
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


def _run_interactive(harness: InstallHarness, input_text: str) -> subprocess.CompletedProcess[str]:
    """Run the installer with a real pseudo-terminal and scripted answers."""
    script = shutil.which("script")
    if script is None:
        raise RuntimeError("script utility is required")
    return subprocess.run(
        [script, "-q", "-e", "-c", shlex.quote(str(harness.script)), "/dev/null"],
        input=input_text,
        env=harness.env,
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
    assert "Ready bots:\nbot-one: 8645\n" in result.stdout
    assert "Directory with your bots" not in result.stdout
    assert "Use these bots? [Y/n]" not in result.stdout
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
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
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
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
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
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
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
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
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        TAILSCALE_STATUS_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
    assert TAILSCALE_COMMAND not in commands


def test_install_with_folder_without_ready_bots_stops_before_init(tmp_path: Path) -> None:
    """A supplied folder with no ready bots never reaches init or systemd."""
    harness = _make_harness(tmp_path)
    bots_dir = harness.script.parent / "empty bots"
    harness.env["FAKE_BOTS_STATUS"] = "1"
    result = _run_install(harness, bots_dir)
    assert result.returncode == 1
    assert _commands(harness.log) == [
        PIP_COMMAND,
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
    ]
    assert not (harness.home / ".config" / "roost" / "roost.toml").exists()


@pytest.mark.parametrize("argument", [None, ""], ids=["missing", "empty"])
def test_install_without_argument_without_tty_fails_immediately(tmp_path: Path, argument: str | None) -> None:
    """Missing and empty folder arguments fail before reading an open stdin pipe."""
    harness = _make_harness(tmp_path)
    command = [str(harness.script)] + ([] if argument is None else [argument])
    with subprocess.Popen(
        command,
        env=harness.env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            pytest.fail("The installer waited for input without a folder argument")
    assert process.returncode == 1
    assert stdout == ""
    assert stderr == "Error: Directory with your bots is required when no terminal is available.\n"
    assert not harness.log.exists()


@pytest.mark.parametrize("use_fallback", [False, True])
def test_interactive_enter_accepts_hermes_proposal(tmp_path: Path, use_fallback: bool) -> None:
    """Enter accepts HERMES_HOME or an existing ~/.hermes fallback."""
    harness = _make_harness(tmp_path)
    if use_fallback:
        proposed = harness.home / ".hermes"
        harness.env["HERMES_HOME"] = ""
    else:
        proposed = harness.script.parent / "hermes home"
        harness.env["HERMES_HOME"] = str(proposed)
    proposed.mkdir()
    bots_command = f"venv-python|-m|roost|bots|--bots-dir|{proposed}"
    init_command = f"venv-python|-m|roost|init|--bots-dir|{proposed}"
    confirmation = "Use these bots? [Y/n]"
    harness.env["FAKE_ECHO_COMMANDS"] = "1"
    result = _run_interactive(harness, "\n\nn\n")
    assert result.returncode == 0
    assert f"Directory with your bots [{proposed}]" in result.stdout
    assert confirmation in result.stdout
    assert _commands(harness.log)[1:3] == [bots_command, init_command]
    assert result.stdout.index("roost bots") < result.stdout.index(confirmation) < result.stdout.index("roost init")


@pytest.mark.parametrize("reject", [True, False])
def test_interactive_retry_returns_to_folder_prompt(tmp_path: Path, reject: bool) -> None:
    """Rejection and no-ready results repeat folder selection before one init."""
    harness = _make_harness(tmp_path)
    first = harness.script.parent / "first bots"
    second = harness.script.parent / "second bots"
    if reject:
        input_text = f"{first}\nn\n{second}\ny\nn\n"
        confirmation_count = 2
    else:
        harness.env["FAKE_EMPTY_BOTS_DIR"] = str(first)
        input_text = f"{first}\n{second}\ny\nn\n"
        confirmation_count = 1
    result = _run_interactive(harness, input_text)
    assert result.returncode == 0
    assert result.stdout.count("Directory with your bots") == 2
    assert result.stdout.count("Use these bots? [Y/n]") == confirmation_count
    commands = _commands(harness.log)
    bots_commands = [line for line in commands if "|roost|bots|" in line]
    init_commands = [line for line in commands if "|roost|init|" in line]
    assert bots_commands == [
        f"venv-python|-m|roost|bots|--bots-dir|{first}",
        f"venv-python|-m|roost|bots|--bots-dir|{second}",
    ]
    assert init_commands == [f"venv-python|-m|roost|init|--bots-dir|{second}"]
    assert commands.index(bots_commands[0]) < commands.index(bots_commands[1]) < commands.index(init_commands[0])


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
        f"venv-python|-m|roost|bots|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|init|--bots-dir|{bots_dir}",
        f"venv-python|-m|roost|service|--config|{config}",
        DAEMON_COMMAND,
        ENABLE_COMMAND,
        RESTART_COMMAND,
        f"venv-python|-m|roost|check|--config|{config}",
    ]
