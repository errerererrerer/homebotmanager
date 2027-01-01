"""Safe model switching commands and background job endpoints."""

import os
import subprocess
import threading
from pathlib import Path
from typing import TextIO, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .config import ModelConfig
from .jobs import JobFailure, JobManager
from .audit import AuditWriter
from .model_switch import ModelSwitchService, SwitchPlan
from .security import DEVICE_HEADER
from .status import CommandRunner


def mode_command(mode: str, models: tuple[ModelConfig, ...]) -> list[str]:
    """Return the exact configured argument list for a model id."""
    for model in models:
        if model.id == mode:
            return list(model.command)
    raise ValueError("invalid mode")


def _open_output(path: Path) -> TextIO:
    """Open a truncated UTF-8 output stream with private permissions."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    stream: TextIO | None = None
    try:
        stream = cast(TextIO, os.fdopen(descriptor, "r+", encoding="utf-8", errors="replace"))
        try:
            os.fchmod(stream.fileno(), 0o600)
        except OSError:
            stream.close()
            raise
        return stream
    finally:
        if stream is None:
            os.close(descriptor)


def _output_reason(output: TextIO) -> str:
    """Read the final 4000 characters without failing on invalid UTF-8."""
    output.flush()
    output.seek(0)
    return output.read()[-4000:]


class ModeSwitcher:
    """Serialize one file-backed model switch through the job manager."""

    def __init__(
        self,
        jobs: JobManager,
        state_dir: Path,
        runner: CommandRunner,
        audit: AuditWriter | None = None,
        switch_service: ModelSwitchService | None = None,
    ) -> None:
        """Store injected dependencies and the per-switcher busy state."""
        self._jobs = jobs
        self._state_dir = state_dir
        self._runner = runner
        self._audit = audit
        self._switch_service = switch_service
        self._lock = threading.Lock()
        self._busy = False

    def _release(self) -> None:
        """Release the busy marker while holding the switcher lock."""
        with self._lock:
            self._busy = False

    def _run(self, plan: SwitchPlan, output: TextIO) -> dict[str, object]:
        """Run one resolved plan and close its output before releasing busy state."""
        try:
            if self._switch_service is not None:
                self._switch_service.run(plan)
            if plan.command is not None:
                completed = self._runner(
                    list(plan.command),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                if completed.returncode != 0:
                    raise JobFailure("script failed", _output_reason(output))
            return {}
        finally:
            try:
                output.close()
            finally:
                self._release()

    def start(
        self,
        mode: str,
        device_id: str,
        models: tuple[ModelConfig, ...],
    ) -> str:
        """Open the output file and submit one owned switching worker."""
        if self._switch_service is None:
            command = mode_command(mode, models)
            plan = SwitchPlan(command=tuple(command), target=None, previous=None)
        else:
            plan = self._switch_service.resolve(mode, models)
        with self._lock:
            if self._busy:
                raise HTTPException(status_code=409, detail="switch already running")
            self._busy = True

        output = None
        submitted = False
        try:
            if self._audit is not None:
                self._audit(device_id, "mode", mode, "requested")
            output = _open_output(self._state_dir / "mode-output.log")
            job_id = self._jobs.submit(device_id, lambda: self._run(plan, output))
            submitted = True
            return job_id
        finally:
            if not submitted:
                try:
                    if output is not None:
                        output.close()
                finally:
                    self._release()

    def result(self, device_id: str, job_id: str) -> dict[str, object] | None:
        """Return only the owned job's public status and safe failure fields."""
        job = self._jobs.get(device_id, job_id)
        if job is None:
            return None
        response: dict[str, object] = {"status": job.status}
        if job.detail is not None:
            response["detail"] = job.detail
        if job.reason is not None:
            response["reason"] = job.reason
        return response


class ModeRequest(BaseModel):
    """Validate the model id field in JSON requests."""

    mode: str


def create_router(
    switcher: ModeSwitcher,
    models: tuple[ModelConfig, ...],
) -> APIRouter:
    """Create mode endpoints with all dependencies supplied by the switcher."""
    router = APIRouter()

    @router.post("/v1/mode", status_code=202)
    def post_mode(payload: ModeRequest, request: Request) -> dict[str, str]:
        """Start one switching job or map an output-file error to a safe 500."""
        try:
            job_id = switcher.start(payload.mode, request.headers[DEVICE_HEADER], models=models)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid request") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail="internal error") from exc
        return {"job_id": job_id}

    @router.get("/v1/mode/{job_id}")
    def get_mode(job_id: str, request: Request) -> dict[str, object]:
        """Return an owned job result or one generic not-found response."""
        result = switcher.result(request.headers[DEVICE_HEADER], job_id)
        if result is None:
            raise HTTPException(status_code=404, detail="not found")
        return result

    return router
