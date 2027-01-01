"""Bounded and read-only runs of Git in the configured repositories."""

import os
import selectors
import signal
import subprocess
import time
from collections.abc import Sequence
from contextlib import suppress

from .config import RepoConfig

MAX_OUTPUT_BYTES = 5 * 1024 * 1024
GIT_TIMEOUT_SECONDS = 10.0

# A bot can change the repository, so none of its settings may start a program or reach the network.
_SAFE_OPTIONS = (
    "--no-optional-locks",
    "--no-pager",
    "--literal-pathspecs",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "log.showSignature=false",
    "-c",
    "protocol.allow=never",
)


class GitError(Exception):
    """Git is unavailable, failed or took too long."""


class GitTooLarge(GitError):
    """Git returned more data than the server accepts."""


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Kill an unreaped process together with everything it started."""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _collect(process: subprocess.Popen[bytes], deadline: float, limit: int) -> bytes:
    """Read the whole output within the time and size limits."""
    assert process.stdout is not None
    chunks: list[bytes] = []
    size = 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise GitError("git timed out")
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                return b"".join(chunks)
            size += len(chunk)
            if size > limit:
                raise GitTooLarge("git output is too large")
            chunks.append(chunk)


def run_git(
    repo: RepoConfig,
    arguments: Sequence[str | bytes],
    timeout: float = GIT_TIMEOUT_SECONDS,
    limit: int = MAX_OUTPUT_BYTES,
) -> bytes:
    """Run one read-only Git command and return its bounded output."""
    command = [*repo.git, "-C", repo.path, *_SAFE_OPTIONS, *arguments]
    deadline = time.monotonic() + timeout
    try:
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            try:
                output = _collect(process, deadline, limit)
                code = process.wait(max(0.1, deadline - time.monotonic()))
            except (GitError, OSError, subprocess.TimeoutExpired):
                _stop(process)
                raise
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError("git is unavailable") from exc
    if code != 0:
        raise GitError("git failed")
    return output
