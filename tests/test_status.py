"""Tests for server status collection and its signed status endpoint."""

import base64
import json
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from roost.app import create_app
from roost.approvals import _read_file
from roost.bots import BotStatus
from roost.bot_model import used_detected_model
from roost.config import BotConfig, ModelConfig, Settings
from roost.model_discovery import DetectedModel
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.status import create_router, current_mode, group_running, queue_held, service_states
from roost.store import Phone, save_phone

_BOTS = (
    BotConfig(name="bot-planner", port=8645, label="bot-planner"),
    BotConfig(name="bot-coder", port=8642, label="bot-coder"),
    BotConfig(name="bot-reviewer", port=8644, label="bot-reviewer"),
    BotConfig(name="bot-admin", port=8646, label="bot-admin"),
    BotConfig(name="bot-assistant", port=8647, label="bot-assistant"),
)


def _completed(returncode: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
    """Build one completed command result."""
    return subprocess.CompletedProcess([], returncode, stdout)


@pytest.mark.parametrize(
    ("returncode", "stdout", "expected"),
    [
        (0, "active\n", "active"),
        (3, "inactive\n", "inactive"),
        (1, "inactive\n", "inactive"),
        (0, "inactive\n", "inactive"),
        (2, "failed\n", "unknown"),
        (0, "activating\n", "unknown"),
    ],
)
def test_service_states_map_command_results(returncode: int, stdout: str, expected: str) -> None:
    """Each systemctl result maps to one safe public service state."""
    runner = Mock(return_value=_completed(returncode, stdout))
    assert service_states(runner, _status_models()) == {
        "first.service": expected,
        "second.service": expected,
    }
    options = {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "timeout": 5.0}
    assert runner.call_args_list == [
        call(["systemctl", "--user", "is-active", name], **options) for name in ("first.service", "second.service")
    ]


def test_service_states_convert_timeouts_to_unknown() -> None:
    """A timed-out service is unknown without hiding the other service result."""
    runner = Mock(side_effect=[subprocess.TimeoutExpired(cmd=["systemctl"], timeout=1.5), _completed(0, "active\n")])
    assert service_states(runner, _status_models(), timeout=1.5) == {
        "first.service": "unknown",
        "second.service": "active",
    }
    assert [item.kwargs["timeout"] for item in runner.call_args_list] == [1.5, 1.5]


def _mode_bots(states: tuple[str | None, str | None]) -> list[BotStatus]:
    """Build only the coder and assistant states relevant to mode selection."""
    return [
        BotStatus(name=name, state=state, tasks=None)
        for name, state in zip(("bot-coder", "bot-assistant"), states, strict=True)
        if state is not None
    ]


@pytest.mark.parametrize(
    ("services", "states", "expected"),
    [
        ({"first.service": "active", "second.service": "inactive"}, ("running", "running"), "first"),
        ({"first.service": "inactive", "second.service": "active"}, ("running", "stopped"), "second"),
        ({"first.service": "inactive", "second.service": "inactive"}, ("running", "running"), "mixed"),
        ({"first.service": "inactive", "second.service": "inactive"}, ("running", "stopped"), "mixed"),
        ({"first.service": "active", "second.service": "inactive"}, ("stopped", "running"), "mixed"),
        ({"first.service": "inactive", "second.service": "active"}, ("running", "unresponsive"), "mixed"),
        ({"first.service": "active", "second.service": "active"}, (None, None), "mixed"),
        ({"first.service": "active", "second.service": "inactive"}, ("running", None), "mixed"),
    ],
)
def test_current_mode_requires_the_complete_bot_and_service_combination(
    services: dict[str, str], states: tuple[str | None, str | None], expected: str
) -> None:
    """Only complete configured bot and service combinations select a model."""
    assert current_mode(services, _mode_bots(states), models=_status_models()) == expected


def _model(
    model_id: str,
    service: str,
    running: tuple[str, ...] = (),
    stopped: tuple[str, ...] = (),
) -> ModelConfig:
    """Build one configured model for status selection tests."""
    return ModelConfig(model_id, model_id, service, (f"/bin/{model_id}",), running, stopped)


def _status_models() -> tuple[ModelConfig, ...]:
    """Build the two explicit models used by status selection tests."""
    return (
        _model("first", "first.service", running=("bot-coder", "bot-assistant")),
        _model("second", "second.service", running=("bot-coder",), stopped=("bot-assistant",)),
    )


def test_service_states_deduplicates_configured_services() -> None:
    """Two models sharing one service produce exactly one systemctl query."""
    models = (_model("one", "shared.service"), _model("two", "shared.service"))
    runner = Mock(return_value=_completed(0, "active\n"))
    assert service_states(runner, models=models) == {"shared.service": "active"}
    assert runner.call_count == 1
    assert runner.call_args.args[0] == ["systemctl", "--user", "is-active", "shared.service"]


def test_current_mode_uses_the_first_ready_configured_model() -> None:
    """Configured requirements select the first match, including a model without bots."""
    models = (
        _model("first", "first.service", running=("bot-coder",)),
        _model("second", "second.service"),
    )
    bots = [BotStatus(name="bot-coder", state="running", tasks=1)]
    assert current_mode({"first.service": "active", "second.service": "active"}, bots, models=models) == "first"
    assert current_mode({"second.service": "active"}, [], models=models[1:]) == "second"


def test_empty_models_have_no_services_or_mode() -> None:
    """An empty model list performs no service query and yields mixed mode."""
    runner = Mock()
    assert service_states(runner, models=()) == {}
    assert current_mode({}, [], models=()) == "mixed"
    runner.assert_not_called()


@pytest.mark.parametrize("held", [False, True])
def test_queue_held_checks_the_dispatch_marker(tmp_path: Path, held: bool) -> None:
    """The queue is held exactly when planner-dispatch.hold exists."""
    if held:
        (tmp_path / "planner-dispatch.hold").touch()
    assert queue_held(tmp_path) is held


def _successful_pgrep_runner() -> Mock:
    """Build a runner whose pgrep finds the group."""
    return Mock(return_value=_completed(0, ""))


def _assert_pgrep_call(runner: Mock, pattern: str, timeout: float = 5.0) -> None:
    """Assert one pgrep invocation with the captured pattern and options."""
    runner.assert_called_once_with(
        ["pgrep", "-f", pattern],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _captured_group_pattern(runner: Mock, bots_dir: Path) -> str:
    """Return the pattern from one successful group check."""
    assert group_running(runner, bots_dir) is True
    pattern = runner.call_args.args[0][2]
    _assert_pgrep_call(runner, pattern)
    return pattern


@pytest.mark.parametrize(("returncode", "expected"), [(0, True), (1, False), (2, None), (-1, None)])
def test_group_running_maps_pgrep_exit_codes(tmp_path: Path, returncode: int, expected: bool | None) -> None:
    """Only pgrep codes zero and one have a definite running-group answer."""
    runner = Mock(return_value=_completed(returncode, ""))
    assert group_running(runner, tmp_path) is expected
    _assert_pgrep_call(runner, runner.call_args.args[0][2])


def test_group_running_converts_timeout_to_unknown(tmp_path: Path) -> None:
    """A pgrep timeout is unknown rather than a definite false value."""
    runner = Mock(side_effect=subprocess.TimeoutExpired(cmd=["pgrep"], timeout=2.0))
    assert group_running(runner, tmp_path, timeout=2.0) is None
    _assert_pgrep_call(runner, runner.call_args.args[0][2], timeout=2.0)


@pytest.mark.parametrize("prefix", ["bash", "/bin/bash", "/usr/bin/bash"])
@pytest.mark.parametrize("arguments", ["", " --group 50a"])
def test_group_running_pattern_accepts_exact_script_commands(tmp_path: Path, prefix: str, arguments: str) -> None:
    """Each bash prefix accepts the configured script with optional arguments."""
    workflow = tmp_path / "workflow"
    workflow.mkdir()
    pattern = _captured_group_pattern(_successful_pgrep_runner(), tmp_path)
    command = f"{prefix} {workflow / 'run-group.sh'}{arguments}"
    assert bool(re.search(pattern, command)) is True


def test_group_running_pattern_accepts_both_workflow_paths(tmp_path: Path) -> None:
    """A real workflow symlink accepts both its alias and resolved directory path."""
    bots_dir = tmp_path / "bots"
    workflow = bots_dir / "workflow"
    resolved = tmp_path / "resolved workflow"
    resolved.mkdir()
    bots_dir.mkdir()
    workflow.symlink_to(resolved, target_is_directory=True)
    pattern = _captured_group_pattern(_successful_pgrep_runner(), bots_dir)

    for script in (workflow / "run-group.sh", resolved / "run-group.sh"):
        assert bool(re.search(pattern, f"bash {script}")) is True


@pytest.mark.parametrize("case", ["subfolder", "copy", "old-name", "backup", "relative", "argument", "other-shell"])
def test_group_running_pattern_rejects_other_commands(tmp_path: Path, case: str) -> None:
    """Only the exact configured script immediately after bash can match."""
    workflow = tmp_path / "workflow"
    workflow.mkdir()
    script = workflow / "run-group.sh"
    pattern = _captured_group_pattern(_successful_pgrep_runner(), tmp_path)
    commands = {
        "subfolder": f"bash {tmp_path}/workflow/optimize/run-group.sh",
        "copy": f"bash {tmp_path / 'copy' / 'run-group.sh'}",
        "old-name": f"bash {workflow / 'run-group-old.sh'}",
        "backup": f"bash {script}.bak",
        "relative": "bash workflow/run-group.sh",
        "argument": f"bash /bin/echo {script}",
        "other-shell": f"/bin/sh {script}",
    }
    assert bool(re.search(pattern, commands[case])) is False


def test_group_running_pattern_escapes_posix_metacharacters(tmp_path: Path) -> None:
    """Path metacharacters are literals while spaces remain readable in the pattern."""
    bots_dir = tmp_path / "bots dir.with+chars(1)"
    workflow = bots_dir / "workflow"
    workflow.mkdir(parents=True)
    pattern = _captured_group_pattern(_successful_pgrep_runner(), bots_dir)
    command = f"/bin/bash {workflow / 'run-group.sh'} --group 50a"
    assert bool(re.search(pattern, command)) is True
    assert bool(re.search(pattern, command.replace("dir.with", "dirXwith"))) is False


def test_group_running_missing_workflow_returns_false(tmp_path: Path) -> None:
    """A missing workflow folder still produces one pgrep call and a false result."""
    runner = Mock(return_value=_completed(1, ""))
    assert group_running(runner, tmp_path) is False
    _assert_pgrep_call(runner, runner.call_args.args[0][2])


def _settings(tmp_path: Path) -> Settings:
    """Create isolated settings with explicit bots and models for status routes."""
    return Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", bots=_BOTS, models=_status_models())


def _write_status_order(settings: Settings, progress: str | None = None) -> None:
    """Create one real queue order for status route tests."""
    queue = settings.bots_dir / "bot-planner" / "queue"
    plans = queue.parent / "plans"
    queue.mkdir(parents=True)
    plans.mkdir()
    order_id = "20261231-040000"
    (queue / f"{order_id}.json").write_text(json.dumps({"plan": "plan-x.md", "groups": ["35b"]}), encoding="utf-8")
    (queue / f"{order_id}.status").write_text("running: worker\n", encoding="utf-8")
    if progress is not None:
        (queue / f"{order_id}.progress").write_text(progress, encoding="utf-8")
    (plans / "plan-x.md").write_text("## Group 35b — Coder\n**Goal:** write code\n", encoding="utf-8")


def _write_status_history(settings: Settings, durations: tuple[int, ...]) -> list[str]:
    """Write historical done actions and return their queue identifiers."""
    queue = settings.bots_dir / "bot-planner" / "queue"
    order_ids = [f"20261230-{index:06d}" for index in range(len(durations))]
    for order_id, duration in zip(order_ids, durations, strict=True):
        (queue / f"{order_id}.progress").write_text(
            json.dumps({"groups": [{"state": "done", "started": 3000 - duration, "ended": 3000}]}),
            encoding="utf-8",
        )
    return order_ids


def _five_statuses() -> list[BotStatus]:
    """Return five deterministic registry statuses for response assertions."""
    return [
        BotStatus(name="bot-planner", state="running", tasks=2),
        BotStatus(name="bot-coder", state="running", tasks=1),
        BotStatus(name="bot-reviewer", state="stopped", tasks=None),
        BotStatus(name="bot-admin", state="unresponsive", tasks=None),
        BotStatus(name="bot-assistant", state="running", tasks=0),
    ]


_REQUEST_TIME = 1704067200


def _expected_status() -> dict[str, object]:
    """Return the exact public payload expected from the deterministic doubles."""
    return {
        "request_time": _REQUEST_TIME,
        "mode": "first",
        "services": {"first.service": "active", "second.service": "inactive"},
        "models": [
            {"id": "first", "label": "first", "state": "active", "program": None, "loaded": None},
            {"id": "second", "label": "second", "state": "inactive", "program": None, "loaded": None},
        ],
        "bots": [
            {"name": bot.name, "state": bot.state, "tasks": bot.tasks, "label": bot.name} for bot in _five_statuses()
        ],
        "queue_held": True,
        "group_running": True,
        "plan_progress": {"order": None, "waiting": []},
        "approvals": True,
        "photos": False,
    }


def _route_client(
    settings: Settings,
    registry: Mock,
    runner: Mock,
    clock: Callable[[], float] | None = None,
    opener: Callable[..., object] | None = None,
) -> TestClient:
    """Build a test client with only the status router and injected doubles."""
    request_clock = clock if clock is not None else lambda: _REQUEST_TIME
    request_opener = opener if opener is not None else Mock(side_effect=OSError("offline"))
    app = FastAPI()
    app.include_router(create_router(settings, registry, runner, clock=request_clock, opener=request_opener))
    return TestClient(app)


def test_status_route_passes_configured_bots_dir_to_group_check(tmp_path: Path) -> None:
    """The status route scopes the group check to the configured bots directory."""
    settings = replace(_settings(tmp_path), models=())
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    with patch("roost.status.group_running", return_value=False) as group_running:
        with _route_client(settings, registry, runner) as client:
            response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json()["group_running"] is False
    group_running.assert_called_once_with(runner, settings.bots_dir)


@pytest.mark.parametrize("photos", [False, True])
def test_status_route_returns_the_photos_setting(tmp_path: Path, photos: bool) -> None:
    """The status response exposes both configured photo capabilities."""
    settings = replace(_settings(tmp_path), photos=photos)
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(1, ""))
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json()["photos"] is photos


def test_status_route_with_no_models_returns_empty_collections(tmp_path: Path) -> None:
    """An explicitly empty model list still returns a complete status response."""
    settings = replace(_settings(tmp_path), models=())
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(1, ""))
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json() == {
        "request_time": _REQUEST_TIME,
        "mode": "mixed",
        "services": {},
        "models": [],
        "bots": [],
        "queue_held": False,
        "group_running": False,
        "plan_progress": {"order": None, "waiting": []},
        "approvals": True,
        "photos": False,
    }
    assert runner.call_count == 1


def test_status_route_with_approvals_disabled_skips_queue_checks(tmp_path: Path) -> None:
    """Disabled approvals hide queue state without invoking pgrep or reading progress."""
    settings = replace(_settings(tmp_path), models=(), approvals=False)
    _write_status_order(settings)
    (settings.bots_dir / "planner-dispatch.hold").touch()
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    clock = Mock(return_value=_REQUEST_TIME)
    with patch("roost.plan_progress.PlanProgressReader.read", return_value={"order": None, "waiting": []}) as read:
        with _route_client(settings, registry, runner, clock=clock) as client:
            response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json() == {
        "request_time": _REQUEST_TIME,
        "mode": "mixed",
        "services": {},
        "models": [],
        "bots": [],
        "queue_held": False,
        "group_running": None,
        "plan_progress": None,
        "approvals": False,
        "photos": False,
    }
    read.assert_not_called()
    runner.assert_not_called()
    clock.assert_called_once_with()


def test_status_route_reads_request_clock_once(tmp_path: Path) -> None:
    """One request uses one PC clock value for its response and running progress."""
    settings = replace(_settings(tmp_path), models=())
    progress = json.dumps(
        {
            "plan": "plan-x.md",
            "updated": 1704070000,
            "groups": [
                {"id": "35b", "state": "running", "step": "review", "round": 2, "started": 1704067200, "ended": None}
            ],
        }
    )
    _write_status_order(settings, progress=progress)
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(0, ""))
    clock = Mock(return_value=1704070800.9)
    with _route_client(settings, registry, runner, clock=clock) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json()["request_time"] == 1704070800
    assert response.json()["plan_progress"]["order"]["groups"][0]["duration_seconds"] == 3600
    clock.assert_called_once_with()


@pytest.mark.parametrize(
    ("returncode", "expected_running", "expected_order_state", "progress"),
    [
        (0, True, "running", None),
        (1, False, "stopped", None),
        (0, True, "running", "{"),
    ],
)
def test_status_route_reads_plan_progress_with_one_pgrep(
    tmp_path: Path, returncode: int, expected_running: bool, expected_order_state: str, progress: str | None
) -> None:
    """The route shares one pgrep result and tolerates an invalid progress file."""
    settings = replace(_settings(tmp_path), models=())
    _write_status_order(settings, progress=progress)
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(returncode, ""))
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json()["group_running"] is expected_running
    assert response.json()["plan_progress"] == {
        "order": {
            "id": "20261231-040000",
            "plan": "plan-x.md",
            "name": None,
            "started": 1798689600,
            "state": expected_order_state,
            "groups": [
                {
                    "id": "35b",
                    "title": "Coder",
                    "state": None,
                    **dict.fromkeys(("step", "round", "elapsed_seconds", "started", "ended", "duration_seconds")),
                }
            ],
        },
        "waiting": [],
    }
    assert runner.call_count == 1
    assert runner.call_args.args[0][0] == "pgrep"


def test_status_route_uses_configured_labels_without_commands(tmp_path: Path) -> None:
    """Configured model and bot labels are public while command vectors stay private."""
    model = replace(_model("custom", "custom.service", running=("bot-coder",)), label="Custom label")
    settings = replace(_settings(tmp_path), bots=(BotConfig("bot-coder", 8642, "Coder label"),), models=(model,))
    registry = Mock()
    registry.statuses.return_value = [
        BotStatus(name="bot-coder", state="running", tasks=1),
        BotStatus(name="other", state="stopped", tasks=None),
    ]
    runner = Mock(side_effect=[_completed(0, "active\n"), _completed(1, "")])
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "custom"
    assert payload["models"] == [
        {"id": "custom", "label": "Custom label", "state": "active", "program": None, "loaded": None}
    ]
    assert payload["bots"] == [
        {"name": "bot-coder", "state": "running", "tasks": 1, "label": "Coder label"},
        {"name": "other", "state": "stopped", "tasks": None, "label": "other"},
    ]


def test_status_route_exposes_model_states_without_extra_queries(tmp_path: Path) -> None:
    """Each model exposes its existing service state without another systemctl query."""
    models = (
        _model("active", "active.service"),
        _model("inactive", "inactive.service"),
        _model("unknown", "unknown.service"),
    )
    settings = replace(_settings(tmp_path), models=models)
    registry = Mock(statuses=Mock(return_value=[]))
    timeout = subprocess.TimeoutExpired(cmd=["systemctl"], timeout=5.0)
    runner = Mock(side_effect=[_completed(0, "active\n"), _completed(3, "inactive\n"), timeout, _completed(1, "")])
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json()["models"] == [
        {"id": "active", "label": "active", "state": "active", "program": None, "loaded": None},
        {"id": "inactive", "label": "inactive", "state": "inactive", "program": None, "loaded": None},
        {"id": "unknown", "label": "unknown", "state": "unknown", "program": None, "loaded": None},
    ]
    assert [item.args[0][0] for item in runner.call_args_list] == [
        "systemctl",
        "systemctl",
        "systemctl",
        "pgrep",
    ]


def test_status_route_returns_the_exact_public_shape(tmp_path: Path) -> None:
    """The status endpoint serializes all five bots and every status component."""
    settings = _settings(tmp_path)
    settings.bots_dir.mkdir()
    (settings.bots_dir / "planner-dispatch.hold").touch()
    registry = Mock()
    registry.statuses.return_value = _five_statuses()
    runner = _status_runner()
    with _route_client(settings, registry, runner) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    assert response.json() == _expected_status()
    registry.statuses.assert_called_once_with()


def test_status_route_turns_state_oserror_into_internal_error(tmp_path: Path) -> None:
    """A state I/O failure has a safe JSON error without exception details."""
    settings = _settings(tmp_path)
    registry = Mock()
    registry.statuses.side_effect = OSError("private state detail")
    with _route_client(settings, registry, Mock()) as client:
        response = client.get("/v1/status")
    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}


def _public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Encode a test private key's public key in the server's DER format."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


def _signed_status_headers(
    private_key: ec.EllipticCurvePrivateKey,
    device_id: str,
    path: str = "/v1/status",
    method: str = "GET",
    nonce: str = "status-nonce-0001",
) -> dict[str, str]:
    """Sign one empty-body request for the requested route."""
    timestamp = int(time.time())
    signed_text = canonical_request(method, path, timestamp, nonce, b"")
    signature = private_key.sign(signed_text, ec.ECDSA(hashes.SHA256()))
    return {
        DEVICE_HEADER: device_id,
        KEY_HEADER: "approval" if method == "POST" else "device",
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
    }


def _status_runner() -> Mock:
    """Return deterministic service and pgrep results for the application route."""
    return Mock(side_effect=[_completed(0, "active\n"), _completed(3, "inactive\n"), _completed(0, "")])


def test_signed_status_request_returns_the_exact_response(tmp_path: Path) -> None:
    """The composed application authenticates GET /v1/status and returns five bots."""
    settings = _settings(tmp_path)
    settings.bots_dir.mkdir()
    (settings.bots_dir / "planner-dispatch.hold").touch()
    device_private = ec.generate_private_key(ec.SECP256R1())
    approval_private = ec.generate_private_key(ec.SECP256R1())
    device_id = "status-phone"
    save_phone(
        settings.state_dir,
        Phone(device_id, _public_key(device_private), _public_key(approval_private), "Status phone"),
    )
    runner = _status_runner()
    with (
        patch("roost.bots.BotRegistry.statuses", return_value=_five_statuses()),
        patch("subprocess.run", new=runner),
        patch("roost.status.discover_models", return_value=()),
        patch("roost.status.time.time", return_value=_REQUEST_TIME),
    ):
        with TestClient(create_app(settings)) as client:
            response = client.get("/v1/status", headers=_signed_status_headers(device_private, device_id))
    assert response.status_code == 200
    assert response.json() == _expected_status()


def test_disabled_approvals_routes_are_404_after_signature(tmp_path: Path) -> None:
    """Disabling approvals removes both routes, not signature verification."""
    settings = replace(_settings(tmp_path), approvals=False)
    device_private = ec.generate_private_key(ec.SECP256R1())
    approval_private = ec.generate_private_key(ec.SECP256R1())
    device_id = "status-phone"
    save_phone(
        settings.state_dir,
        Phone(device_id, _public_key(device_private), _public_key(approval_private), "Status phone"),
    )
    with TestClient(create_app(settings)) as client:
        signed_response = client.get(
            "/v1/approvals",
            headers=_signed_status_headers(device_private, device_id, "/v1/approvals"),
        )
        decision_response = client.post(
            "/v1/approvals/20261228-120000",
            headers=_signed_status_headers(
                approval_private,
                device_id,
                "/v1/approvals/20261228-120000",
                method="POST",
                nonce="approvals-decision-nonce-0001",
            ),
        )
        unsigned_response = client.get("/v1/approvals")
    assert signed_response.status_code == 404
    assert decision_response.status_code == 404
    assert unsigned_response.status_code == 401
    assert unsigned_response.json() == {"detail": "unauthorized"}


def test_status_request_without_signature_is_unauthorized(tmp_path: Path) -> None:
    """The new route remains behind the existing global signature middleware."""
    runner = Mock()
    with (
        patch("roost.bots.BotRegistry.statuses") as statuses,
        patch("subprocess.run", new=runner),
        patch("roost.status.discover_models", return_value=()),
    ):
        with TestClient(create_app(_settings(tmp_path))) as client:
            response = client.get("/v1/status")
    assert response.status_code == 401
    assert response.json() == {"detail": "unauthorized"}
    statuses.assert_not_called()
    runner.assert_not_called()


def _write_history_order(settings: Settings, order_id: str, status: str = "done\n") -> None:
    """Create one finished queue order for history route tests."""
    queue = settings.bots_dir / "bot-planner" / "queue"
    plans = queue.parent / "plans"
    queue.mkdir(parents=True, exist_ok=True)
    plans.mkdir(exist_ok=True)
    (queue / f"{order_id}.json").write_text(json.dumps({"plan": "plan-x.md", "groups": ["35b"]}), encoding="utf-8")
    (queue / f"{order_id}.status").write_text(status, encoding="utf-8")
    (plans / "plan-x.md").write_text("## Group 35b — Coder\n**Goal:** write code\n", encoding="utf-8")


def test_history_route_paginates_with_before(tmp_path: Path) -> None:
    """The history route returns older orders without repeating the cursor order."""
    settings = replace(_settings(tmp_path), models=())
    for order_id in ("20261229-000000", "20261230-000000", "20261231-000000"):
        _write_history_order(settings, order_id)
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    with _route_client(settings, registry, runner) as client:
        first = client.get("/v1/status/history?limit=2")
        second = client.get("/v1/status/history?before=20261230-000000&limit=2")
    assert first.status_code == 200
    assert [order["id"] for order in first.json()["orders"]] == ["20261231-000000", "20261230-000000"]
    assert first.json()["next_before"] == "20261230-000000"
    assert first.json()["more"] is True
    assert second.status_code == 200
    assert [order["id"] for order in second.json()["orders"]] == ["20261229-000000"]
    assert second.json()["next_before"] == "20261229-000000"
    assert second.json()["more"] is False


def test_status_route_does_not_read_history(tmp_path: Path) -> None:
    """The existing status response keeps its separate current-plan read path."""
    settings = replace(_settings(tmp_path), models=())
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(1, ""))
    with patch("roost.plan_progress.PlanProgressReader.history") as history:
        with _route_client(settings, registry, runner) as client:
            response = client.get("/v1/status")
    assert response.status_code == 200
    history.assert_not_called()


def test_history_route_with_approvals_disabled_returns_empty_page(tmp_path: Path) -> None:
    """Disabled approvals do not read the queue and return an empty history page."""
    settings = replace(_settings(tmp_path), models=(), approvals=False)
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    with patch("roost.plan_progress.PlanProgressReader.history") as history:
        with _route_client(settings, registry, runner) as client:
            response = client.get("/v1/status/history")
    assert response.status_code == 200
    assert response.json() == {"orders": [], "next_before": None, "more": False}
    history.assert_not_called()


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "before=bad"])
def test_history_route_validates_query_parameters(tmp_path: Path, query: str) -> None:
    """Invalid cursors and page sizes are rejected by the HTTP boundary."""
    settings = replace(_settings(tmp_path), models=())
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    with _route_client(settings, registry, runner) as client:
        response = client.get(f"/v1/status/history?{query}")
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("error", "status_code", "detail"),
    [(ValueError("bad cursor"), 422, "invalid request"), (OSError("read failed"), 500, "internal error")],
)
def test_history_route_maps_reader_errors(tmp_path: Path, error: Exception, status_code: int, detail: str) -> None:
    """History reader failures use the same safe public error responses."""
    settings = replace(_settings(tmp_path), models=())
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock()
    with patch("roost.plan_progress.PlanProgressReader.history", side_effect=error):
        with _route_client(settings, registry, runner) as client:
            response = client.get("/v1/status/history")
    assert response.status_code == status_code
    assert response.json() == {"detail": detail}


def test_status_reuses_reader_and_reads_clock_once_per_request(tmp_path: Path) -> None:
    """Two requests share the median cache while each reads its own clock value."""
    settings = replace(_settings(tmp_path), models=())
    current_id = "20261231-040000"
    progress = json.dumps(
        {
            "plan": "plan-x.md",
            "updated": 1000,
            "groups": [{"id": "35b", "state": "running", "step": "review", "round": 2, "started": 900, "ended": None}],
        }
    )
    _write_status_order(settings, progress=progress)
    historical_ids = _write_status_history(settings, (60, 120, 180, 240, 300))
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(0, ""))
    clock = Mock(side_effect=[1000.0, 1001.0])
    read_file = Mock(wraps=_read_file)
    with patch("roost.plan_progress._read_file", new=read_file):
        with _route_client(settings, registry, runner, clock=clock) as client:
            first = client.get("/v1/status")
            first_reads = [item.args[0].name for item in read_file.call_args_list if item.args[0].suffix == ".progress"]
            read_file.reset_mock()
            second = client.get("/v1/status")
            second_reads = [
                item.args[0].name for item in read_file.call_args_list if item.args[0].suffix == ".progress"
            ]
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["request_time"] == 1000
    assert second.json()["request_time"] == 1001
    assert first.json()["plan_progress"]["order"]["groups"][0]["estimated_seconds"] == 180
    assert second.json()["plan_progress"]["order"]["groups"][0]["estimated_seconds"] == 180
    assert clock.call_count == 2
    historical_reads = [name for name in first_reads if name != f"{current_id}.progress"]
    assert sorted(historical_reads) == sorted(f"{order_id}.progress" for order_id in historical_ids)
    assert second_reads == [f"{current_id}.progress"]


def test_history_route_does_not_calculate_estimates(tmp_path: Path) -> None:
    """History keeps its legacy shape and never invokes the estimate scan."""
    settings = replace(_settings(tmp_path), models=())
    order_id = "20261231-000000"
    _write_history_order(settings, order_id)
    queue = settings.bots_dir / "bot-planner" / "queue"
    (queue / f"{order_id}.progress").write_text(
        json.dumps(
            {
                "plan": "plan-x.md",
                "updated": 2000,
                "groups": [{"id": "35b", "state": "done", "round": 0, "started": 100, "ended": 200}],
            }
        ),
        encoding="utf-8",
    )
    registry = Mock(statuses=Mock(return_value=[]))
    with patch("roost.plan_progress.PlanProgressReader._read_estimated_seconds") as estimate:
        with _route_client(settings, registry, Mock()) as client:
            response = client.get("/v1/status/history")
    assert response.status_code == 200
    order = response.json()["orders"][0]
    assert "expected_end" not in order
    assert ["estimated_seconds" in group for group in order["groups"]] == [False]
    estimate.assert_not_called()


def test_status_with_insufficient_estimates_keeps_legacy_shape(tmp_path: Path) -> None:
    """Four historical actions do not add optional fields to the status response."""
    settings = replace(_settings(tmp_path), models=())
    progress = json.dumps(
        {
            "plan": "plan-x.md",
            "updated": 1000,
            "groups": [{"id": "35b", "state": "running", "step": "review", "round": 2, "started": 900, "ended": None}],
        }
    )
    _write_status_order(settings, progress=progress)
    _write_status_history(settings, (60, 120, 180, 240))
    registry = Mock(statuses=Mock(return_value=[]))
    runner = Mock(return_value=_completed(0, ""))
    with _route_client(settings, registry, runner, clock=lambda: 1000.0) as client:
        response = client.get("/v1/status")
    assert response.status_code == 200
    order = response.json()["plan_progress"]["order"]
    assert "expected_end" not in order
    assert "estimated_seconds" not in order["groups"][0]


_DETECTED_URL = "http://127.0.0.1:8090"
_INACTIVE_RESULT = _completed(1, "")


def _detected(model_id=None, program="Basalt", name="model", url=_DETECTED_URL, loaded=True):
    """Build one detected model for status response tests."""
    return DetectedModel(model_id or f"{program.lower()}/{name}", program, name, url, loaded, 4096)


def _mode_settings(tmp_path: Path, models: tuple[ModelConfig, ...] = ()) -> Settings:
    """Create status settings with bots and no dispatcher work."""
    return replace(_settings(tmp_path), models=models, bots=(_BOTS[1], _BOTS[4]), approvals=False)


def _entry(model_id: str, label: str, state: str, program: str | None, loaded: bool | None) -> dict[str, object]:
    """Build one exact public model entry for response assertions."""
    return {"id": model_id, "label": label, "state": state, "program": program, "loaded": loaded}


def _configured(model_id: str, model: str | None = None) -> ModelConfig:
    """Build a configured model with an optional detected-model link."""
    return replace(_model(model_id, f"{model_id}.service"), model=model)


def _write_mode_config(settings, default="model", base_url="http://localhost:8090/v1/", bot="bot-coder"):
    """Write one bot configuration, or an empty section when default is None."""
    path = settings.bots_dir / bot / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "model:\n" if default is None else f"model:\n  default: {default}\n  base_url: {base_url}\n"
    path.write_text(text, encoding="utf-8")


def _get_detected_status(settings: Settings, discover: Mock, registry=None, runner=None) -> Response:
    """Request status with an injected discovery double and network-safe defaults."""
    registry = registry if registry is not None else Mock(statuses=Mock(return_value=[]))
    runner = runner if runner is not None else Mock(return_value=_INACTIVE_RESULT)
    with patch("roost.status.discover_models", new=discover), _route_client(settings, registry, runner) as client:
        return client.get("/v1/status")


def test_status_route_appends_detected_models_with_safe_fields(tmp_path: Path) -> None:
    """Detected entries expose only public fields and map loaded state to state."""
    settings = _mode_settings(tmp_path)
    detected = (
        _detected(model_id="basalt/live", name="live", loaded=True),
        _detected(model_id="llama-server/path.gguf", program="llama-server", name="/models/path.gguf", loaded=False),
        _detected(model_id="ollama/unknown", program="Ollama", name="unknown", loaded=None),
    )
    discover = Mock(return_value=detected)
    response = _get_detected_status(settings, discover)
    assert response.status_code == 200
    assert response.json()["models"] == [
        _entry("basalt/live", "live", "active", "Basalt", True),
        _entry("llama-server/path.gguf", "path.gguf", "inactive", "llama-server", False),
        _entry("ollama/unknown", "unknown", "unknown", "Ollama", None),
    ]
    assert discover.call_args.args[:2] == (settings.model_url, settings.port)


@pytest.mark.parametrize(("program", "prefix"), [("Basalt", "basalt"), ("llama-server", "llama-server")])
def test_status_route_matches_configured_models_and_keeps_ollama(tmp_path: Path, program: str, prefix: str) -> None:
    """Every matching configured entry shares one detected model while Ollama remains separate."""
    settings = _mode_settings(
        tmp_path,
        models=(_configured("first", "shared"), _configured("second", "shared"), _configured("third", "missing")),
    )
    detected = (
        _detected(model_id=f"{prefix}/shared", program=program, name="shared", loaded=False),
        _detected(model_id="ollama/shared", program="Ollama", name="shared", loaded=None),
    )
    response = _get_detected_status(settings, Mock(return_value=detected))
    assert response.status_code == 200
    assert response.json()["models"] == [
        _entry("first", "first", "inactive", program, False),
        _entry("second", "second", "inactive", program, False),
        _entry("third", "third", "inactive", None, None),
        _entry("ollama/shared", "shared", "unknown", "Ollama", None),
    ]


@pytest.mark.parametrize("second_default", ["shared", "other", None])
@pytest.mark.parametrize(("program", "configured_name"), [("Basalt", None), ("Ollama", "shared")])
def test_status_route_uses_unlinked_detected_mode(tmp_path: Path, program, configured_name, second_default) -> None:
    """Every readable bot must confirm an unlinked Basalt or Ollama model."""
    settings = _mode_settings(tmp_path, models=(_configured("configured", configured_name),))
    _write_mode_config(settings, default="shared")
    _write_mode_config(settings, bot="bot-assistant", default=second_default)
    detected = _detected(program=program, name="shared", loaded=False)
    response = _get_detected_status(settings, Mock(return_value=(detected,)))
    assert response.status_code == 200
    assert response.json()["mode"] == (detected.id if second_default == "shared" else "mixed")


@pytest.mark.parametrize("program", ["Basalt", "llama-server"])
@pytest.mark.parametrize("case", ["linked", "name", "address", "no-readable", "error", "key-error"])
def test_status_route_keeps_current_mode_when_detected_model_is_not_used(tmp_path: Path, case: str, program: str):
    """Links, mismatches, missing configs and discovery errors preserve legacy mode."""
    settings = _mode_settings(tmp_path, models=(_configured("configured", "model" if case == "linked" else None),))
    if case in ("linked", "name", "address"):
        _write_mode_config(settings)
    detected = _detected(
        program=program,
        name="other" if case == "name" else "model",
        url="http://127.0.0.1:8091" if case == "address" else _DETECTED_URL,
    )
    error = KeyError("offline") if case == "key-error" else OSError("offline")
    discover = Mock(side_effect=error) if case in ("error", "key-error") else Mock(return_value=(detected,))
    runner = Mock(return_value=_completed(0, "active\n"))
    with patch("roost.status.used_detected_model", wraps=used_detected_model) as used:
        response = _get_detected_status(settings, discover, runner=runner)
    assert response.status_code == 200
    assert response.json()["mode"] == "configured"
    if case == "linked":
        used.assert_not_called()


def test_status_route_runs_discovery_and_registry_in_parallel_and_rescans(tmp_path: Path) -> None:
    """Two requests overlap both workers and perform two fresh scans."""
    settings = _mode_settings(tmp_path)
    discovery_started = threading.Event()
    registry_started = threading.Event()

    def discover_call(*_args: object) -> tuple[DetectedModel, ...]:
        """Wait for the registry worker to prove concurrent startup."""
        discovery_started.set()
        assert registry_started.wait(timeout=2) is True
        return ()

    def statuses_call() -> list[BotStatus]:
        """Wait for the discovery worker to prove concurrent startup."""
        registry_started.set()
        assert discovery_started.wait(timeout=2) is True
        return []

    discover, registry = Mock(side_effect=discover_call), Mock(statuses=Mock(side_effect=statuses_call))
    for _ in range(2):
        response = _get_detected_status(settings, discover, registry=registry)
        assert response.status_code == 200
    assert (discover.call_count, registry.statuses.call_count) == (2, 2)
