"""Tests for bot discovery and safe initial configuration creation."""

import json
import logging
from pathlib import Path
import shlex
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from unittest.mock import Mock, call, patch

import pytest
from test_messages import _create_database as _create_message_database
from test_messages import _row as _message_row
from test_model_speed import FakeResponse

from roost.bot_paths import bot_database, bot_directory, bot_env_path, is_hermes_layout, read_env
from roost.bots import BotRegistry
from roost.config import BotConfig, ModelConfig, Settings, load_settings
from roost.__main__ import main
from roost.delivery import BotFiles, ChatFile
from roost.doctor import check_settings
from roost.files import PhoneFiles
from roost.messages import BotMessage, MessagePage, NoteStyle, NoticeMessagePage, read_messages, read_notice_messages
from roost.response_collector import ResponseCollector
from roost.response_sources import read_bot_rows, read_model_requests
from roost.response_stats import ResponseStore
from roost.response_summary import ResponseSummary
from roost.setup_config import find_bots, init_config, next_commands, write_new_file
from roost.setup_config import SkippedBot, discover_bots, init_config_report
from roost.tokens import TokenUsage, bot_tokens
from roost.telegram import SendResult, TelegramSender


def _write_env(directory: Path, name: str, text: str) -> None:
    """Write one bot environment fixture without exposing its contents."""
    (directory / name).parent.mkdir(parents=True, exist_ok=True)
    for legacy in ("API_SERVER_KEY=secret\n", "planner-secret", "coder-secret"):
        text = text.replace(legacy, legacy.replace("secret", "secret-1234567890"))
    (directory / name).write_text(text, encoding="utf-8")


def _env_text(api_key: str = "1234567890123456", port: int | str | None = 8645, enabled: str | None = None) -> str:
    """Build one valid discovery fixture with optional port and enabled values."""
    values = {"API_SERVER_KEY": api_key, "API_SERVER_PORT": port, "API_SERVER_ENABLED": enabled}
    return "".join(f"{key}={value}\n" for key, value in values.items() if value is not None)


_HERMES_ENV = "API_SERVER_KEY={}\nTELEGRAM_BOT_TOKEN={}\nTELEGRAM_ALLOWED_USERS={}\nPRIVATE_VALUE=do-not-expose\n"
EXPECTED_NO_READY_MESSAGE = (
    "No ready bots. Set API_SERVER_ENABLED=true and API_SERVER_KEY in the bot .env; "
    "use different API_SERVER_PORT values for multiple bots."
)


def _cli_args(bots_dir: Path, state_dir: Path, config_path: Path) -> list[str]:
    """Build one init command with explicit temporary paths."""
    return [
        "init",
        "--bots-dir",
        str(bots_dir),
        "--state-dir",
        str(state_dir),
        "--config",
        str(config_path),
    ]


def test_find_bots_discovers_valid_files_in_name_order(tmp_path: Path) -> None:
    """Valid env files are sorted while incomplete and unsafe files are skipped."""
    _write_env(
        tmp_path,
        "bot-planner.env",
        "API_SERVER_KEY='planner-secret'\nAPI_SERVER_PORT=\"8645\"\n",
    )
    _write_env(
        tmp_path,
        "bot-coder.env",
        "API_SERVER_KEY=\"coder-secret\"\nAPI_SERVER_PORT='8642'\n",
    )
    _write_env(tmp_path, "bot-no-key.env", "API_SERVER_PORT=8651\n")
    _write_env(tmp_path, "bot-no-port.env", "API_SERVER_KEY=secret\n")
    _write_env(tmp_path, "bot-bad-port.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=bad\n")
    _write_env(tmp_path, "Bad Name.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8652\n")
    _write_env(tmp_path, "notes.txt", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8653\n")
    _write_env(tmp_path / "bot-nested.env", "inside.env", _env_text(port=8654))

    assert find_bots(tmp_path) == [
        BotConfig(name="bot-coder", port=8642, label="Coder"),
        BotConfig(name="bot-planner", port=8645, label="Planner"),
    ]
    expected_skipped = [
        SkippedBot("Bad Name", "bad name"),
        SkippedBot("bot-bad-port", "bad port"),
        SkippedBot("bot-no-key", "missing key"),
        SkippedBot("bot-no-port", "same port as bot-coder"),
    ]
    assert discover_bots(tmp_path) == (find_bots(tmp_path), expected_skipped)


def test_discover_bots_uses_shared_env_wrapper(tmp_path: Path) -> None:
    """Discovery delegates environment reads to the required local wrapper."""
    _write_env(tmp_path, "bot-one.env", _env_text())
    values = {"API_SERVER_KEY": "1234567890123456", "API_SERVER_PORT": "8645"}
    with patch("roost.setup_config._read_env", return_value=values) as read_wrapper:
        assert discover_bots(tmp_path) == ([BotConfig(name="bot-one", port=8645, label="One")], [])
    read_wrapper.assert_called_once_with(tmp_path / "bot-one.env")


@pytest.mark.parametrize(
    ("filename", "expected_label"),
    [
        ("bot-my_bot.env", "My bot"),
        ("bot-.env", "bot-"),
        ("bot-" + "a" * 60 + ".env", "bot-" + "a" * 36),
    ],
)
def test_find_bots_derives_and_limits_labels(tmp_path: Path, filename: str, expected_label: str) -> None:
    """Labels use a readable name or a nonblank forty-character fallback."""
    _write_env(tmp_path, filename, "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")

    bots = find_bots(tmp_path)

    assert len(bots) == 1
    assert bots[0].label == expected_label


@pytest.mark.parametrize("raw_port", ["", "bad", "0", "65536", "-1", "true", "12.5", "+8645", "8_645"])
def test_find_bots_skips_invalid_ports(tmp_path: Path, raw_port: str) -> None:
    """Every malformed or out-of-range bot port excludes the file."""
    _write_env(tmp_path, "bot-one.env", f"API_SERVER_KEY=secret\nAPI_SERVER_PORT={raw_port}\n")

    assert not find_bots(tmp_path)


def test_find_bots_skips_unreadable_files(tmp_path: Path) -> None:
    """An env read failure excludes only that file without exposing its error."""
    _write_env(tmp_path, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")

    with patch.object(Path, "read_text", side_effect=OSError("unreadable")):
        assert not find_bots(tmp_path)


def test_find_bots_skips_symlinked_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Only regular env files are discovered; non-candidates stay out of reports."""
    _write_env(tmp_path, "bot-real.env", _env_text(port=8645))
    (tmp_path / "bot-link.env").symlink_to(tmp_path / "bot-real.env")
    _write_env(tmp_path, ".env", _env_text(port=8646))
    _write_env(tmp_path / "folder.env", "inside.env", _env_text(port=8647))

    assert find_bots(tmp_path) == [BotConfig(name="bot-real", port=8645, label="Real")]
    assert discover_bots(tmp_path) == (find_bots(tmp_path), [])
    for name in (".env", "folder.env", "bot-nested.env"):
        isolated = tmp_path / "isolated" / name.removesuffix(".env")
        if name == ".env":
            _write_env(isolated, name, _env_text())
        else:
            _write_env(isolated / name, "inside.env", _env_text())
        assert (discover_bots(isolated), main(["bots", "--bots-dir", str(isolated)])) == (([], []), 1)
        assert capsys.readouterr() == (f"{EXPECTED_NO_READY_MESSAGE}\n", "")


@pytest.mark.parametrize(
    ("filename", "text", "expected_ready", "expected_skipped"),
    [
        ("bot-one.env", "API_SERVER_PORT=8645\n", [], [("bot-one", "missing key")]),
        ("bot-one.env", _env_text("short"), [], [("bot-one", "key too short")]),
        ("bot-one.env", _env_text("1" * 15), [], [("bot-one", "key too short")]),
        ("bot-one.env", _env_text("1" * 16), [("bot-one", 8645, "One")], []),
        ("bot-one.env", _env_text(port="bad"), [], [("bot-one", "bad port")]),
        ("bot-one.env", _env_text(port=None), [("bot-one", 8642, "One")], []),
        ("bot-one.env", _env_text(port=1), [("bot-one", 1, "One")], []),
        ("bot-one.env", _env_text(port=65535), [("bot-one", 65535, "One")], []),
        ("Bad Name.env", _env_text(), [], [("Bad Name", "bad name")]),
        *[
            ("bot-disabled.env", _env_text(enabled=value), [], [("bot-disabled", "API disabled")])
            for value in ("false", "0", "no", "off", "FALSE", "No", "OFF")
        ],
    ],
)
def test_discover_bots_reports_validation_reasons(
    tmp_path: Path,
    filename: str,
    text: str,
    expected_ready: list[tuple[str, int, str]],
    expected_skipped: list[tuple[str, str]],
) -> None:
    """Validation failures and key/port boundaries have exact ready and skip results."""
    _write_env(tmp_path, filename, text)
    ready, skipped = discover_bots(tmp_path)
    assert [(bot.name, bot.port, bot.label) for bot in ready] == expected_ready
    assert [(bot.name, bot.reason) for bot in skipped] == expected_skipped


def test_discover_bots_enforces_twenty_bot_configuration_limit(tmp_path: Path) -> None:
    """The twenty-first otherwise ready bot is skipped without changing order."""
    for index in range(21):
        _write_env(tmp_path, f"bot-{index:02d}.env", _env_text(port=9000 + index))
    ready, skipped = discover_bots(tmp_path)
    assert [bot.name for bot in ready] == [f"bot-{index:02d}" for index in range(20)]
    assert skipped == [SkippedBot("bot-20", "configuration limit")]


def test_discover_bots_hermes_default_profiles_and_reserved_name(tmp_path: Path) -> None:
    """Hermes default works alone and with sorted profiles and a reserved-name failure."""
    for with_profiles in (False, True):
        bots_dir = tmp_path / ("bots with space" if with_profiles else "bots")
        _write_env(bots_dir, ".env", _env_text(port=None))
        (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
        expected, expected_skipped = [BotConfig("default", 8642, "Hermes")], []
        if with_profiles:
            for name, port in (("bot-two", 8646), ("bot-one", 8645), ("default", 9000)):
                _write_env(bots_dir / "profiles" / name, ".env", _env_text(port=port))
            (bots_dir / "profiles" / "empty").mkdir()
            expected += [BotConfig("bot-one", 8645, "One"), BotConfig("bot-two", 8646, "Two")]
            expected_skipped = [SkippedBot("default", "bad name")]
        assert discover_bots(bots_dir) == (expected, expected_skipped)


def test_write_new_file_creates_private_file(tmp_path: Path) -> None:
    """The atomic writer stores exact text with the requested private mode."""
    path = tmp_path / "roost.toml"

    write_new_file(path, 'host = "127.0.0.1"\n', 0o600)

    assert path.read_text(encoding="utf-8") == 'host = "127.0.0.1"\n'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_write_new_file_preserves_existing_file(tmp_path: Path) -> None:
    """An existing destination raises FileExistsError and keeps its content."""
    path = tmp_path / "roost.toml"
    path.write_text("original\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_new_file(path, "replacement\n", 0o600)

    assert path.read_text(encoding="utf-8") == "original\n"


def test_write_new_file_removes_temporary_file_on_error(tmp_path: Path) -> None:
    """A link failure leaves neither the destination nor a temporary file."""
    path = tmp_path / "roost.toml"

    with (
        patch("roost.setup_config.os.link", side_effect=OSError("link failed")),
        pytest.raises(OSError, match="link failed"),
    ):
        write_new_file(path, "content\n", 0o600)

    assert not list(tmp_path.iterdir())


def test_init_config_writes_loadable_private_settings(tmp_path: Path) -> None:
    """Generated TOML round-trips exactly and uses private paths and comments."""
    bots_dir = tmp_path / "bots dir"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-planner.env", "API_SERVER_KEY=planner-secret\nAPI_SERVER_PORT=8645\n")
    _write_env(bots_dir, "bot-coder.env", "API_SERVER_KEY=coder-secret\nAPI_SERVER_PORT=8642\n")
    state_dir = tmp_path / "state dir"
    config_path = tmp_path / "config dir" / 'bot "quoted".toml'

    returned_path, found = init_config(bots_dir, state_dir, config_path, 8650)

    expected_bots = [
        BotConfig(name="bot-coder", port=8642, label="Coder"),
        BotConfig(name="bot-planner", port=8645, label="Planner"),
    ]
    assert returned_path == config_path
    assert found == expected_bots
    assert load_settings(config_path) == Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=bots_dir,
        state_dir=state_dir,
        note_prefix="",
        note_aside="",
        bots=tuple(expected_bots),
        models=(),
        approvals=False,
    )
    text = config_path.read_text(encoding="utf-8")
    assert 'note_prefix = ""' in text
    assert 'note_aside = ""' in text
    assert "approvals = false" in text
    assert "models = []" in text
    assert "# [[models]]" in text
    assert "# Set approvals = true to enable the approval queue." in text
    assert text.count("[[bots]]") == 2
    assert "planner-secret" not in text
    assert "coder-secret" not in text
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700

    lines = text.splitlines()
    example_start = lines.index("# [[models]]")
    models_index = lines.index("models = []")
    assert lines[example_start - 1] == (
        '# To add a model, first remove the line "models = []" ' "and append the table at the end of this file."
    )
    example = [line.removeprefix("# ") for line in lines[example_start:models_index]]
    assert example == [
        "[[models]]",
        'id = "example"',
        'label = "Example"',
        'service = "example-server"',
        'command = ["/absolute/path/to/script", "example"]',
    ]
    edited = "\n".join(line for line in lines if line != "models = []")
    config_path.write_text(f"{edited}\n" + "\n".join(example) + "\n", encoding="utf-8")

    settings = load_settings(config_path)
    assert settings.models == (
        ModelConfig(
            id="example",
            label="Example",
            service="example-server",
            command=("/absolute/path/to/script", "example"),
        ),
    )


def test_init_config_report_skips_disabled_and_duplicate_ports(tmp_path: Path) -> None:
    """Only earlier ready bots reserve ports; the report contains ready and skipped bots."""
    _write_env(tmp_path, "bot-a.env", _env_text(port=8645))
    _write_env(tmp_path, "bot-b.env", _env_text(port=8646, enabled="off"))
    _write_env(tmp_path, "bot-c.env", _env_text(port=8646))
    _write_env(tmp_path, "bot-d.env", _env_text(port=8645))
    config_path = tmp_path / "roost.toml"
    returned_path, ready, skipped = init_config_report(tmp_path, tmp_path / "state", config_path, 8650)
    assert [(bot.name, bot.port, bot.label) for bot in ready] == [("bot-a", 8645, "A"), ("bot-c", 8646, "C")]
    assert [(bot.name, bot.reason) for bot in skipped] == [("bot-b", "API disabled"), ("bot-d", "same port as bot-a")]
    assert (returned_path, load_settings(config_path).bots) == (config_path, tuple(ready))


def test_init_config_normalizes_relative_and_home_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relative and home paths become absolute in the returned settings."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))

    returned_path, _found = init_config(Path("bots"), Path("~/state"), Path("config/roost.toml"), 8650)

    assert returned_path == tmp_path / "config" / "roost.toml"
    settings = load_settings(returned_path)
    assert settings.bots_dir == bots_dir
    assert settings.state_dir == tmp_path / "state"


def test_init_config_rejects_missing_directory_without_writes(tmp_path: Path) -> None:
    """A missing bots directory fails before creating config or state paths."""
    config_path = tmp_path / "new-config" / "roost.toml"
    state_dir = tmp_path / "new-state"

    with pytest.raises(ValueError, match="Bots directory"):
        init_config(tmp_path / "missing", state_dir, config_path, 8650)

    assert not config_path.exists()
    assert not config_path.parent.exists()
    assert not state_dir.exists()


def test_init_config_rejects_no_bots_without_writes(tmp_path: Path) -> None:
    """An empty bots directory fails before creating config or state paths."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    config_path = tmp_path / "new-config" / "roost.toml"
    state_dir = tmp_path / "new-state"

    with pytest.raises(ValueError, match="No usable bots"):
        init_config(bots_dir, state_dir, config_path, 8650)

    assert not config_path.exists()
    assert not config_path.parent.exists()
    assert not state_dir.exists()


@pytest.mark.parametrize(
    ("bot_ports", "server_port"),
    [([8650], 8650), ([8645], 80)],
)
def test_init_config_rejects_invalid_settings_without_writes(
    tmp_path: Path, bot_ports: list[int], server_port: int
) -> None:
    """Conflicting and invalid ports fail before any path is created."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    for index, port in enumerate(bot_ports):
        _write_env(bots_dir, f"bot-{index}.env", f"API_SERVER_KEY=secret\nAPI_SERVER_PORT={port}\n")
    config_path = tmp_path / "new-config" / "roost.toml"
    state_dir = tmp_path / "new-state"

    with pytest.raises(ValueError):
        init_config(bots_dir, state_dir, config_path, server_port)

    assert not config_path.exists()
    assert not config_path.parent.exists()
    assert not state_dir.exists()


def test_init_cli_success_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Successful init prints bots and check, service, serve and pair commands in order."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config" / "roost.toml"

    result = main(_cli_args(bots_dir, state_dir, config_path))

    captured = capsys.readouterr()
    executable = shlex.quote(sys.executable)
    quoted_config = shlex.quote(str(config_path))
    assert result == 0
    assert captured.out == (
        "Found bots:\n"
        "bot-one: 8645\n"
        f"Configuration: {config_path}\n"
        "Next commands:\n"
        f"{executable} -m roost check --config {quoted_config}\n"
        f"{executable} -m roost service --config {quoted_config}\n"
        f"{executable} -m roost serve --config {quoted_config}\n"
        f"{executable} -m roost pair --config {quoted_config}\n"
    )
    assert captured.err == ""
    assert "secret" not in captured.out + captured.err
    assert "secret" not in config_path.read_text(encoding="utf-8")


@pytest.mark.parametrize("ready", [True, False])
def test_bots_cli_reports_ready_and_skipped_without_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ready: bool
) -> None:
    """The bots subcommand reports exact results without writing configuration or state."""
    if ready:
        _write_env(tmp_path, "bot-one.env", _env_text())
        _write_env(tmp_path, "bot-two.env", "API_SERVER_PORT=8646\n")
        expected = (0, "Ready bots:\nbot-one: 8645\nSkipped bots:\nbot-two: missing key\n")
    else:
        _write_env(tmp_path, "bot-one.env", "API_SERVER_PORT=8645\n")
        expected = (1, f"Skipped bots:\nbot-one: missing key\n{EXPECTED_NO_READY_MESSAGE}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    result, captured = main(["bots", "--bots-dir", str(tmp_path)]), capsys.readouterr()
    assert (result, captured.out, captured.err) == (*expected, "")
    assert not (tmp_path / ".config" / "roost" / "roost.toml").exists()
    assert not (tmp_path / ".local" / "share" / "roost").exists()


def test_init_cli_hermes_default_and_profiles(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Init writes only ready Hermes bots and displays the default as Hermes."""
    (tmp_path / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    _write_env(tmp_path, ".env", _env_text(port=None))
    for name, text in (("bot-one", _env_text()), ("bot-two", "API_SERVER_PORT=8646\n")):
        _write_env(tmp_path / "profiles" / name, ".env", text)
    config_path = tmp_path / "config" / "roost.toml"
    result, captured = main(_cli_args(tmp_path, tmp_path / "state", config_path)), capsys.readouterr()
    expected_prefix = "Found bots:\nHermes: 8642\nbot-one: 8645\nSkipped bots:\nbot-two: missing key\n"
    assert (result, captured.err, captured.out.startswith(expected_prefix)) == (0, "", True)
    expected = (BotConfig("default", 8642, "Hermes"), BotConfig("bot-one", 8645, "One"))
    assert load_settings(config_path).bots == expected


def test_next_commands_quote_executable_and_config_with_spaces() -> None:
    """Commands remain directly executable when both paths contain spaces."""
    with patch("sys.executable", "/tmp/python env/bin/python"):
        commands = next_commands(Path("/tmp/config dir/roost.toml"))

    assert commands == [
        "'/tmp/python env/bin/python' -m roost check --config '/tmp/config dir/roost.toml'",
        "'/tmp/python env/bin/python' -m roost service --config '/tmp/config dir/roost.toml'",
        "'/tmp/python env/bin/python' -m roost serve --config '/tmp/config dir/roost.toml'",
        "'/tmp/python env/bin/python' -m roost pair --config '/tmp/config dir/roost.toml'",
    ]


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("missing_directory", "Bots directory does not exist"),
        ("no_bots", EXPECTED_NO_READY_MESSAGE),
    ],
)
def test_init_cli_failures_return_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scenario: str, message: str
) -> None:
    """Discovery and validation failures are secret-free and write no config."""
    bots_dir = tmp_path / "bots"
    if scenario != "missing_directory":
        bots_dir.mkdir()
    if scenario == "no_bots":
        _write_env(bots_dir, "bot-one.env", "API_SERVER_PORT=8645\n")
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config" / "roost.toml"

    result = main(_cli_args(bots_dir, state_dir, config_path))

    captured = capsys.readouterr()
    assert result == 1
    if scenario == "no_bots":
        assert (captured.out, captured.err) == (f"Skipped bots:\nbot-one: missing key\n{message}\n", "")
    else:
        assert captured.out == ""
        assert message in captured.err
    assert "secret" not in captured.err
    assert not config_path.exists()
    assert not config_path.parent.exists()
    assert not state_dir.exists()


def test_init_cli_preserves_existing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An existing config produces status one and remains byte-for-byte intact."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    state_dir = tmp_path / "state"
    config_path = tmp_path / "roost.toml"
    config_path.write_text("original\n", encoding="utf-8")

    result = main(_cli_args(bots_dir, state_dir, config_path))

    captured = capsys.readouterr()
    assert result == 1
    assert captured.out == ""
    assert captured.err == f"Configuration file already exists: {config_path}\n"
    assert config_path.read_text(encoding="utf-8") == "original\n"


def test_init_cli_uses_documented_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Omitted options use the documented home state, config and server port."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    monkeypatch.setenv("HOME", str(tmp_path))

    result = main(["init", "--bots-dir", str(bots_dir)])

    assert result == 0
    capsys.readouterr()
    settings = load_settings(tmp_path / ".config" / "roost" / "roost.toml")
    assert settings.port == 8650
    assert settings.state_dir == tmp_path / ".local" / "share" / "roost"
    assert settings.bots_dir == bots_dir


def test_init_module_command(tmp_path: Path) -> None:
    """The real python -m roost entry point creates the requested config."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    config_path = tmp_path / "roost.toml"

    completed = subprocess.run(
        [sys.executable, "-m", "roost", "init", "--bots-dir", str(bots_dir), "--config", str(config_path)],
        text=True,
        timeout=10,
        check=False,
        capture_output=True,
        cwd=Path(__file__).resolve().parents[1],
    )

    assert completed.returncode == 0
    assert config_path.exists()
    assert "bot-one: 8645" in completed.stdout
    assert "secret" not in completed.stdout + completed.stderr


@pytest.mark.parametrize(
    ("layout", "bot", "expected"),
    [
        ("separate", "bot-one", ("bot-one", "bot-one.env", "bot-one/state.db", False)),
        ("hermes-default", "default", (".", ".env", "state.db", True)),
        ("hermes-profiles", "default", (".", ".env", "state.db", True)),
        (
            "hermes-profiles",
            "bot-one",
            ("profiles/bot-one", "profiles/bot-one/.env", "profiles/bot-one/state.db", True),
        ),
        (
            "hermes-profiles",
            "bot-two",
            ("profiles/bot-two", "profiles/bot-two/.env", "profiles/bot-two/state.db", True),
        ),
        ("env-only", "bot-one", ("bot-one", "bot-one.env", "bot-one/state.db", False)),
        ("spaces", "bot-one", ("bot-one", "bot-one.env", "bot-one/state.db", False)),
        ("config-directory", "bot-one", ("bot-one", "bot-one.env", "bot-one/state.db", False)),
        ("profiles-file", "bot-one", ("bot-one", "bot-one.env", "bot-one/state.db", False)),
    ],
)
def test_bot_paths_match_each_layout(
    tmp_path: Path, layout: str, bot: str, expected: tuple[str, str, str, bool]
) -> None:
    """Each layout maps the default, profiles and separate bots to exact paths."""
    directory, env_name, database_name, hermes = expected
    bots_dir = tmp_path / ("bots dir" if layout == "spaces" else "bots")
    bots_dir.mkdir()
    if layout in {"hermes-default", "hermes-profiles"}:
        (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    if layout == "hermes-profiles":
        for name in ("default", "bot-one", "bot-two"):
            (bots_dir / "profiles" / name).mkdir(parents=True)
    if layout == "env-only":
        (bots_dir / ".env").write_text("API_SERVER_KEY=secret\n", encoding="utf-8")
    if layout == "config-directory":
        (bots_dir / "config.yaml").mkdir()
    if layout == "profiles-file":
        (bots_dir / "profiles").write_text("not a directory\n", encoding="utf-8")

    assert is_hermes_layout(bots_dir) == hermes
    assert bot_directory(bots_dir, bot) == bots_dir / directory
    assert bot_env_path(bots_dir, bot) == bots_dir / env_name
    assert bot_database(bots_dir, bot) == bots_dir / database_name


def test_read_env_filters_parses_and_unquotes_values(tmp_path: Path) -> None:
    """Only requested names are returned with one matching quote pair removed."""
    path = tmp_path / "bot.env"
    path.write_text(
        " API_SERVER_KEY = 'first=key' \n"
        'API_SERVER_PORT= "8645" \n'
        'API_SERVER_ENABLED="off\n'
        "OTHER=value\n"
        "no separator\n",
        encoding="utf-8",
    )

    values = read_env(path, {"API_SERVER_KEY", "API_SERVER_PORT", "API_SERVER_ENABLED"})

    assert values == {
        "API_SERVER_KEY": "first=key",
        "API_SERVER_PORT": "8645",
        "API_SERVER_ENABLED": '"off',
    }


def test_read_env_follows_symlinks_and_hides_read_failures(tmp_path: Path) -> None:
    """Symbolic links behave as before while decoding and I/O failures return no values."""
    real = tmp_path / "real.env"
    real.write_text("API_SERVER_KEY=linked\n", encoding="utf-8")
    link = tmp_path / "link.env"
    link.symlink_to(real)
    invalid = tmp_path / "invalid.env"
    invalid.write_bytes(b"\xff")

    assert read_env(link, {"API_SERVER_KEY"}) == {"API_SERVER_KEY": "linked"}
    expected: dict[str, str] = {}
    assert read_env(invalid, {"API_SERVER_KEY"}) == expected
    with patch.object(Path, "read_text", side_effect=OSError("unreadable")):
        assert read_env(real, {"API_SERVER_KEY"}) == expected


@pytest.mark.parametrize(
    ("layout", "bot"),
    [("separate", "bot-one"), ("hermes-default", "default"), ("hermes-profiles", "bot-one")],
)
def test_registry_reads_quoted_short_key_in_each_layout(
    tmp_path: Path, layout: str, bot: str, caplog: pytest.LogCaptureFixture
) -> None:
    """The registry accepts short quoted keys without exposing them in output."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    if layout != "separate":
        (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    if layout == "hermes-profiles":
        env_path = bots_dir / "profiles" / bot / ".env"
        env_path.parent.mkdir(parents=True)
    elif layout == "hermes-default":
        env_path = bots_dir / ".env"
    else:
        env_path = bots_dir / f"{bot}.env"
    env_path.write_text("API_SERVER_KEY='tiny'\n", encoding="utf-8")
    registry = BotRegistry(
        bots_dir,
        opener=Mock(side_effect=OSError("offline")),
        bots=(BotConfig(name=bot, port=8645, label=bot),),
    )

    configured = registry.get(bot)

    assert configured is not None
    assert configured.api_key == "tiny"
    assert "tiny" not in repr(configured)
    registry.statuses()
    assert "tiny" not in caplog.text


def test_registry_read_failure_gives_empty_key(tmp_path: Path) -> None:
    """An environment read error produces an empty cached key without a secret."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    (bots_dir / "bot-one.env").write_text("API_SERVER_KEY=private\n", encoding="utf-8")
    config = BotConfig(name="bot-one", port=8645, label="One")

    with patch.object(Path, "read_text", side_effect=OSError("unreadable")):
        registry = BotRegistry(bots_dir, opener=Mock(), bots=(config,))

    configured = registry.get("bot-one")
    assert configured is not None
    assert configured.api_key == ""


@pytest.mark.parametrize(("bot", "env_relative"), [("default", ".env"), ("bot-one", "profiles/bot-one/.env")])
def test_hermes_readers_use_default_and_profile_env(tmp_path: Path, bot: str, env_relative: str) -> None:
    """Telegram and diagnostics read the same Hermes env without exposing values."""
    (tmp_path / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    _write_env(tmp_path, env_relative, _HERMES_ENV.format("", "hermes-token", "111,222"))
    opener = Mock(return_value=Mock(status=200, read=Mock(return_value=b'{"ok":true}')))
    sender = TelegramSender(tmp_path, opener=opener, bots=[bot])
    assert sender.send(bot, "Hello") is SendResult.SENT
    assert opener.call_args.args[0].full_url == "https://api.telegram.org/bothermes-token/sendMessage"
    assert json.loads(opener.call_args.args[0].data) == {"chat_id": "111", "text": "Hello"}
    settings = Settings("127.0.0.1", 8650, tmp_path, tmp_path / "state", bots=(BotConfig(bot, 8645, bot),))
    registry = BotRegistry(tmp_path, opener=Mock(), bots=settings.bots)
    with patch("roost.doctor._tailscale_line", return_value="OK Tailscale"):
        lines = check_settings(settings, Mock(), registry=registry)
    assert lines[2] == f"WARN Bot {bot}: API_SERVER_KEY is missing; set API_SERVER_KEY in {tmp_path / env_relative}"
    assert "do-not-expose" not in "\n".join(lines)


@pytest.mark.parametrize(("bot", "env_relative"), [("default", ".env"), ("bot-one", "profiles/bot-one/.env")])
def test_hermes_secrets_stay_out_of_output_logs_exceptions_and_toml(
    tmp_path: Path,
    bot: str,
    env_relative: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Hermes credentials remain absent from every public output channel."""
    api_key, token = "api-key-secret-1234567890", "hermes-token-secret"
    (tmp_path / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    _write_env(tmp_path, env_relative, _HERMES_ENV.format(api_key, token, "111"))
    sender = TelegramSender(tmp_path, opener=Mock(side_effect=OSError(token)), bots=[bot])
    settings = Settings("127.0.0.1", 8650, tmp_path, tmp_path / "state", bots=(BotConfig(bot, 8642, bot),))
    registry = BotRegistry(tmp_path, opener=Mock(side_effect=OSError(api_key)), bots=settings.bots)
    with caplog.at_level(logging.DEBUG):
        assert sender.send(bot, "Hello") is SendResult.RETRY
        with patch("roost.doctor._tailscale_line", return_value="OK Tailscale"):
            lines = check_settings(settings, Mock(), registry=registry)
    config_path = tmp_path / "config" / "roost.toml"
    assert main(_cli_args(tmp_path, tmp_path / "state", config_path)) == 0
    captured = capsys.readouterr()
    assert repr(registry.get(bot)) == f"Bot(name={bot!r}, port=8642)"
    with pytest.raises(ValueError) as exc_info:
        init_config_report(tmp_path, tmp_path / "state", tmp_path / "invalid.toml", 8642)
    outputs = (
        captured.out + captured.err,
        caplog.text,
        config_path.read_text(encoding="utf-8"),
        "\n".join(lines),
        repr(sender),
        repr(registry.get(bot)),
        str(exc_info.value),
    )
    assert all(secret not in output for secret in (api_key, token, "do-not-expose") for output in outputs)


def _create_shared_database(path: Path) -> None:
    """Create one real session and completed exchange readable by every bot reader."""
    _create_message_database(
        path,
        [("session", "telegram")],
        [
            _message_row(1, "user", "question", session="session", timestamp=100.0, platform="tg-1"),
            _message_row(2, "assistant", "answer", session="session", timestamp=102.0),
        ],
    )
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            ALTER TABLE sessions ADD COLUMN parent_session_id TEXT;
            ALTER TABLE sessions ADD COLUMN started_at REAL;
            ALTER TABLE sessions ADD COLUMN input_tokens INTEGER;
            ALTER TABLE sessions ADD COLUMN output_tokens INTEGER;
            ALTER TABLE sessions ADD COLUMN cache_read_tokens INTEGER;
            ALTER TABLE messages ADD COLUMN finish_reason TEXT;
        """)
        connection.execute("""
            UPDATE sessions
            SET started_at = 100.0, input_tokens = 10,
                output_tokens = 20, cache_read_tokens = 3
            """)
        connection.execute("UPDATE messages SET finish_reason = 'stop' WHERE id = 2")
        connection.commit()


@pytest.mark.parametrize(
    ("layout", "bot"),
    [("separate", "bot-one"), ("hermes-default", "default"), ("hermes-profiles", "bot-one")],
)
def test_shared_database_reads_match_in_each_layout(tmp_path: Path, layout: str, bot: str) -> None:
    """Tokens, messages, notices and response statistics use the same bot database."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    if layout != "separate":
        (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    if layout == "hermes-profiles":
        database = bots_dir / "profiles" / bot / "state.db"
    elif layout == "hermes-default":
        database = bots_dir / "state.db"
    else:
        database = bots_dir / bot / "state.db"
    _create_shared_database(database)
    expected_messages = [
        BotMessage(message_id=1, author="user", text="question", time=100.0),
        BotMessage(message_id=2, author="bot", text="answer", time=102.0),
    ]
    style = NoteStyle(prefix="NOTE: ", aside=" ASIDE")

    assert bot_tokens(bots_dir, bot, 100.0) == TokenUsage(bot, 10, 20, 3)
    assert read_messages(bots_dir, bot, None, 30, style) == MessagePage(
        messages=expected_messages, last_id=2, more=False
    )
    assert read_notice_messages(bots_dir, bot, 0, 30, style) == NoticeMessagePage(
        messages=expected_messages, cursor=2, more=False, reset=False
    )
    settings = Settings(
        "127.0.0.1",
        8650,
        bots_dir,
        tmp_path / "state",
        bots=(BotConfig(name=bot, port=8645, label=bot),),
        model_url="http://127.0.0.1:8090",
    )
    store = ResponseStore(settings.state_dir)
    collector = ResponseCollector(settings, store)
    metrics = FakeResponse(
        json.dumps(
            {
                "requests": [
                    {
                        "time": 100.0,
                        "duration_s": 2.0,
                        "ttft_s": 0.25,
                        "output_tokens": 20,
                        "decode_tok_s": 10.0,
                    }
                ]
            }
        ).encode("utf-8")
    )
    with (
        patch("roost.response_collector._file_signature", return_value=None) as signature,
        patch("roost.response_collector.read_bot_rows", wraps=read_bot_rows) as read_rows,
        patch("roost.response_collector.read_model_requests", wraps=read_model_requests),
        patch("roost.response_sources._get_opener", return_value=Mock(return_value=metrics)),
        patch("roost.response_collector.time.time", return_value=102.0),
    ):
        collector.collect_now()
    assert signature.call_args_list == [call(database), call(database.with_name("state.db-wal"))]
    assert read_rows.call_args.args == (bots_dir, bot, 0, 2000)
    assert metrics.closed is True
    assert read_bot_rows(bots_dir, bot, 0, 2000) == [
        {
            "id": 1,
            "session_id": "session",
            "role": "user",
            "timestamp": 100.0,
            "finish_reason": None,
        },
        {
            "id": 2,
            "session_id": "session",
            "role": "assistant",
            "timestamp": 102.0,
            "finish_reason": "stop",
        },
    ]
    assert store.read_turns() == [
        {
            "bot": bot,
            "turn_id": 1,
            "conversation_id": "session",
            "started": 100.0,
            "ended": 102.0,
            "last_message_id": 2,
            "request_count": 1,
        }
    ]
    assert store.read_requests() == [
        {
            "dedup_key": 7151707781702981767,
            "started": 100.0,
            "ended": 102.0,
            "duration_s": 2.0,
            "ttft_s": 0.25,
            "output_tokens": 20,
            "writing_seconds": 2.0,
            "bot": bot,
            "turn_id": 1,
        }
    ]
    assert store.read_cursor(bot) == 2
    summary = ResponseSummary(store, bots=(bot,), clock=lambda: 102.0).read(now=102.0)
    assert summary is not None
    assert summary["all_time"] == {
        "output_tokens": 20,
        "response_count": 1,
        "tokens_per_response": 20.0,
        "tokens_per_conversation": 20.0,
        "tok_s": 10.0,
        "ttft_s": 0.25,
        "response_s": 2.0,
        "since": 100.0,
        "complete": False,
        "bots": [
            {
                "bot": bot,
                "output_tokens": 20,
                "response_count": 1,
                "tokens_per_response": 20.0,
            }
        ],
    }


@pytest.mark.parametrize(
    ("bot", "home_relative"),
    [("default", "cache/roost"), ("bot-one", "profiles/bot-one/cache/roost")],
)
def test_deliver_writes_hermes_default_and_profile(tmp_path: Path, bot: str, home_relative: str) -> None:
    """Hermes default and profile deliveries keep exact paths and file contents."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
    if bot != "default":
        (bots_dir / "profiles" / bot).mkdir(parents=True)
    uploads = PhoneFiles(tmp_path / "state")
    file_id = "a" * 32
    uploads.write("phone", file_id, 0, b"data")
    source = uploads.path("phone", file_id)
    bot_files = BotFiles(uploads, bots_dir, "")
    home = bots_dir / home_relative
    name = f"{file_id[:8]}-report.txt"

    returned = bot_files.deliver("phone", bot, [ChatFile(id=file_id, name="report.txt", size=4)])

    assert returned == [str(home / name)]
    assert (home / name).read_bytes() == b"data"
    assert not source.exists()


@pytest.mark.parametrize("layout", ["separate", "hermes-profile"])
def test_deliver_rejects_symlinked_bot_directories(tmp_path: Path, layout: str) -> None:
    """No bot or profile symlink can redirect a delivery outside the bots directory."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    bot = "bot-one"
    if layout == "separate":
        (bots_dir / bot).symlink_to(external, target_is_directory=True)
    else:
        (bots_dir / "config.yaml").write_text("profiles: {}\n", encoding="utf-8")
        (bots_dir / "profiles").mkdir()
        (bots_dir / "profiles" / bot).symlink_to(external, target_is_directory=True)
        (bots_dir / bot).mkdir()
    uploads = PhoneFiles(tmp_path / "state")
    file_id = "a" * 32
    uploads.write("phone", file_id, 0, b"data")
    source = uploads.path("phone", file_id)
    bot_files = BotFiles(uploads, bots_dir, "")

    with pytest.raises(OSError):
        bot_files.deliver("phone", bot, [ChatFile(id=file_id, name="report.txt", size=4)])

    assert source.exists()
    expected: list[Path] = []
    assert list(external.iterdir()) == expected
    assert not (bots_dir / bot / "cache").exists()
