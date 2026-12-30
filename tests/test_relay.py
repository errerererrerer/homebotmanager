"""Tests for the persistent Telegram reply relay."""

import json
import logging
import os
import re
import stat
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import homebotmanager.relay as relay_module
from homebotmanager.bot_client import BotError, BotReply
from homebotmanager.messages import APP_NOTE_MARKER
from homebotmanager.relay import TelegramRelay
from homebotmanager.telegram import SendResult, split_text


def _make_relay(tmp_path: Path, send: Mock, note: Mock, now: float = 1700000000.0) -> TelegramRelay:
    """Build a relay with a fixed clock and explicit test doubles."""
    return TelegramRelay(tmp_path, send, note, clock=lambda: now)


def _record(**changes: object) -> dict[str, object]:
    """Build a valid raw outbox record with selected overrides."""
    record: dict[str, object] = {
        "bot": "bot-coder",
        "question": "Question",
        "answer": "Answer",
        "created_at": 1700000000.0,
        "next_part": 0,
    }
    record.update(changes)
    return record


def _write_raw(tmp_path: Path, data: object, name: str = "0000000000001-00000000.json") -> Path:
    """Write a raw JSON or malformed payload into the outbox."""
    outbox = tmp_path / "telegram-outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def test_add_persists_private_entry_and_delivers_it(tmp_path: Path) -> None:
    """An added reply is stored privately and delivered once in order."""
    send = Mock(return_value=SendResult.SENT)
    note = Mock()
    relay = TelegramRelay(tmp_path, send, note, clock=lambda: 1700000000.0)

    with patch("homebotmanager.relay.threading.Event.set") as wake:
        relay.add("bot-coder", "Question\nignored", "Answer")
    wake.assert_called_once_with()
    send.assert_not_called()

    outbox = tmp_path / "telegram-outbox"
    files = list(outbox.glob("*.json"))
    assert len(files) == 1
    assert re.fullmatch(r"\d{13}-[0-9a-f]{8}\.json", files[0].name) is not None
    assert stat.S_IMODE(outbox.stat().st_mode) == 0o700
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert json.loads(files[0].read_text(encoding="utf-8")) == {
        "bot": "bot-coder",
        "question": "Question\nignored",
        "answer": "Answer",
        "created_at": 1700000000.0,
        "next_part": 0,
    }

    assert relay.deliver() is True

    send.assert_called_once_with("bot-coder", "📱 Question\n\nAnswer")
    note.assert_called_once()
    assert note.call_args.args[0] == "bot-coder"
    assert note.call_args.args[1].startswith("[homebotmanager]")
    assert not list(outbox.glob("*.json"))


def test_start_launches_one_daemon_worker(tmp_path: Path) -> None:
    """Starting the relay creates one daemon thread running the worker loop."""
    relay = TelegramRelay(tmp_path, Mock(), Mock())

    with patch("homebotmanager.relay.threading.Thread") as thread_type:
        relay.start()
        relay.start()

    thread_type.assert_called_once_with(target=relay.run_forever, daemon=True)
    thread_type.return_value.start.assert_called_once_with()


def test_message_and_note_text_are_bounded(tmp_path: Path) -> None:
    """Long questions and answers are shortened without losing section labels."""
    send = Mock(return_value=SendResult.SENT)
    note = Mock()
    relay = _make_relay(tmp_path, send, note)

    relay.add("bot-coder", "q" * 701, "a" * 2301)
    assert relay.deliver() is True

    telegram_text = send.call_args.args[1]
    assert telegram_text.startswith("📱 " + "q" * 199 + "…\n\n")
    note_text = note.call_args.args[1]
    assert note_text.startswith(f"{APP_NOTE_MARKER} The user wrote this in the phone app")
    question_section = note_text.split("Question: ", 1)[1].split("\nAnswer: ", 1)[0]
    answer_section = note_text.split("\nAnswer: ", 1)[1]
    assert len(question_section) == 700
    assert question_section.endswith("…")
    assert len(answer_section) == 2300
    assert answer_section.endswith("…")


def test_retry_resumes_at_the_saved_part_in_a_new_relay(tmp_path: Path) -> None:
    """A retry preserves the next part and a new relay resumes there."""
    answer = "a" * 7000
    parts = split_text("📱 Question\n\n" + answer)
    assert [len(part) for part in parts] == [12, 4000, 3000]
    first_send = Mock(side_effect=[SendResult.SENT, SendResult.RETRY])
    first_note = Mock()
    first_relay = _make_relay(tmp_path, first_send, first_note)
    first_relay.add("bot-coder", "Question", answer)

    assert first_relay.deliver() is False

    assert first_send.call_count == 2
    first_note.assert_not_called()
    entry_path = next((tmp_path / "telegram-outbox").glob("*.json"))
    assert json.loads(entry_path.read_text(encoding="utf-8"))["next_part"] == 1

    second_send = Mock(return_value=SendResult.SENT)
    second_note = Mock()
    second_relay = _make_relay(tmp_path, second_send, second_note)

    assert second_relay.deliver() is True

    assert [call.args[1] for call in second_send.call_args_list] == parts[1:]
    second_note.assert_called_once()
    assert not list((tmp_path / "telegram-outbox").glob("*.json"))


def test_two_answers_are_delivered_in_filename_order(tmp_path: Path) -> None:
    """Older outbox filenames are sent before newer answers."""
    send = Mock(return_value=SendResult.SENT)
    note = Mock()
    now = [1700000000.0]
    relay = TelegramRelay(tmp_path, send, note, clock=lambda: now[0])
    relay.add("bot-coder", "First", "One")
    now[0] = 1700000001.0
    relay.add("bot-coder", "Second", "Two")
    now[0] = 1700000002.0

    assert relay.deliver() is True

    assert [call.args[1] for call in send.call_args_list] == [
        "📱 First\n\nOne",
        "📱 Second\n\nTwo",
    ]


def test_refused_entry_is_discarded_and_next_entry_continues(tmp_path: Path) -> None:
    """A permanent refusal does not block the following queued answer."""
    send = Mock(side_effect=[SendResult.REFUSED, SendResult.SENT])
    note = Mock()
    now = [1700000000.0]
    relay = TelegramRelay(tmp_path, send, note, clock=lambda: now[0])
    relay.add("bot-coder", "First", "One")
    now[0] = 1700000001.0
    relay.add("bot-coder", "Second", "Two")
    now[0] = 1700000002.0

    assert relay.deliver() is True

    assert send.call_count == 2
    assert send.call_args_list[1].args[1] == "📱 Second\n\nTwo"
    note.assert_called_once()


def test_expired_and_malformed_entries_are_removed_without_logging_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Expired and unreadable files are discarded without sending or exposing text."""
    _write_raw(tmp_path, _record(created_at=1699913599.0), "0000000000001-00000000.json")
    _write_raw(tmp_path, "{not json", "0000000000002-00000000.json")
    send = Mock()
    note = Mock()
    relay = _make_relay(tmp_path, send, note)

    with caplog.at_level(logging.WARNING):
        assert relay.deliver() is True

    send.assert_not_called()
    note.assert_not_called()
    assert not list((tmp_path / "telegram-outbox").glob("*.json"))
    assert "Question" not in caplog.text
    assert "Answer" not in caplog.text


def test_entry_at_the_age_limit_is_still_delivered(tmp_path: Path) -> None:
    """Exactly twenty-four hours old is not older than the expiry limit."""
    _write_raw(tmp_path, _record(created_at=1699913600.0))
    send = Mock(return_value=SendResult.SENT)
    relay = _make_relay(tmp_path, send, Mock())

    assert relay.deliver() is True

    send.assert_called_once_with("bot-coder", "📱 Question\n\nAnswer")


@pytest.mark.parametrize(
    "data",
    [
        [],
        _record(bot=1),
        _record(created_at="bad"),
        _record(created_at=True),
        _record(created_at=10**400),
        _record(created_at=float("nan")),
        _record(created_at=float("inf")),
        _record(next_part=-1),
        _record(next_part=True),
    ],
)
def test_invalid_entry_fields_are_removed(tmp_path: Path, data: object, caplog: pytest.LogCaptureFixture) -> None:
    """Malformed field types and positions are treated as unreadable entries."""
    _write_raw(tmp_path, data)
    send = Mock()
    note = Mock()

    with caplog.at_level(logging.WARNING):
        assert _make_relay(tmp_path, send, note).deliver() is True

    send.assert_not_called()
    note.assert_not_called()
    assert not list((tmp_path / "telegram-outbox").glob("*.json"))
    assert "Question" not in caplog.text
    assert "Answer" not in caplog.text


@pytest.mark.parametrize("error", [OSError("private note error"), subprocess.SubprocessError("private note error")])
def test_note_failures_do_not_spoil_delivery(
    tmp_path: Path, error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    """Note script errors are logged by type after the queue file is gone."""
    note = Mock(side_effect=error)
    relay = _make_relay(tmp_path, Mock(return_value=SendResult.SENT), note)
    relay.add("bot-coder", "Private question", "Private answer")

    with caplog.at_level(logging.WARNING):
        assert relay.deliver() is True

    assert not list((tmp_path / "telegram-outbox").glob("*.json"))
    assert "Private question" not in caplog.text
    assert "Private answer" not in caplog.text


def test_failed_unlink_does_not_resend_the_last_part(tmp_path: Path) -> None:
    """A failed final unlink leaves a completed position for the next pass."""
    send = Mock(return_value=SendResult.SENT)
    note = Mock()
    relay = _make_relay(tmp_path, send, note)
    relay.add("bot-coder", "Question", "Answer")
    entry_path = next((tmp_path / "telegram-outbox").glob("*.json"))
    original_unlink = Path.unlink

    def fail_target(self: Path, missing_ok: bool = False) -> None:
        if self == entry_path:
            raise OSError("private unlink detail")
        original_unlink(self, missing_ok=missing_ok)

    with patch("homebotmanager.relay.Path.unlink", autospec=True, side_effect=fail_target):
        assert relay.deliver() is False

    assert send.call_count == 1
    assert json.loads(entry_path.read_text(encoding="utf-8"))["next_part"] == 1
    note.assert_not_called()

    assert relay.deliver() is True

    send.assert_called_once()
    note.assert_called_once()
    assert not entry_path.exists()


def test_run_forever_uses_capped_backoff_and_resets_after_empty(
    tmp_path: Path,
) -> None:
    """Retry delays double to 300 seconds and reset after a drained queue."""
    relay = _make_relay(tmp_path, Mock(), Mock())
    waits: list[float | None] = []

    def wait(_self: object, timeout: float | None = None) -> bool:
        waits.append(timeout)
        if len(waits) == 10:
            raise RuntimeError("stop worker")
        return False

    with (
        patch.object(relay, "deliver", side_effect=[False] * 8 + [True, False]) as deliver,
        patch("homebotmanager.relay.threading.Event.wait", autospec=True, side_effect=wait),
        pytest.raises(RuntimeError, match="stop worker"),
    ):
        relay.run_forever()

    assert waits == [5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 300.0, 300.0, None, 5.0]
    assert deliver.call_count == 10


def test_run_forever_survives_oserror_and_resets_delay(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """An OSError causes a retry wait rather than ending the worker."""
    relay = _make_relay(tmp_path, Mock(), Mock())
    waits: list[float | None] = []

    def wait(_self: object, timeout: float | None = None) -> bool:
        waits.append(timeout)
        if len(waits) == 2:
            raise RuntimeError("stop worker")
        return False

    with (
        patch.object(relay, "deliver", side_effect=[OSError("private failure"), True]) as deliver,
        patch("homebotmanager.relay.threading.Event.wait", autospec=True, side_effect=wait),
        caplog.at_level(logging.WARNING),
        pytest.raises(RuntimeError, match="stop worker"),
    ):
        relay.run_forever()

    assert deliver.call_count == 2
    assert waits == [5.0, None]
    assert "private failure" not in caplog.text


def test_deliver_treats_a_missing_outbox_as_empty(tmp_path: Path) -> None:
    """A relay with no queue directory has nothing to deliver."""
    relay = _make_relay(tmp_path, Mock(), Mock())

    assert relay.deliver() is True
    assert not (tmp_path / "telegram-outbox").exists()


def test_failed_discard_leaves_the_file_for_retry(tmp_path: Path) -> None:
    """An unreadable file remains queued if its removal fails."""
    path = _write_raw(tmp_path, "{not json")
    relay = _make_relay(tmp_path, Mock(), Mock())

    with patch("homebotmanager.relay.Path.unlink", autospec=True, side_effect=OSError("private detail")):
        assert relay.deliver() is False

    assert path.exists()


def test_same_millisecond_adds_keep_insertion_order(tmp_path: Path) -> None:
    """Random suffixes cannot reverse two answers created in one millisecond."""
    send = Mock(return_value=SendResult.SENT)
    relay = TelegramRelay(tmp_path, send, Mock(), clock=lambda: 1700000000.0)

    with patch("homebotmanager.relay.secrets.token_hex", side_effect=["ffffffff", "00000000"]):
        relay.add("bot-coder", "First", "One")
        relay.add("bot-coder", "Second", "Two")

    assert relay.deliver() is True
    assert [call.args[1] for call in send.call_args_list] == [
        "📱 First\n\nOne",
        "📱 Second\n\nTwo",
    ]


def test_relayed_ask_queues_one_successful_reply_and_returns_it_unchanged() -> None:
    """A successful bot reply is queued once and returned as the same object."""
    reply = BotReply(text="answer", session_id="session")
    ask = Mock(return_value=reply)
    add = Mock()
    wrapped = relay_module.relayed_ask(ask, add)

    result = wrapped("bot-coder", "question", None)

    assert result == reply
    assert result is reply
    ask.assert_called_once_with("bot-coder", "question", None)
    add.assert_called_once_with("bot-coder", "question", "answer")


def test_relayed_ask_propagates_bot_errors_without_queueing() -> None:
    """A bot failure reaches the caller without creating an outbox entry."""
    ask = Mock(side_effect=BotError("bot error"))
    add = Mock()
    wrapped = relay_module.relayed_ask(ask, add)

    with pytest.raises(BotError, match="bot error"):
        wrapped("bot-coder", "question", "session")

    add.assert_not_called()


def test_relayed_ask_preserves_the_reply_when_queue_write_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An outbox OSError is logged by type without replacing the bot reply."""
    reply = BotReply(text="answer", session_id="session")
    add = Mock(side_effect=OSError("private queue detail"))
    wrapped = relay_module.relayed_ask(Mock(return_value=reply), add)

    with caplog.at_level(logging.WARNING):
        result = wrapped("bot-coder", "question", None)

    assert result == reply
    assert "OSError" in caplog.text
    assert "private queue detail" not in caplog.text


@pytest.mark.parametrize("text", ["", " ", "\n\t"])
def test_relayed_ask_does_not_queue_whitespace_only_replies(text: str) -> None:
    """Empty and whitespace-only answers never enter the Telegram outbox."""
    reply = BotReply(text=text, session_id="session")
    add = Mock()
    wrapped = relay_module.relayed_ask(Mock(return_value=reply), add)

    result = wrapped("bot-coder", "question", None)

    assert result == reply
    add.assert_not_called()


def test_conversation_note_uses_the_isolated_script_and_private_input(tmp_path: Path) -> None:
    """The note callback passes exact arguments, stdin, environment and timeout."""
    script = tmp_path / "workflow" / "chat.py"
    script.parent.mkdir()
    script.touch()
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    note = relay_module.conversation_note(tmp_path, runner)

    note("bot-coder", "note text")

    assert runner.call_args.args[0] == [
        "/usr/bin/python3",
        "-I",
        str(tmp_path / "workflow" / "chat.py"),
        "note",
        "bot-coder",
    ]
    assert runner.call_args.kwargs == {
        "input": "note text",
        "env": {**os.environ, "CHAT_WAIT": "60"},
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "timeout": 200,
        "check": False,
        "shell": False,
    }


def test_conversation_note_checks_script_type_on_every_call(tmp_path: Path) -> None:
    """Missing, non-regular and newly created scripts are handled on each call."""
    runner = Mock()
    note = relay_module.conversation_note(tmp_path, runner)
    script = tmp_path / "workflow" / "chat.py"

    note("bot-coder", "missing")
    runner.assert_not_called()

    script.parent.mkdir()
    script.mkdir()
    note("bot-coder", "directory")
    runner.assert_not_called()

    script.rmdir()
    real_script = tmp_path / "real-chat.py"
    real_script.touch()
    script.symlink_to(real_script)
    note("bot-coder", "symlink")
    runner.assert_not_called()

    script.unlink()
    script.touch()
    note("bot-coder", "regular")
    runner.assert_called_once()
    assert runner.call_args.args[0] == [
        "/usr/bin/python3",
        "-I",
        str(script),
        "note",
        "bot-coder",
    ]
