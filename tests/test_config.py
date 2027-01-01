"""Tests for loading and validating the TOML server configuration."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from roost import config
from roost.config import DEFAULT_BOTS, BotConfig, ModelConfig, Settings, load_settings


@pytest.fixture(name="config_path")
def config_path_fixture(tmp_path: Path) -> Path:
    """Create a valid configuration file in a temporary directory."""
    path = tmp_path / "roost.toml"
    path.write_text(
        f'host = "127.0.0.1"\n'
        "port = 8650\n"
        f'bots_dir = "{tmp_path / "bots"}"\n'
        f'state_dir = "{tmp_path / "state"}"\n',
        encoding="utf-8",
    )
    return path


def _rewrite_field(path: Path, field: str, value: str | None) -> None:
    """Replace one TOML field with a raw value, or remove it when value is None."""
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith(f"{field} =")]
    if value is not None:
        lines.append(f"{field} = {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_bots(path: Path, text: str) -> None:
    """Append raw TOML bot configuration to a valid base file."""
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")


def _assert_invalid_bots(path: Path, text: str) -> None:
    """Require a sanitized bots error for one invalid configuration value."""
    _append_bots(path, text)
    with pytest.raises(ValueError, match="bots") as exc_info:
        load_settings(path)
    assert str(exc_info.value) == "Invalid bots configuration"


def _assert_invalid_models(path: Path, text: str) -> None:
    """Require a sanitized models error for one invalid configuration value."""
    _append_bots(path, text)
    with pytest.raises(ValueError, match="models") as exc_info:
        load_settings(path)
    assert str(exc_info.value) == "Invalid models configuration"


def _assert_invalid_repos(path: Path, text: str) -> None:
    """Require the sanitized repository error for one invalid value."""
    _append_bots(path, text)
    with pytest.raises(ValueError, match="repos") as exc_info:
        load_settings(path)
    assert str(exc_info.value) == "Invalid repos configuration"


def test_load_valid_settings(config_path: Path, tmp_path: Path) -> None:
    """A valid TOML file produces all settings with their expected values."""
    settings = load_settings(config_path)

    assert settings == Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
    )


def test_repos_preserve_order_defaults_and_aware_since(config_path: Path, tmp_path: Path) -> None:
    """Repository tables retain order, command defaults and timezone-aware since values."""
    missing = tmp_path / "missing-repository"
    assert not missing.exists()
    _append_bots(
        config_path,
        f"""
[[repos]]
name = "Repo.One"
path = "{missing}"
since = 2027-01-01T12:00:00+02:00

[[repos]]
name = "repo_two"
path = "/another/repository"
git = ["custom-git", "--flag"]
""",
    )

    settings = load_settings(config_path)

    assert settings.repos == (
        config.RepoConfig(
            name="Repo.One",
            path=str(missing),
            since=datetime(2027, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2))),
        ),
        config.RepoConfig(
            name="repo_two",
            path="/another/repository",
            git=("custom-git", "--flag"),
        ),
    )


def test_missing_repos_means_empty(config_path: Path) -> None:
    """An omitted repository array preserves the empty default."""
    repos = load_settings(config_path).repos
    assert repos == tuple()


def test_empty_repos_means_empty(config_path: Path) -> None:
    """An explicit empty repository array has the same empty default."""
    _append_bots(config_path, "repos = []\n")

    repos = load_settings(config_path).repos
    assert repos == tuple()


def test_missing_bots_uses_default_bots(config_path: Path) -> None:
    """An omitted bots section preserves the five default bot configurations."""
    assert load_settings(config_path).bots == DEFAULT_BOTS


def test_custom_bots_preserve_order_and_default_label(config_path: Path) -> None:
    """Custom tables retain their order and default an omitted label to the name."""
    _append_bots(
        config_path,
        """
[[bots]]
name = "bot-one"
port = 8651
label = "First bot"

[[bots]]
name = "bot-two"
port = 8652
""",
    )

    settings = load_settings(config_path)

    assert settings.bots == (
        BotConfig(name="bot-one", port=8651, label="First bot"),
        BotConfig(name="bot-two", port=8652, label="bot-two"),
    )


def test_optional_note_fields_default_to_empty(config_path: Path) -> None:
    """Omitted note fields preserve the original empty-text behavior."""
    settings = load_settings(config_path)

    assert settings.note_prefix == ""
    assert settings.note_aside == ""


def test_approvals_defaults_to_true(config_path: Path) -> None:
    """An omitted approvals field preserves the enabled queue behavior."""
    assert load_settings(config_path).approvals is True


@pytest.mark.parametrize(("raw_value", "expected"), [("true", True), ("false", False)])
def test_approvals_accepts_boolean_values(config_path: Path, raw_value: str, expected: bool) -> None:
    """Both TOML boolean values are preserved in the immutable settings."""
    _rewrite_field(config_path, "approvals", raw_value)

    assert load_settings(config_path).approvals is expected


@pytest.mark.parametrize("raw_value", ["1", '"no"'])
def test_approvals_rejects_non_boolean_values(config_path: Path, raw_value: str) -> None:
    """Numbers and strings cannot enable or disable the approvals queue."""
    _rewrite_field(config_path, "approvals", raw_value)

    with pytest.raises(ValueError, match="approvals"):
        load_settings(config_path)


def test_model_url_defaults_to_empty(config_path: Path) -> None:
    """An omitted model server address preserves the unset configuration."""
    assert load_settings(config_path).model_url == ""


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ('""', ""),
        ('"http://127.0.0.1:8090"', "http://127.0.0.1:8090"),
    ],
)
def test_model_url_accepts_empty_and_loopback_addresses(config_path: Path, raw_value: str, expected: str) -> None:
    """Empty and exact loopback HTTP addresses are preserved in settings."""
    _rewrite_field(config_path, "model_url", raw_value)

    assert load_settings(config_path).model_url == expected


@pytest.mark.parametrize(
    ("raw_value", "value"),
    [
        ("123", "123"),
        ('"https://127.0.0.1:8090"', "https://127.0.0.1:8090"),
        ('"http://example.com:8090"', "http://example.com:8090"),
        ('"http://127.0.0.1"', "http://127.0.0.1"),
        ('"http://127.0.0.1:8090/"', "http://127.0.0.1:8090/"),
        ('"http://127.0.0.1:8090/x"', "http://127.0.0.1:8090/x"),
        ('"http://user@127.0.0.1:8090"', "http://user@127.0.0.1:8090"),
        ('"http://127.0.0.1:0"', "http://127.0.0.1:0"),
        ('"http://127.0.0.1:65536"', "http://127.0.0.1:65536"),
        ('"http://127.0.0.1:100000"', "http://127.0.0.1:100000"),
        ('"http://127.0.0.1:8090\\n"', "http://127.0.0.1:8090\n"),
        ('"http://127.0.0.1:8650"', "http://127.0.0.1:8650"),
    ],
)
def test_model_url_rejects_invalid_values_without_exposing_them(config_path: Path, raw_value: str, value: str) -> None:
    """Invalid addresses identify model_url without printing the supplied value."""
    _rewrite_field(config_path, "model_url", raw_value)

    with pytest.raises(ValueError, match="model_url") as exc_info:
        load_settings(config_path)
    assert value not in str(exc_info.value)


def test_file_settings_default_to_compatible_values(config_path: Path) -> None:
    """Omitted file settings preserve paths on the PC and disable photo visibility."""
    settings = load_settings(config_path)

    assert settings.bot_home == ""
    assert settings.photos is False


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ('""', ""),
        ('"/opt/data"', "/opt/data"),
    ],
)
def test_bot_home_accepts_empty_and_absolute_paths(config_path: Path, raw_value: str, expected: str) -> None:
    """Empty text and an absolute container path are preserved exactly."""
    _rewrite_field(config_path, "bot_home", raw_value)

    assert load_settings(config_path).bot_home == expected


@pytest.mark.parametrize(
    ("raw_value", "message"),
    [
        ('"relative/path"', "bot_home must be an absolute path"),
        ("123", "Invalid type for bot_home: expected str"),
    ],
)
def test_bot_home_rejects_invalid_values(config_path: Path, raw_value: str, message: str) -> None:
    """Relative paths and non-text values are refused with field-specific errors."""
    _rewrite_field(config_path, "bot_home", raw_value)

    with pytest.raises(ValueError, match="bot_home") as exc_info:
        load_settings(config_path)
    assert str(exc_info.value) == message


def test_photos_accepts_true(config_path: Path) -> None:
    """A TOML true value enables photo visibility in settings."""
    _rewrite_field(config_path, "photos", "true")

    assert load_settings(config_path).photos is True


def test_photos_rejects_text(config_path: Path) -> None:
    """Text cannot enable photo visibility and produces the standard type error."""
    _rewrite_field(config_path, "photos", '"true"')

    with pytest.raises(ValueError, match="photos") as exc_info:
        load_settings(config_path)
    assert str(exc_info.value) == "Invalid type for photos: expected bool"


@pytest.mark.parametrize(
    ("field", "raw_value", "expected"),
    [
        ("note_prefix", '"prefix"', "prefix"),
        ("note_prefix", '"prefix\\nline"', "prefix\nline"),
        ("note_aside", '"aside"', "aside"),
        ("note_aside", '"aside\\nline"', "aside\nline"),
    ],
)
def test_optional_note_fields_preserve_text(config_path: Path, field: str, raw_value: str, expected: str) -> None:
    """Provided note text is preserved exactly for every field and variant."""
    _rewrite_field(config_path, field, raw_value)

    settings = load_settings(config_path)

    assert getattr(settings, field) == expected


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("host", '"0.0.0.0"'),
        ("host", "123"),
        ("bots_dir", '"relative/bots"'),
        ("bots_dir", "123"),
        ("state_dir", '"relative/state"'),
        ("state_dir", "false"),
        ("note_prefix", "123"),
        ("note_aside", "123"),
    ],
)
def test_invalid_field_value(config_path: Path, field: str, value: str) -> None:
    """An invalid value or type identifies the field in a ValueError."""
    _rewrite_field(config_path, field, value)

    with pytest.raises(ValueError, match=field):
        load_settings(config_path)


@pytest.mark.parametrize("port", [1024, 8651, 65535])
def test_server_port_accepts_documented_range(config_path: Path, port: int) -> None:
    """The server accepts the lower bound, an ordinary port and the upper bound."""
    _rewrite_field(config_path, "port", str(port))

    assert load_settings(config_path).port == port


@pytest.mark.parametrize("raw_value", ["1023", "65536", "true"])
def test_server_port_rejects_invalid_values(config_path: Path, raw_value: str) -> None:
    """Ports outside the server range and boolean values are rejected."""
    _rewrite_field(config_path, "port", raw_value)

    with pytest.raises(ValueError, match="port"):
        load_settings(config_path)


def test_server_port_cannot_equal_a_bot_port(config_path: Path) -> None:
    """A server and bot cannot share one listening port."""
    _append_bots(config_path, '[[bots]]\nname = "bot-one"\nport = 8650\n')

    with pytest.raises(ValueError, match="port"):
        load_settings(config_path)


@pytest.mark.parametrize(
    "raw_bots",
    [
        'bots = "not-a-list"',
        "bots = 1",
        'bots = ["not-a-table"]',
        "bots = []",
    ],
)
def test_invalid_bots_containers(config_path: Path, raw_bots: str) -> None:
    """Non-table values, non-table entries and an empty list are refused."""
    _assert_invalid_bots(config_path, raw_bots)


def test_too_many_bots(config_path: Path) -> None:
    """More than twenty bot tables are refused."""
    tables = "\n".join(f'[[bots]]\nname = "bot-{index}"\nport = {9000 + index}\n' for index in range(21))

    _assert_invalid_bots(config_path, tables)


@pytest.mark.parametrize(
    "raw_bots",
    [
        '[[bots]]\nname = "bot-one"\n',
        "[[bots]]\nport = 8651\n",
        '[[bots]]\nname = "bot-one"\nport = 8651\nextra = "value"\n',
    ],
)
def test_invalid_bots_fields(config_path: Path, raw_bots: str) -> None:
    """Missing required fields and unknown bot fields are refused."""
    _assert_invalid_bots(config_path, raw_bots)


@pytest.mark.parametrize(
    "raw_bots",
    [
        "[[bots]]\nname = 1\nport = 8651\n",
        "[[bots]]\nname = true\nport = 8651\n",
        '[[bots]]\nname = "bot-one"\nport = "8651"\n',
        '[[bots]]\nname = "bot-one"\nport = true\n',
        '[[bots]]\nname = "bot-one"\nport = 8651\nlabel = 1\n',
        '[[bots]]\nname = "bot-one"\nport = 8651\nlabel = true\n',
    ],
)
def test_invalid_bots_types(config_path: Path, raw_bots: str) -> None:
    """Bot names, ports and labels must have their documented TOML types."""
    _assert_invalid_bots(config_path, raw_bots)


@pytest.mark.parametrize("name", ["", "Bot", "-bot", "_bot", "bot.name", "bot/name", "a" * 65])
def test_invalid_bot_names(config_path: Path, name: str) -> None:
    """Names must be safe, lowercase path components of at most 64 characters."""
    _assert_invalid_bots(config_path, f'[[bots]]\nname = "{name}"\nport = 8651\n')


@pytest.mark.parametrize("port", ["0", "-1", "65536"])
def test_invalid_bot_ports(config_path: Path, port: str) -> None:
    """Bot ports outside one through 65535 are refused."""
    _assert_invalid_bots(config_path, f'[[bots]]\nname = "bot-one"\nport = {port}\n')


@pytest.mark.parametrize("label", ['""', '"   "', '"' + "x" * 41 + '"', "123", "true"])
def test_invalid_bot_labels(config_path: Path, label: str) -> None:
    """Labels must be nonblank text no longer than forty characters."""
    _assert_invalid_bots(config_path, f'[[bots]]\nname = "bot-one"\nport = 8651\nlabel = {label}\n')


@pytest.mark.parametrize(
    "raw_bots",
    [
        ('[[bots]]\nname = "bot-one"\nport = 8651\n' + '[[bots]]\nname = "bot-one"\nport = 8652\n'),
        ('[[bots]]\nname = "bot-one"\nport = 8651\n' + '[[bots]]\nname = "bot-two"\nport = 8651\n'),
    ],
)
def test_duplicate_bots(config_path: Path, raw_bots: str) -> None:
    """Duplicate names and duplicate ports are both refused."""
    _assert_invalid_bots(config_path, raw_bots)


@pytest.mark.parametrize("field", ["host", "port", "bots_dir", "state_dir"])
def test_missing_field(config_path: Path, field: str) -> None:
    """Every required setting is reported when it is absent."""
    _rewrite_field(config_path, field, None)

    with pytest.raises(ValueError, match=field):
        load_settings(config_path)


def test_missing_file(tmp_path: Path) -> None:
    """A nonexistent configuration path is a ValueError naming path."""
    with pytest.raises(ValueError, match="path"):
        load_settings(tmp_path / "missing.toml")


def test_relative_config_path() -> None:
    """A relative configuration path is rejected before it is opened."""
    with pytest.raises(ValueError, match="path"):
        load_settings(Path("relative.toml"))


def test_malformed_toml(config_path: Path) -> None:
    """Malformed TOML is reported as a configuration path error."""
    config_path.write_text("host = [", encoding="utf-8")

    with pytest.raises(ValueError, match="path"):
        load_settings(config_path)


def test_missing_models_means_no_models(config_path: Path) -> None:
    """Omitted models disable model switching."""
    settings = load_settings(config_path)

    assert settings.models == tuple()


def test_empty_models_means_no_models(config_path: Path) -> None:
    """An explicit empty models array also disables model switching."""
    _append_bots(config_path, "models = []\n")

    settings = load_settings(config_path)

    assert settings.models == tuple()


def test_active_models_fallback_is_removed() -> None:
    """The removed fallback helper is not part of the configuration API."""
    with pytest.raises(AttributeError, match="active_models"):
        getattr(config, "active_models")


def test_custom_models_preserve_order_labels_and_requirements(config_path: Path) -> None:
    """Model tables retain their order, default labels and configured commands."""
    _append_bots(
        config_path,
        """
[[models]]
id = "first"
label = "First model"
service = "first.service"
command = ["/bin/first", "--flag"]
running_bots = ["bot-coder"]
stopped_bots = ["bot-assistant"]

[[models]]
id = "second"
service = "second.service"
command = ["/bin/second"]
""",
    )

    settings = load_settings(config_path)

    assert settings.models == (
        ModelConfig(
            id="first",
            label="First model",
            service="first.service",
            command=("/bin/first", "--flag"),
            running_bots=("bot-coder",),
            stopped_bots=("bot-assistant",),
        ),
        ModelConfig(
            id="second",
            label="second",
            service="second.service",
            command=("/bin/second",),
        ),
    )


@pytest.mark.parametrize(
    "raw_models",
    ['models = "not-a-list"', "models = 1", 'models = ["not-a-table"]'],
)
def test_invalid_models_containers(config_path: Path, raw_models: str) -> None:
    """Non-table model values and non-table entries are refused."""
    _assert_invalid_models(config_path, raw_models)


def test_too_many_models(config_path: Path) -> None:
    """More than ten model tables are refused."""
    tables = "\n".join(
        f'[[models]]\nid = "model-{index}"\nservice = "service-{index}"\ncommand = ["/bin/true"]\n'
        for index in range(11)
    )

    _assert_invalid_models(config_path, tables)


@pytest.mark.parametrize(
    "raw_models",
    [
        '[[models]]\nservice = "svc"\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = "one"\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = "one"\nservice = "svc"\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nextra = "value"\n',
    ],
)
def test_invalid_model_fields(config_path: Path, raw_models: str) -> None:
    """Missing required fields and unknown model fields are refused."""
    _assert_invalid_models(config_path, raw_models)


@pytest.mark.parametrize(
    "raw_models",
    [
        '[[models]]\nid = 1\nservice = "svc"\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = true\nservice = "svc"\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = "one"\nservice = 1\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = "one"\nservice = true\ncommand = ["/bin/true"]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nlabel = 1\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nlabel = true\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = "/bin/true"\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = [1]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = [true]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nrunning_bots = "bot-coder"\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nrunning_bots = [1]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nstopped_bots = "bot-coder"\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nstopped_bots = [false]\n',
    ],
)
def test_invalid_model_types(config_path: Path, raw_models: str) -> None:
    """Model identifiers, services, commands and bot arrays require their TOML types."""
    _assert_invalid_models(config_path, raw_models)


@pytest.mark.parametrize("model_id", ["", "Bot", "-bot", "_bot", "bot.name", "bot/name", "a" * 65, "mixed"])
def test_invalid_model_ids(config_path: Path, model_id: str) -> None:
    """Model ids are safe lowercase components and cannot be the mixed fallback."""
    raw = f'[[models]]\nid = "{model_id}"\nservice = "svc"\ncommand = ["/bin/true"]\n'

    _assert_invalid_models(config_path, raw)


@pytest.mark.parametrize("label", ['""', '"   "', '"' + "x" * 41 + '"', "123", "true"])
def test_invalid_model_labels(config_path: Path, label: str) -> None:
    """Model labels are nonblank text no longer than forty characters."""
    raw = f'[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nlabel = {label}\n'

    _assert_invalid_models(config_path, raw)


@pytest.mark.parametrize("service", ["", "bad service", ".service", "a" * 129, "service/name"])
def test_invalid_model_services(config_path: Path, service: str) -> None:
    """Services use the documented safe systemd-name alphabet and length."""
    raw = f'[[models]]\nid = "one"\nservice = "{service}"\ncommand = ["/bin/true"]\n'

    _assert_invalid_models(config_path, raw)


@pytest.mark.parametrize(
    "command",
    [
        "[]",
        '[""]',
        '["relative/script"]',
        '["/bin/true", ""]',
        '["/bin/true", "bad\\u0000"]',
    ],
)
def test_invalid_model_commands(config_path: Path, command: str) -> None:
    """Commands are nonempty absolute argument lists without empty or NUL elements."""
    raw = f'[[models]]\nid = "one"\nservice = "svc"\ncommand = {command}\n'

    _assert_invalid_models(config_path, raw)


@pytest.mark.parametrize(
    "raw_models",
    [
        '[[models]]\nid = "same"\nservice = "one"\ncommand = ["/bin/one"]\n'
        '[[models]]\nid = "same"\nservice = "two"\ncommand = ["/bin/two"]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nrunning_bots = ["bot-unknown"]\n',
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nstopped_bots = ["bot-unknown"]\n',
    ],
)
def test_invalid_model_identities_and_bot_references(config_path: Path, raw_models: str) -> None:
    """Duplicate ids and bot requirements outside the configured bot list are refused."""
    _assert_invalid_models(config_path, raw_models)


def test_model_config_model_defaults_to_none(config_path: Path) -> None:
    """An omitted optional model name preserves the existing model configuration."""
    _append_bots(
        config_path,
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\n',
    )

    assert load_settings(config_path).models[0].model is None


def test_model_config_model_preserves_program_name(config_path: Path) -> None:
    """A configured model name keeps its slash and exact text."""
    _append_bots(
        config_path,
        '[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nmodel = "org/model"\n',
    )

    assert load_settings(config_path).models[0].model == "org/model"


@pytest.mark.parametrize("raw_model", ["1", "true", '""', '"   "'])
def test_model_config_model_rejects_invalid_values(config_path: Path, raw_model: str) -> None:
    """A present model name must be nonempty text rather than another TOML type."""
    _append_bots(
        config_path,
        f'[[models]]\nid = "one"\nservice = "svc"\ncommand = ["/bin/true"]\nmodel = {raw_model}\n',
    )

    with pytest.raises(ValueError) as exc_info:
        load_settings(config_path)
    assert str(exc_info.value) == "Invalid models configuration"


@pytest.mark.parametrize(
    "raw_repos",
    ['repos = "not-a-list"', "repos = 1", 'repos = ["not-a-table"]'],
)
def test_invalid_repos_containers(config_path: Path, raw_repos: str) -> None:
    """Non-list repository values and non-table entries are refused."""
    _assert_invalid_repos(config_path, raw_repos)


def test_too_many_repos(config_path: Path) -> None:
    """More than ten repository tables are refused."""
    tables = "\n".join(f'[[repos]]\nname = "repo-{index}"\npath = "/repo/{index}"\n' for index in range(11))

    _assert_invalid_repos(config_path, tables)


def test_ten_repos_are_accepted(config_path: Path) -> None:
    """Exactly ten repository tables remain valid."""
    tables = "\n".join(f'[[repos]]\nname = "repo-{index}"\npath = "/repo/{index}"\n' for index in range(10))
    _append_bots(config_path, tables)

    assert len(load_settings(config_path).repos) == 10


@pytest.mark.parametrize(
    "raw_repos",
    [
        '[[repos]]\npath = "/repo"\n',
        '[[repos]]\nname = "repo"\n',
        '[[repos]]\nname = "repo"\npath = "/repo"\nextra = "value"\n',
    ],
)
def test_invalid_repo_fields(config_path: Path, raw_repos: str) -> None:
    """Missing required fields and unknown repository fields are refused."""
    _assert_invalid_repos(config_path, raw_repos)


@pytest.mark.parametrize("name", ["", "...", "a" * 65, "bot/name", "bad name"])
def test_invalid_repo_names(config_path: Path, name: str) -> None:
    """Repository names enforce the documented alphabet, length and dot rule."""
    _assert_invalid_repos(config_path, f'[[repos]]\nname = "{name}"\npath = "/repo"\n')


@pytest.mark.parametrize("name", ["A.b_c-d", "_", "-", ".a", "a" * 64])
def test_valid_repo_names(config_path: Path, name: str) -> None:
    """Repository names accept every documented character and the 64-character boundary."""
    _append_bots(config_path, f'[[repos]]\nname = "{name}"\npath = "/repo"\n')

    assert load_settings(config_path).repos[0].name == name


def test_duplicate_repo_names(config_path: Path) -> None:
    """Two repository tables cannot reuse one name."""
    tables = '[[repos]]\nname = "same"\npath = "/one"\n' + '[[repos]]\nname = "same"\npath = "/two"\n'

    _assert_invalid_repos(config_path, tables)


@pytest.mark.parametrize("raw_path", ['"relative/path"', '""', "1", "true", '"bad\\u0000/path"'])
def test_invalid_repo_paths(config_path: Path, raw_path: str) -> None:
    """Repository paths must be absolute, nonempty text without NUL."""
    _assert_invalid_repos(config_path, f'[[repos]]\nname = "repo"\npath = {raw_path}\n')


@pytest.mark.parametrize("raw_name", ["1", "true", "[]"])
def test_invalid_repo_name_types(config_path: Path, raw_name: str) -> None:
    """Repository names must be text rather than another TOML type."""
    _assert_invalid_repos(config_path, f'[[repos]]\nname = {raw_name}\npath = "/repo"\n')


@pytest.mark.parametrize(
    "raw_git",
    ['"git"', "[]", '[""]', "[1]", "[true]", '["git", ""]', '["git", "bad\\u0000"]'],
)
def test_invalid_repo_git(config_path: Path, raw_git: str) -> None:
    """Repository commands are nonempty argument lists without empty or NUL words."""
    _assert_invalid_repos(config_path, f'[[repos]]\nname = "repo"\npath = "/repo"\ngit = {raw_git}\n')


@pytest.mark.parametrize(
    "raw_since",
    ["2027-01-01", "2027-01-01T12:00:00", '"2027-01-01T12:00:00Z"', "1", "true"],
)
def test_invalid_repo_since(config_path: Path, raw_since: str) -> None:
    """Repository since values require an aware TOML datetime."""
    _assert_invalid_repos(config_path, f'[[repos]]\nname = "repo"\npath = "/repo"\nsince = {raw_since}\n')
