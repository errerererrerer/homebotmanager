"""Tests for locked, secret-free JSON audit events."""

import json
import os
import stat
import subprocess
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx import Response

from homebotmanager.app import create_app
from homebotmanager.audit import write_audit
from homebotmanager.bot_client import BotReply
from homebotmanager.chat import ChatRequest, ChatService
from homebotmanager.config import BotConfig, ModelConfig, Settings
from homebotmanager.mode import ModeSwitcher
from homebotmanager.security import DEVICE_HEADER
from homebotmanager.store import Phone, _locked_state


def _phone() -> Phone:
    """Build a phone value whose keys are irrelevant to the mocked loader."""
    return Phone("phone-id", "device-public", "approval-public", "Test phone")


def _records(path: Path) -> list[dict[str, object]]:
    """Decode every complete JSON line in an audit log."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("action", "target", "result"),
    [
        ("pair", "phone-id", "paired"),
        ("revoke", "phone-id", "requested"),
        ("mode", "first", "requested"),
        ("chat", "bot-coder", "requested"),
        ("approval", "12345678-123456", "requested"),
    ],
)
def test_write_audit_records_exact_public_fields(tmp_path: Path, action: str, target: str, result: str) -> None:
    """Every supported action writes only the six planned fields and private mode."""
    with (
        patch("homebotmanager.audit.load_phone", return_value=_phone()) as load_mock,
        patch("homebotmanager.audit.time.time", return_value=1700000000),
    ):
        write_audit(tmp_path, "phone-id", action, target, result)

    load_mock.assert_called_once_with(tmp_path, "phone-id")
    assert _records(tmp_path / "audit.log") == [
        {
            "time": 1700000000,
            "device_id": "phone-id",
            "phone": "Test phone",
            "action": action,
            "target": target,
            "result": result,
        }
    ]
    assert stat.S_IMODE((tmp_path / "audit.log").stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("action", "result", "message"),
    [("delete", "requested", "invalid action"), ("mode", "done", "invalid result")],
)
def test_write_audit_rejects_unknown_action_and_result(tmp_path: Path, action: str, result: str, message: str) -> None:
    """Invalid event values are rejected before phone lookup or file creation."""
    with patch("homebotmanager.audit.load_phone") as load_mock:
        with pytest.raises(ValueError, match=message):
            write_audit(tmp_path, "phone-id", action, "target", result)

    load_mock.assert_not_called()
    assert (tmp_path / "audit.log").exists() is False


def test_write_audit_uses_an_empty_phone_for_an_unknown_device(tmp_path: Path) -> None:
    """An unknown device has an empty phone name rather than a fabricated value."""
    with patch("homebotmanager.audit.load_phone", return_value=None):
        write_audit(tmp_path, "missing", "mode", "second", "requested")

    assert _records(tmp_path / "audit.log")[0]["phone"] == ""


def test_write_audit_uses_cli_phone_without_loading_a_device(tmp_path: Path) -> None:
    """The CLI identity has its own phone name and needs no device record."""
    with patch("homebotmanager.audit.load_phone") as load_mock:
        write_audit(tmp_path, "cli", "pair", "cli", "requested")

    load_mock.assert_not_called()
    assert _records(tmp_path / "audit.log")[0]["phone"] == "cli"


def test_concurrent_audit_appends_are_complete_and_locked(tmp_path: Path) -> None:
    """Two parallel writers produce two complete lines under the state lock."""
    with (
        patch("homebotmanager.audit.load_phone", return_value=None),
        patch("homebotmanager.audit._locked_state", wraps=_locked_state) as lock_mock,
    ):
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(write_audit, tmp_path, f"phone-{index}", "chat", "bot-coder", "requested")
                for index in range(2)
            ]
            for future in futures:
                future.result(timeout=2)

    records = _records(tmp_path / "audit.log")
    assert len(records) == 2
    assert {record["device_id"] for record in records} == {"phone-0", "phone-1"}
    assert all(record["action"] == "chat" for record in records)
    assert lock_mock.call_count == 2


def test_short_audit_write_raises_and_closes_the_descriptor(tmp_path: Path) -> None:
    """A short os.write is an OSError and the audit descriptor is closed."""
    descriptors: list[int] = []

    def short_write(descriptor: int, data: bytes) -> int:
        """Report a short write while retaining the descriptor for the check."""
        descriptors.append(descriptor)
        return len(data) - 1

    with (
        patch("homebotmanager.audit.load_phone", return_value=None),
        patch("homebotmanager.audit.os.write", side_effect=short_write) as write_mock,
    ):
        with pytest.raises(OSError, match="short write"):
            write_audit(tmp_path, "phone-id", "mode", "first", "requested")

    write_mock.assert_called_once()
    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])


def _audit_models() -> tuple[ModelConfig, ...]:
    """Build explicit models for composed mode audit tests."""
    return (
        ModelConfig(
            id="first",
            label="First audit",
            service="audit-first.service",
            command=("/bin/first",),
        ),
        ModelConfig(
            id="second",
            label="Second audit",
            service="audit-second.service",
            command=("/bin/second",),
        ),
    )


def _settings(tmp_path: Path) -> Settings:
    """Build isolated server settings with explicit bots and models."""
    return Settings(
        "127.0.0.1",
        8650,
        tmp_path / "bots",
        tmp_path / "state",
        bots=(BotConfig(name="bot-coder", port=8642, label="bot-coder"),),
        models=_audit_models(),
    )


def _post(app: FastAPI, path: str, payload: dict[str, object]) -> Response:
    """Post one JSON request with authentication isolated."""
    with patch("homebotmanager.app.verify_request"), TestClient(app) as client:
        return client.post(path, json=payload, headers={DEVICE_HEADER: "phone"})


def _blocked_submit() -> tuple[Mock, threading.Event, threading.Event]:
    """Return a submit double that holds the first busy marker until released."""
    started, release = threading.Event(), threading.Event()

    def submit(_owner: str, worker: Callable[[], dict[str, object]]) -> str:
        """Run the worker only after the test releases the blocked submission."""
        started.set()
        assert release.wait(timeout=2) is True
        worker()
        return "job-id"

    jobs = Mock()
    jobs.submit.side_effect = submit
    return jobs, started, release


def test_mode_audit_failure_is_safe_and_precedes_the_retry(tmp_path: Path) -> None:
    """A mode audit error returns 500, runs no script and permits a later switch."""
    ran = threading.Event()
    audit = Mock(side_effect=[OSError("private audit detail"), None])

    def run(_command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        """Check that the successful retry was audited before script execution."""
        assert audit.call_count == 2
        ran.set()
        return subprocess.CompletedProcess(args=[], returncode=0)

    runner = Mock(side_effect=run)
    (tmp_path / "state").mkdir()
    with (
        patch("homebotmanager.app.subprocess.run", new=runner),
        patch("homebotmanager.app.write_audit", new=audit),
    ):
        app = create_app(_settings(tmp_path))
        first = _post(app, "/v1/mode", {"mode": "first"})
        assert (first.status_code, first.json()) == (500, {"detail": "internal error"})
        assert "private audit detail" not in first.text
        runner.assert_not_called()

        second = _post(app, "/v1/mode", {"mode": "second"})
        assert second.status_code == 202

    assert ran.wait(timeout=2) is True
    runner.assert_called_once()
    assert audit.call_args_list == [
        call(tmp_path / "state", "phone", "mode", "first", "requested"),
        call(tmp_path / "state", "phone", "mode", "second", "requested"),
    ]


def test_mode_busy_refusal_does_not_add_an_audit_event(tmp_path: Path) -> None:
    """A concurrent 409 is refused before a second audit record is written."""
    jobs, started, release = _blocked_submit()
    (tmp_path / "state").mkdir()
    audit = Mock()
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    switcher = ModeSwitcher(jobs, tmp_path / "state", runner, audit)

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(switcher.start, "first", "phone", models=_audit_models())
        try:
            assert started.wait(timeout=2) is True
            with pytest.raises(HTTPException) as caught:
                switcher.start("second", "phone", models=_audit_models())
        finally:
            release.set()
        assert first.result(timeout=2) == "job-id"

    assert caught.value.status_code == 409
    audit.assert_called_once_with("phone", "mode", "first", "requested")


def test_chat_audit_failure_is_safe_and_precedes_the_retry(tmp_path: Path) -> None:
    """A chat audit error returns 500, calls no bot and permits a later message."""
    answered = threading.Event()
    audit = Mock(side_effect=[OSError("private audit detail"), None])

    def answer(_registry: object, _bot: str, message: str, _session_id: str | None) -> BotReply:
        """Check that the retry was audited before the bot request."""
        assert audit.call_count == 2
        assert message == "second"
        answered.set()
        return BotReply(text="answer", session_id="session")

    ask = Mock(side_effect=answer)
    with (
        patch("homebotmanager.app.ask_bot", new=ask),
        patch("homebotmanager.app.write_audit", new=audit),
    ):
        app = create_app(_settings(tmp_path))
        first = _post(app, "/v1/chat/bot-coder", {"message": "private message"})
        assert (first.status_code, first.json()) == (500, {"detail": "internal error"})
        assert "private audit detail" not in first.text
        ask.assert_not_called()

        second = _post(app, "/v1/chat/bot-coder", {"message": "second"})
        assert second.status_code == 202

    assert answered.wait(timeout=2) is True
    ask.assert_called_once()
    assert audit.call_args_list == [
        call(tmp_path / "state", "phone", "chat", "bot-coder", "requested"),
        call(tmp_path / "state", "phone", "chat", "bot-coder", "requested"),
    ]
    assert "private message" not in repr(audit.call_args_list)


def test_chat_busy_refusal_does_not_add_an_audit_event(tmp_path: Path) -> None:
    """A concurrent chat 409 is refused before a second audit record is written."""
    jobs, started, release = _blocked_submit()
    audit = Mock()
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = ChatService(jobs, ask, tmp_path / "state", audit)

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(service.start, "phone", "bot-coder", ChatRequest(message="first"))
        try:
            assert started.wait(timeout=2) is True
            with pytest.raises(HTTPException) as caught:
                service.start("phone", "bot-coder", ChatRequest(message="second"))
        finally:
            release.set()
        assert first.result(timeout=2) == "job-id"

    assert caught.value.status_code == 409
    audit.assert_called_once_with("phone", "chat", "bot-coder", "requested")


def test_chat_audit_log_excludes_the_message_body(tmp_path: Path) -> None:
    """The composed chat route logs the bot target but never the message text."""
    answered = threading.Event()
    message = "private message body"

    def answer(_registry: object, _bot: str, _message: str, _session_id: str | None) -> BotReply:
        """Finish the real background chat after its audit write."""
        answered.set()
        return BotReply(text="answer", session_id="session")

    with patch("homebotmanager.app.ask_bot", side_effect=answer):
        app = create_app(_settings(tmp_path))
        response = _post(app, "/v1/chat/bot-coder", {"message": message})
        assert response.status_code == 202

    assert answered.wait(timeout=2) is True
    audit_text = (tmp_path / "state" / "audit.log").read_text(encoding="utf-8")
    assert _records(tmp_path / "state" / "audit.log")[0]["target"] == "bot-coder"
    assert message not in audit_text
