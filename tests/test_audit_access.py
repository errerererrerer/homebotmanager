"""Tests for audit events attached to pairing, revocation and decisions."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from homebotmanager.__main__ import main
from homebotmanager.app import create_app
from homebotmanager.audit import write_audit
from homebotmanager.config import Settings
from homebotmanager.security import DEVICE_HEADER, NONCE_HEADER, SIGNATURE_HEADER, TIME_HEADER

DEVICE_ID = "phone-123"
PAIRING_CODE = "pairing-secret"
DEVICE_KEY = "device-public"
APPROVAL_KEY = "approval-public"
ORDER_ID = "12345678-123456"
PLAN_NAME = "plan-test.md"
PLAN_SHA256 = "digest"
SIGNATURE_VALUE = "signature-secret"


def _settings(tmp_path: Path) -> Settings:
    """Build isolated settings for one audit integration test."""
    return Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")


def _pair_payload() -> dict[str, str]:
    """Build pairing input containing values that must never reach the audit log."""
    return {
        "code": PAIRING_CODE,
        "name": "Test phone",
        "device_key": DEVICE_KEY,
        "approval_key": APPROVAL_KEY,
    }


def _post_pair(app: FastAPI, payload: dict[str, str]) -> Response:
    """Send one pairing request without requiring a signature."""
    with TestClient(app) as client:
        return client.post("/v1/pair", json=payload)


def _reader() -> Mock:
    """Build a reader with one matching waiting order."""
    reader = Mock()
    reader.exists.return_value = True
    reader.get.return_value = SimpleNamespace(id=ORDER_ID, plan=PLAN_NAME, group_ids=("1",), plan_sha256=PLAN_SHA256)
    return reader


def _decision_app(tmp_path: Path, reader: Mock) -> FastAPI:
    """Compose the real application with an isolated order reader."""
    with patch("homebotmanager.app.ApprovalReader", return_value=reader):
        return create_app(_settings(tmp_path))


def _decision_payload() -> dict[str, object]:
    """Build a decision matching the reader snapshot."""
    return {"plan_sha256": PLAN_SHA256, "groups": ["1"], "plan": PLAN_NAME, "decision": "approve"}


def _post_decision(app: FastAPI, payload: dict[str, object]) -> Response:
    """Post a decision with signature-shaped headers and isolated authentication."""
    headers = {
        DEVICE_HEADER: DEVICE_ID,
        TIME_HEADER: "1700000000",
        NONCE_HEADER: "decision-nonce-0001",
        SIGNATURE_HEADER: SIGNATURE_VALUE,
    }
    with patch("homebotmanager.app.verify_request"), TestClient(app) as client:
        return client.post(f"/v1/approvals/{ORDER_ID}", json=payload, headers=headers)


def test_http_pair_audits_after_registration_without_secrets(tmp_path: Path) -> None:
    """A successful pairing writes one paired event after registration and no secrets."""
    settings = _settings(tmp_path)
    audit = Mock(wraps=write_audit)
    register = Mock(return_value=True)
    calls = Mock()
    calls.attach_mock(register, "register")
    calls.attach_mock(audit, "audit")

    with (
        patch("homebotmanager.app.secrets.token_hex", return_value=DEVICE_ID),
        patch("homebotmanager.app.register_phone", new=register),
        patch("homebotmanager.app.write_audit", new=audit),
    ):
        app = create_app(settings)
        response = _post_pair(app, _pair_payload())

    assert (response.status_code, response.json()) == (200, {"device_id": DEVICE_ID})
    assert [item[0] for item in calls.mock_calls] == ["register", "audit"]
    audit.assert_called_once_with(settings.state_dir, DEVICE_ID, "pair", DEVICE_ID, "paired")
    audit_text = (settings.state_dir / "audit.log").read_text(encoding="utf-8")
    assert PAIRING_CODE not in audit_text
    assert DEVICE_KEY not in audit_text
    assert APPROVAL_KEY not in audit_text


def test_http_pair_failure_does_not_write_an_event(tmp_path: Path) -> None:
    """A rejected pairing code cannot create an audit event."""
    settings = _settings(tmp_path)
    with (
        patch("homebotmanager.app.secrets.token_hex", return_value=DEVICE_ID),
        patch("homebotmanager.app.register_phone", return_value=False),
        patch("homebotmanager.app.write_audit") as audit,
    ):
        app = create_app(settings)
        response = _post_pair(app, _pair_payload())

    assert (response.status_code, response.json()) == (403, {"detail": "forbidden"})
    audit.assert_not_called()


def test_http_pair_audit_error_is_a_safe_500(tmp_path: Path) -> None:
    """An audit failure after registration returns no device id or private error."""
    settings = _settings(tmp_path)
    with (
        patch("homebotmanager.app.secrets.token_hex", return_value=DEVICE_ID),
        patch("homebotmanager.app.register_phone", return_value=True),
        patch("homebotmanager.app.write_audit", side_effect=OSError("private audit detail")),
    ):
        app = create_app(settings)
        response = _post_pair(app, _pair_payload())

    assert (response.status_code, response.json()) == (500, {"detail": "internal error"})
    assert "device_id" not in response.json()
    assert "private audit detail" not in response.text


def test_decision_audit_precedes_save_and_excludes_signature(tmp_path: Path) -> None:
    """A valid decision is audited before saving and its signature stays out of the log."""
    reader = _reader()
    audit = Mock(wraps=write_audit)
    save = Mock(return_value=True)
    calls = Mock()
    calls.attach_mock(audit, "audit")
    calls.attach_mock(save, "save")

    with (
        patch("homebotmanager.app.write_audit", new=audit),
        patch("homebotmanager.decisions.save_decision", new=save),
    ):
        app = _decision_app(tmp_path, reader)
        response = _post_decision(app, _decision_payload())

    assert response.status_code == 200
    assert [item[0] for item in calls.mock_calls] == ["audit", "save"]
    audit.assert_called_once_with(tmp_path / "state", DEVICE_ID, "approval", ORDER_ID, "requested")
    save.assert_called_once()
    assert save.call_args.args[1]["signature"] == SIGNATURE_VALUE
    audit_text = (tmp_path / "state" / "audit.log").read_text(encoding="utf-8")
    assert SIGNATURE_VALUE not in audit_text


def test_decision_audit_error_blocks_the_decision_file(tmp_path: Path) -> None:
    """An audit error returns 500 before any decision file is created."""
    with patch("homebotmanager.app.write_audit", side_effect=OSError("private audit detail")):
        app = _decision_app(tmp_path, _reader())
        response = _post_decision(app, _decision_payload())

    assert (response.status_code, response.json()) == (500, {"detail": "internal error"})
    assert not (tmp_path / "state" / "decisions" / f"{ORDER_ID}.json").exists()
    assert "private audit detail" not in response.text


@pytest.mark.parametrize(
    ("mode", "status", "detail"),
    [
        ("missing", 404, "not found"),
        ("not_waiting", 409, "not waiting"),
        ("order_changed", 409, "order changed"),
    ],
)
def test_decision_refusals_do_not_write_an_event(tmp_path: Path, mode: str, status: int, detail: str) -> None:
    """Missing, non-waiting and changed orders are refused before auditing."""
    reader = _reader()
    payload = _decision_payload()
    if mode == "missing":
        reader.exists.return_value = False
    elif mode == "not_waiting":
        reader.get.return_value = None
    else:
        payload["plan"] = "plan-other.md"

    with patch("homebotmanager.app.write_audit") as audit:
        app = _decision_app(tmp_path, reader)
        response = _post_decision(app, payload)

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    audit.assert_not_called()
    assert not (tmp_path / "state" / "decisions" / f"{ORDER_ID}.json").exists()


def test_cli_pair_audits_before_code_creation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The PC pair command audits its request before creating a code."""
    settings = _settings(tmp_path)
    audit = Mock(wraps=write_audit)
    create = Mock(return_value="PAIRING-CODE")
    calls = Mock()
    calls.attach_mock(audit, "audit")
    calls.attach_mock(create, "create")

    with (
        patch("homebotmanager.__main__.load_settings", return_value=settings),
        patch("homebotmanager.__main__.write_audit", new=audit),
        patch("homebotmanager.__main__.create_pairing_code", new=create),
    ):
        result = main(["pair", "--config", "unused"])

    assert result == 0
    assert [item[0] for item in calls.mock_calls] == ["audit", "create"]
    audit.assert_called_once_with(settings.state_dir, "cli", "pair", "cli", "requested")
    create.assert_called_once_with(settings.state_dir)
    assert capsys.readouterr().out == "PAIRING-CODE\n"


def test_cli_revoke_audits_before_deleting_phone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The PC revoke command audits the phone id before deletion."""
    settings = _settings(tmp_path)
    audit = Mock(wraps=write_audit)
    delete = Mock()
    calls = Mock()
    calls.attach_mock(audit, "audit")
    calls.attach_mock(delete, "delete")

    with (
        patch("homebotmanager.__main__.load_settings", return_value=settings),
        patch("homebotmanager.__main__.write_audit", new=audit),
        patch("homebotmanager.__main__.delete_phone", new=delete),
    ):
        result = main(["revoke", DEVICE_ID, "--config", "unused"])

    assert result == 0
    assert [item[0] for item in calls.mock_calls] == ["audit", "delete"]
    audit.assert_called_once_with(settings.state_dir, DEVICE_ID, "revoke", DEVICE_ID, "requested")
    delete.assert_called_once_with(settings.state_dir, DEVICE_ID)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize("command", ["pair", "revoke"])
def test_cli_audit_error_prevents_action(tmp_path: Path, command: str, capsys: pytest.CaptureFixture[str]) -> None:
    """A CLI audit error is nonzero, static and prevents the requested action."""
    settings = _settings(tmp_path)
    with (
        patch("homebotmanager.__main__.load_settings", return_value=settings),
        patch("homebotmanager.__main__.write_audit", side_effect=OSError("private audit detail")),
        patch("homebotmanager.__main__.create_pairing_code") as create,
        patch("homebotmanager.__main__.delete_phone") as delete,
    ):
        argv = ["pair", "--config", "unused"] if command == "pair" else ["revoke", DEVICE_ID, "--config", "unused"]
        result = main(argv)

    assert result != 0
    create.assert_not_called()
    delete.assert_not_called()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Audit error\n"
