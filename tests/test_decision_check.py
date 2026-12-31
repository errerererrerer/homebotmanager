"""Tests for verified saved approval decisions and their PC command."""

import base64
import binascii
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from roost.app import create_app
from roost.config import Settings
from roost.__main__ import main
from roost.decision_check import InvalidDecision, load_verified_decision
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, delete_phone, save_phone

ORDER_ID = "12345678-123456"
OTHER_ORDER_ID = "99999999-999999"
DEVICE_ID = "approval-phone"
PLAN_NAME = "plan-test.md"
PLAN_TEXT = "# Plan\n## Group 1 — First group\n**Goal:** text\n"
PLAN_SHA256 = hashlib.sha256(PLAN_TEXT.encode("utf-8")).hexdigest()
ROOT = Path(__file__).resolve().parents[1]


def _write_order(tmp_path: Path) -> None:
    """Write one valid waiting order and its immutable plan snapshot."""
    queue = tmp_path / "bots" / "bot-planner" / "queue"
    plans = tmp_path / "bots" / "bot-planner" / "plans"
    queue.mkdir(parents=True, exist_ok=True)
    plans.mkdir(parents=True, exist_ok=True)
    (queue / f"{ORDER_ID}.json").write_text(json.dumps({"plan": PLAN_NAME, "groups": ["1"]}), encoding="utf-8")
    (queue / f"{ORDER_ID}.status").write_text("waiting: approval\n", encoding="utf-8")
    (plans / PLAN_NAME).write_text(PLAN_TEXT, encoding="utf-8")


def _public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Encode a generated public key in the server signing format."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


def _write_config(tmp_path: Path) -> Path:
    """Write an absolute configuration for the real module command."""
    config = tmp_path / "roost.toml"
    config.write_text(
        'host = "127.0.0.1"\nport = 8650\n'
        f"bots_dir = \"{tmp_path / 'bots'}\"\n"
        f"state_dir = \"{tmp_path / 'state'}\"\n",
        encoding="utf-8",
    )
    return config


def _decision_case(
    tmp_path: Path, decision: str = "approve"
) -> tuple[Path, dict[str, object], ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey]:
    """Create a real signed POST record with distinct device and approval keys."""
    _write_order(tmp_path)
    state_dir = tmp_path / "state"
    device = ec.generate_private_key(ec.SECP256R1())
    approval = ec.generate_private_key(ec.SECP256R1())
    save_phone(
        state_dir,
        Phone(DEVICE_ID, _public_key(device), _public_key(approval), "Approval phone"),
    )
    app = create_app(Settings("127.0.0.1", 8650, tmp_path / "bots", state_dir))
    payload = {
        "decision": decision,
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": PLAN_SHA256,
    }
    body = json.dumps(payload).encode("utf-8")
    timestamp = int(time.time())
    nonce = "decision-check-nonce-0001"
    signature = approval.sign(
        canonical_request("POST", f"/v1/approvals/{ORDER_ID}", timestamp, nonce, body), ec.ECDSA(hashes.SHA256())
    )
    headers = {
        DEVICE_HEADER: DEVICE_ID,
        KEY_HEADER: "approval",
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
        "Content-Type": "application/json",
    }
    with patch("roost.decisions.time.time", return_value=timestamp + 1), TestClient(app) as client:
        response = client.post(f"/v1/approvals/{ORDER_ID}", content=body, headers=headers)
    assert response.status_code == 200
    record = cast(
        dict[str, object],
        json.loads((state_dir / "decisions" / f"{ORDER_ID}.json").read_text(encoding="utf-8")),
    )
    return state_dir, record, device, approval


def _write_record(state_dir: Path, record: dict[str, object], order_id: str = ORDER_ID) -> None:
    """Replace one saved record after a test has changed an untrusted field."""
    path = state_dir / "decisions" / f"{order_id}.json"
    path.write_text(json.dumps(record), encoding="utf-8")


def _assert_decision_accepted(state_dir: Path, record: dict[str, object]) -> None:
    """Confirm the original signed record returns exactly its public decision."""
    assert load_verified_decision(state_dir, ORDER_ID) == {
        "id": ORDER_ID,
        "decision": "approve",
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": PLAN_SHA256,
        "decided_at": cast(int, record["decided_at"]),
        "phone": "Approval phone",
    }


def _assert_decision_rejected(state_dir: Path, message: str) -> None:
    """Reject the public decision with the exact required error message."""
    with pytest.raises(InvalidDecision) as exc:
        load_verified_decision(state_dir, ORDER_ID)
    assert str(exc.value) == message


def _run_decision(config: Path, order_id: str = ORDER_ID) -> subprocess.CompletedProcess[str]:
    """Run the actual module entry point with an isolated configuration."""
    command = [sys.executable, "-m", "roost", "decision", order_id, "--config", str(config)]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False, timeout=10)


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_verified_decision_returns_only_public_signed_fields(tmp_path: Path, decision: str) -> None:
    """Both signed decisions produce exactly the public result and phone name."""
    state_dir, record, _, _ = _decision_case(tmp_path, decision)

    result = load_verified_decision(state_dir, ORDER_ID)

    assert result == {
        "id": ORDER_ID,
        "decision": decision,
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": PLAN_SHA256,
        "decided_at": cast(int, record["decided_at"]),
        "phone": "Approval phone",
    }


def test_missing_decision_returns_none(tmp_path: Path) -> None:
    """Only an absent decision file has the special None result."""
    assert load_verified_decision(tmp_path / "state", ORDER_ID) is None


@pytest.mark.parametrize("order_id", ["../escape", "bad", 123])
def test_invalid_order_id_is_rejected(tmp_path: Path, order_id: object) -> None:
    """Unsafe identifiers never become filesystem paths."""
    with pytest.raises(InvalidDecision, match="invalid decision id"):
        load_verified_decision(tmp_path, cast(str, order_id))


def test_changed_record_decision_is_rejected(tmp_path: Path) -> None:
    """An unsigned record field cannot override the signed body."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    record["decision"] = "reject"
    _write_record(state_dir, record)

    with pytest.raises(InvalidDecision, match="signed fields do not match"):
        load_verified_decision(state_dir, ORDER_ID)


def test_changed_signed_body_is_rejected(tmp_path: Path) -> None:
    """Changing the signed JSON body invalidates the decision."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    body = cast(dict[str, object], json.loads(base64.b64decode(cast(str, record["body_base64"]), validate=True)))
    body["decision"] = "reject"
    record["body_base64"] = base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii")
    _write_record(state_dir, record)

    with pytest.raises(InvalidDecision, match="signed fields do not match"):
        load_verified_decision(state_dir, ORDER_ID)


def test_device_key_signature_is_rejected(tmp_path: Path) -> None:
    """A signature made with the device key is not an approval-key signature."""
    state_dir, record, device, _ = _decision_case(tmp_path)
    body = base64.b64decode(cast(str, record["body_base64"]), validate=True)
    signed_text = canonical_request(
        cast(str, record["method"]),
        cast(str, record["path"]),
        cast(int, record["time"]),
        cast(str, record["nonce"]),
        body,
    )
    signature = device.sign(signed_text, ec.ECDSA(hashes.SHA256()))
    record["signature"] = base64.b64encode(signature).decode("ascii")
    _write_record(state_dir, record)

    with pytest.raises(InvalidDecision, match="invalid decision signature"):
        load_verified_decision(state_dir, ORDER_ID)


def test_removed_phone_is_rejected(tmp_path: Path) -> None:
    """A decision cannot be accepted after its phone is unpaired."""
    state_dir, _, _, _ = _decision_case(tmp_path)
    delete_phone(state_dir, DEVICE_ID)

    with pytest.raises(InvalidDecision, match="phone is not paired"):
        load_verified_decision(state_dir, ORDER_ID)


def test_copied_record_under_another_id_is_rejected(tmp_path: Path) -> None:
    """Copying a signed record does not change its verified order identity."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    _write_record(state_dir, record, OTHER_ORDER_ID)

    with pytest.raises(InvalidDecision, match="decision request does not match"):
        load_verified_decision(state_dir, OTHER_ORDER_ID)


def test_time_outside_the_decision_window_is_rejected(tmp_path: Path) -> None:
    """The request and decision timestamps must differ by at most 60 seconds."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    record["time"] = cast(int, record["decided_at"]) + 61
    _write_record(state_dir, record)

    with pytest.raises(InvalidDecision, match="invalid decision timestamp"):
        load_verified_decision(state_dir, ORDER_ID)


@pytest.mark.parametrize(
    "body_base64",
    [
        pytest.param(None, id="none"),
        pytest.param(123, id="integer"),
        pytest.param("not-valid-base64!", id="invalid-base64"),
        pytest.param(base64.b64encode(b"{not-json").decode("ascii"), id="invalid-json"),
        pytest.param(base64.b64encode(b'{"decision":"unknown"}').decode("ascii"), id="invalid-model"),
    ],
)
def test_invalid_signed_body_is_rejected(tmp_path: Path, body_base64: object) -> None:
    """Reject malformed signed bodies after accepting the original record."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    _assert_decision_accepted(state_dir, record)
    record["body_base64"] = body_base64
    _write_record(state_dir, record)

    _assert_decision_rejected(state_dir, "invalid signed decision body")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("nonce", None),
        ("nonce", "short"),
        ("device_id", None),
        ("device_id", ""),
        ("signature", None),
        ("signature", 123),
    ],
)
def test_invalid_identity_fields_are_rejected(tmp_path: Path, field: str, value: object) -> None:
    """Reject each invalid identity field after accepting the original record."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    _assert_decision_accepted(state_dir, record)
    record[field] = value
    _write_record(state_dir, record)

    _assert_decision_rejected(state_dir, "invalid decision request fields")


def test_symlink_decision_is_rejected(tmp_path: Path) -> None:
    """A symbolic link is not accepted as a saved regular decision file."""
    state_dir, _, _, _ = _decision_case(tmp_path)
    path = state_dir / "decisions" / f"{ORDER_ID}.json"
    target = path.with_name("linked.json")
    target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.unlink()
    path.symlink_to(target.name)

    with pytest.raises(InvalidDecision, match="unable to read decision file"):
        load_verified_decision(state_dir, ORDER_ID)


@pytest.mark.parametrize(
    ("raw", "message"),
    [(b"{", "invalid decision JSON"), (b"[]", "decision must be a JSON object")],
)
def test_bad_decision_json_is_rejected(tmp_path: Path, raw: bytes, message: str) -> None:
    """Malformed JSON and non-object JSON are controlled refusals."""
    state_dir, _, _, _ = _decision_case(tmp_path)
    path = state_dir / "decisions" / f"{ORDER_ID}.json"
    path.write_bytes(raw)

    with pytest.raises(InvalidDecision, match=message):
        load_verified_decision(state_dir, ORDER_ID)


@pytest.mark.parametrize(
    "error",
    [
        OSError("disk error"),
        ValueError("value error"),
        KeyError("key error"),
        TypeError("type error"),
        RecursionError("recursion error"),
    ],
)
def test_phone_loading_failures_are_rejected(tmp_path: Path, error: Exception) -> None:
    """Normalize each phone loading failure after accepting the signed record."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    _assert_decision_accepted(state_dir, record)
    with patch("roost.decision_check.load_phone", side_effect=error):
        _assert_decision_rejected(state_dir, "unable to load paired phone")


@pytest.mark.parametrize(
    "error",
    [binascii.Error("bad base64"), TypeError("type error"), ValueError("value error")],
)
def test_signature_verification_failures_are_rejected(tmp_path: Path, error: Exception) -> None:
    """Normalize each signature verification failure after accepting the signed record."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    _assert_decision_accepted(state_dir, record)
    with patch("roost.decision_check.verify_signature", side_effect=error):
        _assert_decision_rejected(state_dir, "invalid decision signature")


def test_decision_command_prints_one_public_json_line(tmp_path: Path) -> None:
    """The real command emits one safe JSON line and leaves state bytes unchanged."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    config = _write_config(tmp_path)
    before = {path: path.read_bytes() for path in state_dir.rglob("*") if path.is_file()}

    completed = _run_decision(config)

    after = {path: path.read_bytes() for path in state_dir.rglob("*") if path.is_file()}
    assert completed.returncode == 0
    assert completed.stderr == ""
    lines = completed.stdout.splitlines()
    assert len(lines) == 1
    output = cast(dict[str, object], json.loads(lines[0]))
    assert output == {
        "id": ORDER_ID,
        "decision": "approve",
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": PLAN_SHA256,
        "decided_at": cast(int, record["decided_at"]),
        "phone": "Approval phone",
    }
    assert "signature" not in completed.stdout + completed.stderr
    assert "device_id" not in completed.stdout + completed.stderr
    assert str(state_dir) not in completed.stdout + completed.stderr
    assert after == before


def test_decision_command_missing_file_has_empty_output(tmp_path: Path) -> None:
    """A missing decision returns status 3 without stdout or stderr."""
    config = _write_config(tmp_path)

    completed = _run_decision(config)

    assert (completed.returncode, completed.stdout, completed.stderr) == (3, "", "")


def test_decision_command_invalid_record_has_safe_error(tmp_path: Path) -> None:
    """An invalid decision returns status 4 and only a static reason."""
    state_dir, record, _, _ = _decision_case(tmp_path)
    record["decision"] = "reject"
    _write_record(state_dir, record)
    config = _write_config(tmp_path)

    completed = _run_decision(config)

    assert completed.returncode == 4
    assert completed.stdout == ""
    assert completed.stderr == "Decision error: signed fields do not match\n"
    assert str(state_dir) not in completed.stderr
    assert "signature" not in completed.stderr


def test_decision_main_returns_all_statuses_in_process(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The in-process entry point covers missing, valid and invalid decisions."""
    config = _write_config(tmp_path)
    arguments = ["decision", ORDER_ID, "--config", str(config)]

    assert main(arguments) == 3
    missing = capsys.readouterr()
    assert (missing.out, missing.err) == ("", "")

    state_dir, record, _, _ = _decision_case(tmp_path)
    assert main(arguments) == 0
    valid = capsys.readouterr()
    assert valid.err == ""
    assert json.loads(valid.out)["id"] == ORDER_ID

    record["decision"] = "reject"
    _write_record(state_dir, record)
    assert main(arguments) == 4
    invalid = capsys.readouterr()
    assert invalid.out == ""
    assert invalid.err == "Decision error: signed fields do not match\n"
