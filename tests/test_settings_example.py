"""Tests for the example configuration and synchronized documentation."""

from dataclasses import fields
from pathlib import Path
import re
import tomllib
import xml.etree.ElementTree as ET

import pytest

from roost.config import BotConfig, ModelConfig, Settings, load_settings

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = ROOT / "roost" / "settings.example.toml"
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

# Optional Git repositories for commit history.
# [[repos]]
# name = "example"
# path = "/absolute/path/to/repository"
# git = ["git"]
# since = 2027-01-01T00:00:00Z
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
    "/v1/commits",
    "/v1/commits/{repo}/{sha}",
    "/v1/commits/{repo}/{sha}/files/{index}",
}
REQUIRED_SNIPPETS = (
    "python -m roost serve",
    "python -m roost pair",
    "python -m roost revoke <id>",
    ".venv/bin/python -m roost init --bots-dir",
    ".venv/bin/python -m roost check",
    ".venv/bin/python -m roost service",
    "systemctl --user daemon-reload",
    "systemctl --user enable --now roost",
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
    "X-Roost-Signature",
    "X-Roost-Nonce",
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
CONFIGURATION_SNIPPETS = {
    "python -m roost serve",
    "[[bots]]",
    "[[models]]",
    "approvals",
}
PLANNER_SNIPPETS = {
    "<bots_dir>/bot-planner/queue/<id>.json",
    "<id>.status",
    "<bots_dir>/bot-planner/plans/",
    "planner-dispatch.hold",
    "decision",
}
API_SNIPPETS = {
    "/docs",
    "/redoc",
    "/openapi.json",
}
SECURITY_SNIPPETS = {
    "X-Roost-Signature",
    "X-Roost-Nonce",
}
QUICK_START_COMMANDS = (
    "git clone https://github.com/errerererrerer/roost.git",
    "cd roost",
    "./install.sh /absolute/path/to/bots",
    "(cd android && ./gradlew assembleDebug)",
    "adb install -r android/app/build/outputs/apk/debug/app-debug.apk",
    ".venv/bin/python -m roost pair --config ~/.config/roost/roost.toml",
)
SCREENSHOT_SOURCES = (
    "docs/screenshots/status.png",
    "docs/screenshots/chat.png",
    "docs/screenshots/usage.png",
    "docs/screenshots/settings-dark.png",
)
APK_RELEASE_URL = "https://github.com/errerererrerer/roost/releases"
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
    "`[[models]].model`",
    "`[[repos]].name`",
    "`[[repos]].path`",
    "`[[repos]].git`",
    "`[[repos]].since`",
)
HERMES_README_SNIPPETS = (
    "$HERMES_HOME",
    "~/.hermes",
    "API_SERVER_ENABLED=true",
    "API_SERVER_KEY",
    "API_SERVER_PORT",
    "<name>.env",
    "profiles/<name>/",
)
HERMES_CONFIGURATION_SNIPPETS = (
    "<name>.env",
    "<name>/",
    "profiles/<name>/",
    "config.yaml",
    "state.db",
    ".venv/bin/python -m roost bots --bots-dir /absolute/path/to/bots",
    "does not write configuration",
    "does not require `--config`",
    "returns exit status 1",
    "`[[models]].model`",
    'model = "my-model"',
    "non-empty model name",
    "Basalt or llama-server",
    "non-empty `model_url`",
    "http://127.0.0.1:8090",
    "http://127.0.0.1:11434",
    "without duplicates",
    "own port",
    "parallel",
    "1 s",
    "GET /api/version",
    "GET /api/tags",
    "GET /api/ps",
    "GET /v1/models",
    "basalt/<name>",
    "ollama/<name>",
    "llama-server/<name>",
    "provider: custom",
    "omitting `provider`",
    "64 000",
    "OLLAMA_CONTEXT_LENGTH",
    "num_ctx",
    "Modelfile",
    "Unsupported bot settings files are not changed",
    "state_dir",
    "<name>.config.yaml.bak",
    "0700",
    "0600",
    "transactional",
    "previous files are restored",
    "previous model",
)
API_MODEL_SNIPPETS = (
    "`models` list",
    "`id`, `label`, `state`, `program` and `loaded`",
    "`Basalt`, `Ollama`, `llama-server` or `null`",
    "`true`, `false` or `null`",
    "`mode` field",
    "`current_mode`",
    "`mixed`",
    "addresses, paths or context",
    "`basalt/<name>`",
    "`ollama/<name>`",
    "`llama-server/<name>`",
    "The `reason` key is absent when the error occurs before the model is started",
    "`script failed`",
    "at most the last 4000 characters of its result",
    "During detected model switching",
    "no secrets, addresses or model response content",
)
MODE_FAILURE_DETAILS = (
    "bots busy",
    "order running",
    "bot settings not supported",
    "context too small",
    "unload failed",
    "load failed",
    "test failed",
    "bot settings not saved",
)
MODE_REASONS = ("previous model restored", "previous model not restored")


def _readme_paths() -> list[Path]:
    """Return existing README paths, including the optional Polish version."""
    paths = [ROOT / "README.md"]
    polish_path = ROOT / "README.pl.md"
    if polish_path.exists():
        paths.append(polish_path)
    return paths


def _read_documents() -> list[str]:
    """Read the English README and the Polish README when it exists."""
    return [path.read_text(encoding="utf-8") for path in _readme_paths()]


def _read_doc(name: str) -> str:
    """Read one English document from docs/."""
    return (ROOT / "docs" / name).read_text(encoding="utf-8")


def _relative_links(text: str) -> list[str]:
    """Return relative Markdown links and HTML image sources, excluding external links and anchors."""
    links = re.findall(r"\[[^\]]*\]\(([^)]+)\)", text)
    links.extend(re.findall(r"<img\b[^>]*?\bsrc\s*=\s*['\"]([^'\"]+)['\"]", text, flags=re.IGNORECASE))
    return [
        link
        for link in links
        if not re.match(r"^[a-z][a-z0-9+.-]*:", link, flags=re.IGNORECASE) and not link.startswith(("#", "//"))
    ]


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
    """The example contains exact bot, model and repository settings and loads successfully."""
    text = EXAMPLE_PATH.read_text(encoding="utf-8")
    assert text == EXPECTED_EXAMPLE
    assert "# [[repos]]" in text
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
    assert "repos" not in data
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
    assert settings.repos == tuple()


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
    """The configuration document has one example and both READMEs have none."""
    expected = f"```toml\n{EXPECTED_EXAMPLE}```"
    configuration = _read_doc("CONFIGURATION.md")

    assert _code_blocks(configuration).count(expected) == 1
    for text in _read_documents():
        assert _code_blocks(text).count(expected) == 0


def test_api_endpoints_are_complete() -> None:
    """The API document lists exactly the public HTTP endpoints."""
    assert _endpoint_paths(_read_doc("API.md")) == sorted(EXPECTED_ENDPOINTS)


def test_readme_required_content() -> None:
    """Required snippets are checked in their destination README or document."""
    configuration = _read_doc("CONFIGURATION.md")
    planner = _read_doc("PLANNER.md")
    api = _read_doc("API.md")
    security_details = _read_doc("SECURITY_DETAILS.md")
    readmes = _read_documents()

    for snippet in REQUIRED_SNIPPETS:
        if snippet in CONFIGURATION_SNIPPETS:
            assert snippet in configuration
        elif snippet in PLANNER_SNIPPETS:
            assert snippet in planner
        elif snippet in API_SNIPPETS:
            assert snippet in api
        elif snippet in SECURITY_SNIPPETS:
            assert snippet in security_details
        else:
            for text in readmes:
                assert snippet in text


def test_readme_config_path_is_explicit_and_safe() -> None:
    """Configuration documents and READMEs require --config and safe paths."""
    documents = [*_read_documents(), _read_doc("CONFIGURATION.md")]
    for text in documents:
        assert "~/.config/roost/roost.toml" in text
        assert "--config" in text
        assert "/tmp/roost.toml" not in text


def test_readme_quick_start_order() -> None:
    """Both READMEs keep the complete setup commands in the planned order."""
    for text in _read_documents():
        positions = [text.find(command) for command in QUICK_START_COMMANDS]
        assert -1 not in positions
        assert positions == sorted(positions)


def test_readme_line_limit() -> None:
    """The English README stays within the planned line limit."""
    assert len((ROOT / "README.md").read_text(encoding="utf-8").splitlines()) <= 120


def _assert_readme_screenshots(path: Path) -> None:
    """Check one README's ordered screenshot row and documentation sections."""
    lines = path.read_text(encoding="utf-8").splitlines()
    screenshot_lines = [line for line in lines if all(source in line for source in SCREENSHOT_SOURCES)]
    assert len(screenshot_lines) == 1
    screenshot_line = screenshot_lines[0]
    assert re.findall(r'<img src="([^"]+)"', screenshot_line) == list(SCREENSHOT_SOURCES)
    assert screenshot_line.count('width="200"') == 4
    screenshot_index = lines.index(screenshot_line)
    assert screenshot_index + 2 < len(lines)
    assert lines[screenshot_index + 1] == ""
    how_it_works_heading = lines[screenshot_index + 2]
    assert how_it_works_heading.startswith("## ")
    next_section_index = next(
        (index for index in range(screenshot_index + 3, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    assert next_section_index < len(lines)
    section = "\n".join(lines[screenshot_index + 3 : next_section_index])
    assert section.count('<img src="docs/how-it-works.svg"') == 1
    first_requirement = next(
        (line for line in lines[next_section_index + 1 :] if line.strip()),
        "",
    )
    assert first_requirement.startswith("- Linux")
    if path.name == "README.md":
        assert how_it_works_heading == "## How it works"
        assert lines[next_section_index] == "## Prerequisites"


def test_readme_screenshots() -> None:
    """Each README has one ordered four-image row before the requirements heading."""
    for path in _readme_paths():
        _assert_readme_screenshots(path)


def test_readme_screenshots_rejects_quick_start_heading(tmp_path: Path) -> None:
    """A Quick start heading in place of requirements is rejected."""
    path = tmp_path / "README.md"
    original = (ROOT / "README.md").read_text(encoding="utf-8")
    modified = original.replace("## Prerequisites", "## Quick start", 1)
    assert modified != original
    path.write_text(modified, encoding="utf-8")

    with pytest.raises(AssertionError):
        _assert_readme_screenshots(path)


def _assert_safe_svg(text: str) -> None:
    """Check the raw SVG text and its parsed structure."""
    namespace = "http://www.w3.org/2000/svg"
    assert text.lower().count("http") == 1
    assert text.count('xmlns="http://www.w3.org/2000/svg"') == 1
    assert "&#" not in text
    assert "<!" not in text

    root = ET.fromstring(text)
    assert root.tag == f"{{{namespace}}}svg"
    title = root.find(f"{{{namespace}}}title")
    desc = root.find(f"{{{namespace}}}desc")
    assert title is not None
    assert desc is not None
    assert title.text is not None
    assert desc.text is not None
    assert title.text.strip() != ""
    assert desc.text.strip() != ""
    scripts = [element for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "script"]
    assert scripts == []


def test_documentation_svgs_are_safe_xml() -> None:
    """Both documentation SVGs have safe raw XML and structure."""
    for filename in ("how-it-works.svg", "message-flow.svg"):
        text = (ROOT / "docs" / filename).read_text(encoding="utf-8")
        _assert_safe_svg(text)

    valid_svg = '<svg xmlns="http://www.w3.org/2000/svg">' + "<title>Safe</title><desc>Safe</desc></svg>"
    _assert_safe_svg(valid_svg)

    invalid_documents = (
        valid_svg.replace("<svg ", '<svg href="http://evil.example" ', 1),
        valid_svg.replace("Safe</title>", "http://evil.example</title>", 1),
        valid_svg.replace(
            "</svg>",
            '<style>@import url("http://evil.example/style.css")</style></svg>',
            1,
        ),
        valid_svg.replace("<svg ", '<svg xmlns:x="http://evil.example" ', 1),
        valid_svg.replace(
            "</svg>",
            '<x:item xmlns:x="http://evil.example"/></svg>',
            1,
        ),
        valid_svg.replace("Safe</title>", "&#104;ttp</title>", 1),
        valid_svg.replace("</svg>", "<script/></svg>", 1),
        valid_svg.replace("<title>Safe</title>", "<title/>", 1),
    )
    for document in invalid_documents:
        with pytest.raises(AssertionError):
            _assert_safe_svg(document)


def test_readme_apk_release_paragraphs() -> None:
    """Each README starts the app section with a ready APK release paragraph."""
    for path in _readme_paths():
        text = path.read_text(encoding="utf-8")
        assert APK_RELEASE_URL in text
        release_index = text.index(APK_RELEASE_URL)
        section_start = text.rfind("\n## ", 0, release_index) + 1
        section = text[section_start:]
        heading, first_paragraph, _ = section.split("\n\n", 2)
        assert heading.startswith("## ")
        assert "APK" in first_paragraph
        assert APK_RELEASE_URL in first_paragraph
        assert text.count(first_paragraph) == 1


def test_readme_documents_every_settings_field() -> None:
    """The configuration document names every top-level and nested TOML setting."""
    configuration = _read_doc("CONFIGURATION.md")
    for field in fields(Settings):
        assert f"`{field.name}`" in configuration
    for snippet in NESTED_SETTING_SNIPPETS:
        assert snippet in configuration


def test_relative_links_include_html_image_sources() -> None:
    """Relative HTML image sources are checked like Markdown links."""
    text = (
        "[Guide](docs/GUIDE.md) "
        '<img src="docs/screenshots/status.png" alt="Status"> '
        '<img src="https://example.com/external.png" alt="External"> '
        "[Anchor](#section)"
    )

    assert _relative_links(text) == ["docs/GUIDE.md", "docs/screenshots/status.png"]


def test_relative_documentation_links_exist() -> None:
    """Every relative Markdown link in READMEs and docs points to a file."""
    polish_path = ROOT / "README.pl.md"
    paths = [*_readme_paths(), *sorted((ROOT / "docs").glob("*.md"))]

    for path in paths:
        text = path.read_text(encoding="utf-8")
        for link in _relative_links(text):
            if link == "README.pl.md" and not polish_path.exists():
                continue
            target = (path.parent / link).resolve()
            assert target.is_file(), f"{path.relative_to(ROOT)}: {link}"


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


def test_hermes_readme_guidance() -> None:
    """Both READMEs describe installer discovery, credentials and directory layouts."""
    for path in _readme_paths():
        text = path.read_text(encoding="utf-8")
        for snippet in HERMES_README_SNIPPETS:
            assert snippet in text
        assert text.count("$HERMES_HOME") == 1
        assert text.count("API_SERVER_ENABLED=true") == 1
        assert text.count("<name>.env") == 3
        assert text.count("profiles/<name>/") == 2


def test_readme_model_switching_guidance() -> None:
    """The English README states which programs are scanned and switched."""
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "The app shows models found in Basalt, Ollama and llama-server and switches all bots to them." in english


def test_hermes_configuration_guidance() -> None:
    """The configuration guide documents discovery, safe switching and recovery."""
    configuration = _read_doc("CONFIGURATION.md")
    for snippet in HERMES_CONFIGURATION_SNIPPETS:
        assert snippet in configuration


def test_model_status_and_mode_api_guidance() -> None:
    """The API guide documents model fields, identifiers and safe job results."""
    api = _read_doc("API.md")
    for snippet in API_MODEL_SNIPPETS:
        assert snippet in api
    for detail in MODE_FAILURE_DETAILS:
        assert f"`{detail}`" in api
    for reason in MODE_REASONS:
        assert f"`{reason}`" in api


def test_project_versions_match() -> None:
    """The package and Android version names stay synchronized without a release literal."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    gradle = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    match = re.search(r'versionName\s*=\s*"([^"]+)"', gradle)
    assert match is not None
    assert project["project"]["version"] == match.group(1)
