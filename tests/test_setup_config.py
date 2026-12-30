"""Tests for bot discovery and safe initial configuration creation."""

from pathlib import Path
import shlex
import stat
import subprocess
import sys
from unittest.mock import patch

import pytest

from homebotmanager.config import BotConfig, ModelConfig, Settings, load_settings
from homebotmanager.__main__ import main
from homebotmanager.setup_config import find_bots, init_config, next_commands, write_new_file


def _write_env(directory: Path, name: str, text: str) -> None:
    """Write one bot environment fixture without exposing its contents."""
    (directory / name).write_text(text, encoding="utf-8")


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
    (tmp_path / "bot-nested.env").mkdir()
    _write_env(tmp_path / "bot-nested.env", "inside.env", "API_SERVER_KEY=secret\n")

    assert find_bots(tmp_path) == [
        BotConfig(name="bot-coder", port=8642, label="Coder"),
        BotConfig(name="bot-planner", port=8645, label="Planner"),
    ]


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


def test_find_bots_skips_symlinked_files(tmp_path: Path) -> None:
    """Only regular env files are discovered, not symbolic links."""
    _write_env(tmp_path, "bot-real.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    (tmp_path / "bot-link.env").symlink_to(tmp_path / "bot-real.env")

    assert find_bots(tmp_path) == [BotConfig(name="bot-real", port=8645, label="Real")]


def test_write_new_file_creates_private_file(tmp_path: Path) -> None:
    """The atomic writer stores exact text with the requested private mode."""
    path = tmp_path / "homebotmanager.toml"

    write_new_file(path, 'host = "127.0.0.1"\n', 0o600)

    assert path.read_text(encoding="utf-8") == 'host = "127.0.0.1"\n'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_write_new_file_preserves_existing_file(tmp_path: Path) -> None:
    """An existing destination raises FileExistsError and keeps its content."""
    path = tmp_path / "homebotmanager.toml"
    path.write_text("original\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_new_file(path, "replacement\n", 0o600)

    assert path.read_text(encoding="utf-8") == "original\n"


def test_write_new_file_removes_temporary_file_on_error(tmp_path: Path) -> None:
    """A link failure leaves neither the destination nor a temporary file."""
    path = tmp_path / "homebotmanager.toml"

    with (
        patch("homebotmanager.setup_config.os.link", side_effect=OSError("link failed")),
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


def test_init_config_normalizes_relative_and_home_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relative and home paths become absolute in the returned settings."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))

    returned_path, _found = init_config(Path("bots"), Path("~/state"), Path("config/homebotmanager.toml"), 8650)

    assert returned_path == tmp_path / "config" / "homebotmanager.toml"
    settings = load_settings(returned_path)
    assert settings.bots_dir == bots_dir
    assert settings.state_dir == tmp_path / "state"


def test_init_config_rejects_missing_directory_without_writes(tmp_path: Path) -> None:
    """A missing bots directory fails before creating config or state paths."""
    config_path = tmp_path / "new-config" / "homebotmanager.toml"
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
    config_path = tmp_path / "new-config" / "homebotmanager.toml"
    state_dir = tmp_path / "new-state"

    with pytest.raises(ValueError, match="No usable bots"):
        init_config(bots_dir, state_dir, config_path, 8650)

    assert not config_path.exists()
    assert not config_path.parent.exists()
    assert not state_dir.exists()


@pytest.mark.parametrize(
    ("bot_ports", "server_port"),
    [([8645, 8645], 8650), ([8650], 8650), ([8645], 80)],
)
def test_init_config_rejects_invalid_settings_without_writes(
    tmp_path: Path, bot_ports: list[int], server_port: int
) -> None:
    """Duplicate, conflicting and invalid ports fail before any path is created."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    for index, port in enumerate(bot_ports):
        _write_env(bots_dir, f"bot-{index}.env", f"API_SERVER_KEY=secret\nAPI_SERVER_PORT={port}\n")
    config_path = tmp_path / "new-config" / "homebotmanager.toml"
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
    config_path = tmp_path / "config" / "homebotmanager.toml"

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
        f"{executable} -m homebotmanager check --config {quoted_config}\n"
        f"{executable} -m homebotmanager service --config {quoted_config}\n"
        f"{executable} -m homebotmanager serve --config {quoted_config}\n"
        f"{executable} -m homebotmanager pair --config {quoted_config}\n"
    )
    assert captured.err == ""
    assert "secret" not in captured.out + captured.err
    assert "secret" not in config_path.read_text(encoding="utf-8")


def test_next_commands_quote_executable_and_config_with_spaces() -> None:
    """Commands remain directly executable when both paths contain spaces."""
    with patch("sys.executable", "/tmp/python env/bin/python"):
        commands = next_commands(Path("/tmp/config dir/homebotmanager.toml"))

    assert commands == [
        "'/tmp/python env/bin/python' -m homebotmanager check --config '/tmp/config dir/homebotmanager.toml'",
        "'/tmp/python env/bin/python' -m homebotmanager service --config '/tmp/config dir/homebotmanager.toml'",
        "'/tmp/python env/bin/python' -m homebotmanager serve --config '/tmp/config dir/homebotmanager.toml'",
        "'/tmp/python env/bin/python' -m homebotmanager pair --config '/tmp/config dir/homebotmanager.toml'",
    ]


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("missing_directory", "Bots directory does not exist"),
        ("no_bots", "No usable bots found"),
        ("duplicate_port", "Invalid bots configuration"),
    ],
)
def test_init_cli_failures_return_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scenario: str, message: str
) -> None:
    """Discovery and validation failures are secret-free and write no config."""
    bots_dir = tmp_path / "bots"
    if scenario != "missing_directory":
        bots_dir.mkdir()
    if scenario == "duplicate_port":
        for index in range(2):
            _write_env(bots_dir, f"bot-{index}.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config" / "homebotmanager.toml"

    result = main(_cli_args(bots_dir, state_dir, config_path))

    captured = capsys.readouterr()
    assert result == 1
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
    config_path = tmp_path / "homebotmanager.toml"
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
    settings = load_settings(tmp_path / ".config" / "homebotmanager" / "homebotmanager.toml")
    assert settings.port == 8650
    assert settings.state_dir == tmp_path / ".local" / "share" / "homebotmanager"
    assert settings.bots_dir == bots_dir


def test_init_module_command(tmp_path: Path) -> None:
    """The real python -m homebotmanager entry point creates the requested config."""
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    _write_env(bots_dir, "bot-one.env", "API_SERVER_KEY=secret\nAPI_SERVER_PORT=8645\n")
    config_path = tmp_path / "homebotmanager.toml"

    completed = subprocess.run(
        [sys.executable, "-m", "homebotmanager", "init", "--bots-dir", str(bots_dir), "--config", str(config_path)],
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
