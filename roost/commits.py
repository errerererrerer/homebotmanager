"""Read-only commit history and line changes of the configured Git repositories."""

import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Query

from .config import RepoConfig
from .git_reader import GitError, GitTooLarge, run_git
from .redaction import is_secret_path, redact_lines, redact_text

LOGGER = logging.getLogger(__name__)

_MAX_COMMITS = 50
_MAX_FILES = 300
_MAX_LINES = 500
_MAX_LINE_LENGTH = 1000
_MAX_BODY_LENGTH = 20000

_SHA = re.compile(r"[0-9a-f]{7,64}", flags=re.ASCII)
_MENTION = re.compile(r"\bcommit ([0-9a-f]{7,64}) \(([A-Za-z0-9._-]{1,64})\)", flags=re.ASCII)
_HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)", flags=re.DOTALL)
_STATUS = {"A": "added", "D": "deleted", "R": "renamed"}

_LOG = ("log", "-z", "--no-show-signature", "--no-notes", "--no-color", "--encoding=UTF-8")
_DIFF = ("diff-tree", "-r", "-M", "--no-commit-id", "--no-ext-diff", "--no-textconv", "--no-color", "--full-index")


class CommitNotFound(Exception):
    """The repository, commit or file is unknown or too old to be shown."""


@dataclass(frozen=True)
class Commit:
    """One commit with its secrets already hidden."""

    repo: str
    sha: str
    subject: str
    time: int
    parents: tuple[str, ...] = ()
    body: str = ""

    def summary(self) -> dict[str, object]:
        """Return the public fields used in the commit list."""
        return {"repo": self.repo, "sha": self.sha, "subject": self.subject, "time": self.time}


@dataclass(frozen=True)
class ChangedFile:
    """One file changed by a commit, with the raw names needed by Git."""

    path: bytes
    old_path: bytes | None
    status: str
    blobs: tuple[bytes, bytes]
    additions: int = 0
    deletions: int = 0
    binary: bool = False

    @property
    def hidden(self) -> bool:
        """Return whether the content of this file must never be sent."""
        names = (self.path, self.old_path or b"")
        return any(is_secret_path(_decode(name)) for name in names)

    def public(self, index: int) -> dict[str, object]:
        """Return the public description of this file."""
        return {
            "index": index,
            "path": _decode(self.path),
            "old_path": None if self.old_path is None else _decode(self.old_path),
            "status": self.status,
            "additions": self.additions,
            "deletions": self.deletions,
            "binary": self.binary,
            "hidden": self.hidden,
        }


@dataclass(frozen=True)
class DiffLine:
    """One line of a file change, with its line numbers."""

    kind: str
    old: int | None
    new: int | None
    text: str

    def public(self) -> dict[str, object]:
        """Return the public fields of this line, cut to the accepted length."""
        text = self.text
        if len(text) > _MAX_LINE_LENGTH:
            text = text[: _MAX_LINE_LENGTH - 3] + "..."
        return {"kind": self.kind, "old": self.old, "new": self.new, "text": text}


def _decode(value: bytes) -> str:
    """Decode text from Git, replacing bytes that are not valid UTF-8."""
    return value.decode("utf-8", "replace")


def _is_recent(repo: RepoConfig, timestamp: float) -> bool:
    """Return whether a time is not earlier than the configured start."""
    return repo.since is None or timestamp >= repo.since.timestamp()


def _list_repo(repo: RepoConfig) -> list[Commit]:
    """Read the newest visible commits of one repository."""
    output = run_git(repo, [*_LOG, "-n", str(_MAX_COMMITS), "--format=format:%H%x00%ct%x00%s", "HEAD", "--"])
    fields = output.split(b"\0")
    commits = []
    for sha, timestamp, subject in zip(fields[::3], fields[1::3], fields[2::3]):
        if _is_recent(repo, int(timestamp)):
            commits.append(Commit(repo.name, _decode(sha), redact_text(_decode(subject)), int(timestamp)))
    return commits


def list_commits(repos: Collection[RepoConfig]) -> list[Commit]:
    """Join the newest commits of all repositories, skipping unavailable ones."""
    commits: list[Commit] = []
    failed = 0
    for repo in repos:
        try:
            commits.extend(_list_repo(repo))
        except (GitError, ValueError):
            failed += 1
            LOGGER.warning("Commit history of one repository is unavailable")
    if repos and failed == len(repos):
        raise GitError("no repository is available")
    return sorted(commits, key=lambda commit: (-commit.time, commit.repo, commit.sha))[:_MAX_COMMITS]


def read_commit(repo: RepoConfig, sha: str) -> Commit:
    """Read the description of one commit that may be shown."""
    if _SHA.fullmatch(sha) is None:
        raise CommitNotFound
    try:
        output = run_git(repo, [*_LOG, "-n", "1", "--format=format:%H%x00%ct%x00%P%x00%s%x00%b", sha, "--"])
    except GitTooLarge:
        raise
    except GitError:
        # A working repository that does not know the commit is not an outage.
        run_git(repo, ["rev-parse", "--git-dir"])
        raise CommitNotFound from None
    fields = output.split(b"\0")
    # A branch or a tag can have a name that looks like a commit.
    if len(fields) < 5 or not fields[0].startswith(sha.encode("ascii")) or not _is_recent(repo, int(fields[1])):
        raise CommitNotFound
    return Commit(
        repo=repo.name,
        sha=_decode(fields[0]),
        subject=redact_text(_decode(fields[3])),
        time=int(fields[1]),
        parents=tuple(_decode(fields[2]).split()),
        body=redact_text(_decode(fields[4]).strip())[:_MAX_BODY_LENGTH],
    )


def _compared(commit: Commit) -> list[str]:
    """Return the compared versions: the first parent, or nothing for a first commit."""
    return [commit.parents[0], commit.sha] if commit.parents else ["--root", commit.sha]


def _parse_files(output: bytes) -> list[ChangedFile]:
    """Join the raw and the counted description of every changed file."""
    fields = iter(output.split(b"\0"))
    files: list[ChangedFile] = []
    counts: dict[bytes, tuple[bytes, bytes]] = {}
    for field in fields:
        if field.startswith(b":"):
            _, _, old_blob, new_blob, letter = field.split(b" ")
            status = _STATUS.get(_decode(letter[:1]), "modified")
            old_path = next(fields) if status == "renamed" else None
            files.append(ChangedFile(next(fields), old_path, status, (old_blob, new_blob)))
        elif field:
            added, deleted, path = field.split(b"\t", 2)
            if not path:
                next(fields)
                path = next(fields)
            counts[path] = (added, deleted)
    result = []
    for file in files:
        added, deleted = counts.get(file.path, (b"0", b"0"))
        result.append(
            ChangedFile(
                path=file.path,
                old_path=file.old_path,
                status=file.status,
                blobs=file.blobs,
                additions=0 if added == b"-" else int(added),
                deletions=0 if deleted == b"-" else int(deleted),
                binary=added == b"-",
            )
        )
    return result


def changed_files(repo: RepoConfig, commit: Commit) -> list[ChangedFile]:
    """Read all files changed by a commit, compared with its first parent."""
    output = run_git(repo, [*_DIFF, "-z", "--raw", "--no-abbrev", "--numstat", *_compared(commit), "--"])
    try:
        return _parse_files(output)
    except (ValueError, StopIteration) as exc:
        raise GitError("unexpected git output") from exc


@dataclass
class _Hunk:
    """One fragment of a patch that is being read."""

    lines: list[DiffLine]
    old: int
    new: int
    old_left: int
    new_left: int

    def add(self, raw: bytes) -> None:
        """Add one patch line and advance the line numbers."""
        mark, text = raw[:1], _decode(raw[1:].removesuffix(b"\r"))
        if mark == b"\\":
            return
        if mark == b"+":
            self.lines.append(DiffLine("added", None, self.new, text))
        elif mark == b"-":
            self.lines.append(DiffLine("removed", self.old, None, text))
        else:
            self.lines.append(DiffLine("context", self.old, self.new, text))
        if mark != b"+":
            self.old += 1
            self.old_left -= 1
        if mark != b"-":
            self.new += 1
            self.new_left -= 1

    def redacted(self) -> list[DiffLine]:
        """Return the lines of this fragment with their secrets hidden."""
        heading, *content = self.lines
        texts = redact_lines([line.text for line in content])
        # The heading repeats some earlier line, which is not a neighbour of the fragment.
        numbers, separator, context = heading.text.partition(" @@")
        title = numbers + separator + redact_lines([context])[0]
        return [
            DiffLine("hunk", None, None, title),
            *(DiffLine(line.kind, line.old, line.new, text) for line, text in zip(content, texts)),
        ]


def _start_hunk(raw: bytes) -> _Hunk | None:
    """Start a fragment when the line is a fragment heading."""
    match = _HUNK.fullmatch(raw)
    if match is None:
        return None
    old, old_count, new, new_count = (None if value is None else int(value) for value in match.groups()[:4])
    assert old is not None and new is not None
    return _Hunk(
        lines=[DiffLine("hunk", None, None, _decode(raw.removesuffix(b"\r")))],
        old=old,
        new=new,
        old_left=1 if old_count is None else old_count,
        new_left=1 if new_count is None else new_count,
    )


def parse_patch(output: bytes, blobs: tuple[bytes, bytes]) -> list[DiffLine]:
    """Return the lines of one file, chosen by its blobs when a patch has more files."""
    sections: list[tuple[bytes, list[DiffLine]]] = []
    hunk: _Hunk | None = None
    for raw in output.split(b"\n"):
        if hunk is not None and (hunk.old_left > 0 or hunk.new_left > 0):
            hunk.add(raw)
            continue
        if hunk is not None:
            sections[-1][1].extend(hunk.redacted())
            hunk = None
        if raw.startswith(b"diff --git "):
            sections.append((b"", []))
        elif raw.startswith(b"index ") and sections:
            sections[-1] = (raw.split(b" ")[1], sections[-1][1])
        elif sections:
            hunk = _start_hunk(raw)
    wanted = b"..".join(blobs)
    chosen = [lines for index, lines in sections if index == wanted] or [lines for _, lines in sections]
    return [line for lines in chosen for line in lines]


def file_lines(repo: RepoConfig, commit: Commit, file: ChangedFile) -> list[DiffLine]:
    """Read all line changes of one file that may be shown."""
    if file.hidden or file.binary or file.additions + file.deletions == 0:
        return []
    paths = [file.path] if file.old_path is None else [file.old_path, file.path]
    output = run_git(repo, [*_DIFF, "-p", "--unified=3", "--inter-hunk-context=0", *_compared(commit), "--", *paths])
    return parse_patch(output, file.blobs)


def mentioned_commit(text: str, timestamp: float, repos: Collection[RepoConfig]) -> dict[str, str] | None:
    """Return the commit named in the first line of a script message."""
    match = _MENTION.search(text.split("\n", 1)[0])
    if match is None:
        return None
    repo = next((repo for repo in repos if repo.name == match.group(2)), None)
    if repo is None or not _is_recent(repo, timestamp):
        return None
    return {"repo": repo.name, "sha": match.group(1)}


def create_router(repos: Sequence[RepoConfig]) -> APIRouter:
    """Create the signed commit history endpoints."""
    by_name = {repo.name: repo for repo in repos}
    router = APIRouter()

    def find(name: str, sha: str) -> tuple[RepoConfig, Commit, list[ChangedFile]]:
        """Read one commit with its files, or raise a sanitized HTTP error."""
        try:
            repo = by_name[name]
            commit = read_commit(repo, sha)
            return repo, commit, changed_files(repo, commit)
        except (KeyError, CommitNotFound):
            raise HTTPException(status_code=404, detail="not found") from None
        except (GitError, ValueError):
            raise HTTPException(status_code=503, detail="git error") from None

    @router.get("/v1/commits")
    def get_commits() -> dict[str, object]:
        """Return the newest commits of all repositories."""
        try:
            commits = list_commits(repos)
        except GitError:
            raise HTTPException(status_code=503, detail="git error") from None
        return {"commits": [commit.summary() for commit in commits], "available": bool(repos)}

    @router.get("/v1/commits/{repo}/{sha}")
    def get_commit(repo: str, sha: str) -> dict[str, object]:
        """Return one commit and the files it changed, without their lines."""
        _, commit, files = find(repo, sha)
        return {
            **commit.summary(),
            "body": commit.body,
            "additions": sum(file.additions for file in files),
            "deletions": sum(file.deletions for file in files),
            "files": [file.public(index) for index, file in enumerate(files[:_MAX_FILES])],
            "more_files": max(0, len(files) - _MAX_FILES),
        }

    @router.get("/v1/commits/{repo}/{sha}/files/{index}")
    def get_file(repo: str, sha: str, index: int, offset: int = Query(default=0, ge=0)) -> dict[str, object]:
        """Return one page of the changed lines of one file."""
        config, commit, files = find(repo, sha)
        if not 0 <= index < len(files):
            raise HTTPException(status_code=404, detail="not found")
        try:
            lines = file_lines(config, commit, files[index])
        except GitTooLarge:
            return {"lines": [], "next_offset": None, "too_large": True}
        except (GitError, ValueError):
            raise HTTPException(status_code=503, detail="git error") from None
        end = offset + _MAX_LINES
        return {
            "lines": [line.public() for line in lines[offset:end]],
            "next_offset": end if end < len(lines) else None,
            "too_large": False,
        }

    return router
