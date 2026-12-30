"""Tests for the hardware and token usage endpoint."""

import time
from pathlib import Path
from unittest.mock import Mock, call, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from homebotmanager.app import create_app
from homebotmanager.config import BotConfig, Settings
from homebotmanager.tokens import TokenUsage
from homebotmanager.usage import UsageDependencies, collect_usage, create_router

_BOTS = ("bot-planner", "bot-coder", "bot-reviewer", "bot-admin", "bot-assistant")
_NOW = 1798286400.0
_NULL_ROW = (None, None, None)
_CPU = {"percent": 50, "cores": [50, 25], "watts": 1.0}
_MEMORY = {"used_mb": 12000, "total_mb": 16000}
_GPU = {
    "name": "Test GPU",
    "temperature_c": 72.0,
    "limit_watts": 450.0,
    "watts": 250.5,
    "memory_total_mb": 24564.0,
    "memory_used_mb": 1024.0,
    "percent": 95.0,
}


def _dependencies(
    tmp_path: Path,
    plug_file: Path | None = None,
    clock: Mock | None = None,
    bots: tuple[str, ...] = _BOTS,
    model_url: str = "",
) -> UsageDependencies:
    """Create isolated usage dependencies with deterministic clocks."""
    return UsageDependencies(
        tmp_path / "bots",
        tmp_path / "proc",
        tmp_path / "powercap",
        Mock(),
        clock if clock is not None else Mock(return_value=_NOW),
        Mock(),
        plug_file=plug_file,
        bots=bots,
        model_url=model_url,
    )


def _client(dependencies: UsageDependencies) -> TestClient:
    """Build a client with only the usage router."""
    app = FastAPI()
    app.include_router(create_router(dependencies))
    return TestClient(app)


def _rows(
    values: list[tuple[int | None, int | None, int | None]],
    bots: tuple[str, ...] = _BOTS,
) -> list[dict[str, object]]:
    """Build exact public token rows in the supplied order."""
    return [
        {"bot": bot, "input": value[0], "output": value[1], "cached": value[2]}
        for bot, value in zip(bots, values, strict=True)
    ]


def test_usage_route_returns_the_complete_response(tmp_path: Path) -> None:
    """The endpoint combines three token windows and all three hardware readers."""
    dependencies = _dependencies(tmp_path)
    sensor = tmp_path / "hwmon" / "hwmon0"
    sensor.mkdir(parents=True)
    (sensor / "name").write_text("coretemp", encoding="utf-8")
    (sensor / "temp1_label").write_text("Package id 0", encoding="utf-8")
    (sensor / "temp1_input").write_text("61500", encoding="utf-8")
    today = [TokenUsage("bot-planner", 1, 2, 3), None, TokenUsage("bot-reviewer", 4, 5, 6), None, None]
    week = [TokenUsage("bot-planner", 7, 8, 9), None, TokenUsage("bot-reviewer", 10, 11, 12), None, None]
    month = [TokenUsage("bot-planner", 13, 14, 15), None, TokenUsage("bot-reviewer", 16, 17, 18), None, None]
    with (
        patch("homebotmanager.usage.day_start", side_effect=[100.0, 50.0, 10.0]) as day_start,
        patch("homebotmanager.usage.all_tokens", side_effect=[today, week, month]) as tokens,
        patch("homebotmanager.usage.read_cpu", return_value=_CPU) as cpu,
        patch("homebotmanager.usage.read_memory", return_value=_MEMORY),
        patch("homebotmanager.usage.read_gpu", return_value=_GPU),
    ):
        with _client(dependencies) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json() == {
        "tokens": {
            "today": _rows([(1, 2, 3), _NULL_ROW, (4, 5, 6), _NULL_ROW, _NULL_ROW]),
            "week": _rows([(7, 8, 9), _NULL_ROW, (10, 11, 12), _NULL_ROW, _NULL_ROW]),
            "month": _rows([(13, 14, 15), _NULL_ROW, (16, 17, 18), _NULL_ROW, _NULL_ROW]),
        },
        "cpu": _CPU,
        "memory": _MEMORY,
        "gpu": _GPU,
        "plug": None,
        "cpu_temperature_c": 61.5,
        "model_speed": None,
    }
    assert day_start.call_args_list == [call(_NOW), call(_NOW, days_back=6), call(_NOW, days_back=29)]
    assert tokens.call_args_list == [
        call(dependencies.bots_dir, 100.0, dependencies.bots),
        call(dependencies.bots_dir, 50.0, dependencies.bots),
        call(dependencies.bots_dir, 10.0, dependencies.bots),
    ]
    cpu.assert_called_once_with(
        dependencies.proc_dir, dependencies.powercap_dir, dependencies.sleep, dependencies.clock
    )


def test_usage_route_includes_model_speed(tmp_path: Path) -> None:
    """The usage endpoint appends the injected model speed result."""
    url = "http://127.0.0.1:8090"
    dependencies = _dependencies(tmp_path, model_url=url)
    expected = {"state": "writing", "output_per_s": 86.5, "input_per_s": 3000.2}

    with (
        patch("homebotmanager.usage.day_start", return_value=0.0),
        patch("homebotmanager.usage._safe_read", return_value=None),
        patch("homebotmanager.usage.read_model_speed", return_value=expected) as read_speed,
    ):
        with _client(dependencies) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["model_speed"] == expected
    read_speed.assert_called_once_with(url, dependencies.sleep, time.monotonic)


def test_usage_route_uses_supplied_bots_in_every_window(tmp_path: Path) -> None:
    """All token windows contain exactly the supplied bots and null missing rows."""
    bots = ("custom-two", "custom-one")
    dependencies = _dependencies(tmp_path, bots=bots)

    with (
        patch("homebotmanager.usage.day_start", return_value=0.0),
        patch("homebotmanager.usage._safe_read", return_value=None),
    ):
        with _client(dependencies) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["tokens"] == {
        window: _rows([_NULL_ROW] * 2, bots=bots) for window in ("today", "week", "month")
    }


def test_usage_route_includes_current_plug_power(tmp_path: Path) -> None:
    """A current plug file adds its watt measurement to the usage response."""
    plug_file = tmp_path / "plug.json"
    plug_file.write_text('{"watts": 183.4, "time": 1798286400}', encoding="utf-8")

    with _client(_dependencies(tmp_path, plug_file)) as client:
        response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["plug"] == {"watts": 183.4}


def test_usage_route_marks_stale_plug_power_as_null(tmp_path: Path) -> None:
    """A plug measurement older than 60 seconds has no current watt value."""
    plug_file = tmp_path / "plug.json"
    plug_file.write_text('{"watts": 183.4, "time": 1798286339}', encoding="utf-8")

    with _client(_dependencies(tmp_path, plug_file)) as client:
        response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["plug"] == {"watts": None}


def test_collect_usage_reads_plug_with_a_fresh_clock(tmp_path: Path) -> None:
    """The plug reader receives a clock value captured immediately before its read."""
    plug_file = tmp_path / "plug.json"
    clock = Mock(side_effect=[_NOW, _NOW + 1])
    dependencies = _dependencies(tmp_path, plug_file, clock)

    with (
        patch("homebotmanager.usage.read_cpu", return_value=_CPU),
        patch("homebotmanager.usage.read_memory", return_value=_MEMORY),
        patch("homebotmanager.usage.read_gpu", return_value=_GPU),
        patch("homebotmanager.usage.read_plug", return_value={"watts": 183.4}) as read_plug,
    ):
        result = collect_usage(dependencies)

    assert result["plug"] == {"watts": 183.4}
    assert result["cpu_temperature_c"] is None
    assert (result["cpu"], result["memory"], result["gpu"]) == (_CPU, _MEMORY, _GPU)
    assert result["tokens"] == {window: _rows([_NULL_ROW] * 5) for window in ("today", "week", "month")}
    read_plug.assert_called_once_with(plug_file, _NOW + 1)
    assert clock.call_count == 2


def test_create_app_configures_plug_file(tmp_path: Path) -> None:
    """Application composition points the usage reader at the state plug file."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")

    with patch("homebotmanager.app.UsageDependencies", wraps=UsageDependencies) as constructor:
        create_app(settings)

    assert constructor.call_args.kwargs["plug_file"] == tmp_path / "state" / "plug.json"


def test_create_app_configures_model_url(tmp_path: Path) -> None:
    """Application composition forwards the configured model server address."""
    url = "http://127.0.0.1:8090"
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", model_url=url)

    with patch("homebotmanager.app.UsageDependencies", wraps=UsageDependencies) as constructor:
        create_app(settings)

    assert constructor.call_args.kwargs["model_url"] == url


def test_create_app_uses_configured_bots_for_usage(tmp_path: Path) -> None:
    """The composed usage endpoint returns rows for the configured bot names."""
    bots = (
        BotConfig(name="custom-two", port=9002, label="custom-two"),
        BotConfig(name="custom-one", port=9001, label="custom-one"),
    )
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", bots=bots)

    with (
        patch("homebotmanager.app.verify_request"),
        patch("homebotmanager.usage.day_start", return_value=0.0),
        patch("homebotmanager.usage._safe_read", return_value=None),
    ):
        with TestClient(create_app(settings)) as client:
            response = client.get("/v1/usage")

    names = tuple(bot.name for bot in bots)
    assert response.status_code == 200
    assert response.json()["tokens"] == {
        window: _rows([_NULL_ROW] * 2, bots=names) for window in ("today", "week", "month")
    }


def test_usage_route_marks_a_bot_without_database_as_null(tmp_path: Path) -> None:
    """Missing bot databases produce null token values in all three windows."""
    with (
        patch("homebotmanager.usage.day_start", return_value=0.0),
        patch("homebotmanager.usage.read_cpu", return_value=None),
        patch("homebotmanager.usage.read_memory", return_value=None),
        patch("homebotmanager.usage.read_gpu", return_value=None),
    ):
        with _client(_dependencies(tmp_path)) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["tokens"] == {
        "today": _rows([_NULL_ROW] * 5),
        "week": _rows([_NULL_ROW] * 5),
        "month": _rows([_NULL_ROW] * 5),
    }


def test_usage_route_contains_read_errors_without_paths(tmp_path: Path) -> None:
    """Read failures return null fields and never expose private paths."""
    with (
        patch("homebotmanager.usage.day_start", return_value=0.0),
        patch("homebotmanager.usage.all_tokens", side_effect=OSError("private /bots")),
        patch("homebotmanager.usage.read_cpu", side_effect=OSError("private /proc")),
        patch("homebotmanager.usage.read_memory", side_effect=OSError("private /proc/meminfo")),
        patch("homebotmanager.usage.read_gpu", side_effect=OSError("private /gpu")),
    ):
        with _client(_dependencies(tmp_path)) as client:
            response = client.get("/v1/usage")

    body = response.json()
    assert (response.status_code, body["cpu"], body["memory"], body["gpu"]) == (200, None, None, None)
    assert body["tokens"] == {
        "today": _rows([_NULL_ROW] * 5),
        "week": _rows([_NULL_ROW] * 5),
        "month": _rows([_NULL_ROW] * 5),
    }
    assert "private" not in response.text


def test_usage_request_without_signature_is_unauthorized(tmp_path: Path) -> None:
    """The composed application keeps usage behind the global device-key middleware."""
    settings = Settings(host="127.0.0.1", port=8650, bots_dir=tmp_path / "bots", state_dir=tmp_path / "state")
    with patch("homebotmanager.usage.collect_usage") as collect:
        with TestClient(create_app(settings)) as client:
            response = client.get("/v1/usage")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    collect.assert_not_called()
