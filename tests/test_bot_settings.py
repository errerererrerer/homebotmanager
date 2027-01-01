"""Tests for byte-preserving bot model settings and transactional saves."""

from collections.abc import Callable
import logging
import os
from pathlib import Path
import stat
from unittest.mock import patch
import pytest
from roost.bot_model import read_bot_model
from roost.bot_settings import (
    BotSettingsItem,
    BotSettingsSaveError,
    BotSettingsUnsupported,
    prepare_bot_settings,
    render_bot_settings,
    save_bot_settings,
)
from roost.config import BotConfig

_ORIGINAL = (
    b"model:\n  default: old-model # keep # value\n  base_url: http://old.example # endpoint\n"
    b"  context_length: 1000\nother:\n  default: untouched\n"
)
_RENDERED = (
    b'model:\n  default: "qwen3:0.6b" # keep # value\n  base_url: "https://new.example/v1" # endpoint\n'
    b"  context_length: 64000\nother:\n  default: untouched\n"
)
_LAYOUTS = [
    ("separate", "bot-one", "bot-one/config.yaml"),
    ("hermes-default", "default", "config.yaml"),
    ("hermes-profile", "bot-one", "profiles/bot-one/config.yaml"),
]


def _bot(name: str = "bot-one") -> BotConfig:
    return BotConfig(name=name, port=8642, label=name)


def _write(path: Path, content: bytes = _ORIGINAL, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)


def _render(items: tuple[BotSettingsItem, ...]) -> tuple[BotSettingsItem, ...]:
    return render_bot_settings(items, "qwen3:0.6b", "https://new.example/v1", 64000)


def _crlf(default: str, base_url: str, context: str) -> bytes:
    return (
        "# before\r\nmodel: # section comment\r\n"
        f"  default: {default} # comment # inside\r\n  base_url: {base_url}\r\n"
        f"  context_length: {context} # context comment\r\n  provider: 'custom'\r\nother:\r\n"
        "  default: untouched\r\n  base_url: untouched\r\n"
    ).encode()


def _items(tmp_path: Path, content: bytes = _ORIGINAL) -> tuple[Path, tuple[BotSettingsItem, ...]]:
    path = tmp_path / "bot-one" / "config.yaml"
    _write(path, content)
    return path, prepare_bot_settings(tmp_path, (_bot(),))


def _assert_unsupported(call: Callable[[], object]) -> None:
    with pytest.raises(BotSettingsUnsupported, match="^bot settings not supported$") as caught:
        call()
    assert (caught.value.__context__, caught.value.__cause__) == (None, None)


@pytest.mark.parametrize(("layout", "name", "relative"), _LAYOUTS)
def test_prepare_and_render_both_layouts(tmp_path: Path, layout: str, name: str, relative: str) -> None:
    """Prepare and render exact snapshots in separate and Hermes layouts."""
    bots_dir = tmp_path / "bots with space"
    path = bots_dir / relative
    if layout == "hermes-profile":
        (bots_dir / "profiles").mkdir(parents=True)
    _write(path)
    bot = _bot(name)
    items = prepare_bot_settings(bots_dir, (bot,))
    assert (len(items), items[0]) == (1, BotSettingsItem(bot, path, _ORIGINAL, 0o640))
    updated = _render(items)
    assert (updated[0].updated, path.read_bytes()) == (_RENDERED, _ORIGINAL)
    path.write_bytes(updated[0].updated)
    assert read_bot_model(bots_dir, name) == {"default": "qwen3:0.6b", "base_url": "https://new.example/v1"}


def test_render_preserves_crlf_quotes_unicode_and_other_sections(tmp_path: Path) -> None:
    """Render only model values while retaining CRLF and unrelated bytes."""
    content = _crlf("'old # model'", '"http://old.example/#fragment"', "12")
    path, items = _items(tmp_path, content)
    updated = render_bot_settings(items, "qwen3:turtle 🐢", "http://new.example/#x", 0)
    expected = _crlf('"qwen3:turtle 🐢"', '"http://new.example/#x"', "0")
    assert updated[0].updated == expected
    path.write_bytes(updated[0].updated)
    assert read_bot_model(tmp_path, "bot-one") == {"default": "qwen3:turtle 🐢", "base_url": "http://new.example/#x"}


def test_missing_context_is_inserted_before_unterminated_base_url(tmp_path: Path) -> None:
    """Insert context without adding a final newline to the original file."""
    content = b"model:\r\n  default: old\r\n  base_url: http://old"
    _, items = _items(tmp_path, content)
    updated = render_bot_settings(items, "new", "http://new", 123)
    assert updated[0].updated == (
        b"model:\r\n" b'  default: "new"\r\n' b"  context_length: 123\r\n" b'  base_url: "http://new"'
    )


@pytest.mark.parametrize("provider", [b"custom", b'"custom"', b"'custom'", None])
def test_provider_forms_and_missing_optional_fields(tmp_path: Path, provider: bytes | None) -> None:
    """Accept custom provider forms and missing optional fields."""
    suffix = b"" if provider is None else b"  provider: " + provider + b"\n"
    content = b"model:\n  default: old\n  base_url: old" + suffix
    _, items = _items(tmp_path, content)
    assert items[0].original == content
    if provider is None:
        updated = render_bot_settings(items, "new", "new-url", 1)
        assert updated[0].updated == (b'model:\n  default: "new"\n  context_length: 1\n  base_url: "new-url"')


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"model:\n  : bad\n",
        b"model:\n  # only a comment\n",
        b"model:\n  default: \n  base_url: old\n",
        b"other:\n  default: old\n  base_url: old\n",
        b"model:\n  base_url: old\n",
        b"model:\n  default: old\n",
        b"model: {default: old}\n",
        b"model:\n  default: one\n  default: two\n  base_url: old\n",
        b"model:\n  default: old\n  base_url: old\n  provider: other\n",
        b'model:\n  default: old\n  base_url: old\n  provider: "other"\n',
        b"\xff",
    ],
)
def test_unsupported_content_has_no_writes(tmp_path: Path, content: bytes) -> None:
    """Reject every unsupported structure without changing the source."""
    path = tmp_path / "bot-one" / "config.yaml"
    _write(path, content)
    _assert_unsupported(lambda: prepare_bot_settings(tmp_path, (_bot(),)))
    assert (path.read_bytes(), list(tmp_path.rglob("*.bak"))) == (content, [])
    broken = BotSettingsItem(_bot(), path, content, 0o640)
    _assert_unsupported(lambda: render_bot_settings((broken,), "new", "new-url", 1))


def test_missing_file_and_read_error_are_unsupported(tmp_path: Path) -> None:
    """Normalize missing and unreadable configuration paths."""
    _assert_unsupported(lambda: prepare_bot_settings(tmp_path, (_bot(),)))
    assert not list(tmp_path.rglob("*.bak"))
    path = tmp_path / "bot-one" / "config.yaml"
    path.mkdir(parents=True)
    _assert_unsupported(lambda: prepare_bot_settings(tmp_path, (_bot(),)))


@pytest.mark.parametrize("context", [True, -1])
def test_invalid_context_is_rejected(tmp_path: Path, context: int) -> None:
    """Reject booleans and negative values as context."""
    _, items = _items(tmp_path)
    with pytest.raises(BotSettingsUnsupported, match="^bot settings not supported$"):
        render_bot_settings(items, "new", "new-url", context)


def _two_items(tmp_path: Path) -> tuple[Path, Path, tuple[BotSettingsItem, ...]]:
    bots_dir = tmp_path / "bots"
    _write(bots_dir / "bot-one" / "config.yaml")
    _write(bots_dir / "bot-two" / "config.yaml", mode=0o600)
    bots = (_bot("bot-one"), BotConfig(name="bot-two", port=8643, label="bot-two"))
    return bots_dir, tmp_path / "state", _render(prepare_bot_settings(bots_dir, bots))


def test_save_writes_private_backups_and_preserves_target_modes(tmp_path: Path) -> None:
    """Save both bots and retain original bytes in private backups."""
    save_bot_settings((), tmp_path / "empty-state")
    assert not (tmp_path / "empty-state").exists()
    _, state_dir, items = _two_items(tmp_path)
    save_bot_settings(items, state_dir)
    assert [item.path.read_bytes() for item in items] == [_RENDERED, _RENDERED]
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700
    for item in items:
        backup = state_dir / f"{item.bot.name}.config.yaml.bak"
        assert (backup.read_bytes(), stat.S_IMODE(backup.stat().st_mode)) == (item.original, 0o600)
        assert stat.S_IMODE(item.path.stat().st_mode) == item.mode


@pytest.mark.parametrize("fail_calls", [{2}, {2, 3}, {2, 3, 4}])
def test_failed_second_replace_rolls_back_first(tmp_path: Path, fail_calls: set[int]) -> None:
    """Restore both originals after repeated replace failures."""
    _, state_dir, items = _two_items(tmp_path)
    originals = [item.original for item in items]
    real_replace = os.replace

    def fail_requested(source: str | Path, target: str | Path) -> None:
        """Fail only the requested update and restore attempts."""
        if mocked.call_count in fail_calls:
            raise OSError("injected replace failure")
        real_replace(source, target)

    with patch("roost.bot_settings.os.replace", side_effect=fail_requested) as mocked:
        with pytest.raises(BotSettingsSaveError, match="^bot settings not saved$") as caught:
            save_bot_settings(items, state_dir)
    assert [item.path.read_bytes() for item in items] == originals
    assert mocked.call_count == len(fail_calls) + 2
    assert [stat.S_IMODE(item.path.stat().st_mode) for item in items] == [0o640, 0o600]
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700
    for item in items:
        backup = state_dir / f"{item.bot.name}.config.yaml.bak"
        assert (backup.read_bytes(), stat.S_IMODE(backup.stat().st_mode)) == (item.original, 0o600)
    assert (caught.value.__context__, caught.value.__cause__) == (None, None)


def test_permanent_restore_failure_keeps_backup_and_restores_other(tmp_path: Path) -> None:
    """Keep a private backup and restore other files after permanent rollback failure."""
    bots_dir, state_dir, items = _two_items(tmp_path)
    third_bot = BotConfig(name="bot-three", port=8644, label="bot-three")
    _write(bots_dir / "bot-three" / "config.yaml")
    items = _render((*items, prepare_bot_settings(bots_dir, (third_bot,))[0]))
    real_replace = os.replace

    def fail_requested(source: str | Path, target: str | Path) -> None:
        """Fail the third update and every restore of the second target."""
        if mocked.call_count == 3 or (mocked.call_count > 3 and Path(target) == items[1].path):
            raise OSError("injected permanent replace failure")
        real_replace(source, target)

    with patch("roost.bot_settings.os.replace", side_effect=fail_requested) as mocked:
        with pytest.raises(BotSettingsSaveError, match="^bot settings not saved$"):
            save_bot_settings(items, state_dir)
    assert items[0].path.read_bytes() == items[0].original
    assert items[2].path.read_bytes() == items[2].original
    backup = state_dir / "bot-two.config.yaml.bak"
    assert backup.read_bytes() == items[1].original
    assert (stat.S_IMODE(backup.stat().st_mode), mocked.call_count) == (0o600, 7)


def test_changed_target_prevents_all_writes(tmp_path: Path) -> None:
    """Refuse a save when any target changed after preparation."""
    _, state_dir, items = _two_items(tmp_path)
    items[1].path.write_bytes(b"changed externally")
    with pytest.raises(BotSettingsSaveError, match="^bot settings not saved$"):
        save_bot_settings(items, state_dir)
    assert [item.path.read_bytes() for item in items] == [items[0].original, b"changed externally"]
    assert not state_dir.exists()


def test_backup_failure_leaves_configurations_untouched(tmp_path: Path) -> None:
    """Do not replace targets when private backup creation fails."""
    _, state_dir, items = _two_items(tmp_path)
    with patch("roost.bot_settings._write_private", side_effect=OSError("backup")):
        with pytest.raises(BotSettingsSaveError, match="^bot settings not saved$"):
            save_bot_settings(items, state_dir)
    assert [item.path.read_bytes() for item in items] == [item.original for item in items]


def test_symlink_target_is_updated_without_replacing_link(tmp_path: Path) -> None:
    """Follow an existing config symlink but leave the link itself intact."""
    bots_dir = tmp_path / "bots"
    link = bots_dir / "bot-one" / "config.yaml"
    target = tmp_path / "target.yaml"
    outside = tmp_path / "outside.yaml"
    _write(target)
    outside.write_bytes(b"do not touch")
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    items = prepare_bot_settings(bots_dir, (_bot(),))
    save_bot_settings(_render(items), tmp_path / "state")
    assert (items[0].path, link.is_symlink(), target.read_bytes()) == (target, True, _RENDERED)
    assert outside.read_bytes() == b"do not touch"


def test_repr_and_save_error_hide_file_contents(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Keep file contents out of representations, logs and public exceptions."""
    secret = "file-secret-value"
    content = b"model:\n  default: file-secret-value\n  base_url: old\n  context_length: 1\n"
    _, items = _items(tmp_path, content)
    with patch("roost.bot_settings.os.replace", side_effect=OSError(secret)), caplog.at_level(logging.DEBUG):
        with pytest.raises(BotSettingsSaveError) as caught:
            save_bot_settings(_render(items), tmp_path / "state")
    assert str(caught.value) == "bot settings not saved"
    texts = (repr(items), str(caught.value), repr(caught.value), caplog.text)
    assert [secret in text for text in texts] == [False] * 4
    assert (caught.value.__context__, caught.value.__cause__) == (None, None)
