"""Tests for persistent per-phone and per-bot conversation identifiers."""

import hashlib
import json
import stat
from pathlib import Path
from unittest.mock import patch

import pytest

from homebotmanager.conversations import (
    forget_message_job,
    load_conversation,
    load_message_job,
    save_conversation,
    save_message_job,
)
from homebotmanager.store import Phone, _locked_state, consume_nonce, delete_phone, load_phone, save_phone

DEVICE_ID = "phone-123"
DEVICE_DIGEST = hashlib.sha256(DEVICE_ID.encode("utf-8")).hexdigest()
INVALID_BOT_NAMES = [
    "",
    ".",
    "..",
    "/",
    "\\",
    "\0",
    "bot/name",
    "bot\\name",
    "bot\0name",
    f"../../device-{DEVICE_DIGEST}",
]


def _conversation_file(state_dir: Path, device_id: str, bot: str) -> Path:
    """Return the expected SHA-256-addressed conversation file."""
    digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
    return state_dir / "conversations" / digest / f"{bot}.json"


def _message_file(state_dir: Path, device_id: str, bot: str) -> Path:
    """Return the expected SHA-256-addressed message-job file."""
    return _conversation_file(state_dir, device_id, bot).with_name(f"{bot}.messages.json")


def _make_phone(device_id: str) -> Phone:
    """Build a phone using the shared public signing vector."""
    fixture = Path(__file__).parent / "fixtures" / "signing_vectors.json"
    key = json.loads(fixture.read_text(encoding="utf-8"))["public_key_b64"]
    return Phone(device_id=device_id, device_key=key, approval_key=key, name="Test phone")


def test_conversation_round_trip_uses_hashed_private_paths(tmp_path: Path) -> None:
    """A session is stored under the hashed phone directory with private modes."""
    device_id = "phone-123"
    session_id = "session-abc"

    save_conversation(tmp_path, device_id, "bot-coder", session_id)

    conversation_file = _conversation_file(tmp_path, device_id, "bot-coder")
    assert load_conversation(tmp_path, device_id, "bot-coder") == session_id
    assert json.loads(conversation_file.read_text(encoding="utf-8")) == {"session_id": session_id}
    assert stat.S_IMODE((tmp_path / "conversations").stat().st_mode) == 0o700
    assert stat.S_IMODE(conversation_file.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(conversation_file.stat().st_mode) == 0o600


def test_conversations_are_isolated_by_phone_and_bot(tmp_path: Path) -> None:
    """Different phones and bots never share a saved session identifier."""
    save_conversation(tmp_path, "phone-123", "bot-coder", "session-coder")
    save_conversation(tmp_path, "phone-123", "bot-planner", "session-planner")
    save_conversation(tmp_path, "phone-456", "bot-coder", "session-other-phone")

    assert load_conversation(tmp_path, "phone-123", "bot-coder") == "session-coder"
    assert load_conversation(tmp_path, "phone-123", "bot-planner") == "session-planner"
    assert load_conversation(tmp_path, "phone-456", "bot-coder") == "session-other-phone"


def test_save_conversation_replaces_previous_session(tmp_path: Path) -> None:
    """Saving the same pair replaces its previous identifier."""
    save_conversation(tmp_path, "phone-123", "bot-coder", "old-session")

    save_conversation(tmp_path, "phone-123", "bot-coder", "new-session")

    assert load_conversation(tmp_path, "phone-123", "bot-coder") == "new-session"
    conversation_file = _conversation_file(tmp_path, "phone-123", "bot-coder")
    assert json.loads(conversation_file.read_text(encoding="utf-8")) == {"session_id": "new-session"}


def test_load_conversation_returns_none_for_missing_pair(tmp_path: Path) -> None:
    """An unknown phone and bot pair has no saved session identifier."""
    assert load_conversation(tmp_path, "phone-123", "bot-coder") is None


def test_load_conversation_rejects_missing_session_id(tmp_path: Path) -> None:
    """A conversation object without a string session ID is rejected."""
    save_conversation(tmp_path, "phone-123", "bot-coder", "session-abc")
    _conversation_file(tmp_path, "phone-123", "bot-coder").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="Conversation state must contain a session ID"):
        load_conversation(tmp_path, "phone-123", "bot-coder")


@pytest.mark.parametrize("bot", INVALID_BOT_NAMES)
def test_load_conversation_rejects_invalid_bot_names(tmp_path: Path, bot: str) -> None:
    """Invalid bot names cannot select a path outside the phone directory."""
    with pytest.raises(ValueError, match="Invalid bot name"):
        load_conversation(tmp_path, DEVICE_ID, bot)

    outside_file = tmp_path / f"device-{DEVICE_DIGEST}.json"
    assert not outside_file.exists()


@pytest.mark.parametrize("bot", INVALID_BOT_NAMES)
def test_save_conversation_rejects_invalid_bot_names(tmp_path: Path, bot: str) -> None:
    """Invalid bot names are refused before any conversation file is written."""
    with (
        patch("homebotmanager.conversations._atomic_write_json") as write_mock,
        pytest.raises(ValueError, match="Invalid bot name"),
    ):
        save_conversation(tmp_path, DEVICE_ID, bot, "session-abc")

    write_mock.assert_not_called()
    outside_file = tmp_path / f"device-{DEVICE_DIGEST}.json"
    assert not outside_file.exists()


def test_delete_phone_removes_phone_nonces_and_conversations_under_one_lock(tmp_path: Path) -> None:
    """Phone revocation removes its device state and all conversations under one lock."""
    phone = _make_phone("phone-123")
    nonce = "abcdefghijklmnop"
    save_phone(tmp_path, phone)
    assert consume_nonce(tmp_path, "phone-123", nonce, 100) is True
    save_conversation(tmp_path, "phone-123", "bot-coder", "session-coder")
    save_conversation(tmp_path, "phone-123", "bot-planner", "session-planner")
    save_conversation(tmp_path, "phone-456", "bot-coder", "session-other-phone")

    with patch("homebotmanager.store._locked_state", wraps=_locked_state) as lock_mock:
        delete_phone(tmp_path, "phone-123")

    assert lock_mock.call_count == 1
    assert load_phone(tmp_path, "phone-123") is None
    assert not list(tmp_path.glob("device-*.json"))
    assert not _conversation_file(tmp_path, "phone-123", "bot-coder").parent.exists()
    assert load_conversation(tmp_path, "phone-456", "bot-coder") == "session-other-phone"
    assert consume_nonce(tmp_path, "phone-123", nonce, 200) is True


def test_save_conversation_write_error_preserves_previous_session(tmp_path: Path) -> None:
    """A failed replacement propagates without rolling back the previous session."""
    save_conversation(tmp_path, "phone-123", "bot-coder", "old-session")

    with (
        patch("homebotmanager.conversations._atomic_write_json", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        save_conversation(tmp_path, "phone-123", "bot-coder", "new-session")

    assert load_conversation(tmp_path, "phone-123", "bot-coder") == "old-session"


def test_delete_phone_conversation_error_leaves_phone_deleted(tmp_path: Path) -> None:
    """A conversation removal failure does not restore the disconnected phone."""
    phone = _make_phone("phone-123")
    save_phone(tmp_path, phone)
    save_conversation(tmp_path, "phone-123", "bot-coder", "session-abc")

    with (
        patch("homebotmanager.store.shutil.rmtree", side_effect=OSError("remove failed")),
        pytest.raises(OSError, match="remove failed"),
    ):
        delete_phone(tmp_path, "phone-123")

    assert load_phone(tmp_path, "phone-123") is None
    assert not list(tmp_path.glob("device-*.json"))
    assert _conversation_file(tmp_path, "phone-123", "bot-coder").exists() is True


def test_message_job_round_trip_uses_private_file_and_pair_isolation(tmp_path: Path) -> None:
    """A saved message job is private, persistent and isolated by phone and bot."""
    message_id = "a" * 32
    job_id = "b" * 32

    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_id) is None
    save_message_job(tmp_path, DEVICE_ID, "bot-coder", message_id, job_id)

    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_id) == job_id
    assert load_message_job(tmp_path, DEVICE_ID, "bot-planner", message_id) is None
    assert load_message_job(tmp_path, "phone-456", "bot-coder", message_id) is None
    message_file = _message_file(tmp_path, DEVICE_ID, "bot-coder")
    assert message_file.exists() is True
    assert stat.S_IMODE(message_file.stat().st_mode) == 0o600


def test_message_jobs_keep_200_newest_and_forget_only_one(tmp_path: Path) -> None:
    """Saving 201 records evicts the oldest and forgetting preserves every other record."""
    message_ids = [f"{index:032x}" for index in range(201)]
    job_ids = [f"{index + 1000:032x}" for index in range(201)]
    for message_id, job_id in zip(message_ids, job_ids, strict=True):
        save_message_job(tmp_path, DEVICE_ID, "bot-coder", message_id, job_id)

    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_ids[0]) is None
    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_ids[1]) == job_ids[1]
    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_ids[-1]) == job_ids[-1]

    forget_message_job(tmp_path, DEVICE_ID, "bot-coder", message_ids[1])

    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", message_ids[1]) is None
    records = json.loads(_message_file(tmp_path, DEVICE_ID, "bot-coder").read_text(encoding="utf-8"))["messages"]
    assert [record["message_id"] for record in records] == message_ids[2:]


def test_delete_phone_removes_message_jobs(tmp_path: Path) -> None:
    """Phone revocation removes the message-job file with its conversation directory."""
    phone = _make_phone(DEVICE_ID)
    save_phone(tmp_path, phone)
    save_message_job(tmp_path, DEVICE_ID, "bot-coder", "a" * 32, "b" * 32)

    delete_phone(tmp_path, DEVICE_ID)

    assert not _message_file(tmp_path, DEVICE_ID, "bot-coder").exists()
    assert load_message_job(tmp_path, DEVICE_ID, "bot-coder", "a" * 32) is None


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("{}", "Message state must contain a messages list"),
        ('{"messages": [1]}', "Message records must be objects"),
        (
            '{"messages": [{"message_id": 1, "job_id": "job"}]}',
            "Message records must contain string IDs",
        ),
    ],
)
def test_message_job_rejects_invalid_state(tmp_path: Path, contents: str, message: str) -> None:
    """Malformed message state is rejected with the exact validation error."""
    path = _message_file(tmp_path, DEVICE_ID, "bot-coder")
    path.parent.mkdir(mode=0o700, parents=True)
    path.write_text(contents, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_message_job(tmp_path, DEVICE_ID, "bot-coder", "a" * 32)
