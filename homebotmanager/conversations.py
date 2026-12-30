"""Persistent conversation session identifiers for phone and bot pairs."""

from pathlib import Path

from .store import _atomic_write_json, _conversation_directory, _locked_state, _read_json


def _conversation_path(state_dir: Path, device_id: str, bot: str) -> Path:
    """Return the JSON file for one phone and bot pair."""
    if not bot or bot in {".", ".."} or any(separator in bot for separator in ("/", "\\", "\0")):
        raise ValueError("Invalid bot name")
    return _conversation_directory(state_dir, device_id) / f"{bot}.json"


def _messages_path(state_dir: Path, device_id: str, bot: str) -> Path:
    """Return the JSON file for message-job identifiers for one pair."""
    conversation_path = _conversation_path(state_dir, device_id, bot)
    return conversation_path.with_name(f"{bot}.messages.json")


def _prepare_conversation_directory(directory: Path, device_id: str) -> Path:
    """Create private conversation directories and return the phone directory."""
    conversation_dir = _conversation_directory(directory, device_id)
    conversation_dir.parent.mkdir(mode=0o700, exist_ok=True)
    conversation_dir.parent.chmod(0o700)
    conversation_dir.mkdir(mode=0o700, exist_ok=True)
    conversation_dir.chmod(0o700)
    return conversation_dir


def _read_message_records(path: Path) -> list[dict[str, str]]:
    """Read validated message and job identifier pairs from one state file."""
    if not path.exists():
        return []
    records = _read_json(path).get("messages")
    if not isinstance(records, list):
        raise ValueError("Message state must contain a messages list")
    result: list[dict[str, str]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Message records must be objects")
        message_id = record.get("message_id")
        job_id = record.get("job_id")
        if not isinstance(message_id, str) or not isinstance(job_id, str):
            raise ValueError("Message records must contain string IDs")
        result.append({"message_id": message_id, "job_id": job_id})
    return result


def load_conversation(state_dir: Path, device_id: str, bot: str) -> str | None:
    """Load a saved session identifier, or return None when it is absent."""
    with _locked_state(state_dir) as directory:
        conversation_path = _conversation_path(directory, device_id, bot)
        if not conversation_path.exists():
            return None
        data = _read_json(conversation_path)
    session_id = data.get("session_id")
    if not isinstance(session_id, str):
        raise ValueError("Conversation state must contain a session ID")
    return session_id


def save_conversation(state_dir: Path, device_id: str, bot: str, session_id: str) -> None:
    """Atomically replace the session identifier for one phone and bot pair."""
    with _locked_state(state_dir) as directory:
        conversation_path = _conversation_path(directory, device_id, bot)
        _prepare_conversation_directory(directory, device_id)
        _atomic_write_json(conversation_path, {"session_id": session_id})


def load_message_job(state_dir: Path, device_id: str, bot: str, message_id: str) -> str | None:
    """Load the job identifier associated with one message, if it was accepted."""
    with _locked_state(state_dir) as directory:
        path = _messages_path(directory, device_id, bot)
        for record in _read_message_records(path):
            if record["message_id"] == message_id:
                return record["job_id"]
    return None


def save_message_job(state_dir: Path, device_id: str, bot: str, message_id: str, job_id: str) -> None:
    """Atomically save one message-job pair, retaining only the newest 200."""
    with _locked_state(state_dir) as directory:
        path = _messages_path(directory, device_id, bot)
        _prepare_conversation_directory(directory, device_id)
        records = [record for record in _read_message_records(path) if record["message_id"] != message_id]
        records.append({"message_id": message_id, "job_id": job_id})
        _atomic_write_json(path, {"messages": records[-200:]})


def forget_message_job(state_dir: Path, device_id: str, bot: str, message_id: str) -> None:
    """Remove only one message-job pair without disturbing the others."""
    with _locked_state(state_dir) as directory:
        path = _messages_path(directory, device_id, bot)
        if not path.exists():
            return
        records = [record for record in _read_message_records(path) if record["message_id"] != message_id]
        _atomic_write_json(path, {"messages": records})
