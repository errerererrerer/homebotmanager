"""Tests for the example configuration and synchronized documentation."""

from dataclasses import fields
from pathlib import Path
import re
import tomllib

from homebotmanager.config import BotConfig, ModelConfig, Settings, load_settings

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = ROOT / "homebotmanager" / "settings.example.toml"
EXPECTED_EXAMPLE = """# Required server and directory settings.
host = "127.0.0.1"
port = 8650
bots_dir = "/absolute/path/to/bots"
state_dir = "/absolute/path/to/state"

# Optional message prefixes and approval queue control.
note_prefix = ""
note_aside = ""
approvals = false
# Optional local model server address, for example http://127.0.0.1:8090, used to show tokens per second.
model_url = ""
# Empty uses the PC path; otherwise set the absolute folder visible to the bot.
bot_home = ""
# Whether bots can see photos.
photos = false

# Bot endpoints and their display labels.
[[bots]]
name = "bot-one"
port = 8642
label = "Bot one"

[[bots]]
name = "bot-two"
port = 8643
label = "Bot two"

# The first model command item must be an executable absolute path.
[[models]]
id = "example"
label = "Example model"
service = "example-server"
command = ["/absolute/path/to/example-model.sh", "example"]
running_bots = ["bot-one"]
stopped_bots = ["bot-two"]
"""
EXPECTED_ENDPOINTS = {
    "/v1/pair",
    "/v1/status",
    "/v1/usage",
    "/v1/mode",
    "/v1/mode/{job_id}",
    "/v1/chat/{bot}",
    "/v1/chat/{bot}/{job_id}",
    "/v1/files/{file_id}",
    "/v1/messages/{bot}",
    "/v1/approvals",
    "/v1/approvals/{id}",
    "/v1/notices",
}
REQUIRED_SNIPPETS = (
    "python -m homebotmanager serve",
    "python -m homebotmanager pair",
    "python -m homebotmanager revoke <id>",
    ".venv/bin/python -m homebotmanager init --bots-dir",
    ".venv/bin/python -m homebotmanager check",
    ".venv/bin/python -m homebotmanager service",
    "systemctl --user daemon-reload",
    "systemctl --user enable --now homebotmanager",
    "loginctl enable-linger",
    "tailscale serve --bg --tcp 8650 tcp://127.0.0.1:8650",
    "adb install",
    "http://<pc-name>.<tailnet>.ts.net:8650",
    "tailscale funnel",
    "127.0.0.1:8650",
    "Tailscale",
    "/docs",
    "/redoc",
    "/openapi.json",
    "device_key",
    "approval_key",
    "X-HomeBotManager-Signature",
    "X-HomeBotManager-Nonce",
    "API_SERVER_ENABLED",
    "API_SERVER_KEY",
    "API_SERVER_PORT",
    "state.db",
    "Android 9",
    "[[bots]]",
    "[[models]]",
    "approvals",
    "<bots_dir>/bot-planner/queue/<id>.json",
    "<id>.status",
    "<bots_dir>/bot-planner/plans/",
    "planner-dispatch.hold",
    "decision",
    "JDK 21",
    "Android SDK 37",
    "ANDROID_HOME",
    "~/.android/debug.keystore",
    "LICENSE.md",
)
QUICK_START_COMMANDS = (
    "git clone https://github.com/errerererrerer/homebotmanager.git",
    "cd homebotmanager",
    "./install.sh /absolute/path/to/bots",
    "(cd android && ./gradlew assembleDebug)",
    "adb install -r android/app/build/outputs/apk/debug/app-debug.apk",
    ".venv/bin/python -m homebotmanager pair --config ~/.config/homebotmanager/homebotmanager.toml",
)
NESTED_SETTING_SNIPPETS = (
    "`[[bots]].name`",
    "`[[bots]].port`",
    "`[[bots]].label`",
    "`[[models]].id`",
    "`[[models]].label`",
    "`[[models]].service`",
    "`[[models]].command`",
    "`[[models]].running_bots`",
    "`[[models]].stopped_bots`",
)


def _read_documents() -> list[str]:
    """Read the English README and the Polish README when it exists."""
    documents = [(ROOT / "README.md").read_text(encoding="utf-8")]
    polish_path = ROOT / "README.pl.md"
    if polish_path.exists():
        documents.append(polish_path.read_text(encoding="utf-8"))
    return documents


def _heading_levels(text: str) -> list[int]:
    """Return the heading level of every Markdown heading in order."""
    return [len(mark) for mark in re.findall(r"^(#{1,6}) ", text, flags=re.MULTILINE)]


def _code_blocks(text: str) -> list[str]:
    """Return every complete fenced code block, including its language."""
    return re.findall(r"```[^\n]*\n.*?```", text, flags=re.DOTALL)


def _endpoint_paths(text: str) -> list[str]:
    """Return sorted unique inline-code HTTP endpoint paths."""
    return sorted(set(re.findall(r"`(/v1/[^`]+)`", text)))


def test_example_settings_load() -> None:
    """The example contains exact bot and model settings and loads successfully."""
    text = EXAMPLE_PATH.read_text(encoding="utf-8")
    assert text == EXPECTED_EXAMPLE
    data = tomllib.loads(text)

    assert data == {
        "host": "127.0.0.1",
        "port": 8650,
        "bots_dir": "/absolute/path/to/bots",
        "state_dir": "/absolute/path/to/state",
        "note_prefix": "",
        "note_aside": "",
        "approvals": False,
        "model_url": "",
        "bot_home": "",
        "photos": False,
        "bots": [
            {"name": "bot-one", "port": 8642, "label": "Bot one"},
            {"name": "bot-two", "port": 8643, "label": "Bot two"},
        ],
        "models": [
            {
                "id": "example",
                "label": "Example model",
                "service": "example-server",
                "command": ["/absolute/path/to/example-model.sh", "example"],
                "running_bots": ["bot-one"],
                "stopped_bots": ["bot-two"],
            }
        ],
    }
    settings = load_settings(EXAMPLE_PATH)
    assert settings == Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=Path("/absolute/path/to/bots"),
        state_dir=Path("/absolute/path/to/state"),
        note_prefix="",
        note_aside="",
        bots=(
            BotConfig(name="bot-one", port=8642, label="Bot one"),
            BotConfig(name="bot-two", port=8643, label="Bot two"),
        ),
        models=(
            ModelConfig(
                id="example",
                label="Example model",
                service="example-server",
                command=("/absolute/path/to/example-model.sh", "example"),
                running_bots=("bot-one",),
                stopped_bots=("bot-two",),
            ),
        ),
        approvals=False,
        model_url="",
        bot_home="",
        photos=False,
    )
    assert settings.model_url == ""
    assert settings.bot_home == ""
    assert settings.photos is False


def test_readme_heading_levels_match() -> None:
    """Every available README uses the same heading level at every position."""
    documents = _read_documents()
    expected = _heading_levels(documents[0])

    for text in documents:
        assert _heading_levels(text) == expected


def test_readme_code_blocks_match() -> None:
    """Every available README contains identical configuration and command blocks."""
    documents = _read_documents()
    expected = _code_blocks(documents[0])

    for text in documents:
        assert _code_blocks(text) == expected


def test_readme_example_matches_settings_example() -> None:
    """Both READMEs contain exactly one copy of the loadable example configuration."""
    expected = f"```toml\n{EXPECTED_EXAMPLE}```"

    for text in _read_documents():
        assert _code_blocks(text).count(expected) == 1


def test_readme_endpoints_match_and_are_complete() -> None:
    """Every available README lists exactly the twelve public HTTP endpoints."""
    for text in _read_documents():
        assert _endpoint_paths(text) == sorted(EXPECTED_ENDPOINTS)


def test_readme_required_content() -> None:
    """Both READMEs document commands, network access and signing headers."""
    for text in _read_documents():
        for snippet in REQUIRED_SNIPPETS:
            assert snippet in text


def test_readme_config_path_is_explicit_and_safe() -> None:
    """Both READMEs require --config and never use the obsolete tmp path."""
    for text in _read_documents():
        assert "~/.config/homebotmanager/homebotmanager.toml" in text
        assert "--config" in text
        assert "/tmp/homebotmanager.toml" not in text


def test_readme_quick_start_order() -> None:
    """Both READMEs keep the complete setup commands in the planned order."""
    for text in _read_documents():
        positions = [text.find(command) for command in QUICK_START_COMMANDS]
        assert -1 not in positions
        assert positions == sorted(positions)


def test_readme_documents_every_settings_field() -> None:
    """Both READMEs name every top-level and nested TOML setting."""
    for text in _read_documents():
        for field in fields(Settings):
            assert f"`{field.name}`" in text
        for snippet in NESTED_SETTING_SNIPPETS:
            assert snippet in text


def test_security_license_and_project_metadata() -> None:
    """Private vulnerability reporting, the MIT license and package metadata exist."""
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    license_text = (ROOT / "LICENSE.md").read_text(encoding="utf-8")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert "GitHub" in security
    assert "Security" in security
    assert "Report a vulnerability" in security
    assert "mailto:" not in security
    assert license_text.startswith("MIT License")
    assert "Copyright (c) 2026 errerererrerer" in license_text
    assert project["project"]["license"] == "MIT"
    assert project["project"]["license-files"] == ["LICENSE.md"]
