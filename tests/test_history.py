"""Local history, problems while typing, formatting."""

import re
import subprocess
import zlib
from pathlib import Path

import pytest

from tests.test_tools import write
from workbench.models import FileVersion, Message
from workbench.services import git

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def base(task):
    return f"/api/tasks/{task.pk}"


def save(api, base, path: str, old: str, new: str) -> None:
    body = {"path": path, "content": new, "expected": old}
    assert api.put(f"{base}/file/", body, format="json").status_code == 200


def test_typing_keeps_the_version_before(api, task, base) -> None:
    write(task.worktree, {"a.txt": "one\n"})
    save(api, base, "a.txt", "one\n", "two\n")
    save(api, base, "a.txt", "two\n", "three\n")
    [version] = api.get(f"{base}/history/", {"path": "a.txt"}).json()
    [file] = api.get(f"{base}/history/", {"path": "a.txt", "version": version["id"]}).json()
    assert [line["text"] for line in file["lines"] if line["kind"] == "del"] == ["one"]
    body = {"path": "a.txt", "version": version["id"]}
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    with open(f"{task.worktree}/a.txt") as file:
        assert file.read() == "one\n"
    assert len(api.get(f"{base}/history/", {"path": "a.txt"}).json()) == 2


def test_a_deleted_file_comes_back(api, task, base) -> None:
    write(task.worktree, {"b/c.txt": "precious"})
    api.post(f"{base}/files/", {"action": "delete", "path": "b/c.txt"}, format="json")
    [gone] = api.get(f"{base}/history/").json()
    assert gone["path"] == "b/c.txt"
    [version] = api.get(f"{base}/history/", {"path": "b/c.txt"}).json()
    body = {"path": "b/c.txt", "version": version["id"]}
    api.post(f"{base}/history/", body, format="json")
    with open(f"{task.worktree}/b/c.txt") as file:
        assert file.read() == "precious"
    assert api.get(f"{base}/history/").json() == []


# GIT_ATTR_SOURCE came with git 2.41.
FOUND = re.search(r"(\d+)\.(\d+)", subprocess.check_output(["git", "version"], text=True))
OLD_GIT = tuple(map(int, FOUND.groups())) < (2, 41)

BYTES = pytest.mark.parametrize(
    "before",
    ["perch\u00e9\n".encode("latin-1"), b"\x89PNG\r\n\x1a\n\x00\xff", "s\u00ec\r\nno\n".encode()],
    ids=["latin-1", "picture", "windows-lines"],
)


@BYTES
def test_a_copy_comes_back_byte_by_byte(api, task, base, before) -> None:
    file = Path(task.worktree, "odd.dat")
    file.write_bytes(before)
    api.post(f"{base}/files/", {"action": "delete", "path": "odd.dat"}, format="json")
    [version] = api.get(f"{base}/history/", {"path": "odd.dat"}).json()
    body = {"path": "odd.dat", "version": version["id"]}
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert file.read_bytes() == before


def at_a_turn(task, path: str) -> dict[str, str]:
    """The files as they are now become the ones before a turn."""
    saved = git.checkpoint(task)
    Message.objects.create(task=task, role="user", text="Change it", checkpoint=saved)
    return {"path": path, "version": f"c{saved}"}


@BYTES
def test_a_file_comes_back_byte_by_byte_from_before_a_turn(api, task, base, before) -> None:
    file = Path(task.worktree, "odd.dat")
    file.write_bytes(before)
    body = at_a_turn(task, "odd.dat")
    file.write_text("changed by the agent")
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert file.read_bytes() == before


def test_line_ends_that_git_converts_come_back_too(api, task, base) -> None:
    """Git keeps them as \\n and gives back \\r\\n: so must the history."""
    write(task.worktree, {".gitattributes": "*.bat text eol=crlf\n"})
    file = Path(task.worktree, "run.bat")
    file.write_bytes(b"echo one\r\necho two\r\n")
    body = at_a_turn(task, "run.bat")
    file.write_text("changed by the agent")
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert file.read_bytes() == b"echo one\r\necho two\r\n"


@pytest.mark.skipif(OLD_GIT, reason="this git reads .gitattributes from the folder only")
@pytest.mark.parametrize(
    ("rules", "later", "before"),
    [("", "*.bat text eol=crlf\n", b"one\n"), ("*.bat text eol=crlf\n", "", b"one\r\n")],
    ids=["rule-added", "rule-removed"],
)
def test_line_ends_follow_the_rules_of_then(api, task, base, rules, later, before) -> None:
    write(task.worktree, {".gitattributes": rules})
    file = Path(task.worktree, "run.bat")
    file.write_bytes(before)
    body = at_a_turn(task, "run.bat")
    write(task.worktree, {".gitattributes": later, "run.bat": "changed by the agent"})
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert file.read_bytes() == before


def test_a_file_that_was_not_there_yet_stays_as_it_is(api, task, base) -> None:
    body = at_a_turn(task, "new.txt")
    write(task.worktree, {"new.txt": "mine"})
    assert api.post(f"{base}/history/", body, format="json").status_code == 409
    assert Path(task.worktree, "new.txt").read_text() == "mine"


def test_a_version_that_git_cannot_rebuild_is_not_written(api, task, base) -> None:
    """For example a file of Git LFS on a machine that does not have it any more."""
    for name, value in (("clean", "cat"), ("smudge", "false"), ("required", "true")):
        git.git(task.worktree, "config", f"filter.gone.{name}", value)
    write(task.worktree, {".gitattributes": "*.big filter=gone\n", "a.big": "one"})
    body = at_a_turn(task, "a.big")
    write(task.worktree, {"a.big": "mine"})
    assert api.post(f"{base}/history/", body, format="json").status_code == 409
    assert Path(task.worktree, "a.big").read_text() == "mine"


def test_the_filters_of_a_project_do_not_see_the_secrets_of_banco(
    api, task, base, tmp_path, monkeypatch
) -> None:
    """They are programs of the project, and git starts them to rebuild a version."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "the login")
    seen = tmp_path / "seen"
    git.git(task.worktree, "config", "filter.look.smudge", f"env >> '{seen}'; cat")
    write(task.worktree, {".gitattributes": "*.big filter=look\n", "a.big": "one"})
    body = at_a_turn(task, "a.big")
    write(task.worktree, {"a.big": "mine"})
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert Path(task.worktree, "a.big").read_text() == "one"
    assert "PATH=" in seen.read_text() and "the login" not in seen.read_text()


def test_a_link_and_a_folder_are_not_versions_of_a_file(api, task, base) -> None:
    """Git keeps the name a link leads to: written through the link, it ruined the other file."""
    write(task.worktree, {"real.txt": "precious", "was/inside.txt": "x"})
    Path(task.worktree, "link.txt").symlink_to("real.txt")
    link = at_a_turn(task, "link.txt")
    Path(task.worktree, "was/inside.txt").unlink()
    Path(task.worktree, "was").rmdir()
    write(task.worktree, {"real.txt": "changed", "was": "a file now"})
    cases = [("link.txt", "real.txt", "changed")]
    cases += [(path, "was", "a file now") for path in ("was", "was/")]
    for path, name, text in cases:
        body = link | {"path": path}
        assert api.get(f"{base}/history/", {"path": body["path"]}).json() == []
        assert api.post(f"{base}/history/", body, format="json").status_code == 409
        assert Path(task.worktree, name).read_text() == text


@pytest.mark.parametrize("kind", ["copy", "turn"])
@pytest.mark.parametrize("away", [False, True], ids=["link-inside", "link-outside"])
def test_a_file_that_became_a_link_comes_back_when_the_link_is_deleted(
    api, task, base, tmp_path, kind, away
) -> None:
    """Written through the link, its old text ended up in the file the link leads to."""
    write(task.worktree, {"a.txt": "one"})
    other = tmp_path / "outside.txt" if away else Path(task.worktree, "real.txt")
    other.write_text("precious")
    body = at_a_turn(task, "a.txt")
    if kind == "copy":
        save(api, base, "a.txt", "one", "two")
        body["version"] = f"v{FileVersion.objects.get().pk}"
    file = Path(task.worktree, "a.txt")
    file.unlink()
    file.symlink_to(other)
    ids = [version["id"] for version in api.get(f"{base}/history/", {"path": "a.txt"}).json()]
    assert body["version"] in ids
    shown = api.get(f"{base}/history/", body).json()[0]["lines"]
    assert [line["text"] for line in shown if line["kind"] == "del"] == ["one"]
    assert "precious" not in str(shown)
    assert api.post(f"{base}/history/", body, format="json").status_code == 409
    assert file.is_symlink()
    gone = {"action": "delete", "path": "a.txt"}
    assert api.post(f"{base}/files/", gone, format="json").status_code == 200
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert other.read_text() == "precious"
    assert not file.is_symlink() and file.read_text() == "one"


def test_what_is_written_through_a_link_belongs_to_the_file_it_changes(api, task, base) -> None:
    write(task.worktree, {"real.txt": "one"})
    link = Path(task.worktree, "link.txt")
    link.symlink_to("real.txt")
    save(api, base, "link.txt", "one", "two")
    assert api.get(f"{base}/history/", {"path": "link.txt"}).json() == []
    version = api.get(f"{base}/history/", {"path": "real.txt"}).json()[0]["id"]
    body = {"path": "real.txt", "version": version}
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert link.is_symlink() and link.read_text() == "one"


@pytest.mark.parametrize("path", ["../out.txt", "..", ".git", ".git/config", "away/out.txt"])
def test_a_version_stays_in_the_folder_of_the_work(api, task, base, tmp_path, path) -> None:
    Path(task.worktree, "away").symlink_to(tmp_path)
    kept = FileVersion.objects.create(
        project=task.project, root=task.worktree, path=path, content=zlib.compress(b"x")
    )
    body = {"path": path, "version": f"v{kept.pk}"}
    assert api.post(f"{base}/history/", body, format="json").status_code == 409
    assert not (tmp_path / "out.txt").exists()


def test_versions_belong_to_their_file(api, task, base) -> None:
    write(task.worktree, {"a.txt": "one", "b.txt": "x"})
    save(api, base, "a.txt", "one", "two")
    version = f"v{FileVersion.objects.get().pk}"
    query = {"path": "b.txt", "version": version}
    assert api.get(f"{base}/history/", query).status_code == 409
    query = {"path": "a.txt", "version": "cHEAD"}
    assert api.get(f"{base}/history/", query).status_code == 409


def test_python_problems_with_a_fix(api, base) -> None:
    body = {"path": "x.py", "content": "import os\nprint(missing)\n"}
    found = {
        item["code"]: item for item in api.post(f"{base}/inspect/", body, format="json").json()
    }
    assert found["F401"]["severity"] == "warning"
    assert found["F401"]["fix"]["edits"][0]["line"] == 1
    assert (found["F821"]["severity"], found["F821"]["line"]) == ("error", 2)
    body = {"path": "x.py", "content": "def f(:\n"}
    assert api.post(f"{base}/inspect/", body, format="json").json()[0]["severity"] == "error"


def test_formatting(api, base) -> None:
    body = {"path": "x.py", "content": "x = {'a':1}\n"}
    assert api.post(f"{base}/format/", body, format="json").json()["content"] == 'x = {"a": 1}\n'
    body = {"path": "x.py", "content": "def f(:\n"}
    assert api.post(f"{base}/format/", body, format="json").status_code == 409
    body = {"path": "x.ts", "content": "let a=1"}
    assert "Prettier" in str(api.post(f"{base}/format/", body, format="json").json())
