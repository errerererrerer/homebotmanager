"""In-memory background jobs with ownership and safe result snapshots."""

import logging
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    """Immutable public snapshot of one background job."""

    job_id: str
    device_id: str
    status: str
    result: dict[str, object] | None = None
    detail: str | None = None
    reason: str | None = None


class JobFailure(Exception):
    """A worker failure with a safe public detail and optional reason."""

    def __init__(self, detail: str, reason: str | None = None) -> None:
        """Store the safe failure fields without adding private diagnostics."""
        super().__init__(detail)
        self.detail = detail
        self.reason = reason


class _WorkerFailureContext:
    """Suppress ordinary worker exceptions while logging only their type."""

    def __enter__(self) -> None:
        """Enter the worker failure context."""

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        """Log an ordinary exception type and suppress only Exception subclasses."""
        if exc_type is None or exc_value is None or traceback is None:
            return False
        if issubclass(exc_type, Exception):
            _LOGGER.error("%s", type(exc_value).__name__)
            return True
        return False


class JobManager:
    """Run workers in daemon threads and expose their current snapshots."""

    def __init__(self, max_finished: int = 100) -> None:
        """Create an empty in-memory job manager."""
        if max_finished < 0:
            raise ValueError("max_finished must be non-negative")
        self._max_finished = max_finished
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._finished: OrderedDict[str, None] = OrderedDict()

    def submit(self, device_id: str, worker: Callable[[], dict[str, object]], job_id: str | None = None) -> str:
        """Store and start one owned worker, returning its generated or supplied identifier."""
        if job_id is None:
            job_id = secrets.token_hex(16)
        with self._lock:
            started = False
            try:
                self._jobs[job_id] = Job(job_id=job_id, device_id=device_id, status="waiting")
                thread = threading.Thread(target=self._run, args=(device_id, job_id, worker), daemon=True)
                thread.start()
                started = True
            finally:
                if not started:
                    self._jobs.pop(job_id, None)
        return job_id

    def get(self, device_id: str, job_id: str) -> Job | None:
        """Return a job snapshot only when both identifiers match its owner."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.device_id == device_id:
                return job
            return None

    def _run(self, device_id: str, job_id: str, worker: Callable[[], dict[str, object]]) -> None:
        """Execute one worker and publish its final snapshot."""
        with self._lock:
            self._jobs[job_id] = Job(job_id=job_id, device_id=device_id, status="running")
        final = Job(job_id=job_id, device_id=device_id, status="failed", detail="internal error")
        try:
            with _WorkerFailureContext():
                try:
                    result = worker()
                except JobFailure as exc:
                    final = Job(
                        job_id=job_id,
                        device_id=device_id,
                        status="failed",
                        detail=exc.detail,
                        reason=exc.reason,
                    )
                else:
                    final = Job(job_id=job_id, device_id=device_id, status="done", result=result)
        finally:
            with self._lock:
                self._jobs[job_id] = final
                self._finished[job_id] = None
                while len(self._finished) > self._max_finished:
                    oldest_id, _ = self._finished.popitem(last=False)
                    self._jobs.pop(oldest_id, None)
