"""Tests for in-memory background jobs."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from homebotmanager.jobs import Job, JobFailure, JobManager


def _wait_for_job(manager: JobManager, device_id: str, job_id: str, status: str) -> Job:
    """Wait until a job reaches the requested public status."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        job = manager.get(device_id, job_id)
        if job is not None and job.status == status:
            return job
        time.sleep(0.001)
    raise AssertionError(f"job {job_id} did not reach {status}")


def test_submit_completes_with_worker_result() -> None:
    """A submitted worker publishes its exact successful result."""
    manager = JobManager()

    job_id = manager.submit("phone", lambda: {"answer": 42})

    assert _wait_for_job(manager, "phone", job_id, "done") == Job(
        job_id=job_id,
        device_id="phone",
        status="done",
        result={"answer": 42},
    )


def test_job_failure_preserves_safe_detail_and_reason() -> None:
    """An explicit job failure keeps only its safe detail and reason."""
    manager = JobManager()

    def worker() -> dict[str, object]:
        """Raise the planned safe job failure."""
        raise JobFailure("script failed", "reason text")

    job_id = manager.submit("phone", worker)

    assert _wait_for_job(manager, "phone", job_id, "failed") == Job(
        job_id=job_id,
        device_id="phone",
        status="failed",
        detail="script failed",
        reason="reason text",
    )


def test_ordinary_exception_is_sanitized_and_logged_by_type_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An ordinary worker exception never exposes its message."""
    manager = JobManager()
    secret = "private worker failure"

    def worker() -> dict[str, object]:
        """Raise an ordinary exception containing private text."""
        raise RuntimeError(secret)

    with caplog.at_level(logging.ERROR, logger="homebotmanager.jobs"):
        job_id = manager.submit("phone", worker)
        job = _wait_for_job(manager, "phone", job_id, "failed")

    assert job == Job(job_id=job_id, device_id="phone", status="failed", detail="internal error")
    assert caplog.messages == ["RuntimeError"]
    assert secret not in caplog.text
    assert secret not in repr(job)


def test_job_ids_are_unique_32_character_tokens() -> None:
    """Each submission returns a distinct token with the planned length."""
    manager = JobManager()

    first = manager.submit("phone", lambda: {})
    second = manager.submit("phone", lambda: {})

    assert len(first) == 32
    assert len(second) == 32
    assert first != second


def test_get_enforces_ownership_and_a_new_manager_is_empty() -> None:
    """Only the owner can read a job, and a new manager has no old jobs."""
    manager = JobManager()
    job_id = manager.submit("phone", lambda: {"value": 1})
    expected = Job(job_id=job_id, device_id="phone", status="done", result={"value": 1})

    assert _wait_for_job(manager, "phone", job_id, "done") == expected
    assert manager.get("other-phone", job_id) is None
    assert manager.get("phone", "unknown-job") is None
    assert JobManager().get("phone", job_id) is None


def test_submit_exposes_waiting_job_and_daemon_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """A job is waiting before its daemon thread starts."""
    manager = JobManager()
    thread = Mock()
    thread_factory = Mock(return_value=thread)
    monkeypatch.setattr("homebotmanager.jobs.threading.Thread", thread_factory)

    job_id = manager.submit("phone", lambda: {})

    assert manager.get("phone", job_id) == Job(job_id=job_id, device_id="phone", status="waiting")
    assert thread_factory.call_args.kwargs["daemon"] is True
    thread.start.assert_called_once_with()


def test_submit_removes_waiting_job_when_thread_start_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A thread start failure removes the waiting snapshot and propagates."""
    manager = JobManager()
    thread = Mock()
    thread.start.side_effect = RuntimeError("start failed")
    thread_factory = Mock(return_value=thread)
    monkeypatch.setattr("homebotmanager.jobs.threading.Thread", thread_factory)

    with pytest.raises(RuntimeError, match="start failed"):
        manager.submit("phone", lambda: {})

    job_id = thread_factory.call_args.kwargs["args"][1]
    assert manager.get("phone", job_id) is None


def test_running_snapshot_and_daemon_worker_are_observable() -> None:
    """A blocked worker is visible as running and executes as a daemon."""
    manager = JobManager()
    started = threading.Event()
    release = threading.Event()
    daemon_flags: list[bool] = []

    def worker() -> dict[str, object]:
        """Block until the test observes the running snapshot."""
        daemon_flags.append(threading.current_thread().daemon)
        started.set()
        release.wait(timeout=2)
        return {"finished": True}

    job_id = manager.submit("phone", worker)
    try:
        assert started.wait(timeout=2) is True
        assert manager.get("phone", job_id) == Job(job_id=job_id, device_id="phone", status="running")
    finally:
        release.set()

    assert _wait_for_job(manager, "phone", job_id, "done") == Job(
        job_id=job_id,
        device_id="phone",
        status="done",
        result={"finished": True},
    )
    assert daemon_flags == [True]


def test_finished_jobs_are_evicted_in_fifo_order() -> None:
    """Only the newest hundred finished jobs remain after the limit is exceeded."""
    manager = JobManager()
    job_ids: list[str] = []

    for index in range(101):
        job_id = manager.submit("phone", lambda index=index: {"index": index})
        job_ids.append(job_id)
        _wait_for_job(manager, "phone", job_id, "done")

    assert manager.get("phone", job_ids[0]) is None
    assert manager.get("phone", job_ids[1]) == Job(
        job_id=job_ids[1], device_id="phone", status="done", result={"index": 1}
    )
    assert manager.get("phone", job_ids[-1]) == Job(
        job_id=job_ids[-1], device_id="phone", status="done", result={"index": 100}
    )


def test_negative_finished_limit_is_rejected() -> None:
    """A negative retention limit is rejected instead of corrupting eviction."""
    with pytest.raises(ValueError, match="max_finished must be non-negative"):
        JobManager(max_finished=-1)


def test_concurrent_submit_and_get_are_synchronized() -> None:
    """Concurrent submissions and reads preserve exact owned snapshots."""
    manager = JobManager()
    started = threading.Event()
    release = threading.Event()
    barrier = threading.Barrier(5)

    def blocked_worker() -> dict[str, object]:
        """Keep the original job running during concurrent reads."""
        started.set()
        release.wait(timeout=2)
        return {"blocked": True}

    original_id = manager.submit("phone", blocked_worker)
    assert started.wait(timeout=2) is True

    def submit_and_read(index: int) -> tuple[str, Job | None]:
        """Submit one job and read the blocked original job."""
        barrier.wait(timeout=2)
        new_id = manager.submit(f"phone-{index}", lambda: {"index": index})
        return new_id, manager.get("phone", original_id)

    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(submit_and_read, index) for index in range(4)]
            barrier.wait(timeout=2)
            results = [future.result(timeout=2) for future in futures]
        expected_running = Job(job_id=original_id, device_id="phone", status="running")
        assert [snapshot for _, snapshot in results] == [expected_running] * 4
    finally:
        release.set()

    assert _wait_for_job(manager, "phone", original_id, "done") == Job(
        job_id=original_id, device_id="phone", status="done", result={"blocked": True}
    )
    for index, (new_id, _snapshot) in enumerate(results):
        assert _wait_for_job(manager, f"phone-{index}", new_id, "done") == Job(
            job_id=new_id, device_id=f"phone-{index}", status="done", result={"index": index}
        )


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
def test_base_exception_finalizes_and_evicts(
    monkeypatch: pytest.MonkeyPatch, exception_type: type[BaseException]
) -> None:
    """Base exceptions propagate while final failure and FIFO eviction still happen."""
    manager = JobManager(max_finished=1)
    first_id = manager.submit("phone", lambda: {"first": True})
    assert _wait_for_job(manager, "phone", first_id, "done") == Job(
        job_id=first_id, device_id="phone", status="done", result={"first": True}
    )
    hook_calls: list[tuple[type[BaseException], BaseException]] = []
    hook_called = threading.Event()

    def hook(args: threading.ExceptHookArgs) -> None:
        """Record the exception that escaped the worker thread."""
        hook_calls.append((args.exc_type, args.exc_value))
        hook_called.set()

    monkeypatch.setattr(threading, "excepthook", hook)

    def worker() -> dict[str, object]:
        """Raise the parameterized non-Exception worker failure."""
        raise exception_type("private base failure")

    failed_id = manager.submit("phone", worker)

    assert hook_called.wait(timeout=2) is True
    assert manager.get("phone", first_id) is None
    assert manager.get("phone", failed_id) == Job(
        job_id=failed_id, device_id="phone", status="failed", detail="internal error"
    )
    assert [call[0] for call in hook_calls] == [exception_type]
