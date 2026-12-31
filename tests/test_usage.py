"""Tests for the hardware and token usage endpoint."""

import base64
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from roost.app import create_app
from roost.config import BotConfig, Settings
from roost.gpus import GpuReadings
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, save_phone
from roost.token_history import HistoryTotals, TokenHistory
from roost.tokens import TokenUsage
from roost.usage import UsageDependencies, collect_usage, create_router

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
_GPU2 = {
    "name": "Second GPU",
    "temperature_c": 65.0,
    "limit_watts": 300.0,
    "watts": 125.5,
    "memory_total_mb": 8192.0,
    "memory_used_mb": 512.0,
    "percent": 40.0,
}
_GPU_CARDS = [_GPU, _GPU2]
_GPU_READINGS = GpuReadings(first_nvidia=_GPU, cards=_GPU_CARDS)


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


def _write_bot_sessions(database: Path, rows: list[tuple[str, float, int, int, int]]) -> None:
    """Create one source database with the supplied session rows."""
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at REAL, input_tokens INTEGER, "
            "output_tokens INTEGER, cache_read_tokens INTEGER)"
        )
        connection.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", rows)
        connection.commit()


def test_usage_route_returns_the_complete_response(tmp_path: Path) -> None:
    """The endpoint combines four token windows and all three hardware readers."""
    history = Mock()
    all_time = [TokenUsage("bot-planner", 19, 20, 21), None, TokenUsage("bot-reviewer", 22, 23, 24), None, None]
    history.read.return_value = HistoryTotals(since=100, usages=all_time)
    dependencies = replace(_dependencies(tmp_path), token_history=history)
    dependencies.proc_dir.mkdir()
    (dependencies.proc_dir / "uptime").write_text("123.99 456.78", encoding="utf-8")
    sensor = tmp_path / "hwmon" / "hwmon0"
    sensor.mkdir(parents=True)
    (sensor / "name").write_text("coretemp", encoding="utf-8")
    (sensor / "temp1_label").write_text("Package id 0", encoding="utf-8")
    (sensor / "temp1_input").write_text("61500", encoding="utf-8")
    today = [TokenUsage("bot-planner", 1, 2, 3), None, TokenUsage("bot-reviewer", 4, 5, 6), None, None]
    week = [TokenUsage("bot-planner", 7, 8, 9), None, TokenUsage("bot-reviewer", 10, 11, 12), None, None]
    month = [TokenUsage("bot-planner", 13, 14, 15), None, TokenUsage("bot-reviewer", 16, 17, 18), None, None]
    with (
        patch("roost.usage.day_start", side_effect=[100.0, 50.0, 10.0]) as day_start,
        patch("roost.usage.all_tokens", side_effect=[today, week, month]) as tokens,
        patch("roost.usage.read_cpu", return_value=_CPU) as cpu,
        patch("roost.usage.read_memory", return_value=_MEMORY),
        patch("roost.usage.read_gpus", return_value=_GPU_READINGS) as read_gpus,
    ):
        with _client(dependencies) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json() == {
        "tokens": {
            "today": _rows([(1, 2, 3), _NULL_ROW, (4, 5, 6), _NULL_ROW, _NULL_ROW]),
            "week": _rows([(7, 8, 9), _NULL_ROW, (10, 11, 12), _NULL_ROW, _NULL_ROW]),
            "month": _rows([(13, 14, 15), _NULL_ROW, (16, 17, 18), _NULL_ROW, _NULL_ROW]),
            "all_time": _rows([(19, 20, 21), _NULL_ROW, (22, 23, 24), _NULL_ROW, _NULL_ROW]),
            "all_time_since": 100,
        },
        "cpu": _CPU,
        "memory": _MEMORY,
        "gpu": _GPU,
        "gpus": _GPU_CARDS,
        "plug": None,
        "cpu_temperature_c": 61.5,
        "model_speed": None,
        "uptime_seconds": 123,
        "response_stats": None,
    }
    assert day_start.call_args_list == [call(_NOW), call(_NOW, days_back=6), call(_NOW, days_back=29)]
    assert tokens.call_args_list == [
        call(dependencies.bots_dir, 100.0, dependencies.bots),
        call(dependencies.bots_dir, 50.0, dependencies.bots),
        call(dependencies.bots_dir, 10.0, dependencies.bots),
    ]
    history.read.assert_called_once_with(dependencies.bots_dir, dependencies.bots)
    cpu.assert_called_once_with(
        dependencies.proc_dir, dependencies.powercap_dir, dependencies.sleep, dependencies.clock
    )
    read_gpus.assert_called_once_with(dependencies.runner, dependencies.powercap_dir.parent / "drm")


def test_collect_usage_preserves_zero_uptime(tmp_path: Path) -> None:
    """A zero uptime remains a valid integer instead of becoming null."""
    dependencies = _dependencies(tmp_path)
    dependencies.proc_dir.mkdir()
    (dependencies.proc_dir / "uptime").write_text("0 0", encoding="utf-8")

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(dependencies)

    assert result["uptime_seconds"] == 0


@pytest.mark.parametrize("unreadable", [False, True], ids=["missing", "unreadable"])
def test_collect_usage_marks_uptime_read_failures_null(tmp_path: Path, unreadable: bool) -> None:
    """Missing and unreadable uptime files produce a safe null value."""
    dependencies = _dependencies(tmp_path)
    dependencies.proc_dir.mkdir()
    if unreadable:
        (dependencies.proc_dir / "uptime").mkdir()

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(dependencies)

    assert result["uptime_seconds"] is None


@pytest.mark.parametrize("content", ["", "not-a-number", "-1 0", "nan 0", "inf 0"])
def test_collect_usage_marks_invalid_uptime_null(tmp_path: Path, content: str) -> None:
    """Empty, malformed, negative and non-finite uptime values produce null."""
    dependencies = _dependencies(tmp_path)
    dependencies.proc_dir.mkdir()
    (dependencies.proc_dir / "uptime").write_text(content, encoding="utf-8")

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(dependencies)

    assert result["uptime_seconds"] is None


def test_usage_route_keeps_all_time_after_source_session_deletion(tmp_path: Path) -> None:
    """A deleted old source session remains in the persistent all-time response."""
    bots = ("bot-coder",)
    old_start = int(_NOW) - 365 * 24 * 60 * 60
    dependencies = replace(_dependencies(tmp_path, bots=bots), token_history=TokenHistory(tmp_path / "state"))
    database = dependencies.bots_dir / "bot-coder" / "state.db"
    _write_bot_sessions(database, [("old-session", float(old_start), 10, 20, 3)])

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
        _client(dependencies) as client,
    ):
        first = client.get("/v1/usage")
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("DELETE FROM sessions WHERE id = ?", ("old-session",))
            connection.commit()
        second = client.get("/v1/usage")

    first_body = first.json()
    second_body = second.json()
    expected_all_time = _rows([(10, 20, 3)], bots=bots)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first_body["tokens"]["all_time"] == expected_all_time
    assert second_body["tokens"]["all_time"] == expected_all_time
    assert first_body["tokens"]["all_time_since"] == old_start
    assert second_body["tokens"]["all_time_since"] == old_start
    assert first_body["tokens"]["today"] == _rows([(0, 0, 0)], bots=bots)
    assert second_body["tokens"] == first_body["tokens"]


def test_usage_route_marks_only_unreadable_bot_all_time_row_null(tmp_path: Path) -> None:
    """A damaged source database nulls only its own persistent token row."""
    bots = ("bot-coder", "bot-planner")
    old_start = int(_NOW) - 365 * 24 * 60 * 60
    dependencies = replace(_dependencies(tmp_path, bots=bots), token_history=TokenHistory(tmp_path / "state"))
    broken = dependencies.bots_dir / "bot-coder" / "state.db"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"broken")
    _write_bot_sessions(
        dependencies.bots_dir / "bot-planner" / "state.db",
        [("old-session", float(old_start), 10, 20, 3)],
    )

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
        _client(dependencies) as client,
    ):
        response = client.get("/v1/usage")

    body = response.json()
    assert response.status_code == 200
    assert body["tokens"]["all_time"] == _rows([_NULL_ROW, (10, 20, 3)], bots=bots)
    assert body["tokens"]["all_time_since"] == old_start
    assert body["tokens"]["today"] == _rows([_NULL_ROW, (0, 0, 0)], bots=bots)


def test_usage_route_contains_history_read_errors(tmp_path: Path) -> None:
    """A history failure nulls only all-time rows and hides private error details."""
    bots = ("bot-coder", "bot-planner")
    history = Mock()
    history.read.side_effect = OSError("private /state")
    dependencies = replace(_dependencies(tmp_path, bots=bots), token_history=history)
    usages = [TokenUsage("bot-coder", 1, 2, 3), TokenUsage("bot-planner", 4, 5, 6)]

    with (
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage.all_tokens", return_value=usages),
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
        _client(dependencies) as client,
    ):
        response = client.get("/v1/usage")

    body = response.json()
    expected_window = _rows([(1, 2, 3), (4, 5, 6)], bots=bots)
    assert response.status_code == 200
    assert body["tokens"] == {
        "today": expected_window,
        "week": expected_window,
        "month": expected_window,
        "all_time": _rows([_NULL_ROW, _NULL_ROW], bots=bots),
        "all_time_since": None,
    }
    assert (body["cpu"], body["memory"], body["gpu"], body["gpus"]) == (None, None, None, None)
    assert "private" not in response.text


def test_usage_route_includes_model_speed(tmp_path: Path) -> None:
    """The usage endpoint appends the injected model speed result."""
    url = "http://127.0.0.1:8090"
    dependencies = _dependencies(tmp_path, model_url=url)
    expected = {"state": "writing", "output_per_s": 86.5, "input_per_s": 3000.2}

    with (
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=expected) as read_speed,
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
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage._safe_read", return_value=None),
    ):
        with _client(dependencies) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["tokens"] == {
        "today": _rows([_NULL_ROW] * 2, bots=bots),
        "week": _rows([_NULL_ROW] * 2, bots=bots),
        "month": _rows([_NULL_ROW] * 2, bots=bots),
        "all_time": None,
        "all_time_since": None,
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
        patch("roost.usage.read_cpu", return_value=_CPU),
        patch("roost.usage.read_memory", return_value=_MEMORY),
        patch("roost.usage.read_gpus", return_value=_GPU_READINGS),
        patch("roost.usage.read_plug", return_value={"watts": 183.4}) as read_plug,
    ):
        result = collect_usage(dependencies)

    assert result["plug"] == {"watts": 183.4}
    assert result["cpu_temperature_c"] is None
    assert (result["cpu"], result["memory"], result["gpu"], result["gpus"]) == (
        _CPU,
        _MEMORY,
        _GPU,
        _GPU_CARDS,
    )
    assert result["tokens"] == {
        "today": _rows([_NULL_ROW] * 5),
        "week": _rows([_NULL_ROW] * 5),
        "month": _rows([_NULL_ROW] * 5),
        "all_time": None,
        "all_time_since": None,
    }
    read_plug.assert_called_once_with(plug_file, _NOW + 1)
    assert clock.call_count == 2


def test_create_app_configures_plug_file(tmp_path: Path) -> None:
    """Application composition points the usage reader at the state plug file."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")

    with patch("roost.app.UsageDependencies", wraps=UsageDependencies) as constructor:
        create_app(settings)

    assert constructor.call_args.kwargs["plug_file"] == tmp_path / "state" / "plug.json"


def test_create_app_configures_model_url(tmp_path: Path) -> None:
    """Application composition forwards the configured model server address."""
    url = "http://127.0.0.1:8090"
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", model_url=url)

    with patch("roost.app.UsageDependencies", wraps=UsageDependencies) as constructor:
        create_app(settings)

    assert constructor.call_args.kwargs["model_url"] == url


def test_signed_create_app_request_creates_token_history(tmp_path: Path) -> None:
    """A real signed usage request initializes the persistent history database."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = base64.b64encode(
        private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode("ascii")
    save_phone(settings.state_dir, Phone("phone", public_key, public_key, "Test phone"))
    timestamp = int(time.time())
    nonce = f"usage-{time.time_ns()}"
    signature = private_key.sign(
        canonical_request("GET", "/v1/usage", timestamp, nonce, b""),
        ec.ECDSA(hashes.SHA256()),
    )
    headers = {
        DEVICE_HEADER: "phone",
        KEY_HEADER: "device",
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
    }

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
        patch("roost.usage.read_plug", return_value=None),
        TestClient(create_app(settings)) as client,
    ):
        response = client.get("/v1/usage", headers=headers)

    database = settings.state_dir / "token-history.db"
    assert response.status_code == 200
    assert database.is_file()
    assert database.stat().st_mode & 0o777 == 0o600


def test_create_app_uses_configured_bots_for_usage(tmp_path: Path) -> None:
    """The composed usage endpoint returns rows for the configured bot names."""
    bots = (
        BotConfig(name="custom-two", port=9002, label="custom-two"),
        BotConfig(name="custom-one", port=9001, label="custom-one"),
    )
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", bots=bots)

    with (
        patch("roost.app.verify_request"),
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage._safe_read", return_value=None),
    ):
        with TestClient(create_app(settings)) as client:
            response = client.get("/v1/usage")

    names = tuple(bot.name for bot in bots)
    assert response.status_code == 200
    assert response.json()["tokens"] == {
        "today": _rows([_NULL_ROW] * 2, bots=names),
        "week": _rows([_NULL_ROW] * 2, bots=names),
        "month": _rows([_NULL_ROW] * 2, bots=names),
        "all_time": _rows([_NULL_ROW] * 2, bots=names),
        "all_time_since": None,
    }


def test_usage_route_marks_a_bot_without_database_as_null(tmp_path: Path) -> None:
    """Missing bot databases produce null token values in all three windows."""
    with (
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage.read_cpu", return_value=None),
        patch("roost.usage.read_memory", return_value=None),
        patch("roost.usage.read_gpus", return_value=None),
    ):
        with _client(_dependencies(tmp_path)) as client:
            response = client.get("/v1/usage")

    assert response.status_code == 200
    assert response.json()["tokens"] == {
        "today": _rows([_NULL_ROW] * 5),
        "week": _rows([_NULL_ROW] * 5),
        "month": _rows([_NULL_ROW] * 5),
        "all_time": None,
        "all_time_since": None,
    }


def test_usage_route_contains_read_errors_without_paths(tmp_path: Path) -> None:
    """Read failures return null fields and never expose private paths."""
    with (
        patch("roost.usage.day_start", return_value=0.0),
        patch("roost.usage.all_tokens", side_effect=OSError("private /bots")),
        patch("roost.usage.read_cpu", side_effect=OSError("private /proc")),
        patch("roost.usage.read_memory", side_effect=OSError("private /proc/meminfo")),
        patch("roost.usage.read_gpus", side_effect=OSError("private /gpu")),
    ):
        with _client(_dependencies(tmp_path)) as client:
            response = client.get("/v1/usage")

    body = response.json()
    assert (response.status_code, body["cpu"], body["memory"], body["gpu"], body["gpus"]) == (
        200,
        None,
        None,
        None,
        None,
    )
    assert body["tokens"] == {
        "today": _rows([_NULL_ROW] * 5),
        "week": _rows([_NULL_ROW] * 5),
        "month": _rows([_NULL_ROW] * 5),
        "all_time": None,
        "all_time_since": None,
    }
    assert "private" not in response.text


def test_usage_request_without_signature_is_unauthorized(tmp_path: Path) -> None:
    """The composed application keeps usage behind the global device-key middleware."""
    settings = Settings(host="127.0.0.1", port=8650, bots_dir=tmp_path / "bots", state_dir=tmp_path / "state")
    with patch("roost.usage.collect_usage") as collect:
        with TestClient(create_app(settings)) as client:
            response = client.get("/v1/usage")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    collect.assert_not_called()


def test_collect_usage_without_response_store_adds_null_stats(tmp_path: Path) -> None:
    """The new optional statistics field is null when no response store is injected."""
    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(_dependencies(tmp_path))

    assert result["response_stats"] is None
    assert result["uptime_seconds"] is None


def test_collect_usage_includes_injected_response_stats(tmp_path: Path) -> None:
    """An injected response reader supplies the optional statistics object."""
    reader = Mock()
    expected = {"today": {"output_tokens": 42}, "hourly": []}
    reader.read.return_value = expected
    dependencies = replace(_dependencies(tmp_path), response_stats=reader)

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(dependencies)

    assert result["response_stats"] == expected
    reader.read.assert_called_once_with()


def test_collect_usage_contains_response_stats_errors(tmp_path: Path) -> None:
    """A store failure produces null without changing the other usage fields."""
    reader = Mock()
    reader.read.side_effect = sqlite3.Error("private database")
    dependencies = replace(_dependencies(tmp_path), response_stats=reader)

    with (
        patch("roost.usage._safe_read", return_value=None),
        patch("roost.usage.read_model_speed", return_value=None),
    ):
        result = collect_usage(dependencies)

    assert result["response_stats"] is None
    assert result["uptime_seconds"] is None
    assert "private database" not in str(result)
