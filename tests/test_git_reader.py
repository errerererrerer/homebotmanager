"""Tests for the limits and the cleanup of Git runs."""

import sys
import time
from pathlib import Path

import pytest

from roost.config import RepoConfig
from roost.git_reader import MAX_OUTPUT_BYTES, GitError, GitTooLarge, run_git


def _program(tmp_path: Path, code: str) -> RepoConfig:
    """Return a repository whose Git command is a small Python program."""
    return RepoConfig(name="demo", path=str(tmp_path), git=(sys.executable, "-c", code))


@pytest.mark.parametrize(("extra", "error"), [(0, None), (1, GitTooLarge)])
def test_output_limit_is_exact(tmp_path: Path, extra: int, error: type[Exception] | None) -> None:
    """Output at the limit is accepted and one more byte is not."""
    config = _program(tmp_path, f"import sys; sys.stdout.write('x' * {MAX_OUTPUT_BYTES + extra})")
    if error is None:
        assert len(run_git(config, [])) == MAX_OUTPUT_BYTES
    else:
        with pytest.raises(error):
            run_git(config, [])


def test_silent_program_is_stopped_with_its_children(tmp_path: Path) -> None:
    """A timeout kills the program and everything it started."""
    child = f"import time, os; open({str(tmp_path / 'child')!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    config = _program(tmp_path, f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])")
    started = time.monotonic()
    with pytest.raises(GitError):
        run_git(config, [], timeout=1.5)
    assert time.monotonic() - started < 10
    pid = int((tmp_path / "child").read_text(encoding="utf-8"))
    for _ in range(50):
        state = Path(f"/proc/{pid}/stat")
        if not state.exists() or state.read_text(encoding="utf-8").split(") ")[1][0] == "Z":
            break
        time.sleep(0.1)
    else:
        pytest.fail("the child is still running")


def test_program_that_closes_its_output_is_stopped(tmp_path: Path) -> None:
    """A program that finishes writing but does not exit is stopped as well."""
    with pytest.raises(GitError):
        run_git(_program(tmp_path, "import os, time; os.close(1); time.sleep(60)"), [], timeout=1)


def test_missing_and_failing_programs_are_reported(tmp_path: Path) -> None:
    """Errors never contain the command or the path."""
    for config in (RepoConfig("demo", str(tmp_path), ("/missing/git",)), _program(tmp_path, "raise SystemExit(3)")):
        with pytest.raises(GitError) as error:
            run_git(config, [])
        assert str(tmp_path) not in str(error.value) and "missing" not in str(error.value)
