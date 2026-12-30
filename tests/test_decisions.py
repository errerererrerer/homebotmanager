"""Tests for persistent approval decisions."""

import base64
import hashlib
import json
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from httpx import Response

from homebotmanager.app import create_app
from homebotmanager.approvals import ApprovalGroup, ApprovalOrder
from homebotmanager.config import Settings
from homebotmanager.decisions import DecisionRequest, decision_record, save_decision
from homebotmanager.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
    verify_signature,
)
from homebotmanager.store import Phone, save_phone

ORDER_ID = "12345678-123456"


def test_save_decision_creates_one_private_record(tmp_path: Path) -> None:
    """The first decision wins and a later decision cannot replace it."""
    state_dir = tmp_path / "state"
    first = {"id": ORDER_ID, "decision": "approve"}
    second = {"id": ORDER_ID, "decision": "reject"}

    assert save_decision(state_dir, first) is True
    assert save_decision(state_dir, second) is False

    path = state_dir / "decisions" / f"{ORDER_ID}.json"
    assert json.loads(path.read_text(encoding="utf-8")) == first
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(path.parent.glob(".*"))


def _order() -> ApprovalOrder:
    """Build one valid order snapshot for record construction."""
    plan_bytes = "# Plan\n## Group 1 — First group\n**Goal:** text\n".encode("utf-8")
    return ApprovalOrder(
        id=ORDER_ID,
        plan="plan-test.md",
        group_ids=("1",),
        groups=(ApprovalGroup(id="1", title="First group"),),
        summary=("text",),
        plan_sha256=hashlib.sha256(plan_bytes).hexdigest(),
        plan_bytes=plan_bytes,
    )


def test_decision_record_preserves_the_signed_raw_request() -> None:
    """The record contains the exact raw path, cached body and signature fields."""
    order = _order()
    body = b'{"decision":"approve"}'
    scope = {
        "type": "http",
        "method": "POST",
        "path": f"/v1/approvals/{ORDER_ID}",
        "raw_path": f"/v1/approvals/{ORDER_ID}".encode("ascii"),
        "query_string": b"source=phone",
        "headers": [
            (b"x-homebotmanager-time", b"1700000000"),
            (b"x-homebotmanager-nonce", b"decision-nonce-0001"),
            (b"x-homebotmanager-signature", b"signed-value"),
        ],
    }
    request = Request(scope)
    request.state.body = body
    payload = DecisionRequest(
        decision="approve",
        plan=order.plan,
        groups=list(order.group_ids),
        plan_sha256=order.plan_sha256,
    )

    record = decision_record(order, payload, request, "approval-phone", 1700000001)

    assert record == {
        "id": ORDER_ID,
        "decision": "approve",
        "plan": "plan-test.md",
        "groups": ["1"],
        "plan_sha256": order.plan_sha256,
        "device_id": "approval-phone",
        "decided_at": 1700000001,
        "method": "POST",
        "path": f"/v1/approvals/{ORDER_ID}?source=phone",
        "time": 1700000000,
        "nonce": "decision-nonce-0001",
        "body_base64": base64.b64encode(body).decode("ascii"),
        "signature": "signed-value",
    }


PLAN_NAME = "plan-test.md"
PLAN_TEXT = "# Plan\n## Group 1 — First group\n**Goal:** text\n"
DEVICE_ID = "approval-phone"


def _write_decision_order(tmp_path: Path) -> Path:
    """Write a valid queued order and plan for the composed application."""
    bots_dir = tmp_path / "bots"
    queue = bots_dir / "bot-planner" / "queue"
    plans = bots_dir / "bot-planner" / "plans"
    queue.mkdir(parents=True)
    plans.mkdir(parents=True)
    (queue / f"{ORDER_ID}.json").write_text(json.dumps({"plan": PLAN_NAME, "groups": ["1"]}), encoding="utf-8")
    (queue / f"{ORDER_ID}.status").write_text("waiting: approval\n", encoding="utf-8")
    (plans / PLAN_NAME).write_text(PLAN_TEXT, encoding="utf-8")
    return bots_dir


def _decision_payload(decision: str = "approve") -> dict[str, object]:
    """Build the payload matching the valid queued order."""
    return {
        "decision": decision,
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": hashlib.sha256(PLAN_TEXT.encode("utf-8")).hexdigest(),
    }


def _decision_app(tmp_path: Path) -> tuple[FastAPI, Settings]:
    """Create the real application with isolated bot and state directories."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state")
    return create_app(settings), settings


def _post_decision(
    app: FastAPI,
    payload: dict[str, object] | bytes,
    order_id: str = ORDER_ID,
    nonce: str = "decision-nonce-0001",
    isolate_auth: bool = True,
) -> Response:
    """Post a JSON body with signature-shaped headers and isolated authentication."""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    headers = {
        DEVICE_HEADER: DEVICE_ID,
        TIME_HEADER: "1700000000",
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: "signed-value",
        "Content-Type": "application/json",
    }
    auth_context = patch("homebotmanager.app.verify_request") if isolate_auth else nullcontext()
    with auth_context, TestClient(app) as client:
        return client.post(f"/v1/approvals/{order_id}", content=body, headers=headers)


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_post_decision_saves_the_complete_record(tmp_path: Path, decision: str) -> None:
    """Both decisions return 200 and persist the exact signed request record."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)
    payload = _decision_payload(decision)
    body = json.dumps(payload).encode("utf-8")

    with patch("homebotmanager.decisions.time.time", return_value=1700000001):
        response = _post_decision(app, payload)

    assert (response.status_code, response.json()) == (200, {"status": "ok"})
    path = settings.state_dir / "decisions" / f"{ORDER_ID}.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "id": ORDER_ID,
        "decision": decision,
        "plan": PLAN_NAME,
        "groups": ["1"],
        "plan_sha256": hashlib.sha256(PLAN_TEXT.encode("utf-8")).hexdigest(),
        "device_id": DEVICE_ID,
        "decided_at": 1700000001,
        "method": "POST",
        "path": f"/v1/approvals/{ORDER_ID}",
        "time": 1700000000,
        "nonce": "decision-nonce-0001",
        "body_base64": base64.b64encode(body).decode("ascii"),
        "signature": "signed-value",
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("field", "value"),
    [("plan", "plan-other.md"), ("groups", ["1", "4a"]), ("plan_sha256", "0" * 64)],
)
def test_post_decision_rejects_a_changed_snapshot(tmp_path: Path, field: str, value: object) -> None:
    """Any submitted plan, group or digest mismatch is a conflict."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)
    payload = _decision_payload()
    payload[field] = value

    response = _post_decision(app, payload)

    assert (response.status_code, response.json()) == (409, {"detail": "order changed"})
    assert not (settings.state_dir / "decisions" / f"{ORDER_ID}.json").exists()


def test_post_decision_rereads_the_plan_before_saving(tmp_path: Path) -> None:
    """A plan changed on disk after listing is detected by a fresh read."""
    bots_dir = _write_decision_order(tmp_path)
    app, _ = _decision_app(tmp_path)
    plan_path = bots_dir / "bot-planner" / "plans" / PLAN_NAME
    plan_path.write_text(PLAN_TEXT + "changed after listing\n", encoding="utf-8")

    response = _post_decision(app, _decision_payload())

    assert (response.status_code, response.json()) == (409, {"detail": "order changed"})


def test_post_decision_distinguishes_not_waiting_and_missing_orders(tmp_path: Path) -> None:
    """A queued but non-waiting order conflicts while absent and bad ids are not found."""
    bots_dir = _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)
    (bots_dir / "bot-planner" / "queue" / f"{ORDER_ID}.status").write_text("done\n", encoding="utf-8")

    not_waiting = _post_decision(app, _decision_payload())
    missing = _post_decision(app, _decision_payload(), "99999999-999999", "decision-nonce-0002")
    invalid = _post_decision(app, _decision_payload(), "bad", "decision-nonce-0003")

    assert (not_waiting.status_code, not_waiting.json()) == (409, {"detail": "not waiting"})
    assert (missing.status_code, missing.json()) == (404, {"detail": "not found"})
    assert (invalid.status_code, invalid.json()) == (404, {"detail": "not found"})
    assert not (settings.state_dir / "decisions").exists()


def test_post_decision_rejects_a_damaged_order(tmp_path: Path) -> None:
    """An existing but unreadable queue object is not treated as missing."""
    bots_dir = _write_decision_order(tmp_path)
    app, _ = _decision_app(tmp_path)
    (bots_dir / "bot-planner" / "queue" / f"{ORDER_ID}.json").write_text("not json", encoding="utf-8")

    response = _post_decision(app, _decision_payload())

    assert (response.status_code, response.json()) == (409, {"detail": "not waiting"})


@pytest.mark.parametrize("payload", [{**_decision_payload(), "decision": "maybe"}, b'{"decision":'])
def test_post_decision_rejects_invalid_payloads(tmp_path: Path, payload: dict[str, object] | bytes) -> None:
    """Invalid decisions and malformed JSON use the static validation response."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)

    response = _post_decision(app, payload)

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})
    assert not (settings.state_dir / "decisions").exists()


def test_post_decision_write_error_cleans_up_and_allows_retry(tmp_path: Path) -> None:
    """A failed link leaves no decision or temporary file and does not block retry."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)

    with patch("homebotmanager.decisions.os.link", side_effect=OSError("disk failure")):
        failed = _post_decision(app, _decision_payload())

    assert (failed.status_code, failed.json()) == (500, {"detail": "internal error"})
    decisions_dir = settings.state_dir / "decisions"
    assert not list(decisions_dir.iterdir())

    retried = _post_decision(app, _decision_payload(), nonce="decision-nonce-0002")

    assert (retried.status_code, retried.json()) == (200, {"status": "ok"})
    assert (decisions_dir / f"{ORDER_ID}.json").is_file()
    assert not list(decisions_dir.glob(".*"))


@pytest.mark.parametrize("decisions", [("approve", "reject"), ("approve", "approve")])
def test_concurrent_decisions_have_one_winner(tmp_path: Path, decisions: tuple[str, str]) -> None:
    """Opposite and identical concurrent requests produce one file and one conflict."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)
    payloads = [_decision_payload(decision) for decision in decisions]
    barrier = threading.Barrier(2)

    def post(index: int) -> Response:
        """Release both requests together with distinct nonces."""
        barrier.wait(timeout=2)
        return _post_decision(app, payloads[index], ORDER_ID, f"decision-nonce-{index:04d}", False)

    with patch("homebotmanager.app.verify_request"), ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(post, index) for index in range(2)]
        responses = [future.result(timeout=2) for future in futures]

    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [response.json() for response in responses if response.status_code == 200] == [{"status": "ok"}]
    assert [response.json() for response in responses if response.status_code == 409] == [{"detail": "already decided"}]
    decisions_dir = settings.state_dir / "decisions"
    assert [path.name for path in decisions_dir.glob("*.json")] == [f"{ORDER_ID}.json"]
    assert not list(decisions_dir.glob(".*"))


def _public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Encode a generated public key for the real authentication middleware."""
    public_bytes = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(public_bytes).decode("ascii")


def _signed_decision_app(
    tmp_path: Path,
) -> tuple[FastAPI, ec.EllipticCurvePrivateKey, ec.EllipticCurvePrivateKey, Settings]:
    """Create a real signed application with separate device and approval keys."""
    _write_decision_order(tmp_path)
    app, settings = _decision_app(tmp_path)
    device = ec.generate_private_key(ec.SECP256R1())
    approval = ec.generate_private_key(ec.SECP256R1())
    save_phone(
        settings.state_dir,
        Phone(DEVICE_ID, _public_key(device), _public_key(approval), "Approval phone"),
    )
    return app, device, approval, settings


def _signed_post_decision(
    app: FastAPI,
    private_key: ec.EllipticCurvePrivateKey,
    payload: dict[str, object] | bytes,
    nonce: str,
    key_id: str = "approval",
) -> Response:
    """Send a genuinely signed decision request through the composed app."""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    path = f"/v1/approvals/{ORDER_ID}"
    timestamp = int(time.time())
    signature = private_key.sign(canonical_request("POST", path, timestamp, nonce, body), ec.ECDSA(hashes.SHA256()))
    headers = {DEVICE_HEADER: DEVICE_ID, KEY_HEADER: key_id}
    headers.update(
        {
            TIME_HEADER: str(timestamp),
            NONCE_HEADER: nonce,
            SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
        }
    )
    headers["Content-Type"] = "application/json"
    with TestClient(app) as client:
        return client.post(path, content=body, headers=headers)


def test_signed_decision_record_can_be_verified(tmp_path: Path) -> None:
    """The saved Base64 body and signature verify without any private key."""
    app, _device, approval, settings = _signed_decision_app(tmp_path)
    payload = _decision_payload()
    body = json.dumps(payload).encode("utf-8")

    response = _signed_post_decision(app, approval, payload, "decision-nonce-0001")

    assert response.status_code == 200
    record = json.loads((settings.state_dir / "decisions" / f"{ORDER_ID}.json").read_text(encoding="utf-8"))
    assert base64.b64decode(record["body_base64"]) == body
    signed_text = canonical_request(record["method"], record["path"], record["time"], record["nonce"], body)
    assert verify_signature(_public_key(approval), record["signature"], signed_text) is True
    assert set(record) == {
        "id",
        "decision",
        "plan",
        "groups",
        "plan_sha256",
        "device_id",
        "decided_at",
        "method",
        "path",
        "time",
        "nonce",
        "body_base64",
        "signature",
    }


def test_decision_requires_the_approval_key(tmp_path: Path) -> None:
    """A valid device-key signature cannot save an approval decision."""
    app, device, _approval, settings = _signed_decision_app(tmp_path)

    response = _signed_post_decision(app, device, _decision_payload(), "decision-nonce-0001", key_id="device")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    assert not (settings.state_dir / "decisions").exists()


@pytest.mark.parametrize("order_id", ["../escape", 123])
def test_save_decision_rejects_an_unsafe_id(tmp_path: Path, order_id: object) -> None:
    """A decision id cannot escape the private decisions directory."""
    with pytest.raises(ValueError, match="invalid decision id"):
        save_decision(tmp_path / "state", {"id": order_id})

    assert not (tmp_path / "state").exists()


def test_decision_leaves_planner_files_untouched(tmp_path: Path) -> None:
    """Saving a decision never changes queue, plan or dispatcher hold files."""
    bots_dir = _write_decision_order(tmp_path)
    hold = bots_dir / "bot-planner" / "planner-dispatch.hold"
    hold.write_text("keep\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in bots_dir.rglob("*") if path.is_file()}
    app, _ = _decision_app(tmp_path)

    response = _post_decision(app, _decision_payload())

    after = {path: path.read_bytes() for path in bots_dir.rglob("*") if path.is_file()}
    assert response.status_code == 200
    assert after == before
