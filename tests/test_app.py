"""Tests for the minimal FastAPI application and its command-line startup."""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from roost.__main__ import main
from roost.app import create_app, serve
from roost.bot_client import BotReply
from roost.config import Settings
from roost.relay import TelegramRelay
from roost.status import create_router as create_status_router
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, save_phone


@pytest.fixture(name="settings")
def settings_fixture(tmp_path: Path) -> Settings:
    """Create settings without touching any real bot or state directory."""
    return Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
    )


def _chat_headers(
    private_key: ec.EllipticCurvePrivateKey,
    method: str,
    path: str,
    body: bytes,
) -> dict[str, str]:
    """Sign one chat request with a fresh nonce and the current timestamp."""
    timestamp = int(time.time())
    nonce = f"chat-{time.time_ns()}"
    signature = private_key.sign(
        canonical_request(method, path, timestamp, nonce, body),
        ec.ECDSA(hashes.SHA256()),
    )
    names = (DEVICE_HEADER, KEY_HEADER, TIME_HEADER, NONCE_HEADER, SIGNATURE_HEADER)
    values = ("phone", "device", str(timestamp), nonce, base64.b64encode(signature).decode("ascii"))
    return dict(zip(names, values, strict=True))


def _encoded_public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Encode a generated P-256 public key for the phone store."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_routes_require_signature(settings: Settings, path: str) -> None:
    """Documentation routes are protected by the global signature middleware."""
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get(path)

    assert response.status_code == 401
    assert response.json() == {"detail": "unauthorized"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_routes_are_disabled_with_replaced_authentication(settings: Settings, path: str) -> None:
    """Disabled documentation routes remain 404 when authentication is replaced."""
    app = create_app(settings)

    with TestClient(app) as client, patch("roost.app.verify_request") as verify_mock:
        assert client.get(path).status_code == 404
        verify_mock.assert_called_once()


def _write_config(path: Path, host: str = "127.0.0.1") -> None:
    """Write a complete TOML configuration for a CLI test."""
    lines = [
        f'host = "{host}"',
        "port = 8650",
        f'bots_dir = "{path.parent / "bots"}"',
        f'state_dir = "{path.parent / "state"}"',
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_serve_uses_configured_address(tmp_path: Path) -> None:
    """The serve command starts the relay before uvicorn at the configured address."""
    config = tmp_path / "roost.toml"
    _write_config(config)
    events: list[str] = []

    with (
        patch("roost.app.TelegramRelay.start", side_effect=lambda: events.append("relay")) as start_mock,
        patch("roost.app.ResponseCollector") as collector_class,
        patch("roost.app.uvicorn.run", side_effect=lambda *args, **kwargs: events.append("server")) as run_mock,
    ):
        collector_class.return_value.start.side_effect = lambda: events.append("collector-start")
        collector_class.return_value.stop.side_effect = lambda: events.append("collector-stop")
        result = main(["serve", "--config", str(config)])

    assert result == 0
    start_mock.assert_called_once_with()
    collector_class.return_value.start.assert_called_once_with()
    collector_class.return_value.stop.assert_called_once_with()
    assert events == ["relay", "collector-start", "server", "collector-stop"]
    run_mock.assert_called_once_with(ANY, host="127.0.0.1", port=8650, timeout_graceful_shutdown=5)
    app = run_mock.call_args.args[0]
    assert app.state.settings == Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=tmp_path / "bots",
        state_dir=tmp_path / "state",
    )


def test_create_app_does_not_start_response_collector(settings: Settings) -> None:
    """Application construction stores but does not start the collector."""
    with patch("roost.app.ResponseCollector") as collector_class:
        app = create_app(settings)

    collector_class.return_value.start.assert_not_called()
    assert app.state.response_collector is collector_class.return_value


def test_create_app_injects_existing_response_store(settings: Settings) -> None:
    """Usage receives the collector's existing store rather than a second store."""
    with (
        patch("roost.app.ResponseCollector") as collector_class,
        patch("roost.app.ResponseSummary") as summary_class,
        patch("roost.app.UsageDependencies") as usage_class,
    ):
        create_app(settings)

    names = tuple(bot.name for bot in settings.bots)
    summary_class.assert_called_once_with(collector_class.return_value.store, names)
    assert usage_class.call_args.kwargs["response_stats"] is summary_class.return_value


def test_serve_stops_response_collector_when_server_fails(settings: Settings) -> None:
    """A uvicorn failure still triggers collector shutdown."""
    with (
        patch("roost.app.ResponseCollector") as collector_class,
        patch("roost.app.TelegramRelay.start"),
        patch("roost.app.uvicorn.run", side_effect=RuntimeError("server failed")),
    ):
        with pytest.raises(RuntimeError, match="server failed"):
            serve(settings)

    collector_class.return_value.start.assert_called_once_with()
    collector_class.return_value.stop.assert_called_once_with()


def test_invalid_settings_exit_with_code_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Invalid settings produce status 2 and an error without a traceback."""
    config = tmp_path / "roost.toml"
    _write_config(config, host="0.0.0.0")

    result = main(["serve", "--config", str(config)])
    captured = capsys.readouterr()

    assert result == 2
    assert "host" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""

    completed = subprocess.run(
        [sys.executable, "-m", "roost", "serve", "--config", str(config)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert completed.returncode == 2
    assert "host" in completed.stderr
    assert "Traceback" not in completed.stderr
    assert completed.stdout == ""


def test_create_app_creates_a_lazy_relay_without_starting_its_thread(settings: Settings) -> None:
    """Application construction stores a relay but does not start or create its queue."""
    with patch("roost.app.TelegramRelay.start") as start_mock:
        app = create_app(settings)

    start_mock.assert_not_called()
    assert isinstance(app.state.relay, TelegramRelay)
    assert not (settings.state_dir / "telegram-outbox").exists()


def test_signed_chat_reply_is_returned_and_queued_once(settings: Settings) -> None:
    """A signed phone conversation returns its reply and writes one outbox record."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = _encoded_public_key(private_key)
    save_phone(settings.state_dir, Phone("phone", public_key, public_key, "Test phone"))
    ask = Mock(return_value=BotReply(text="answer", session_id="session"))
    payload = {"message": "question"}
    body = json.dumps(payload).encode("utf-8")

    with patch("roost.app.ask_bot", new=ask):
        app = create_app(settings)
        with TestClient(app) as client:
            post = client.post(
                "/v1/chat/bot-coder",
                content=body,
                headers=_chat_headers(private_key, "POST", "/v1/chat/bot-coder", body)
                | {"Content-Type": "application/json"},
            )
            assert post.status_code == 202
            job_id = post.json()["job_id"]
            deadline = time.monotonic() + 2
            while True:
                result = client.get(
                    f"/v1/chat/bot-coder/{job_id}",
                    headers=_chat_headers(private_key, "GET", f"/v1/chat/bot-coder/{job_id}", b""),
                )
                if result.status_code == 200 and result.json()["status"] == "done":
                    break
                assert time.monotonic() < deadline
                time.sleep(0.001)
            assert result.json() == {"status": "done", "text": "answer"}

    files = list((settings.state_dir / "telegram-outbox").glob("*.json"))
    assert len(files) == 1
    record = json.loads(files[0].read_text(encoding="utf-8"))
    assert record["bot"] == "bot-coder"
    assert record["question"] == "question"
    assert record["answer"] == "answer"
    assert ask.call_count == 1
    assert ask.call_args.args[1:] == ("bot-coder", "question", None)


def test_notices_require_signature_and_accept_signed_device_request(settings: Settings) -> None:
    """The notices route uses the ordinary device key and the global signature middleware."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = _encoded_public_key(private_key)
    save_phone(settings.state_dir, Phone("phone", public_key, public_key, "Test phone"))
    body = json.dumps({"seen": {"chats": {}, "orders": {}}}).encode("utf-8")

    with TestClient(create_app(settings)) as client:
        unsigned = client.post("/v1/notices", content=body, headers={"Content-Type": "application/json"})
        signed = client.post(
            "/v1/notices",
            content=body,
            headers=_chat_headers(private_key, "POST", "/v1/notices", body) | {"Content-Type": "application/json"},
        )

    assert unsigned.status_code == 401
    assert unsigned.json() == {"detail": "unauthorized"}
    assert signed.status_code == 200
    assert signed.json() == {"seen": {"chats": {}, "orders": {}, "messages": {}}, "notices": []}


def test_create_app_passes_opener_to_status_and_switch_service(settings: Settings) -> None:
    """One injected transport reaches both status discovery and model switching."""
    opener = Mock()
    with (
        patch("roost.app.create_status_router", wraps=create_status_router) as status_router,
        patch("roost.app.ModelSwitchService") as service_class,
        patch("roost.app.ModeSwitcher") as switcher_class,
    ):
        create_app(settings, opener=opener)

    status_call = status_router.call_args
    service_call = service_class.call_args
    assert status_call.kwargs == {"opener": opener}
    assert service_call.args[0] is settings
    assert service_call.args[1] is status_call.args[1]
    assert service_call.args[2] is status_call.args[2]
    assert service_call.kwargs == {"opener": opener}
    assert switcher_class.call_args.kwargs["switch_service"] is service_class.return_value


def test_create_app_unknown_mode_uses_only_injected_opener(settings: Settings) -> None:
    """An unknown detected id never falls back to a real network transport."""
    opener = Mock(side_effect=OSError("offline"))
    with patch("roost.app.verify_request"):
        app = create_app(settings, opener=opener)
        with TestClient(app) as client:
            response = client.post(
                "/v1/mode",
                json={"mode": "unknown/detected"},
                headers={DEVICE_HEADER: "phone"},
            )

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})
    assert opener.call_count == 4
    assert {entry.args[0].full_url for entry in opener.call_args_list} == {
        "http://127.0.0.1:8090/api/version",
        "http://127.0.0.1:8090/v1/models",
        "http://127.0.0.1:11434/api/version",
        "http://127.0.0.1:11434/v1/models",
    }
