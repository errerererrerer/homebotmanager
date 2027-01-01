"""Tests for asynchronous bot chat jobs and their public endpoints."""

import inspect
import logging
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx import Response

from roost.app import create_app
from roost.bot_client import BotError, BotReply, ask_bot
from roost.bots import BotRegistry
from roost.chat import ChatRequest, ChatService, FinishedChat, create_router
from roost.config import DEFAULT_BOTS, BotConfig, Settings
from roost.conversations import load_conversation, load_message_job, save_conversation
from roost.jobs import JobManager
from roost.response_stats import ResponseStore
from roost.response_summary import ResponseStatsReader
from roost.security import DEVICE_HEADER


def _service(tmp_path: Path, ask: Mock | None = None, response_stats: ResponseStatsReader | None = None) -> ChatService:
    """Build a chat service with isolated jobs and injected dependencies."""
    return ChatService(
        JobManager(),
        Mock() if ask is None else ask,
        tmp_path / "state",
        response_stats=response_stats,
    )


def _failed_submit_service(tmp_path: Path) -> tuple[Mock, ChatService]:
    """Build a service with a known submission failure for cleanup tests."""
    jobs = Mock()
    jobs.submit.side_effect = RuntimeError("start failed")
    return jobs, ChatService(jobs, Mock(), tmp_path / "state")


def _http_app(
    tmp_path: Path,
    ask: Mock,
    audit: Mock | None = None,
    bots: tuple[BotConfig, ...] = DEFAULT_BOTS,
) -> FastAPI:
    """Compose the real application with isolated chat dependencies."""
    settings = Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
        bots=bots,
    )
    with ExitStack() as stack:
        stack.enter_context(patch("roost.app.ask_bot", new=ask))
        if audit is not None:
            stack.enter_context(patch("roost.app.write_audit", new=audit))
        return create_app(settings)


_FILE_PAYLOAD: dict[str, object] = {
    "message": "hello",
    "files": [{"id": "a" * 32, "name": "report.pdf", "size": 3}],
}


def _post_chat(
    app: FastAPI, payload: dict[str, object] | bytes, bot: str = "bot-coder", device_id: str = "phone"
) -> Response:
    """Post a chat payload through the application with authentication isolated."""
    headers = {DEVICE_HEADER: device_id, "Content-Type": "application/json"}
    with patch("roost.app.verify_request"), TestClient(app) as client:
        if isinstance(payload, bytes):
            return client.post(f"/v1/chat/{bot}", content=payload, headers=headers)
        return client.post(f"/v1/chat/{bot}", json=payload, headers=headers)


def _get_chat(app: FastAPI, bot: str, job_id: str, device_id: str = "phone") -> Response:
    """Get one chat result through the application with authentication isolated."""
    with patch("roost.app.verify_request"), TestClient(app) as client:
        return client.get(f"/v1/chat/{bot}/{job_id}", headers={DEVICE_HEADER: device_id})


def _get_status(app: FastAPI) -> Response:
    """Get the composed status endpoint with authentication isolated."""
    with (
        patch("roost.app.verify_request"),
        patch("roost.status.discover_models", return_value=()),
        TestClient(app) as client,
    ):
        return client.get("/v1/status", headers={DEVICE_HEADER: "phone"})


def _wait_http_result(app: FastAPI, bot: str, job_id: str) -> dict[str, object]:
    """Poll the composed HTTP endpoint until a terminal result is available."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = _get_chat(app, bot, job_id)
        if response.status_code == 200 and response.json()["status"] in ("done", "failed"):
            return response.json()
        time.sleep(0.001)
    raise AssertionError(f"HTTP chat job {job_id} did not finish")


def test_start_rejects_an_unknown_bot_before_creating_a_job(tmp_path: Path) -> None:
    """An unknown bot is refused before the injected client can be called."""
    ask = Mock()
    service = _service(tmp_path, ask)

    with pytest.raises(HTTPException) as caught:
        service.start("phone", "unknown-bot", ChatRequest(message="hello"))

    assert caught.value.status_code == 404
    assert caught.value.detail == "unknown bot"
    ask.assert_not_called()


def test_start_submits_the_combined_owner(tmp_path: Path) -> None:
    """A valid start submits one worker under the phone-and-bot owner."""
    jobs = Mock()
    jobs.submit.return_value = "job-id"
    service = ChatService(jobs, Mock(), tmp_path / "state")

    assert list(inspect.signature(ChatService).parameters) == [
        "jobs",
        "ask",
        "state_dir",
        "audit",
        "bots",
        "response_stats",
    ]
    assert service.start("phone", "bot-coder", ChatRequest(message="hello")) == "job-id"
    assert jobs.submit.call_args.args[0] == "phone/bot-coder"
    assert callable(jobs.submit.call_args.args[1])


@pytest.mark.parametrize("state", [True, False, None])
def test_start_accepts_message_with_group_state(tmp_path: Path, state: bool | None) -> None:
    """A chat job is accepted without consulting the dispatcher status."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask)

    with patch("roost.status.group_running", return_value=state) as group_mock:
        job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))

    group_mock.assert_not_called()
    assert _wait_result(service, "phone", "bot-coder", job_id, "done") == {
        "status": "done",
        "text": "answer",
    }
    ask.assert_called_once_with("bot-coder", "hello", None)


def _wait_result(service: ChatService, device_id: str, bot: str, job_id: str, status: str) -> dict[str, object]:
    """Wait for one exact public chat result."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        result = service.result(device_id, bot, job_id)
        if result is not None and result["status"] == status:
            return result
        time.sleep(0.001)
    raise AssertionError(f"chat job {job_id} did not reach {status}")


def test_worker_loads_and_replaces_conversation_and_enforces_ownership(tmp_path: Path) -> None:
    """The worker persists session IDs and results are visible only to their pair."""
    state_dir = tmp_path / "state"
    save_conversation(state_dir, "phone", "bot-coder", "old-session")
    ask = Mock(
        side_effect=[
            BotReply(text="answer", session_id="new-session"),
            BotReply(text="second answer", session_id="fresh-session"),
        ]
    )
    service = _service(tmp_path, ask)

    first_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
    assert _wait_result(service, "phone", "bot-coder", first_id, "done") == {
        "status": "done",
        "text": "answer",
    }
    assert ask.call_args_list[0].args == ("bot-coder", "hello", "old-session")
    assert load_conversation(state_dir, "phone", "bot-coder") == "new-session"

    second_id = service.start("phone", "bot-coder", ChatRequest(message="again", new_conversation=True))
    assert _wait_result(service, "phone", "bot-coder", second_id, "done") == {
        "status": "done",
        "text": "second answer",
    }
    assert ask.call_args_list[1].args == ("bot-coder", "again", None)
    assert load_conversation(state_dir, "phone", "bot-coder") == "fresh-session"
    assert service.result("other-phone", "bot-coder", first_id) is None
    assert service.result("phone", "bot-reviewer", first_id) is None
    assert service.result("phone", "bot-coder", "unknown-job") is None


def test_concurrent_http_chat_and_result_ownership(tmp_path: Path) -> None:
    """Concurrent requests exclude one pair, allow another bot and hide foreign jobs."""
    started = threading.Event()
    release = threading.Event()

    def ask(_registry: object, bot: str, message: str, _session_id: str | None = None) -> BotReply:
        """Block the first HTTP job and answer the other bot immediately."""
        if message == "first":
            started.set()
            assert release.wait(timeout=2) is True
        return BotReply(text=message, session_id=f"{bot}-{message}")

    app = _http_app(tmp_path, Mock(side_effect=ask))
    with ThreadPoolExecutor(max_workers=1) as executor:
        first_future = executor.submit(_post_chat, app, {"message": "first"})
        try:
            assert started.wait(timeout=2) is True
            first = first_future.result(timeout=2)
            assert first.status_code == 202
            job_id = first.json()["job_id"]
            assert _get_chat(app, "bot-coder", job_id).json() == {"status": "waiting"}

            second = _post_chat(app, {"message": "second"})
            assert (second.status_code, second.json()) == (409, {"detail": "bot is busy"})
            other = _post_chat(app, {"message": "other"}, bot="bot-reviewer")
            assert other.status_code == 202
            other_id = other.json()["job_id"]
            assert _wait_http_result(app, "bot-reviewer", other_id) == {
                "status": "done",
                "text": "other",
            }

            wrong = [
                _get_chat(app, "bot-coder", job_id, "other-phone"),
                _get_chat(app, "bot-reviewer", job_id),
                _get_chat(app, "bot-coder", "unknown-job"),
            ]
            assert [(item.status_code, item.json()) for item in wrong] == [(404, {"detail": "not found"})] * 3
        finally:
            release.set()

    assert _wait_http_result(app, "bot-coder", job_id) == {"status": "done", "text": "first"}


@pytest.mark.parametrize("code", ["bot unreachable", "bot timed out", "bot error"])
def test_bot_errors_are_safe_and_allow_the_next_message(tmp_path: Path, code: str) -> None:
    """Each public bot error becomes the same safe failed detail and frees the pair."""
    ask = Mock(side_effect=[BotError(code), BotReply(text="recovered", session_id="next-session")])
    service = _service(tmp_path, ask)

    first_id = service.start("phone", "bot-coder", ChatRequest(message="first"))
    first = _wait_result(service, "phone", "bot-coder", first_id, "failed")
    assert first == {"status": "failed", "detail": code}
    assert "next-session" not in repr(first)

    second_id = service.start("phone", "bot-coder", ChatRequest(message="second"))
    assert _wait_result(service, "phone", "bot-coder", second_id, "done") == {
        "status": "done",
        "text": "recovered",
    }


def test_session_write_error_is_internal_and_allows_a_retry(tmp_path: Path) -> None:
    """A session persistence failure never leaks its disk error to the phone."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session-id"))
    service = _service(tmp_path, ask)

    with patch("roost.chat.save_conversation", side_effect=[OSError("private disk detail"), None]) as save_mock:
        first_id = service.start("phone", "bot-coder", ChatRequest(message="first"))
        first = _wait_result(service, "phone", "bot-coder", first_id, "failed")
        assert first == {"status": "failed", "detail": "internal error"}
        assert "private disk detail" not in repr(first)

        second_id = service.start("phone", "bot-coder", ChatRequest(message="second"))
        assert _wait_result(service, "phone", "bot-coder", second_id, "done") == {
            "status": "done",
            "text": "answer",
        }
    assert save_mock.call_count == 2


def test_submit_failure_releases_the_pair_for_a_retry(tmp_path: Path) -> None:
    """A failed submission does not leave the phone-bot marker occupied."""
    jobs = Mock()
    jobs.submit.side_effect = RuntimeError("start failed")
    service = ChatService(jobs, Mock(), tmp_path / "state")

    with pytest.raises(RuntimeError, match="start failed"):
        service.start("phone", "bot-coder", ChatRequest(message="first"))

    jobs.submit.side_effect = None
    jobs.submit.return_value = "next-job"
    assert service.start("phone", "bot-coder", ChatRequest(message="second")) == "next-job"
    assert jobs.submit.call_count == 2


def test_bot_error_context_does_not_reach_the_public_result(tmp_path: Path) -> None:
    """A raw transport exception in the BotError context stays private."""
    raw_error = "private raw bot failure"

    def ask(_bot: str, _message: str, _session_id: str | None) -> BotReply:
        """Raise a safe public error with a private exception context."""
        try:
            raise RuntimeError(raw_error)
        except RuntimeError as exc:
            raise BotError("bot error") from exc

    service = _service(tmp_path, Mock(side_effect=ask))
    job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))

    result = _wait_result(service, "phone", "bot-coder", job_id, "failed")
    assert result == {"status": "failed", "detail": "bot error"}
    assert raw_error not in repr(result)


def test_failed_chat_hides_key_raw_error_and_session_from_public_outputs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A real client failure keeps credentials, diagnostics and sessions private."""
    key = "bot-secret"
    raw_error = "private raw bot failure"
    session_id = "private-session-id"
    (tmp_path / "bot-coder.env").write_text(f"API_SERVER_KEY={key}\n", encoding="utf-8")
    registry = BotRegistry(tmp_path)
    opener = Mock(side_effect=OSError(raw_error))
    state_dir = tmp_path / "state"
    save_conversation(state_dir, "phone", "bot-coder", session_id)

    service = ChatService(JobManager(), partial(ask_bot, registry, opener=opener), state_dir)
    app = FastAPI()
    app.include_router(create_router(service, Mock()))
    with caplog.at_level(logging.ERROR):
        post = _post_chat(app, {"message": "hello"})
        assert post.status_code == 202
        job_id = post.json()["job_id"]
        assert _wait_http_result(app, "bot-coder", job_id) == {"status": "failed", "detail": "bot error"}

    result = service.result("phone", "bot-coder", job_id)
    response = _get_chat(app, "bot-coder", job_id)
    assert result == {"status": "failed", "detail": "bot error"}
    assert response.json() == result
    opener.assert_called_once()
    for public_text in (repr(result), post.text, response.text, caplog.text):
        assert key not in public_text
        assert raw_error not in public_text
        assert session_id not in public_text


def test_keyboard_interrupt_releases_the_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A BaseException still finalizes the job and frees the next message."""
    hook_called = threading.Event()
    hook_types: list[type[BaseException]] = []

    def hook(args: threading.ExceptHookArgs) -> None:
        """Record the escaped worker exception without printing it."""
        hook_types.append(args.exc_type)
        hook_called.set()

    monkeypatch.setattr(threading, "excepthook", hook)
    ask = Mock(side_effect=[KeyboardInterrupt(), BotReply(text="after interrupt", session_id="next")])
    service = _service(tmp_path, ask)

    first_id = service.start("phone", "bot-coder", ChatRequest(message="first"))
    assert _wait_result(service, "phone", "bot-coder", first_id, "failed") == {
        "status": "failed",
        "detail": "internal error",
    }
    assert hook_called.wait(timeout=2) is True
    assert hook_types == [KeyboardInterrupt]

    second_id = service.start("phone", "bot-coder", ChatRequest(message="second"))
    assert _wait_result(service, "phone", "bot-coder", second_id, "done") == {
        "status": "done",
        "text": "after interrupt",
    }


def test_chat_request_boundaries() -> None:
    """The public request model accepts both boundaries and defaults a new conversation."""
    request = ChatRequest(message="x")
    assert request.new_conversation is False
    assert ChatRequest(message="x" * 8000).message == "x" * 8000
    with pytest.raises(ValueError):
        ChatRequest(message="")
    with pytest.raises(ValueError):
        ChatRequest(message="x" * 8001)


@pytest.mark.parametrize("length", [1, 8000])
def test_chat_post_accepts_message_boundaries(tmp_path: Path, length: int) -> None:
    """Valid one- and 8000-character messages return an owned asynchronous job."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    app = _http_app(tmp_path, ask)

    response = _post_chat(app, {"message": "x" * length})

    assert response.status_code == 202
    assert set(response.json()) == {"job_id"}
    job_id = response.json()["job_id"]
    assert isinstance(job_id, str)
    assert _wait_http_result(app, "bot-coder", job_id) == {"status": "done", "text": "answer"}


@pytest.mark.parametrize(
    "payload",
    [
        {"message": ""},
        {"message": "x" * 8001},
        {"message": "hello", "message_id": "a" * 31},
        {"message": "hello", "message_id": "A" * 32},
        {"message": "x", "files": [{"id": "A" * 32, "name": "x", "size": 1}]},
        {"message": "x", "files": [{"id": "a" * 32, "name": "", "size": 1}]},
        {"message": "x", "files": [{"id": "a" * 32, "name": "x", "size": 0}]},
        {
            "message": "hello",
            "files": [{"id": f"{index:032x}", "name": "x", "size": 1} for index in range(6)],
        },
        b'{"message":',
    ],
)
def test_chat_validation_errors_are_generic(tmp_path: Path, payload: dict[str, object] | bytes) -> None:
    """Invalid lengths and malformed JSON share one static 422 response."""
    ask = Mock()
    app = _http_app(tmp_path, ask)

    response = _post_chat(app, payload)

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})
    ask.assert_not_called()


def test_start_without_file_delivery_releases_bot(tmp_path: Path) -> None:
    """A missing delivery dependency does not submit or retain the busy bot."""
    jobs = Mock(submit=Mock(return_value="job-id"))
    service = ChatService(jobs, Mock(), tmp_path / "state", bots=["bot-coder"])
    with pytest.raises(ValueError, match="^file delivery unavailable$"):
        service.start("phone", "bot-coder", ChatRequest.model_validate(_FILE_PAYLOAD))
    jobs.submit.assert_not_called()
    assert service.start("phone", "bot-coder", ChatRequest(message="next")) == "job-id"


@pytest.mark.parametrize("message", ["hello", ""])
def test_chat_post_with_file_appends_attachment_and_replays(tmp_path: Path, message: str) -> None:
    """File text and replay use one delivered attachment without another bot call."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    app = _http_app(tmp_path, ask)
    (tmp_path / "bots" / "bot-coder").mkdir(parents=True)
    app.state.files.write("phone", "a" * 32, 0, b"abc")
    payload = {**_FILE_PAYLOAD, "message": message}
    payload["message_id"] = "c" * 32
    response = _post_chat(app, payload)
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert _wait_http_result(app, "bot-coder", job_id)["status"] == "done"
    path = str(tmp_path / "bots" / "bot-coder" / "cache" / "roost" / "aaaaaaaa-report.pdf")
    expected = (message + "\n\n" if message else "") + f"[Attached file: {path}. Open it before answering.]"
    assert ask.call_args.args[1:] == ("bot-coder", expected, None)
    assert Path(path).read_bytes() == b"abc"
    replay = _post_chat(app, payload)
    assert replay.status_code == 202
    assert replay.json() == {"job_id": job_id}
    assert ask.call_count == 1


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [(LookupError("unknown file"), 404, "unknown file"), (OSError("disk"), 500, "internal error")],
)
def test_chat_file_error_and_retry(tmp_path: Path, error: Exception, status: int, detail: str) -> None:
    """File errors release the bot and do not save the replay identifier."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    app = _http_app(tmp_path, ask)
    (tmp_path / "bots" / "bot-coder").mkdir(parents=True)
    payload = dict(_FILE_PAYLOAD)
    payload["message_id"] = "b" * 32
    with patch("roost.delivery.BotFiles.deliver", side_effect=error):
        first = _post_chat(app, payload)
    assert (first.status_code, first.json()) == (status, {"detail": detail})
    ask.assert_not_called()
    app.state.files.write("phone", "a" * 32, 0, b"abc")
    second = _post_chat(app, payload)
    assert second.status_code == 202
    assert _wait_http_result(app, "bot-coder", second.json()["job_id"])["status"] == "done"
    assert ask.call_count == 1


def test_chat_post_rejects_an_unknown_bot(tmp_path: Path) -> None:
    """The HTTP route reports an unknown bot without calling the client."""
    ask = Mock()
    app = _http_app(tmp_path, ask)

    response = _post_chat(app, {"message": "hello"}, bot="unknown-bot")

    assert (response.status_code, response.json()) == (404, {"detail": "unknown bot"})
    ask.assert_not_called()


def test_http_chat_accepts_a_bot_from_configured_list(tmp_path: Path) -> None:
    """The composed chat route accepts a bot present only in settings."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    bots = (BotConfig(name="bot-alpha", port=8651, label="Alpha"),)
    app = _http_app(tmp_path, ask, bots=bots)

    response = _post_chat(app, {"message": "hello"}, bot="bot-alpha")

    assert response.status_code == 202
    assert _wait_http_result(app, "bot-alpha", response.json()["job_id"]) == {
        "status": "done",
        "text": "answer",
    }
    assert ask.call_args.args[1:] == ("bot-alpha", "hello", None)


def test_http_chat_rejects_a_default_bot_outside_configured_list(tmp_path: Path) -> None:
    """A default bot outside the configured list is refused before any bot call."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    bots = (BotConfig(name="bot-alpha", port=8651, label="Alpha"),)
    app = _http_app(tmp_path, ask, bots=bots)

    response = _post_chat(app, {"message": "hello"}, bot="bot-coder")

    assert (response.status_code, response.json()) == (404, {"detail": "unknown bot"})
    ask.assert_not_called()


@pytest.mark.parametrize("state", [True, False, None])
def test_chat_post_accepts_message_with_group_state(tmp_path: Path, state: bool | None) -> None:
    """The composed chat route accepts a bot reply for every dispatcher status."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))

    with (
        patch("roost.status.group_running", return_value=state),
        patch(
            "roost.status.service_states",
            return_value={"mistral-server": "active", "qwen-server": "inactive"},
        ),
        patch("roost.bots.BotRegistry.statuses", return_value=[]),
    ):
        app = _http_app(tmp_path, ask)
        status = _get_status(app)
        assert status.status_code == 200
        assert status.json()["group_running"] == state
        response = _post_chat(app, {"message": "hello"})

    assert response.status_code == 202
    assert set(response.json()) == {"job_id"}
    assert _wait_http_result(app, "bot-coder", response.json()["job_id"]) == {
        "status": "done",
        "text": "answer",
    }
    assert ask.call_count == 1
    assert ask.call_args.args[1:] == ("bot-coder", "hello", None)


def test_chat_post_io_error_is_generic_and_allows_a_retry(tmp_path: Path) -> None:
    """A pre-send audit write error becomes a safe 500 and does not block retry."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    audit = Mock(side_effect=[OSError("private disk detail"), None])
    app = _http_app(tmp_path, ask, audit)

    first = _post_chat(app, {"message": "first"})
    assert (first.status_code, first.json()) == (500, {"detail": "internal error"})
    assert "private disk detail" not in first.text
    ask.assert_not_called()

    second = _post_chat(app, {"message": "second"})
    assert second.status_code == 202
    assert _wait_http_result(app, "bot-coder", second.json()["job_id"]) == {
        "status": "done",
        "text": "answer",
    }
    assert audit.call_count == 2


def test_chat_post_without_signature_is_unauthorized(tmp_path: Path) -> None:
    """The composed chat route remains behind global request authentication."""
    ask = Mock()
    app = _http_app(tmp_path, ask)

    with TestClient(app) as client:
        response = client.post("/v1/chat/bot-coder", json={"message": "hello"})

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    ask.assert_not_called()


def test_message_id_deduplicates_during_and_after_work_and_restart(tmp_path: Path) -> None:
    """One message ID returns its original job without another bot call or audit event."""
    started = threading.Event()
    release = threading.Event()

    def answer(_bot: str, message: str, _session_id: str | None) -> BotReply:
        """Block the first worker so a duplicate can arrive while it is busy."""
        if message == "first":
            started.set()
            assert release.wait(timeout=2) is True
        return BotReply(text=message, session_id="session")

    ask = Mock(side_effect=answer)
    audit = Mock()
    service = ChatService(JobManager(), ask, tmp_path / "state", audit)
    payload = ChatRequest(message="first", message_id="a" * 32)
    first_id = service.start("phone", "bot-coder", payload)
    try:
        assert started.wait(timeout=2) is True
        assert service.start("phone", "bot-coder", payload) == first_id
    finally:
        release.set()

    assert _wait_result(service, "phone", "bot-coder", first_id, "done") == {
        "status": "done",
        "text": "first",
    }
    assert service.start("phone", "bot-coder", payload) == first_id

    restarted_ask = Mock()
    restarted = ChatService(JobManager(), restarted_ask, tmp_path / "state")
    assert restarted.start("phone", "bot-coder", payload) == first_id
    restarted_ask.assert_not_called()
    app = FastAPI()
    app.include_router(create_router(restarted, Mock()))
    assert _get_chat(app, "bot-coder", first_id).status_code == 404
    audit.assert_called_once_with("phone", "chat", "bot-coder", "requested")
    ask.assert_called_once_with("bot-coder", "first", None)


def test_message_id_separates_jobs_by_id_phone_and_bot(tmp_path: Path) -> None:
    """Different IDs and different pairs each receive an independent job."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask)
    first_payload = ChatRequest(message="first", message_id="a" * 32)
    second_payload = ChatRequest(message="second", message_id="b" * 32)

    first_id = service.start("phone", "bot-coder", first_payload)
    assert _wait_result(service, "phone", "bot-coder", first_id, "done")["status"] == "done"
    second_id = service.start("phone", "bot-coder", second_payload)
    assert _wait_result(service, "phone", "bot-coder", second_id, "done")["status"] == "done"
    other_bot_id = service.start("phone", "bot-reviewer", first_payload)
    assert _wait_result(service, "phone", "bot-reviewer", other_bot_id, "done")["status"] == "done"
    other_phone_id = service.start("other-phone", "bot-coder", first_payload)
    assert _wait_result(service, "other-phone", "bot-coder", other_phone_id, "done")["status"] == "done"

    assert len({first_id, second_id, other_bot_id, other_phone_id}) == 4
    assert ask.call_count == 4


def test_same_message_without_id_creates_two_jobs(tmp_path: Path) -> None:
    """Requests without a message ID retain the old independent-job behavior."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask)
    payload = ChatRequest(message="hello")

    first_id = service.start("phone", "bot-coder", payload)
    assert _wait_result(service, "phone", "bot-coder", first_id, "done")["status"] == "done"
    second_id = service.start("phone", "bot-coder", payload)
    assert _wait_result(service, "phone", "bot-coder", second_id, "done")["status"] == "done"

    assert first_id != second_id
    assert ask.call_count == 2


@pytest.mark.parametrize("operation", ["load_message_job", "save_message_job"])
@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_message_job_storage_errors_are_generic_and_allow_retry(
    tmp_path: Path, operation: str, error_type: type[Exception]
) -> None:
    """A message-state read or write failure is safe and does not block a retry."""
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    app = _http_app(tmp_path, ask)
    payload: dict[str, object] = {"message": "first", "message_id": "a" * 32}

    with patch(f"roost.chat.{operation}", side_effect=error_type("private storage detail")):
        first = _post_chat(app, payload)

    assert (first.status_code, first.json()) == (500, {"detail": "internal error"})
    assert "private storage detail" not in first.text
    ask.assert_not_called()

    second = _post_chat(app, payload)
    assert second.status_code == 202
    job_id = second.json()["job_id"]
    assert _wait_http_result(app, "bot-coder", job_id) == {"status": "done", "text": "answer"}
    assert ask.call_count == 1


def test_submit_failure_forgets_message_and_allows_same_retry(tmp_path: Path) -> None:
    """A failed submission removes its saved mapping and releases the pair."""
    jobs, service = _failed_submit_service(tmp_path)
    payload = ChatRequest(message="first", message_id="a" * 32)

    with pytest.raises(RuntimeError, match="start failed"):
        service.start("phone", "bot-coder", payload)

    assert load_message_job(tmp_path / "state", "phone", "bot-coder", "a" * 32) is None
    jobs.submit.side_effect = None
    jobs.submit.return_value = "next-job"
    assert service.start("phone", "bot-coder", payload) == "next-job"
    assert jobs.submit.call_count == 2


@pytest.mark.parametrize("error_type", [OSError, ValueError, RecursionError, RuntimeError])
def test_submit_failure_preserves_original_error_when_forget_fails(tmp_path: Path, error_type: type[Exception]) -> None:
    """A cleanup failure cannot replace the submission error or leave the pair busy."""
    jobs, service = _failed_submit_service(tmp_path)

    with (
        patch("roost.chat.forget_message_job", side_effect=error_type("cleanup failed")),
        pytest.raises(RuntimeError, match="start failed"),
    ):
        service.start(
            "phone",
            "bot-coder",
            ChatRequest(message="first", message_id="a" * 32),
        )

    jobs.submit.side_effect = None
    jobs.submit.return_value = "next-job"
    retry = ChatRequest(message="second", message_id="b" * 32)
    assert service.start("phone", "bot-coder", retry) == "next-job"


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
def test_submit_failure_base_cleanup_error_releases_pair(tmp_path: Path, exception_type: type[BaseException]) -> None:
    """A system-exiting cleanup error still releases the pair for a retry."""
    jobs, service = _failed_submit_service(tmp_path)

    with (
        patch("roost.chat.forget_message_job", side_effect=exception_type("cleanup failed")),
        pytest.raises(exception_type, match="cleanup failed"),
    ):
        service.start(
            "phone",
            "bot-coder",
            ChatRequest(message="first", message_id="a" * 32),
        )

    jobs.submit.side_effect = None
    jobs.submit.return_value = "next-job"
    retry = ChatRequest(message="second", message_id="b" * 32)
    assert service.start("phone", "bot-coder", retry) == "next-job"


def test_finished_returns_successes_and_failures_oldest_first(tmp_path: Path) -> None:
    """Finished conversations retain their start order and failed answers have no text."""
    ask = Mock(
        side_effect=[
            BotReply(text="first answer", session_id="first-session"),
            BotReply(text="second answer", session_id="second-session"),
            BotError("bot failed"),
        ]
    )
    service = _service(tmp_path, ask)
    job_ids = []
    for message, status in (("first", "done"), ("second", "done"), ("third", "failed")):
        job_id = service.start("phone", "bot-coder", ChatRequest(message=message))
        job_ids.append(job_id)
        _wait_result(service, "phone", "bot-coder", job_id, status)

    assert service.finished("phone") == {
        "bot-coder": [
            FinishedChat(job_ids[0], "first answer"),
            FinishedChat(job_ids[1], "second answer"),
            FinishedChat(job_ids[2], None),
        ]
    }


def test_finished_skips_running_and_missing_jobs(tmp_path: Path) -> None:
    """A running job is hidden and a job evicted by JobManager is hidden too."""
    started = threading.Event()
    release = threading.Event()

    def ask(_bot: str, _message: str, _session_id: str | None) -> BotReply:
        """Block one real chat worker while its public state is inspected."""
        started.set()
        assert release.wait(timeout=2) is True
        return BotReply(text="answer", session_id="session")

    service = _service(tmp_path, Mock(side_effect=ask))
    job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
    try:
        assert started.wait(timeout=2) is True
        assert not service.finished("phone")
    finally:
        release.set()
    _wait_result(service, "phone", "bot-coder", job_id, "done")
    assert service.finished("phone") == {"bot-coder": [FinishedChat(job_id, "answer")]}

    evicted_jobs = JobManager(max_finished=0)
    evicted = ChatService(evicted_jobs, Mock(), tmp_path / "evicted-state")
    evicted_id = evicted.start("phone", "bot-coder", ChatRequest(message="hello"))
    deadline = time.monotonic() + 2
    while evicted_jobs.get("phone/bot-coder", evicted_id) is not None and time.monotonic() < deadline:
        time.sleep(0.001)
    assert evicted_jobs.get("phone/bot-coder", evicted_id) is None
    assert not evicted.finished("phone")


def test_finished_keeps_only_the_five_newest_starts(tmp_path: Path) -> None:
    """The sixth started conversation evicts the first from the public history."""
    service = _service(tmp_path, Mock(return_value=BotReply(text="answer", session_id="session")))
    job_ids = []
    for index in range(6):
        job_id = service.start("phone", "bot-coder", ChatRequest(message=str(index)))
        job_ids.append(job_id)
        _wait_result(service, "phone", "bot-coder", job_id, "done")

    assert service.finished("phone") == {"bot-coder": [FinishedChat(job_id, "answer") for job_id in job_ids[1:]]}


def test_finished_isolates_devices_and_deduplicates_message_ids(tmp_path: Path) -> None:
    """A replayed message ID and another phone cannot add a foreign finished entry."""
    service = _service(tmp_path, Mock(return_value=BotReply(text="answer", session_id="session")))
    payload = ChatRequest(message="hello", message_id="a" * 32)
    phone_id = service.start("phone", "bot-coder", payload)
    _wait_result(service, "phone", "bot-coder", phone_id, "done")
    assert service.start("phone", "bot-coder", payload) == phone_id
    other_id = service.start("other-phone", "bot-coder", payload)
    _wait_result(service, "other-phone", "bot-coder", other_id, "done")

    assert service.finished("phone") == {"bot-coder": [FinishedChat(phone_id, "answer")]}
    assert service.finished("other-phone") == {"bot-coder": [FinishedChat(other_id, "answer")]}


def _real_response_reader(
    tmp_path: Path, start: float, end: float, data: tuple[tuple[int, float], ...]
) -> ResponseStatsReader:
    """Build a real reader with one response and its request measurements."""
    store = ResponseStore(tmp_path / "response-state")
    row = {"bot": "bot-coder", "turn_id": 7}
    turn = {**row, "conversation_id": "session", "started": start, "ended": end, "request_count": len(data)}
    assert store.add_turns([turn])
    rows = [
        {**row, "started": start + index, "output_tokens": tokens, "writing_seconds": writing}
        for index, (tokens, writing) in enumerate(data)
    ]
    assert store.add_requests(rows)
    return ResponseStatsReader(tmp_path / "bots", store, lambda: None)


def test_chat_done_result_includes_ready_response_stats(tmp_path: Path) -> None:
    """A finished worker stores ready response statistics without another HTTP read."""
    response_stats = Mock()
    response_stats.chat.return_value = {"output_tokens": 400, "tok_s": 200.0, "response_s": 3.0}
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask, response_stats=response_stats)

    with patch("roost.chat.time.time", return_value=1000.0):
        job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
        result = _wait_result(service, "phone", "bot-coder", job_id, "done")

    expected_stats = {"output_tokens": 400, "tok_s": 200.0, "response_s": 3.0}
    assert result == {"status": "done", "text": "answer", "stats": expected_stats}
    response_stats.collect_now.assert_called_once_with()
    response_stats.chat.assert_called_once_with("bot-coder", "session", 1000.0)


def test_chat_done_result_aggregates_real_response_stats(tmp_path: Path) -> None:
    """A real reader sums tokens and writing time across all response requests."""
    response_started = 990.0
    response_ended = 1003.0
    reader = _real_response_reader(tmp_path, response_started, response_ended, ((100, 2), (200, 4), (100, 1)))
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask, response_stats=reader)

    with patch("roost.chat.time.time", return_value=1000.0):
        job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
        result = _wait_result(service, "phone", "bot-coder", job_id, "done")

    expected_stats = {"output_tokens": 400, "tok_s": 400 / 7, "response_s": response_ended - response_started}
    assert result == {"status": "done", "text": "answer", "stats": expected_stats}


@pytest.mark.parametrize("ended_delta", [-1.0, 0.0], ids=["before", "equal"])
def test_chat_excludes_earlier_response_at_or_before_task_start(tmp_path: Path, ended_delta: float) -> None:
    """An earlier response at or before task start is not combined with the newer response."""
    task_started = 1000.0
    response_started = task_started - 10.0
    response_ended = task_started + ended_delta
    reader = _real_response_reader(tmp_path, response_started, response_ended, ((100, 2),))
    older_expected = {"output_tokens": 100, "tok_s": 50.0, "response_s": response_ended - response_started}
    assert reader.chat("bot-coder", "session", response_started - 1.0) == older_expected

    newer_started = task_started + 1.0
    newer_ended = task_started + 5.0
    newer_turn = {
        "bot": "bot-coder",
        "turn_id": 8,
        "conversation_id": "session",
        "started": newer_started,
        "ended": newer_ended,
        "request_count": 1,
    }
    assert reader.store.add_turns([newer_turn])
    assert reader.store.add_requests(
        [
            {
                "bot": "bot-coder",
                "turn_id": 8,
                "started": newer_started,
                "output_tokens": 300,
                "writing_seconds": 4.0,
            }
        ]
    )
    expected = {"output_tokens": 300, "tok_s": 75.0, "response_s": newer_ended - newer_started}
    assert reader.chat("bot-coder", "session", task_started) == expected
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask, response_stats=reader)

    with patch("roost.chat.time.time", return_value=task_started):
        job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
        result = _wait_result(service, "phone", "bot-coder", job_id, "done")

    assert result == {"status": "done", "text": "answer", "stats": expected}


@pytest.mark.parametrize("mode", ["missing", "error"])
def test_chat_omits_stats_when_measurements_are_unavailable(tmp_path: Path, mode: str) -> None:
    """Missing measurements and reader errors never fail an otherwise done chat."""
    response_stats = Mock()
    if mode == "error":
        response_stats.chat.side_effect = OSError("private reader detail")
    else:
        response_stats.chat.return_value = {"output_tokens": None, "tok_s": None, "response_s": None}
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    service = _service(tmp_path, ask, response_stats=response_stats)

    job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
    result = _wait_result(service, "phone", "bot-coder", job_id, "done")

    assert result == {"status": "done", "text": "answer"}
    response_stats.collect_now.assert_called_once_with()
    response_stats.chat.assert_called_once()


def test_chat_failed_job_does_not_read_response_stats(tmp_path: Path) -> None:
    """A failed answer has no statistics refresh or stats field."""
    response_stats = Mock()
    service = _service(tmp_path, Mock(side_effect=BotError("bot error")), response_stats=response_stats)

    job_id = service.start("phone", "bot-coder", ChatRequest(message="hello"))
    result = _wait_result(service, "phone", "bot-coder", job_id, "failed")

    assert result == {"status": "failed", "detail": "bot error"}
    response_stats.collect_now.assert_not_called()
    response_stats.chat.assert_not_called()
