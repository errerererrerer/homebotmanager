"""Tests for safe model switching commands and background jobs."""

import base64
import os
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TextIO, cast
from unittest.mock import Mock, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from roost.app import create_app
from roost.config import BotConfig, ModelConfig, Settings
from roost.jobs import JobFailure, JobManager
from roost.mode import ModeSwitcher, mode_command
from roost.model_discovery import DetectedModel
from roost.model_switch import ModelSwitchService, SwitchPlan
from roost.status import CommandRunner
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, save_phone

ModePrivateKey = ec.EllipticCurvePrivateKey

_BOTS = (
    BotConfig(name="bot-coder", port=8642, label="bot-coder"),
    BotConfig(name="bot-assistant", port=8647, label="bot-assistant"),
)
_MODE_MODELS = (
    ModelConfig(id="first", label="first", service="first.service", command=("/bin/first",)),
    ModelConfig(id="second", label="second", service="second.service", command=("/bin/second",)),
)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("first", ["/bin/first"]), ("second", ["/bin/second"])],
)
def test_mode_command_uses_the_exact_command(mode: str, expected: list[str]) -> None:
    """Each configured model maps to its exact argument vector."""
    assert mode_command(mode, _MODE_MODELS) == expected


def test_mode_command_rejects_an_unknown_mode() -> None:
    """An unsupported mode is rejected instead of being passed to a command."""
    with pytest.raises(ValueError, match="invalid mode"):
        mode_command("unknown", _MODE_MODELS)


def test_mode_command_rejects_an_empty_model_list() -> None:
    """An empty model list cannot select a command."""
    with pytest.raises(ValueError, match="invalid mode"):
        mode_command("first", ())


def _wait_for_mode_result(switcher: ModeSwitcher, device_id: str, job_id: str) -> dict[str, object]:
    """Wait for a terminal mode result and return its exact public shape."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        result = switcher.result(device_id, job_id)
        if result is not None and result["status"] in ("done", "failed"):
            return result
        time.sleep(0.001)
    raise AssertionError(f"mode job {job_id} did not finish")


def _mode_public_key(private_key: ModePrivateKey) -> str:
    """Encode a generated public key in the repository's signing format."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


def _mode_phone(tmp_path: Path, device_id: str, name: str) -> tuple[ModePrivateKey, ModePrivateKey]:
    """Create and save a phone with device and approval keys."""
    device, approval = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    save_phone(tmp_path / "state", Phone(device_id, _mode_public_key(device), _mode_public_key(approval), name))
    return device, approval


def _mode_signed_headers(
    private_key: ec.EllipticCurvePrivateKey,
    device_id: str,
    body: bytes,
    nonce: str,
    key_id: str = "approval",
) -> dict[str, str]:
    """Build a real signature for a mode request."""
    timestamp = int(time.time())
    signature = private_key.sign(
        canonical_request("POST", "/v1/mode", timestamp, nonce, body),
        ec.ECDSA(hashes.SHA256()),
    )
    return {
        DEVICE_HEADER: device_id,
        KEY_HEADER: key_id,
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
        "Content-Type": "application/json",
    }


def _mode_app(
    tmp_path: Path,
    runner: Mock,
    models: tuple[ModelConfig, ...],
    switch_service: ModelSwitchService | None = None,
) -> FastAPI:
    """Compose an isolated application with an injected command runner."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    settings = Settings(
        host="127.0.0.1",
        port=8650,
        bots_dir=tmp_path / "bots",
        state_dir=state_dir,
        bots=_BOTS,
        models=models,
    )
    opener = Mock(side_effect=OSError("offline"))
    with patch("roost.app.subprocess.run", new=runner):
        if switch_service is None:
            return create_app(settings, opener=opener)
        with patch("roost.app.ModelSwitchService", return_value=switch_service):
            return create_app(settings, opener=opener)


def _blocked_mode_runner() -> tuple[Mock, threading.Event, threading.Event]:
    """Return a blocked runner and its synchronization events."""
    started, release = threading.Event(), threading.Event()

    def blocked_runner(_command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Hold the script until the test releases it."""
        assert "stdout" in kwargs
        started.set()
        assert release.wait(timeout=2) is True
        return subprocess.CompletedProcess(args=[], returncode=0)

    return Mock(side_effect=blocked_runner), started, release


def _custom_model(command: tuple[str, ...] = ("/bin/custom", "--flag")) -> ModelConfig:
    """Build one custom model with an exact argument vector."""
    return ModelConfig(id="custom", label="Custom", service="custom.service", command=command)


def _detected_target() -> DetectedModel:
    """Build one detected target whose identifier contains a slash."""
    return DetectedModel("basalt/live/model", "Basalt", "live/model", "http://127.0.0.1:8090", True, 65536)


def _mode_switcher(
    tmp_path: Path,
    runner: CommandRunner,
    jobs: JobManager | None = None,
    switch_service: ModelSwitchService | None = None,
) -> tuple[ModeSwitcher, Path]:
    """Create a switcher with an isolated state directory."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    manager = jobs if jobs is not None else JobManager()
    return ModeSwitcher(manager, state_dir, runner, switch_service=switch_service), state_dir


def _post_mode_request(app: FastAPI, payload: dict[str, str] | bytes, device_id: str = "phone") -> Response:
    """Post one mode payload with a test device header and no authentication patch."""
    headers = {DEVICE_HEADER: device_id, "Content-Type": "application/json"}
    with TestClient(app) as client:
        if isinstance(payload, bytes):
            return client.post("/v1/mode", content=payload, headers=headers)
        return client.post("/v1/mode", json=payload, headers=headers)


def _post_mode(app: FastAPI, payload: dict[str, str] | bytes, device_id: str = "phone") -> Response:
    """Post one mode payload through authentication with a test device header."""
    with patch("roost.app.verify_request"):
        return _post_mode_request(app, payload, device_id)


def _get_mode(app: FastAPI, job_id: str, device_id: str = "phone") -> Response:
    """Get one mode job through authentication with a test device header."""
    with patch("roost.app.verify_request"), TestClient(app) as client:
        return client.get(f"/v1/mode/{job_id}", headers={DEVICE_HEADER: device_id})


def _wait_for_http_mode(app: FastAPI, job_id: str, device_id: str = "phone") -> dict[str, object]:
    """Poll the HTTP endpoint until its terminal result is available."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = _get_mode(app, job_id, device_id)
        if response.status_code == 200 and response.json()["status"] in ("done", "failed"):
            return response.json()
        time.sleep(0.001)
    raise AssertionError(f"HTTP mode job {job_id} did not finish")


@pytest.mark.parametrize(
    ("mode", "command"),
    [("first", ["/bin/first"]), ("second", ["/bin/second"])],
)
def test_switcher_runs_the_exact_command_and_publishes_done(tmp_path: Path, mode: str, command: list[str]) -> None:
    """A successful command uses the required file-backed subprocess arguments."""
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    switcher, state_dir = _mode_switcher(tmp_path, runner)

    job_id = switcher.start(mode, "phone", models=_MODE_MODELS)
    result = _wait_for_mode_result(switcher, "phone", job_id)

    assert result == {"status": "done"}
    assert runner.call_count == 1
    args, kwargs = runner.call_args
    assert args == (command,)
    assert set(kwargs) == {"stdin", "stdout", "stderr", "start_new_session"}
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["start_new_session"] is True
    output = kwargs["stdout"]
    assert output.mode == "r+"
    assert output.closed is True
    assert stat.S_IMODE((state_dir / "mode-output.log").stat().st_mode) == 0o600


def test_mode_result_reports_running_progress(tmp_path: Path) -> None:
    """A blocked worker exposes its running snapshot through the HTTP endpoint."""
    runner, started, release = _blocked_mode_runner()
    app = _mode_app(tmp_path, runner, _MODE_MODELS)
    response = _post_mode(app, {"mode": "first"})
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert isinstance(job_id, str)
    try:
        assert started.wait(timeout=2) is True
        running = _get_mode(app, job_id)
        assert (running.status_code, running.json()) == (200, {"status": "running"})
    finally:
        release.set()

    assert _wait_for_http_mode(app, job_id) == {"status": "done"}


def test_switcher_preserves_the_last_output_characters_on_failure(tmp_path: Path) -> None:
    """A nonzero script exit exposes only the final 4000 output characters."""

    def fake_runner(_command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Write more than the reason limit and return a refusal code."""
        output = cast(TextIO, kwargs["stdout"])
        output.write("a" * 4001 + "z")
        return subprocess.CompletedProcess(args=[], returncode=1)

    switcher, _ = _mode_switcher(tmp_path, fake_runner)

    job_id = switcher.start("second", "phone", models=_MODE_MODELS)
    result = _wait_for_mode_result(switcher, "phone", job_id)

    assert result == {"status": "failed", "detail": "script failed", "reason": "a" * 3999 + "z"}


def test_switcher_replaces_invalid_utf8_in_the_failure_reason(tmp_path: Path) -> None:
    """Invalid output bytes become replacement characters without escaping the worker."""

    def fake_runner(_command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Write invalid UTF-8 directly to the child-style output descriptor."""
        output = cast(TextIO, kwargs["stdout"])
        os.write(output.fileno(), b"ok\xffbad")
        return subprocess.CompletedProcess(args=[], returncode=1)

    switcher, _ = _mode_switcher(tmp_path, fake_runner)

    job_id = switcher.start("first", "phone", models=_MODE_MODELS)
    result = _wait_for_mode_result(switcher, "phone", job_id)

    assert result == {"status": "failed", "detail": "script failed", "reason": "ok\ufffdbad"}


def test_mode_endpoints_return_202_and_terminal_result(tmp_path: Path) -> None:
    """The composed application starts a job and exposes its terminal HTTP result."""
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    app = _mode_app(tmp_path, runner, _MODE_MODELS)

    response = _post_mode(app, {"mode": "first"})

    assert response.status_code == 202
    assert set(response.json()) == {"job_id"}
    job_id = response.json()["job_id"]
    assert isinstance(job_id, str)
    assert len(job_id) == 32
    assert _wait_for_http_mode(app, job_id) == {"status": "done"}


def test_mode_validation_errors_are_generic_and_do_not_run(tmp_path: Path) -> None:
    """Malformed JSON, missing modes and unsupported modes share one 422 response."""
    runner = Mock()
    app = _mode_app(tmp_path, runner, _MODE_MODELS)

    responses = [_post_mode(app, b'{"mode":'), _post_mode(app, {}), _post_mode(app, {"mode": "unknown"})]

    assert [(item.status_code, item.json()) for item in responses] == [(422, {"detail": "invalid request"})] * 3
    runner.assert_not_called()


def test_mode_job_ownership_and_unknown_ids_have_one_404(tmp_path: Path) -> None:
    """Unknown and differently owned job identifiers are indistinguishable."""
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    app = _mode_app(tmp_path, runner, _MODE_MODELS)
    response = _post_mode(app, {"mode": "second"})
    job_id = response.json()["job_id"]

    other = _get_mode(app, job_id, "other-phone")
    unknown = _get_mode(app, "unknown-job")

    assert (other.status_code, other.json()) == (404, {"detail": "not found"})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "not found"})


def test_mode_post_without_signature_is_unauthorized(tmp_path: Path) -> None:
    """The new POST remains behind the existing signature middleware."""
    runner = Mock()
    app = _mode_app(tmp_path, runner, _MODE_MODELS)

    with TestClient(app) as client:
        response = client.post("/v1/mode", json={"mode": "first"})

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    runner.assert_not_called()


def test_mode_post_with_device_key_is_unauthorized(tmp_path: Path) -> None:
    """A device key cannot start an approval-protected mode switch."""
    device_private, _ = _mode_phone(tmp_path, "device-phone", "Device phone")
    runner = Mock()
    app = _mode_app(tmp_path, runner, _MODE_MODELS)
    body = b'{"mode":"first"}'
    headers = _mode_signed_headers(device_private, "device-phone", body, "mode-device-nonce", "device")

    with TestClient(app) as client:
        response = client.post("/v1/mode", content=body, headers=headers)

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    runner.assert_not_called()


def test_mode_post_accepts_a_real_approval_signature(tmp_path: Path) -> None:
    """A real approval-key signature reaches the composed mode endpoint."""
    device_id = "signed-phone"
    _, approval_private = _mode_phone(tmp_path, device_id, "Signed phone")
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    app = _mode_app(tmp_path, runner, _MODE_MODELS)
    body = b'{"mode":"first"}'
    headers = _mode_signed_headers(approval_private, device_id, body, "mode-nonce-00001")

    with TestClient(app) as client:
        response = client.post("/v1/mode", content=body, headers=headers)

    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert isinstance(job_id, str)
    assert _wait_for_http_mode(app, job_id, device_id) == {"status": "done"}


def test_mode_open_error_is_generic_and_allows_a_retry(tmp_path: Path) -> None:
    """An output open failure does not run the script or leave the switcher busy."""
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    app = _mode_app(tmp_path, runner, _MODE_MODELS)

    with patch("roost.mode.os.open", side_effect=OSError("private disk detail")):
        response = _post_mode(app, {"mode": "first"})

    assert (response.status_code, response.json()) == (500, {"detail": "internal error"})
    assert "private disk detail" not in response.text
    runner.assert_not_called()

    retry = _post_mode(app, {"mode": "first"})
    assert retry.status_code == 202
    assert _wait_for_http_mode(app, retry.json()["job_id"]) == {"status": "done"}


def test_concurrent_mode_posts_have_one_202_and_one_409(tmp_path: Path) -> None:
    """A blocked script makes the second concurrent switch fail with 409."""
    runner, started, release = _blocked_mode_runner()
    app = _mode_app(tmp_path, runner, _MODE_MODELS)
    with patch("roost.app.verify_request"), ThreadPoolExecutor(max_workers=1) as executor:
        first_future = executor.submit(_post_mode_request, app, {"mode": "first"})
        try:
            assert started.wait(timeout=2) is True
            second = _post_mode_request(app, {"mode": "second"})
            assert (second.status_code, second.json()) == (409, {"detail": "switch already running"})
        finally:
            release.set()
        first = first_future.result(timeout=2)

    assert first.status_code == 202
    assert _wait_for_http_mode(app, first.json()["job_id"]) == {"status": "done"}


def test_failed_submit_closes_output_and_allows_a_retry(tmp_path: Path) -> None:
    """A submission failure closes the opened stream and releases busy state."""
    jobs = JobManager()
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    switcher, _ = _mode_switcher(tmp_path, runner, jobs)
    output = Mock()

    with (
        patch("roost.mode._open_output", return_value=output),
        patch.object(jobs, "submit", side_effect=RuntimeError("start failed")),
        pytest.raises(RuntimeError, match="start failed"),
    ):
        switcher.start("first", "phone", models=_MODE_MODELS)

    output.close.assert_called_once_with()
    job_id = switcher.start("first", "phone", models=_MODE_MODELS)
    assert _wait_for_mode_result(switcher, "phone", job_id) == {"status": "done"}


def test_worker_failure_is_sanitized_and_allows_a_retry(tmp_path: Path) -> None:
    """An ordinary runner exception becomes internal error and frees the next switch."""
    run = Mock(side_effect=[RuntimeError("private runner detail"), subprocess.CompletedProcess(args=[], returncode=0)])
    switcher, _ = _mode_switcher(tmp_path, run)

    first_id = switcher.start("first", "phone", models=_MODE_MODELS)
    first = _wait_for_mode_result(switcher, "phone", first_id)
    second_id = switcher.start("second", "phone", models=_MODE_MODELS)
    second = _wait_for_mode_result(switcher, "phone", second_id)

    assert first == {"status": "failed", "detail": "internal error"}
    assert "private runner detail" not in repr(first)
    assert second == {"status": "done"}


def test_each_switch_truncates_the_previous_output(tmp_path: Path) -> None:
    """A new switch overwrites rather than appends to the previous output file."""
    outputs = iter(("old output with a tail", "new"))

    def fake_runner(_command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Write one distinct output value for each invocation."""
        cast(TextIO, kwargs["stdout"]).write(next(outputs))
        return subprocess.CompletedProcess(args=[], returncode=0)

    switcher, state_dir = _mode_switcher(tmp_path, fake_runner)
    first_id = switcher.start("first", "phone", models=_MODE_MODELS)
    assert _wait_for_mode_result(switcher, "phone", first_id) == {"status": "done"}
    second_id = switcher.start("second", "phone", models=_MODE_MODELS)
    assert _wait_for_mode_result(switcher, "phone", second_id) == {"status": "done"}

    assert (state_dir / "mode-output.log").read_text(encoding="utf-8") == "new"


def test_switcher_runs_custom_command_without_changes(tmp_path: Path) -> None:
    """A configured model reaches the runner as its exact argument list."""
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    switcher, _ = _mode_switcher(tmp_path, runner)

    job_id = switcher.start("custom", "phone", models=(_custom_model(),))

    assert _wait_for_mode_result(switcher, "phone", job_id) == {"status": "done"}
    assert runner.call_count == 1
    assert runner.call_args.args[0] == ["/bin/custom", "--flag"]


def test_unknown_configured_mode_has_generic_422_without_side_effects(tmp_path: Path) -> None:
    """An unknown id is rejected before audit or command execution, including an empty list."""
    runner = Mock()
    with patch("roost.app.write_audit") as audit:
        app = _mode_app(tmp_path, runner, models=())

    response = _post_mode(app, {"mode": "first"})

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})
    runner.assert_not_called()
    audit.assert_not_called()


def test_missing_custom_command_fails_and_allows_retry(tmp_path: Path) -> None:
    """A command start failure publishes failed state and releases the next switch."""
    run = Mock(side_effect=[FileNotFoundError("missing"), subprocess.CompletedProcess(args=[], returncode=0)])
    models = (_custom_model(("/missing/model-command",)),)
    switcher, _ = _mode_switcher(tmp_path, run)

    first_id = switcher.start("custom", "phone", models=models)
    assert _wait_for_mode_result(switcher, "phone", first_id) == {
        "status": "failed",
        "detail": "internal error",
    }
    second_id = switcher.start("custom", "phone", models=models)

    assert _wait_for_mode_result(switcher, "phone", second_id) == {"status": "done"}
    assert run.call_count == 2


def test_switcher_runs_detected_plan_without_script(tmp_path: Path) -> None:
    """A detected identifier runs only its service plan and keeps the output file."""
    target = _detected_target()
    plan = SwitchPlan(command=None, target=target, previous=None)
    service = Mock()
    service.resolve.return_value = plan
    runner = Mock()
    switcher, state_dir = _mode_switcher(tmp_path, runner, switch_service=service)

    job_id = switcher.start(target.id, "phone", models=_MODE_MODELS)

    assert _wait_for_mode_result(switcher, "phone", job_id) == {"status": "done"}
    service.resolve.assert_called_once_with(target.id, _MODE_MODELS)
    service.run.assert_called_once_with(plan)
    runner.assert_not_called()
    assert (state_dir / "mode-output.log").exists()


def test_switcher_script_plan_runs_service_before_exact_command(tmp_path: Path) -> None:
    """A script plan performs service work before the unchanged argument vector."""
    events: list[str] = []
    plan = SwitchPlan(command=("/bin/first", "--flag"), target=None, previous=None)
    service = Mock()
    service.resolve.return_value = plan
    service.run.side_effect = lambda _plan: events.append("service")

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        """Record the script after the service and return success."""
        events.append("script")
        assert command == ["/bin/first", "--flag"]
        return subprocess.CompletedProcess(args=command, returncode=0)

    runner = Mock(side_effect=run)
    switcher, _ = _mode_switcher(tmp_path, runner, switch_service=service)

    job_id = switcher.start("first", "phone", models=_MODE_MODELS)

    assert _wait_for_mode_result(switcher, "phone", job_id) == {"status": "done"}
    assert events == ["service", "script"]
    service.resolve.assert_called_once_with("first", _MODE_MODELS)
    service.run.assert_called_once_with(plan)
    assert runner.call_args.args == (["/bin/first", "--flag"],)


def test_mode_detected_failure_is_visible_and_releases_busy(tmp_path: Path) -> None:
    """A service failure keeps its public fields and permits a later switch."""
    target = _detected_target()
    plan = SwitchPlan(command=None, target=target, previous=None)
    service = Mock()
    service.resolve.return_value = plan
    service.run.side_effect = JobFailure("test failed", "previous model restored")
    runner = Mock()
    app = _mode_app(tmp_path, runner, _MODE_MODELS, switch_service=service)

    response = _post_mode(app, {"mode": target.id})

    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert _wait_for_http_mode(app, job_id) == {
        "status": "failed",
        "detail": "test failed",
        "reason": "previous model restored",
    }
    service.run.side_effect = None
    retry = _post_mode(app, {"mode": target.id})
    assert retry.status_code == 202
    assert _wait_for_http_mode(app, retry.json()["job_id"]) == {"status": "done"}
    runner.assert_not_called()


def test_mode_unknown_detected_id_has_no_audit_or_job(tmp_path: Path) -> None:
    """An unresolved identifier is rejected before audit, output or submission."""
    service = Mock()
    service.resolve.side_effect = ValueError("invalid mode")
    runner = Mock()
    with patch("roost.app.write_audit") as audit:
        app = _mode_app(tmp_path, runner, _MODE_MODELS, switch_service=service)
        response = _post_mode(app, {"mode": "unknown/detected"})

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})
    audit.assert_not_called()
    service.run.assert_not_called()
    runner.assert_not_called()
    assert not (tmp_path / "state" / "mode-output.log").exists()


def test_concurrent_detected_posts_have_one_202_and_one_409(tmp_path: Path) -> None:
    """A blocked detected-model run shares the existing busy exclusion."""
    target = _detected_target()
    plan = SwitchPlan(command=None, target=target, previous=None)
    started, release = threading.Event(), threading.Event()
    service = Mock()
    service.resolve.return_value = plan

    def run(_plan: SwitchPlan) -> None:
        """Hold the detected-model worker until the test releases it."""
        started.set()
        assert release.wait(timeout=2) is True

    service.run.side_effect = run
    runner = Mock()
    app = _mode_app(tmp_path, runner, _MODE_MODELS, switch_service=service)
    with patch("roost.app.verify_request"), ThreadPoolExecutor(max_workers=1) as executor:
        first_future = executor.submit(_post_mode_request, app, {"mode": target.id})
        try:
            assert started.wait(timeout=2) is True
            second = _post_mode_request(app, {"mode": target.id})
            assert (second.status_code, second.json()) == (409, {"detail": "switch already running"})
        finally:
            release.set()
        first = first_future.result(timeout=2)

    assert first.status_code == 202
    assert _wait_for_http_mode(app, first.json()["job_id"]) == {"status": "done"}
    runner.assert_not_called()
