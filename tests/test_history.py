"""Local history, problems while typing, formatting."""

import re
import subprocess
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


def test_a_link_and_a_folder_are_not_versions_of_a_file(api, task, base) -> None:
    """Git keeps the name a link leads to: written through the link, it ruined the other file."""
    write(task.worktree, {"real.txt": "precious", "was/inside.txt": "x"})
    Path(task.worktree, "link.txt").symlink_to("real.txt")
    link, folder = at_a_turn(task, "link.txt"), {"path": "was"}
    Path(task.worktree, "was/inside.txt").unlink()
    Path(task.worktree, "was").rmdir()
    write(task.worktree, {"real.txt": "changed", "was": "a file now"})
    for body, name, text in ((link, "real.txt", "changed"), (link | folder, "was", "a file now")):
        assert api.get(f"{base}/history/", {"path": body["path"]}).json() == []
        assert api.post(f"{base}/history/", body, format="json").status_code == 409
        assert Path(task.worktree, name).read_text() == text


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
