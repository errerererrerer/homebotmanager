"""Tests for safe approval queue reading and its signed endpoint."""

import base64
import hashlib
import json
import logging
import os
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient

from homebotmanager.app import create_app
from homebotmanager.approvals import ApprovalGroup, ApprovalOrder, ApprovalReader, create_router
from homebotmanager.approvals import _parse_plan, _read_file
from homebotmanager.config import Settings
from homebotmanager.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from homebotmanager.store import Phone, save_phone

ORDER_ID = "12345678-123456"
PLAN_NAME = "plan-test.md"
PLAN_TEXT = """# Plan
## Group 1 — First group
**Goal:** first description
## Group 4a — Second group
**Purpose:** second description
"""
DEEP_JSON = b'{"plan":"plan-test.md","groups":["1","4a"],"extra":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}"


def _write_order(tmp_path: Path, plan: str = PLAN_NAME, groups: tuple[str, ...] = ("1", "4a")) -> tuple[Path, Path]:
    """Write one valid queued order and its referenced plan."""
    queue = tmp_path / "bots" / "bot-planner" / "queue"
    plans = tmp_path / "bots" / "bot-planner" / "plans"
    queue.mkdir(parents=True)
    plans.mkdir(parents=True)
    order = {"plan": plan, "groups": list(groups)}
    (queue / f"{ORDER_ID}.json").write_text(json.dumps(order), encoding="utf-8")
    (queue / f"{ORDER_ID}.status").write_text("waiting: approval\n", encoding="utf-8")
    (plans / plan).write_text(PLAN_TEXT, encoding="utf-8")
    return queue, plans


def _expected_order() -> ApprovalOrder:
    """Build the exact public order represented by the valid fixture."""
    plan_bytes = PLAN_TEXT.encode("utf-8")
    return ApprovalOrder(
        id=ORDER_ID,
        plan=PLAN_NAME,
        group_ids=("1", "4a"),
        groups=(
            ApprovalGroup(id="1", title="First group"),
            ApprovalGroup(id="4a", title="Second group"),
        ),
        summary=("first description", "second description"),
        plan_sha256=hashlib.sha256(plan_bytes).hexdigest(),
        plan_bytes=plan_bytes,
    )


def _assert_rejected(reader: ApprovalReader, caplog: pytest.LogCaptureFixture, message: str) -> None:
    """Check that an order is absent and its warning is logged."""
    with caplog.at_level(logging.WARNING, logger="homebotmanager.approvals"):
        assert reader.get(ORDER_ID) is None
        assert not reader.list()
    assert message in caplog.text


def test_reader_returns_the_exact_order_and_plan_digest(tmp_path: Path) -> None:
    """A valid waiting order preserves its fields, groups and same-byte digest."""
    _write_order(tmp_path)
    reader = ApprovalReader(tmp_path / "bots")
    expected = _expected_order()

    assert reader.get(ORDER_ID) == expected
    assert reader.list() == [expected]


def test_router_returns_only_the_public_approval_fields(tmp_path: Path) -> None:
    """The GET router serializes groups and summaries without raw plan bytes."""
    _write_order(tmp_path)
    app = FastAPI()
    app.include_router(create_router(ApprovalReader(tmp_path / "bots")))

    with TestClient(app) as client:
        response = client.get("/v1/approvals")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": ORDER_ID,
            "plan": PLAN_NAME,
            "groups": [
                {"id": "1", "title": "First group"},
                {"id": "4a", "title": "Second group"},
            ],
            "summary": ["first description", "second description"],
            "plan_sha256": hashlib.sha256(PLAN_TEXT.encode("utf-8")).hexdigest(),
        }
    ]


def _public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Encode a generated public key in the server's signing format."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


def _approval_app(tmp_path: Path) -> tuple[FastAPI, ec.EllipticCurvePrivateKey]:
    """Create the real application with one paired phone and its device key."""
    settings = Settings(host="127.0.0.1", port=8650, bots_dir=tmp_path / "bots", state_dir=tmp_path / "state")
    device = ec.generate_private_key(ec.SECP256R1())
    approval = ec.generate_private_key(ec.SECP256R1())
    save_phone(
        settings.state_dir,
        Phone("approval-phone", _public_key(device), _public_key(approval), "Approval phone"),
    )
    return create_app(settings), device


def _signed_approvals_headers(private_key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    """Sign an empty-body GET for the approvals route."""
    timestamp = int(time.time())
    nonce = "approvals-nonce-0001"
    signature = private_key.sign(
        canonical_request("GET", "/v1/approvals", timestamp, nonce, b""),
        ec.ECDSA(hashes.SHA256()),
    )
    return {
        DEVICE_HEADER: "approval-phone",
        KEY_HEADER: "device",
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
    }


def test_composed_app_authenticates_and_serves_approvals(tmp_path: Path) -> None:
    """The composed application exposes the reader only after a valid signature."""
    _write_order(tmp_path)
    app, private_key = _approval_app(tmp_path)

    with TestClient(app) as client:
        response = client.get("/v1/approvals", headers=_signed_approvals_headers(private_key))

    assert response.status_code == 200
    assert response.json()[0]["id"] == ORDER_ID


def test_approvals_without_signature_are_unauthorized(tmp_path: Path) -> None:
    """The new GET route remains behind the existing global authentication."""
    app, _ = _approval_app(tmp_path)

    with TestClient(app) as client:
        response = client.get("/v1/approvals")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_plan_parser_uses_layout_instead_of_language_words(tmp_path: Path) -> None:
    """Arbitrary header words and bold labels produce the same parsed groups."""
    _write_order(tmp_path)
    plan_path = tmp_path / "bots" / "bot-planner" / "plans" / PLAN_NAME
    changed = PLAN_TEXT.replace("Group", "Section").replace("Goal", "Objective").replace("Purpose", "Reason")
    plan_path.write_text(changed, encoding="utf-8")
    expected = _expected_order()

    order = ApprovalReader(tmp_path / "bots").get(ORDER_ID)

    assert order is not None
    assert (order.groups, order.summary) == (expected.groups, expected.summary)
    assert order.plan_sha256 == hashlib.sha256(changed.encode("utf-8")).hexdigest()


def test_summary_is_truncated_and_an_unlabelled_group_is_empty(tmp_path: Path) -> None:
    """Descriptions stop at 300 characters and plain text is not a label."""
    _, plans = _write_order(tmp_path)
    long_text = "x" * 301
    (plans / PLAN_NAME).write_text(
        f"## Group 1 — First group\n\n**Goal:** {long_text}\n" "## Group 4a — Second group\nplain text\n",
        encoding="utf-8",
    )

    order = ApprovalReader(tmp_path / "bots").get(ORDER_ID)

    assert order is not None
    assert order.summary == ("x" * 300, "")


@pytest.mark.parametrize("plan", ["bad.md", "../plan-test.md", "plan-Test.md"])
def test_invalid_plan_names_are_skipped_with_a_warning(
    tmp_path: Path, plan: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Unsafe or malformed plan names never reach the filesystem read."""
    _write_order(tmp_path, plan=plan)
    reader = ApprovalReader(tmp_path / "bots")

    _assert_rejected(reader, caplog, "Skipping approval order")


@pytest.mark.parametrize("groups", [(), tuple(str(index) for index in range(11)), ("bad/id",)])
def test_invalid_group_lists_are_skipped_with_a_warning(
    tmp_path: Path, groups: tuple[str, ...], caplog: pytest.LogCaptureFixture
) -> None:
    """Zero, eleven and malformed group identifiers invalidate one order."""
    _write_order(tmp_path, groups=groups)
    reader = ApprovalReader(tmp_path / "bots")

    _assert_rejected(reader, caplog, "Skipping approval order")


@pytest.mark.parametrize("raw", [b"{", b"[]", b"\xff", DEEP_JSON])
def test_bad_order_json_is_skipped_with_a_warning(tmp_path: Path, raw: bytes, caplog: pytest.LogCaptureFixture) -> None:
    """Malformed, non-object, non-UTF-8 and deeply nested JSON are harmless."""
    queue, _ = _write_order(tmp_path)
    (queue / f"{ORDER_ID}.json").write_bytes(raw)
    reader = ApprovalReader(tmp_path / "bots")

    _assert_rejected(reader, caplog, "Skipping approval order")


def test_exists_accepts_a_waiting_order(tmp_path: Path) -> None:
    """A waiting order with valid JSON has a regular queue file."""
    _write_order(tmp_path)
    reader = ApprovalReader(tmp_path / "bots")
    assert reader.exists(ORDER_ID) is True
    assert reader.exists("bad") is False
    assert reader.exists("99999999-999999") is False


def test_exists_accepts_a_non_waiting_order(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A valid queue file exists after the order is no longer waiting."""
    queue, _ = _write_order(tmp_path)
    (queue / f"{ORDER_ID}.status").write_text("done\n", encoding="utf-8")
    reader = ApprovalReader(tmp_path / "bots")
    assert reader.exists(ORDER_ID) is True
    _assert_rejected(reader, caplog, "not waiting")


def test_exists_accepts_a_damaged_order(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A regular queue file exists even when its JSON is damaged."""
    queue, _ = _write_order(tmp_path)
    (queue / f"{ORDER_ID}.json").write_text("not json", encoding="utf-8")
    reader = ApprovalReader(tmp_path / "bots")
    assert reader.exists(ORDER_ID) is True
    _assert_rejected(reader, caplog, "Skipping approval order")


@pytest.mark.parametrize(
    ("target", "kind"),
    [
        ("plan", "directory"),
        ("plan", "symlink"),
        ("plan", "fifo"),
        ("plan", "oversize"),
        ("plan", "missing"),
        ("plan", "noheader"),
        ("queue", "directory"),
        ("queue", "symlink"),
        ("queue", "fifo"),
    ],
)
def test_unsafe_files_are_skipped_without_hanging(
    tmp_path: Path, target: str, kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Directories, links, pipes, oversized and missing plans are harmless."""
    queue, plans = _write_order(tmp_path)
    path = queue / f"{ORDER_ID}.json" if target == "queue" else plans / PLAN_NAME
    path.unlink()
    if kind == "directory":
        path.mkdir()
    elif kind == "symlink":
        path.symlink_to("target")
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "oversize":
        path.write_bytes(b"x" * (1024 * 1024 + 1))
    elif kind == "noheader":
        path.write_text("plain text\n", encoding="utf-8")
    reader = ApprovalReader(tmp_path / "bots")

    with caplog.at_level(logging.WARNING, logger="homebotmanager.approvals"):
        order = reader.get(ORDER_ID)
        listed = reader.list()

    assert order is None
    assert not listed
    assert "Skipping approval" in caplog.text
    if target == "queue":
        assert reader.exists(ORDER_ID) is False


def test_missing_queue_and_invalid_id_are_safe(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """An absent queue is empty and an invalid queue name is only logged."""
    assert not ApprovalReader(tmp_path / "missing").list()
    queue, _ = _write_order(tmp_path)
    (queue / "bad.json").write_text("{}", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="homebotmanager.approvals"):
        listed = ApprovalReader(tmp_path / "bots").list()

    assert listed == [_expected_order()]
    assert "invalid id" in caplog.text


def test_bad_plan_does_not_make_the_http_endpoint_fail(tmp_path: Path) -> None:
    """A malformed plan is omitted from a successful empty HTTP list."""
    _, plans = _write_order(tmp_path)
    (plans / PLAN_NAME).write_text("no group header\n", encoding="utf-8")
    app = FastAPI()
    app.include_router(create_router(ApprovalReader(tmp_path / "bots")))

    with TestClient(app) as client:
        response = client.get("/v1/approvals")

    assert (response.status_code, response.json()) == (200, [])


def test_read_file_rejects_an_oversized_file(tmp_path: Path) -> None:
    """The bounded reader exposes its exact size refusal for direct verification."""
    path = tmp_path / "large"
    path.write_bytes(b"x" * (1024 * 1024 + 1))

    with pytest.raises(ValueError, match="approval file is too large"):
        _read_file(path)


def test_plan_parser_rejects_a_duplicate_group_header() -> None:
    """Duplicate headers are refused instead of choosing an ambiguous title."""
    plan = (PLAN_TEXT + "## Group 1 — Duplicate\n").encode("utf-8")

    with pytest.raises(ValueError, match="duplicate group header"):
        _parse_plan(plan, ("1", "4a"))
