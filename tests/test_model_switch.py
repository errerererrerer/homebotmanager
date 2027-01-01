"""Tests for detected-model switching plans and server-side model operations."""

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from test_model_speed import FakeResponse
from roost.bots import BotStatus
from roost.bot_settings import BotSettingsSaveError
from roost.config import BotConfig, ModelConfig, Settings
from roost.jobs import JobFailure
from roost.model_discovery import DetectedModel
from roost.model_switch import ModelSwitchService, SwitchPlan

_URL = "http://127.0.0.1:8090"
_CHOICES = b'{"choices": [{}]}'
_NO_CHOICES = b'{"choices": []}'
_EMPTY_BODY = b"{}"
_BOT = BotConfig(name="bot", port=8642, label="bot")
_SAVED_CONFIG = b'model:\n  default: "new"\n  base_url: "http://127.0.0.1:8090/v1"\n  context_length: 65536\n'


def _model(name="new", program="Basalt", loaded=False, context=65536, url=_URL):
    return DetectedModel(f"{program.lower()}/{name}", program, name, url, loaded, context)


def _settings(tmp_path: Path, models: tuple[ModelConfig, ...] = ()) -> Settings:
    base = Settings("127.0.0.1", 8651, tmp_path / "bots", tmp_path / "state")
    return replace(base, bots=(_BOT,), models=models, approvals=False, model_url=_URL)


def _service(settings: Settings, **dependencies: object) -> ModelSwitchService:
    registry = dependencies.pop("registry", None) or Mock(statuses=Mock(return_value=[BotStatus("bot", "running", 0)]))
    runner = dependencies.pop("runner", None) or Mock()
    return ModelSwitchService(settings, registry, runner, **dependencies)


def test_resolve_exact_detected_id_uses_a_fresh_scan(tmp_path: Path) -> None:
    """An exact detected identifier wins over configured script identifiers."""
    settings = _ready(tmp_path)
    old, target = _model("old", loaded=True, url="http://127.0.0.1:8091"), _model()
    expected = SwitchPlan(command=None, target=target, previous=old)
    opener = Mock()
    with patch("roost.model_switch.discover_models", return_value=(old, target)) as discover:
        service = _service(settings, opener=opener)
        assert service.resolve(target.id, ()) == expected
        assert service.resolve(target.id, ()) == expected
        with pytest.raises(ValueError, match="^invalid mode$"):
            service.resolve("missing", ())
    assert discover.call_count == 3
    discover.assert_called_with(_URL, 8651, opener)


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize(("program", "match"), [("Basalt", True), ("llama-server", True), ("Basalt", False)])
def test_resolve_config_rules(tmp_path: Path, program: str, match: bool, active: bool) -> None:
    """Configured services use a detected model only when active and matching."""
    config = ModelConfig("script", "Script", "script.service", ("/bin/script", "--flag"), model="shared")
    detected = _model("shared" if match else "other", program, True)
    runner = Mock(return_value=subprocess.CompletedProcess([], 0 if active else 3, stdout="active\n" if active else ""))
    with patch("roost.model_switch.discover_models", return_value=(detected,)):
        plan = _service(_settings(tmp_path), runner=runner).resolve("script", (config,))
    expected = (None, detected) if match and active else (config.command, None)
    assert (plan.command, plan.target) == expected


def _posts(opener: Mock) -> list[tuple[str, str, object, float]]:
    result = []
    for entry in opener.call_args_list:
        request = entry.args[0]
        result.append((request.full_url, request.method, json.loads(request.data), entry.kwargs["timeout"]))
    return result


def _write_config(settings: Settings) -> Path:
    path = settings.bots_dir / "bot" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"model:\n  default: old\n  base_url: http://127.0.0.1:8091/v1\n  context_length: 1000\n")
    return path


@pytest.mark.parametrize("fails", [False, True, "runtime"])
@pytest.mark.parametrize("program", ["Ollama", "Basalt", "llama-server"])
def test_script_run_only_unloads_used_ollama(tmp_path: Path, program: str, fails: bool | str) -> None:
    """A script plan ignores best-effort unload failures and touches only Ollama."""
    previous, response = _model("old", program, True), FakeResponse(_EMPTY_BODY)
    if fails == "runtime":
        opener = Mock(side_effect=RuntimeError("private transport detail"))
    else:
        opener = Mock(side_effect=OSError("private transport detail")) if fails else Mock(return_value=response)
    plan = SwitchPlan(("/bin/script",), None, previous)
    with patch("roost.model_switch.discover_models", return_value=(_model("old", "Ollama", False),)):
        assert _service(_settings(tmp_path), opener=opener).run(plan) is None
    expected = [_ollama_request("old", False)] if program == "Ollama" else []
    assert _posts(opener) == expected
    assert response.closed is (program == "Ollama" and not fails)


@pytest.mark.parametrize("used", [False, True])
def test_loaded_target_is_tested_and_saved_without_unload(tmp_path: Path, used: bool) -> None:
    """An already loaded target is tested and saved without unloading it."""
    settings = _ready(tmp_path)
    target = _model("new", "Basalt", True, 65536)
    previous = target if used else None
    _assert_loaded_save(settings, SwitchPlan(None, target, previous), target)


def _assert_loaded_save(settings: Settings, plan: SwitchPlan, target: DetectedModel) -> None:
    """Check the exact chat and saved bytes for an already loaded target."""
    path = settings.bots_dir / "bot" / "config.yaml"
    response = FakeResponse(_CHOICES)
    opener = Mock(return_value=response)
    _run(settings, plan, [(target,)], opener)
    assert _posts(opener) == [_chat()]
    assert response.closed is True
    assert path.read_bytes() == _SAVED_CONFIG


def _ready(tmp_path: Path) -> Settings:
    settings = _settings(tmp_path)
    _write_config(settings)
    return settings


def _load(name: str = "new") -> tuple[str, str, object, float]:
    return (_URL + "/v1/load", "POST", {"model": name}, 600.0)


def _unload(name: str = "new") -> tuple[str, str, object, float]:
    return (_URL + "/v1/unload", "POST", {"model": name}, 60.0)


def _ollama_request(name: str, loading: bool) -> tuple[str, str, object, float]:
    payload = {"model": name, **({"stream": False} if loading else {"keep_alive": 0})}
    return (_URL + "/api/generate", "POST", payload, 600.0 if loading else 60.0)


def _chat(name: str = "new") -> tuple[str, str, object, float]:
    payload = {"model": name, "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 400}
    return _URL + "/v1/chat/completions", "POST", payload, 120.0


def _run(settings: Settings, plan: SwitchPlan, scans: list[tuple], opener: Mock, **deps: object) -> None:
    with patch("roost.model_switch.discover_models", side_effect=scans):
        _service(settings, opener=opener, **deps).run(plan)


def _failure(settings: Settings, plan: SwitchPlan, detail: str, reason: str | None, scans=(), **deps: object):
    opener = deps.pop("opener", None) or Mock()
    with patch("roost.model_switch.discover_models", side_effect=scans), pytest.raises(JobFailure) as caught:
        _service(settings, opener=opener, **deps).run(plan)
    assert (caught.value.detail, caught.value.reason) == (detail, reason)
    assert str(caught.value) == detail
    return opener


@pytest.mark.parametrize("program", ["Basalt", "Ollama"])
def test_unload_and_load_use_program_specific_requests(tmp_path: Path, program: str) -> None:
    """Only the previous and target models receive their program's POSTs."""
    settings = _ready(tmp_path)
    previous, target, other = _model("old", program, True), _model("new", program), _model("other", program, True)
    unloaded, loaded = _model("old", program, False), _model("new", program, True)
    scans = [(unloaded, target, other)] + [(unloaded, loaded, other)] * 2
    responses = [FakeResponse(_EMPTY_BODY), FakeResponse(_EMPTY_BODY), FakeResponse(_CHOICES)]
    opener = Mock(side_effect=responses)
    _run(settings, SwitchPlan(None, target, previous), scans, opener=opener)
    if program == "Basalt":
        first, second = _unload("old"), _load()
    else:
        first, second = _ollama_request("old", False), _ollama_request("new", True)
    assert _posts(opener) == [first, second, _chat()]
    assert [response.closed for response in responses] == [True, True, True]


@pytest.mark.parametrize("final", [False, True])
def test_unknown_loaded_state_is_resolved_before_loading(tmp_path: Path, final: bool) -> None:
    """Unknown state is rescanned and only a confirmed false state loads."""
    settings = _ready(tmp_path)
    target, known, loaded = _model(loaded=None), _model(loaded=final), _model(loaded=True)
    scans = [(target,), (known,)] + [(loaded,)] * (2 if final is False else 1)
    responses = [FakeResponse(_EMPTY_BODY), FakeResponse(_CHOICES)] if final is False else [FakeResponse(_CHOICES)]
    opener, sleep = Mock(side_effect=responses), Mock()
    _run(settings, SwitchPlan(None, target, None), scans, opener, clock=Mock(return_value=0.0), sleep=sleep)
    expected = [_load(), _chat()] if final is False else [_chat()]
    assert _posts(opener) == expected
    sleep.assert_called_once_with(1.0)


def test_fresh_unloaded_target_is_loaded_before_test(tmp_path: Path) -> None:
    """A fresh false loaded state triggers load/wait instead of a chat and save."""
    settings = _ready(tmp_path)
    path = settings.bots_dir / "bot" / "config.yaml"
    original = path.read_bytes()
    target, unloaded = _model(loaded=True), _model(loaded=False)
    opener = Mock(side_effect=[FakeResponse(_CHOICES), OSError("recovery secret")])
    clock = Mock(side_effect=[0.0, 600.0])
    plan, scans = SwitchPlan(None, target, None), [(unloaded,), (unloaded,)]
    deps = {"opener": opener, "clock": clock, "sleep": Mock()}
    opener = _failure(settings, plan, "load failed", "previous model not restored", scans, **deps)
    assert _posts(opener) == [_load(), _unload()]
    assert path.read_bytes() == original


@pytest.mark.parametrize("case", ["loaded", "timeout"])
def test_fresh_unknown_target_uses_load_timeout(tmp_path: Path, case: str) -> None:
    """A fresh unknown state waits for loading until the 600-second limit."""
    settings = _ready(tmp_path)
    target, unknown, loaded = _model(loaded=True), _model(loaded=None), _model(loaded=True)
    opener = Mock(return_value=FakeResponse(_CHOICES)) if case == "loaded" else Mock()
    clock = Mock(side_effect=[0.0, 61.0, 600.0] if case == "timeout" else [0.0, 61.0])
    sleep = Mock()
    scans = [(unknown,), (unknown,), (loaded if case == "loaded" else unknown,)]
    plan = SwitchPlan(None, target, None)
    deps = {"opener": opener, "clock": clock, "sleep": sleep}
    if case == "timeout":
        _failure(settings, plan, "load failed", None, scans, **deps)
        assert opener.call_count == 0
        assert clock.call_count == 3
    else:
        _run(settings, plan, scans, opener, clock=clock, sleep=sleep)
        assert _posts(opener) == [_chat()]
    sleep.assert_called_once_with(1.0)


@pytest.mark.parametrize("status", [BotStatus("bot", "running", 1), BotStatus("bot", "unresponsive", None)])
def test_busy_bot_is_rejected_before_settings(tmp_path: Path, status: BotStatus) -> None:
    """Busy and unresponsive bots produce the safe pre-movement failure."""
    registry = Mock(statuses=Mock(return_value=[status]))
    opener = _failure(_settings(tmp_path), SwitchPlan(None, _model(), None), "bots busy", None, registry=registry)
    assert opener.call_count == 0


def test_running_group_is_rejected(tmp_path: Path) -> None:
    """An enabled approvals queue blocks the switch before any model request."""
    settings = replace(_settings(tmp_path), approvals=True)
    runner = Mock()
    with patch("roost.model_switch.group_running", return_value=True) as group_running:
        opener = _failure(settings, SwitchPlan(None, _model(), None), "order running", None, runner=runner)
    group_running.assert_called_once_with(runner, settings.bots_dir)
    assert opener.call_count == 0


def test_initial_context_and_settings_errors_have_no_reason(tmp_path: Path) -> None:
    """Small known context and unsupported files fail before model movement."""
    settings = _ready(tmp_path)
    _failure(settings, SwitchPlan(None, _model(context=63999), None), "context too small", None)
    plan = SwitchPlan(None, _model(loaded=True), None)
    _failure(_settings(tmp_path / "missing"), plan, "bot settings not supported", None)


def test_empty_choices_and_save_failure_keep_null_reason_when_loaded(tmp_path: Path) -> None:
    """A loaded target has no recovery reason for test or settings failures."""
    settings = _settings(tmp_path)
    path = _write_config(settings)
    original, target = path.read_bytes(), _model(loaded=True)
    plan = SwitchPlan(None, target, None)
    opener = Mock(return_value=FakeResponse(_NO_CHOICES))
    _failure(settings, plan, "test failed", None, [(target,)], opener=opener)
    opener = Mock(return_value=FakeResponse(_CHOICES))
    with patch("roost.model_switch.save_bot_settings", side_effect=BotSettingsSaveError()):
        _failure(settings, plan, "bot settings not saved", None, [(target,)], opener=opener)
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="^invalid mode$"):
        _service(settings, opener=opener).run(SwitchPlan(None, None, None))
    assert opener.call_count == 1


def test_failed_second_bot_save_rolls_back_both_files(tmp_path: Path) -> None:
    """A real second-bot save failure restores both original configuration files."""
    bots = (_BOT, BotConfig(name="bot-two", port=8643, label="bot-two"))
    settings = replace(_settings(tmp_path), bots=bots)
    first = _write_config(settings)
    second = settings.bots_dir / "bot-two" / "config.yaml"
    second.parent.mkdir(parents=True)
    second.write_bytes(b"model:\n  default: other\n  base_url: http://127.0.0.1:8092/v1\n  context_length: 1000\n")
    originals = [first.read_bytes(), second.read_bytes()]
    target = _model(loaded=True)
    opener = Mock(return_value=FakeResponse(_CHOICES))
    real_replace = os.replace
    plan = SwitchPlan(None, target, None)
    with patch("roost.bot_settings.os.replace") as mocked:

        def fail_second(source: str | Path, destination: str | Path) -> None:
            """Fail only the second requested update, allowing the first rollback."""
            if mocked.call_count == 2:
                raise OSError("injected second save failure")
            real_replace(source, destination)

        mocked.side_effect = fail_second
        _failure(settings, plan, "bot settings not saved", None, [(target,)], opener=opener)
    assert [first.read_bytes(), second.read_bytes()] == originals
    assert mocked.call_count == 3
    assert _posts(opener) == [_chat()]


@pytest.mark.parametrize("restore_fails", [False, True])
def test_failed_unload_attempts_previous_recovery(tmp_path: Path, restore_fails: bool) -> None:
    """A failed unload still attempts previous-model recovery and reports its result."""
    settings = _ready(tmp_path)
    previous, target = _model("old", "Basalt", True), _model("new", "Basalt", True)
    reason = "previous model not restored" if restore_fails else "previous model restored"
    second = OSError("restore secret") if restore_fails else FakeResponse(_EMPTY_BODY)
    opener = Mock(side_effect=[OSError("unload secret"), second])
    scans = [] if restore_fails else [(previous,)]
    plan = SwitchPlan(None, target, previous)
    opener = _failure(settings, plan, "unload failed", reason, scans, opener=opener)
    assert _posts(opener) == [_unload("old"), _load("old")]


@pytest.mark.parametrize("failure", ["test", "busy"])
def test_test_and_busy_after_load_recover_the_new_model(tmp_path: Path, failure: str) -> None:
    """A failed test or a busy bot after loading recovers the new model."""
    settings = _ready(tmp_path)
    target, loaded = _model(loaded=False), _model(loaded=True)
    scans = [(loaded,), (loaded,), (target,)]
    choices = _NO_CHOICES if failure == "test" else _CHOICES
    opener = Mock(side_effect=[FakeResponse(_EMPTY_BODY), FakeResponse(choices), FakeResponse(_EMPTY_BODY)])
    registry = Mock(statuses=Mock(side_effect=[[BotStatus("bot", "stopped", None)], [BotStatus("bot", "running", 1)]]))
    plan = SwitchPlan(None, target, None)
    detail = "test failed" if failure == "test" else "bots busy"
    opener = _failure(settings, plan, detail, "previous model restored", scans, opener=opener, registry=registry)
    assert _posts(opener) == [_load(), _chat(), _unload()]


@pytest.mark.parametrize("failure", ["context", "save"])
def test_post_load_context_and_save_failures_recover(tmp_path: Path, failure: str) -> None:
    """Unknown post-load context and failed settings saves recover the new model."""
    settings = _ready(tmp_path)
    target, loaded = _model(loaded=False), _model(loaded=True)
    fresh = _model("new", "Basalt", True, None if failure == "context" else 65536)
    scans = [(loaded,), (fresh,), (target,)]
    opener = Mock(side_effect=[FakeResponse(_EMPTY_BODY), FakeResponse(_CHOICES), FakeResponse(_EMPTY_BODY)])
    plan = SwitchPlan(None, target, None)
    detail = "context too small" if failure == "context" else "bot settings not saved"
    with patch("roost.model_switch.save_bot_settings", side_effect=BotSettingsSaveError()):
        _failure(settings, plan, detail, "previous model restored", scans, opener=opener)
    expected = [_load(), _unload()] if failure == "context" else [_load(), _chat(), _unload()]
    assert _posts(opener) == expected


def test_load_failure_and_wait_timeout_have_recovery_reasons(tmp_path: Path) -> None:
    """Failed loading and a 600-second wait report independent recovery outcomes."""
    settings = _ready(tmp_path)
    target = _model("new", "Basalt", False)
    plan = SwitchPlan(None, target, None)
    for error in (OSError, RuntimeError):
        opener = Mock(side_effect=[error("load secret"), error("recovery secret")])
        _failure(settings, plan, "load failed", "previous model not restored", [], opener=opener)
        assert _posts(opener) == [_load(), _unload()]
    opener = Mock(side_effect=[FakeResponse(_EMPTY_BODY), FakeResponse(_EMPTY_BODY)])
    clock = Mock(side_effect=[0.0, 600.0, 0.0])
    deps = {"clock": clock, "sleep": Mock()}
    _failure(settings, plan, "load failed", "previous model restored", [(target,), (target,)], opener=opener, **deps)
    target = _model(loaded=None)
    plan = SwitchPlan(None, target, None)
    opener = Mock()
    clock = Mock(side_effect=[0.0, 60.0])
    _failure(settings, plan, "load failed", None, [(target,)], opener=opener, clock=clock, sleep=Mock())
    assert opener.call_count == 0


def test_unload_timeout_for_basalt_previous(tmp_path: Path) -> None:
    """A Basalt unload wait fails safely and attempts previous-model recovery."""
    settings = _ready(tmp_path)
    previous, target = _model("old", "Basalt", True), _model("new", "Basalt", True)
    opener = Mock(side_effect=[FakeResponse(_EMPTY_BODY), FakeResponse(_EMPTY_BODY)])
    scans = [(previous,), (previous,)]
    clock = Mock(side_effect=[0.0, 60.0, 0.0])
    plan = SwitchPlan(None, target, previous)
    deps = {"opener": opener, "clock": clock, "sleep": Mock()}
    _failure(settings, plan, "unload failed", "previous model restored", scans, **deps)
    assert _posts(opener) == [_unload("old"), _load("old")]


def test_llama_server_previous_skips_unload_and_loads_target(tmp_path: Path) -> None:
    """A llama-server previous model is skipped without delaying target loading."""
    settings = _ready(tmp_path)
    previous = _model("old", "llama-server", True, url="http://127.0.0.1:8092")
    target, loaded = _model("new", "Ollama", False), _model("new", "Ollama", True)
    responses = [FakeResponse(_EMPTY_BODY), FakeResponse(_CHOICES)]
    opener = Mock(side_effect=responses)
    clock = Mock(side_effect=[0.0, 60.0])
    sleep = Mock()
    scans = [(previous, loaded), (loaded,)]
    plan = SwitchPlan(None, target, previous)

    _run(settings, plan, scans, opener, clock=clock, sleep=sleep)

    assert _posts(opener) == [_ollama_request("new", True), _chat()]
    assert (settings.bots_dir / "bot" / "config.yaml").read_bytes() == _SAVED_CONFIG
    assert [response.closed for response in responses] == [True, True]
    sleep.assert_not_called()


def test_llama_server_previous_load_failure_uses_normal_recovery(tmp_path: Path) -> None:
    """A target load failure recovers normally without touching llama-server."""
    settings = _ready(tmp_path)
    previous = _model("old", "llama-server", True, url="http://127.0.0.1:8092")
    target = _model("new", "Ollama", False)
    opener = Mock(side_effect=[OSError("load secret"), OSError("recovery secret")])
    clock = Mock(side_effect=[0.0, 60.0])
    plan = SwitchPlan(None, target, previous)
    deps = {"opener": opener, "clock": clock, "sleep": Mock()}

    _failure(settings, plan, "load failed", "previous model not restored", [(previous,)], **deps)

    assert _posts(opener) == [_ollama_request("new", True), _ollama_request("new", False)]
