"""Local history, problems while typing, formatting."""

import pytest

from tests.test_tools import write
from workbench.models import FileVersion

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
