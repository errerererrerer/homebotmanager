"""Tests for commit history on real repositories created in temporary folders."""

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from roost.app import create_app
from roost.commits import (
    create_router,
    list_commits,
    mentioned_commit,
    parse_patch,
)
from roost.config import RepoConfig, Settings
from roost.git_reader import MAX_OUTPUT_BYTES
from roost.redaction import HIDDEN

_START = 1_800_000_000
_SECRET = "ghp_" + "Ab1" * 12


class Repo:
    """One real repository with a controlled clock and isolated settings."""

    def __init__(self, path: Path, name: str = "demo", object_format: str = "sha1") -> None:
        """Create an empty repository that ignores the settings of this computer."""
        self.path = path
        self.config = RepoConfig(name=name, path=str(path))
        self._time = _START
        path.mkdir(parents=True)
        self.git("init", "-q", "-b", "main", f"--object-format={object_format}")

    def git(self, *arguments: str) -> str:
        """Run Git with fixed authors and return its output."""
        environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Author",
            "GIT_AUTHOR_EMAIL": "author@localhost",
            "GIT_AUTHOR_DATE": "1000000000 +0000",
            "GIT_COMMITTER_NAME": "Author",
            "GIT_COMMITTER_EMAIL": "author@localhost",
            "GIT_COMMITTER_DATE": f"{self._time} +0000",
        }
        command = ["git", "-C", str(self.path), *arguments]
        return subprocess.run(command, env=environment, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message: str = "Change", **files: str | bytes | None) -> str:
        """Write, remove and commit files given by name; return the full identifier."""
        return self.commit_files(files, message)

    def commit_files(self, files: dict[str, str | bytes | None], message: str = "Change") -> str:
        """Commit files with any names, one minute after the previous commit."""
        for name, content in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if content is None:
                target.unlink()
            else:
                target.write_bytes(content.encode() if isinstance(content, str) else content)
        self._time += 60
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture(name="repo", params=["sha1", "sha256"])
def repo_fixture(tmp_path: Path, request: pytest.FixtureRequest) -> Repo:
    """Create a repository of each supported object format."""
    return Repo(tmp_path / "repo", object_format=request.param)


def _client(*repos: RepoConfig) -> TestClient:
    """Serve only the commit endpoints."""
    app = FastAPI()
    app.include_router(create_router(repos))
    return TestClient(app)


def _details(repo: Repo, sha: str) -> dict:
    """Read one commit through its endpoint."""
    response = _client(repo.config).get(f"/v1/commits/demo/{sha}")
    assert response.status_code == 200
    return response.json()


def _lines(repo: Repo, sha: str, index: int = 0, offset: int = 0) -> dict:
    """Read one page of a file through its endpoint."""
    response = _client(repo.config).get(f"/v1/commits/demo/{sha}/files/{index}", params={"offset": offset})
    assert response.status_code == 200
    return response.json()


def _short(page: dict) -> list[tuple]:
    """Shorten the lines of a page for comparison."""
    return [(line["kind"], line["old"], line["new"], line["text"]) for line in page["lines"]]


def test_list_joins_repositories_by_committer_time(tmp_path: Path) -> None:
    """The newest commits of all repositories are joined, with full identifiers."""
    first, second = Repo(tmp_path / "a", "a"), Repo(tmp_path / "b", "b", "sha256")
    shas = [first.commit(f"First key {_SECRET}", x="1"), second.commit("Second", x="1"), first.commit("Third", x="2")]
    body = _client(first.config, second.config).get("/v1/commits").json()
    assert body == {
        "available": True,
        "commits": [
            {"repo": "a", "sha": shas[2], "subject": "Third", "time": _START + 120},
            {"repo": "a", "sha": shas[0], "subject": f"First key {HIDDEN}", "time": _START + 60},
            {"repo": "b", "sha": shas[1], "subject": "Second", "time": _START + 60},
        ],
    }
    assert [len(sha) for sha in shas] == [40, 64, 40]


def test_list_is_limited_to_fifty(tmp_path: Path) -> None:
    """Only the newest fifty commits are returned."""
    repo = Repo(tmp_path / "repo")
    for number in range(52):
        repo.commit(f"Commit {number}")
    subjects = [commit.subject for commit in list_commits([repo.config])]
    assert subjects == [f"Commit {number}" for number in range(51, 1, -1)]


def test_since_hides_older_commits_everywhere(tmp_path: Path) -> None:
    """The start time is inclusive and older commits are not found at all."""
    repo = Repo(tmp_path / "repo")
    old, new = repo.commit("Old", x="1"), repo.commit("New", x="2")
    since = datetime.fromtimestamp(_START + 120, timezone.utc)
    client = _client(RepoConfig("demo", str(repo.path), since=since))
    assert [commit["sha"] for commit in client.get("/v1/commits").json()["commits"]] == [new]
    assert client.get(f"/v1/commits/demo/{new}").status_code == 200
    for path in (f"/v1/commits/demo/{old}", f"/v1/commits/demo/{old}/files/0"):
        response = client.get(path)
        assert (response.status_code, response.json()) == (404, {"detail": "not found"})


def test_unavailable_repositories(tmp_path: Path) -> None:
    """One broken repository is skipped, and only a complete outage is an error."""
    repo = Repo(tmp_path / "repo")
    sha = repo.commit(x="1")
    broken = RepoConfig("broken", str(tmp_path / "missing"))
    assert [commit.sha for commit in list_commits([broken, repo.config])] == [sha]
    client = _client(broken)
    for path in ("/v1/commits", f"/v1/commits/broken/{sha}", f"/v1/commits/broken/{sha}/files/0"):
        response = client.get(path)
        assert (response.status_code, response.json()) == (503, {"detail": "git error"})
    assert _client().get("/v1/commits").json() == {"commits": [], "available": False}


def test_unknown_commits_are_not_found(tmp_path: Path) -> None:
    """Unknown names and anything that is not a commit identifier are not found."""
    repo = Repo(tmp_path / "repo")
    sha = repo.commit(x="1")
    repo.git("branch", "abcdef12")
    client = _client(repo.config)
    tree = repo.git("rev-parse", "HEAD^{tree}")
    for name in ("0" * 40, sha[:6], sha.upper(), "HEAD", "--all", "abcdef12", tree):
        assert client.get(f"/v1/commits/demo/{name}").status_code == 404
    assert client.get(f"/v1/commits/other/{sha}").status_code == 404
    assert client.get(f"/v1/commits/demo/{sha}/files/1").status_code == 404
    assert client.get(f"/v1/commits/demo/{sha}/files/-1").status_code == 404
    assert client.get(f"/v1/commits/demo/{sha}/files/0", params={"offset": -1}).status_code == 422


def test_details_describe_every_kind_of_change(repo: Repo) -> None:
    """Every kind of change has its status, names and counters."""
    moved = "".join(f"line {number}\n" for number in range(20))
    repo.commit_files({"gone": "1\n2\n", "old name": moved, "same": moved + "x\n", "b": b"\0\1", "mode": "m\n"})
    (repo.path / "old name").rename(repo.path / "new name")
    (repo.path / "same").rename(repo.path / "same2")
    (repo.path / "mode").chmod(0o755)
    sha = repo.commit_files(
        {"gone": None, "new name": moved + "more\n", "b": b"\0\2", "secrets/a": "k\n"},
        f"Subject\n\nBody {_SECRET}\nsecond",
    )
    result = _details(repo, sha[:10])
    files = result.pop("files")
    assert result == {
        "repo": "demo",
        "sha": sha,
        "subject": "Subject",
        "time": _START + 120,
        "body": f"Body {HIDDEN}\nsecond",
        "additions": 2,
        "deletions": 2,
        "more_files": 0,
    }
    keys = ("index", "path", "old_path", "status", "additions", "deletions", "binary", "hidden")
    assert [tuple(file[key] for key in keys) for file in files] == [
        (0, "b", None, "modified", 0, 0, True, False),
        (1, "gone", None, "deleted", 0, 2, False, False),
        (2, "mode", None, "modified", 0, 0, False, False),
        (3, "new name", "old name", "renamed", 1, 0, False, False),
        (4, "same2", "same", "renamed", 0, 0, False, False),
        (5, "secrets/a", None, "added", 1, 0, False, True),
    ]
    empty = {"lines": [], "next_offset": None, "too_large": False}
    assert [_lines(repo, sha, index) == empty for index in range(6)] == [True, False, True, False, True, True]
    assert _short(_lines(repo, sha, 3))[-1] == ("added", None, 21, "more")


def test_first_and_merge_commits(repo: Repo) -> None:
    """A first commit is compared with nothing and a merge with its first parent."""
    first = repo.commit(a="1\n")
    repo.git("checkout", "-q", "-b", "side")
    repo.commit(side="s\n")
    repo.git("checkout", "-q", "main")
    repo.commit(a="2\n")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge", "side")
    assert _short(_lines(repo, first)) == [("hunk", None, None, "@@ -0,0 +1 @@"), ("added", None, 1, "1")]
    merge = _details(repo, repo.git("rev-parse", "HEAD"))
    assert [(file["path"], file["status"]) for file in merge["files"]] == [("side", "added")]


def test_file_list_is_limited_but_sums_are_complete(tmp_path: Path) -> None:
    """Skipped files are counted and included in the sums."""
    repo = Repo(tmp_path / "repo")
    sha = repo.commit_files({f"f{number:03}": "x\n" for number in range(301)})
    result = _details(repo, sha)
    assert (len(result["files"]), result["more_files"], result["additions"]) == (300, 1, 301)
    assert result["files"][299]["index"] == 299


def test_lines_have_numbers_and_three_lines_of_context(repo: Repo) -> None:
    """Numbers follow both versions, also for lines that look like patch headings."""
    before = [f"l{number}" for number in range(1, 21)]
    after = before.copy()
    after[4:5] = ["-- new", "@@ -1 +1 @@", "++ x\fy\r"]
    after[20] = "déjà vu"
    repo.commit(a="\n".join(before))
    sha = repo.commit(a="\n".join(after))
    assert _short(_lines(repo, sha)) == [
        ("hunk", None, None, "@@ -2,7 +2,9 @@ l1"),
        ("context", 2, 2, "l2"),
        ("context", 3, 3, "l3"),
        ("context", 4, 4, "l4"),
        ("removed", 5, None, "l5"),
        ("added", None, 5, "-- new"),
        ("added", None, 6, "@@ -1 +1 @@"),
        ("added", None, 7, "++ x\fy"),
        ("context", 6, 8, "l6"),
        ("context", 7, 9, "l7"),
        ("context", 8, 10, "l8"),
        ("hunk", None, None, "@@ -16,5 +18,5 @@ l15"),
        ("context", 16, 18, "l16"),
        ("context", 17, 19, "l17"),
        ("context", 18, 20, "l18"),
        ("removed", 19, None, "l19"),
        ("added", None, 21, "déjà vu"),
        ("context", 20, 22, "l20"),
    ]


def test_pages_cut_lines_and_hide_secrets_first(tmp_path: Path) -> None:
    """Secrets are hidden before paging and cutting, also across both limits."""
    repo = Repo(tmp_path / "repo")
    key = ["-----BEGIN " + "PRIVATE KEY-----", *["abcd" * 15] * 6, "-----END " + "PRIVATE KEY-----"]
    lines = ["x" * 1000, "y" * 1001, "z" * 980 + " " + _SECRET, *["plain"] * 493, *key, "last"]
    content = "\n".join(lines).encode() + b"\n\xff\n"
    sha = repo.commit_files({"a": content})
    first, second = _lines(repo, sha), _lines(repo, sha, offset=500)
    texts = [line["text"] for line in first["lines"] + second["lines"]]
    assert texts[1:4] == ["x" * 1000, "y" * 997 + "...", "z" * 980 + " " + HIDDEN]
    assert texts[497:] == [*[HIDDEN] * 8, "last", "\ufffd"]
    assert (len(first["lines"]), first["next_offset"], second["next_offset"]) == (500, 500, None)
    assert _lines(repo, sha, offset=9999) == {"lines": [], "next_offset": None, "too_large": False}


def test_hunk_heading_does_not_show_a_secret(tmp_path: Path) -> None:
    """The line repeated in a fragment heading is hidden too."""
    repo = Repo(tmp_path / "repo")
    lines = [f'password = "{"long" * 3}"', *[" x"] * 10]
    repo.commit(a="\n".join(lines))
    sha = repo.commit(a="\n".join([*lines, " y"]))
    assert _lines(repo, sha)["lines"][0]["text"].endswith(f'@@ password = "{HIDDEN}"')


def test_too_large_change_is_reported(tmp_path: Path) -> None:
    """A huge change gives a clear answer instead of an error."""
    repo = Repo(tmp_path / "repo")
    sha = repo.commit(a="0123456789\n" * (MAX_OUTPUT_BYTES // 11))
    assert _lines(repo, sha) == {"lines": [], "next_offset": None, "too_large": True}


@pytest.mark.parametrize("name", ["a b", "déjà vu", 'quo"te', "new\nline", "*", "[a]", ":(top)x", "-p", "a\tb"])
def test_unusual_names_work(tmp_path: Path, name: str) -> None:
    """Unusual names select exactly one file and are returned unchanged."""
    repo = Repo(tmp_path / "repo")
    sha = repo.commit_files({name: "right\n", "a": "wrong\n"})
    index = next(file["index"] for file in _details(repo, sha)["files"] if file["path"] == name)
    assert _short(_lines(repo, sha, index))[1:] == [("added", None, 1, "right")]
    (repo.path / name).rename(repo.path / "moved")
    sha = repo.commit_files({"moved": "right\n"})
    assert _details(repo, sha)["files"][0]["old_path"] == name


def test_file_replaced_by_a_folder_shows_only_itself(tmp_path: Path) -> None:
    """A folder with the name of a removed file does not add its own lines."""
    repo = Repo(tmp_path / "repo")
    repo.commit_files({"a": "file\n"})
    (repo.path / "a").unlink()
    sha = repo.commit_files({"a/b": "other\n"})
    assert [file["path"] for file in _details(repo, sha)["files"]] == ["a", "a/b"]
    assert _short(_lines(repo, sha))[1:] == [("removed", 1, None, "file")]


def test_repository_settings_cannot_start_programs(tmp_path: Path) -> None:
    """No setting or attribute of a repository starts a program."""
    repo = Repo(tmp_path / "repo")
    marker, trap = tmp_path / "started", tmp_path / "trap.sh"
    trap.write_text(f'#!/bin/sh\necho "$0 $*" >> "{marker}"\ncat "$1" 2>/dev/null\n', encoding="utf-8")
    trap.chmod(0o755)
    repo.commit_files({".gitattributes": "* diff=trap\n", "a": "1\n"})
    sha = repo.commit(a="2\n")
    # A signature that is never checked, only used to start the configured program.
    raw = repo.git("cat-file", "commit", sha)
    heading, message = raw.split("\n\n", 1)
    signature = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abcd\n -----END PGP SIGNATURE-----"
    (repo.path / ".git" / "signed").write_text(f"{heading}\n{signature}\n\n{message}\n", encoding="utf-8")
    sha = repo.git("hash-object", "-t", "commit", "-w", ".git/signed")
    repo.git("update-ref", "HEAD", sha)
    for setting in (
        *("diff.external", "diff.trap.command", "diff.trap.textconv", "core.fsmonitor", "core.pager", "pager.log"),
        *("gpg.program", "core.sshCommand", "core.editor", "interactive.diffFilter"),
    ):
        repo.git("config", setting, str(trap))
    for setting in ("log.showSignature", "color.ui", "diff.noprefix", "diff.suppressBlankEmpty"):
        repo.git("config", setting, "always" if setting == "color.ui" else "true")
    subprocess.run(["git", "-C", str(repo.path), "log", "-p", "-1"], check=True, capture_output=True)
    assert marker.exists()
    marker.unlink()
    assert list_commits([repo.config])[0].sha == sha
    assert _details(repo, sha)["additions"] == 1
    assert _short(_lines(repo, sha))[1:] == [("removed", 1, None, "1"), ("added", None, 1, "2")]
    assert not marker.exists()


def test_unexpected_output_is_an_error(tmp_path: Path) -> None:
    """Output that is not from Git does not break the server."""
    code = "print('a' * 40 + '\\0x\\0\\0s\\0b', end='')"
    client = _client(RepoConfig(name="demo", path=str(tmp_path), git=(sys.executable, "-c", code)))
    for path in ("/v1/commits", "/v1/commits/demo/aaaaaaaa"):
        assert client.get(path).status_code == 503


def test_patch_without_known_blobs_keeps_all_parts() -> None:
    """A change of a file type has two parts and both are shown."""
    part = b"diff --git a/x b/x\nindex %s\n--- a/x\n+++ b/x\n@@ -%s +%s @@\n%s\n"
    patch = part % (b"aa..00", b"1", b"0,0", b"-old") + part % (b"00..bb", b"0,0", b"1", b"+new")
    lines = parse_patch(patch, (b"aa", b"bb"))
    assert [(line.kind, line.text) for line in lines if line.kind != "hunk"] == [("removed", "old"), ("added", "new")]


@pytest.mark.parametrize(
    ("text", "timestamp", "expected"),
    [
        ("Coder – new commit 4a3c80b (demo) work\n\nbody", _START, {"repo": "demo", "sha": "4a3c80b"}),
        ("new commit 4a3c80b (demo)", _START - 1, None),
        ("new commit 4a3c80b (other)", _START, None),
        ("new commit 4A3C80B (demo)", _START, None),
        ("first line\ncommit 4a3c80b (demo)", _START, None),
        ("commit 4a3c8 (demo)", _START, None),
    ],
)
def test_mentioned_commit(text: str, timestamp: float, expected: dict[str, str] | None) -> None:
    """Only a full mention in the first line of a new message is recognized."""
    config = RepoConfig("demo", "/missing", since=datetime.fromtimestamp(_START, timezone.utc))
    assert mentioned_commit(text, timestamp, [config]) == expected


def test_endpoints_require_a_signature(tmp_path: Path) -> None:
    """The application protects every commit endpoint."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", repos=(RepoConfig("demo", "/x"),))
    client = TestClient(create_app(settings))
    for path in ("/v1/commits", "/v1/commits/demo/4a3c80b", "/v1/commits/demo/4a3c80b/files/0"):
        assert client.get(path).status_code == 401
