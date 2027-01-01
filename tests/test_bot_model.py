"""Tests for reading bot model configuration and resolving detected models."""

from pathlib import Path
from unittest.mock import call, patch

import pytest

from roost.bot_model import _parse_value, normalize_model_url, read_bot_model, used_detected_model
from roost.config import BotConfig
from roost.model_discovery import DetectedModel

_URL = "http://127.0.0.1:8090"


def _write(path: Path, text: str) -> None:
    """Write one test configuration file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _model_config(bots_dir: Path, bot: str, default: str = "model", base_url: str = _URL) -> None:
    """Write one separate-layout bot model section."""
    _write(bots_dir / bot / "config.yaml", f"model:\n  default: {default}\n  base_url: {base_url}\n")


def _detected(model_id: str = "basalt/model", program: str = "Basalt", loaded: bool = False) -> DetectedModel:
    """Build one detected model with deterministic public fields."""
    return DetectedModel(model_id, program, "model", _URL, loaded, None)


def _bots(*names: str) -> tuple[BotConfig, ...]:
    """Build bot configurations for resolver tests."""
    return tuple(BotConfig(name=name, port=8642 + index, label=name) for index, name in enumerate(names))


def test_read_bot_model_supports_separate_and_hermes_layouts(tmp_path: Path) -> None:
    """Both supported folder layouts resolve the same model keys."""
    separate = tmp_path / "separate"
    _write(separate / "bot-coder" / "config.yaml", "model:\n  default: separate\n  base_url: http://127.0.0.1:8090\n")
    _write(tmp_path / "hermes" / "config.yaml", "model:\n  default: default-model\n")
    _write(tmp_path / "hermes" / "profiles" / "bot with space" / "config.yaml", "model:\n  default: profile-model\n")
    assert read_bot_model(separate, "bot-coder") == {"default": "separate", "base_url": _URL}
    assert read_bot_model(tmp_path / "hermes", "default") == {"default": "default-model"}
    assert read_bot_model(tmp_path / "hermes", "bot with space") == {"default": "profile-model"}


def test_read_bot_model_parses_quotes_comments_and_ignores_other_sections(tmp_path: Path) -> None:
    """Only top-level model keys are returned and quoted hash characters survive."""
    _write(
        tmp_path / "bot-coder" / "config.yaml",
        """# leading comment
model: # model section
# column-zero comment
  unknown:
    default: wrong
  unknown_list:
    - default: wrong
      base_url: http://127.0.0.1:8091
  unknown_indentless:
  - default: wrong
  default: "org/model#1" # outside comment
  base_url: 'http://localhost:8090/v1/' # another comment
other:
  default: wrong
""",
    )
    assert read_bot_model(tmp_path, "bot-coder") == {
        "default": "org/model#1",
        "base_url": "http://localhost:8090/v1/",
    }


def test_read_bot_model_distinguishes_missing_and_unreadable_files(tmp_path: Path) -> None:
    """Missing files are unknown while readable files without a usable section are empty."""
    assert read_bot_model(tmp_path, "missing") is None
    _write(tmp_path / "other" / "config.yaml", "other:\n  default: value\n")
    _write(tmp_path / "scalar" / "config.yaml", "model: scalar\n  default: value\n")
    _write(tmp_path / "broken" / "config.yaml", 'model:\n  default: "unterminated\n')
    assert read_bot_model(tmp_path, "other") == {}
    assert read_bot_model(tmp_path, "scalar") == {}
    assert read_bot_model(tmp_path, "broken") == {}


@pytest.mark.parametrize("config", ["model:\n  - default: wrong\n    base_url: bad\n  default: good\n"])
def test_read_bot_model_rejects_model_sequence(tmp_path: Path, config: str) -> None:
    """A model-level sequence invalidates the section and all later keys."""
    _write(tmp_path / "bot-coder" / "config.yaml", config)
    assert read_bot_model(tmp_path, "bot-coder") == {}


def test_parse_value_rejects_an_unterminated_quote() -> None:
    """Malformed scalar input reports the exact parser error for direct callers."""
    with pytest.raises(ValueError, match="Unterminated quote"):
        _parse_value('"foo"bar')


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://localhost:8090/v1/", _URL),
        ("http://localhost:8090/v1", _URL),
        ("http://127.0.0.1:8090/", _URL),
        ("http://localhost:8090", _URL),
        ("http://127.0.0.1:8090/v1", _URL),
    ],
)
def test_normalize_model_url_accepts_canonical_loopback_variants(value: str, expected: str) -> None:
    """Localhost, optional /v1 and trailing slashes produce one base URL."""
    assert normalize_model_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8090",
        "http://example.com:8090",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:not-a-port",
        "http://user@127.0.0.1:8090",
        "http://127.0.0.1:8090/api",
        "http://127.0.0.1:8090/v1;foo",
        "http://127.0.0.1:8090/;foo",
        "http://127.0.0.1:8090/v1;",
        "http://127.0.0.1:8090/;",
        "http://127.0.0.1:8090?query=1",
        "http://127.0.0.1:8090#fragment",
    ],
)
def test_normalize_model_url_rejects_unsafe_or_non_base_addresses(value: str) -> None:
    """Only explicit valid loopback HTTP base URLs are accepted."""
    assert normalize_model_url(value) is None


def test_used_detected_model_requires_every_readable_bot_and_reads_once(tmp_path: Path) -> None:
    """All readable bots must match, missing files are skipped and each file is read once."""
    bots_dir = tmp_path / "bots"
    bots = _bots("missing", "one", "two")
    _model_config(bots_dir, "one")
    _model_config(bots_dir, "two")
    detected = _detected()
    with patch("roost.bot_model.read_bot_model", wraps=read_bot_model) as read:
        assert used_detected_model(bots_dir, bots, (detected,)) == detected

    assert read.call_args_list == [call(bots_dir, bot.name) for bot in bots]


@pytest.mark.parametrize(("default", "base_url"), [("other", _URL), ("model", "http://127.0.0.1:8091")])
def test_used_detected_model_rejects_different_name_or_address(tmp_path: Path, default: str, base_url: str) -> None:
    """A single name or URL mismatch prevents a used-model result."""
    bots_dir = tmp_path / "bots"
    _model_config(bots_dir, "one", default=default, base_url=base_url)
    assert used_detected_model(bots_dir, _bots("one"), (_detected(),)) is None


def test_used_detected_model_empty_section_blocks_and_no_readable_files_returns_none(tmp_path: Path) -> None:
    """A readable empty section cannot confirm a model, and no readable files cannot either."""
    bots_dir = tmp_path / "bots"
    _write(bots_dir / "empty" / "config.yaml", "model:\n")
    _model_config(bots_dir, "matching")

    assert used_detected_model(bots_dir, _bots("empty", "matching"), (_detected(),)) is None
    assert used_detected_model(bots_dir, _bots("absent"), (_detected(),)) is None


def test_used_detected_model_returns_first_matching_detected_model(tmp_path: Path) -> None:
    """Detection order decides when the same bot configuration matches multiple entries."""
    bots_dir = tmp_path / "bots"
    _model_config(bots_dir, "one")
    first = _detected()
    second = _detected(model_id="ollama/model", program="Ollama", loaded=True)

    assert used_detected_model(bots_dir, _bots("one"), (first, second)) == first
