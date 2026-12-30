"""Persistent, single-use approval decisions."""

import base64
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Annotated, Literal, cast

from fastapi import APIRouter, HTTPException, Request
from fastapi import Path as FastAPIPath
from pydantic import BaseModel

from .approvals import ApprovalOrder, ApprovalReader, _ORDER_ID
from .audit import AuditWriter
from .security import DEVICE_HEADER, NONCE_HEADER, SIGNATURE_HEADER, TIME_HEADER, _request_path
from .store import _fdopen


class DecisionRequest(BaseModel):
    """Validate the decision and the order snapshot submitted by a phone."""

    decision: Literal["approve", "reject"]
    plan: str
    groups: list[str]
    plan_sha256: str


def decision_record(
    order: ApprovalOrder,
    payload: DecisionRequest,
    request: Request,
    device_id: str,
    decided_at: int,
) -> dict[str, object]:
    """Build a decision record with everything needed to verify its signature."""
    body = cast(bytes, request.state.body)
    return {
        "id": order.id,
        "decision": payload.decision,
        "plan": payload.plan,
        "groups": payload.groups,
        "plan_sha256": payload.plan_sha256,
        "device_id": device_id,
        "decided_at": decided_at,
        "method": request.method,
        "path": _request_path(request),
        "time": int(request.headers[TIME_HEADER]),
        "nonce": request.headers[NONCE_HEADER],
        "body_base64": base64.b64encode(body).decode("ascii"),
        "signature": request.headers[SIGNATURE_HEADER],
    }


def save_decision(state_dir: Path, record: dict[str, object]) -> bool:
    """Create one decision without replacing an existing decision file."""
    order_id = record.get("id")
    if not isinstance(order_id, str) or _ORDER_ID.fullmatch(order_id) is None:
        raise ValueError("invalid decision id")
    decisions_dir = state_dir / "decisions"
    decisions_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    decisions_dir.chmod(0o700)
    target_path = decisions_dir / f"{order_id}.json"
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{order_id}.", dir=decisions_dir)
    temporary_path = Path(temporary_name)
    try:
        with _fdopen(descriptor, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary_path, target_path)
        except FileExistsError:
            return False
        return True
    finally:
        temporary_path.unlink(missing_ok=True)


def create_decision_router(reader: ApprovalReader, state_dir: Path, audit: AuditWriter | None = None) -> APIRouter:
    """Create the signed decision endpoint with an injected order reader."""
    router = APIRouter()

    @router.post("/v1/approvals/{id}")
    def post_decision(
        request: Request,
        payload: DecisionRequest,
        order_id: Annotated[str, FastAPIPath(alias="id")],
    ) -> dict[str, str]:
        """Validate the current order and save one exclusive decision."""
        if not reader.exists(order_id):
            raise HTTPException(status_code=404, detail="not found")
        order = reader.get(order_id)
        if order is None:
            raise HTTPException(status_code=409, detail="not waiting")
        if (
            order.plan != payload.plan
            or list(order.group_ids) != payload.groups
            or order.plan_sha256 != payload.plan_sha256
        ):
            raise HTTPException(status_code=409, detail="order changed")
        device_id = request.headers[DEVICE_HEADER]
        record = decision_record(order, payload, request, device_id, int(time.time()))
        try:
            if audit is not None:
                audit(device_id, "approval", order_id, "requested")
            saved = save_decision(state_dir, record)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        if not saved:
            raise HTTPException(status_code=409, detail="already decided")
        return {"status": "ok"}

    return router
